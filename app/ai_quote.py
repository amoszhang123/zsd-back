"""AI 报价：按报价记录单的材料/数量 + 历史合同单价，给每条明细预估含税单价。

口径（2026-12-15 定）：
  * 输入只发结构化行字段（品类/物料号/品名/规格型号/用量/单位/品牌），
    不带客户名、合同号、金额汇总等敏感信息；不发任何原文件内容。
  * 参考价来自「已确认接单」的历史合同明细：先按 物料号+品名+规格型号 精确匹配，
    没有再按同物料号、再按同品名兜底，每条最多带 5 条最近样本。
  * 输出：逐条「建议单价 + 置信度 + 依据」，由 worker 直接写回 quote_items.price
    并标 price_source='ai'（人工改价后由 PATCH 改成 'human'）。
  * 无历史参考时模型可给 null（需人工核价），也可保守估一个低价低置信度。
"""

from __future__ import annotations

import json

from sqlalchemy.orm import Session, joinedload

from app import ai_client
from app.models.contract import ContractItem
from app.models.order import Order, OrderStep
from app.models.quote import Quote, QuoteItem
from app.config import settings

ACCEPT_STEP = 0          # OrderStep.sort_order：接单
CONFIRMED_STEP = 1       # 走到备料即视为已确认接单（与 routers/quotes.py 口径一致）
STATUS_DONE = "done"
MAX_HISTORY = 5


class AiJobError(Exception):
    """可预期的业务失败：原因直接展示给用户。"""

    def __init__(self, message: str, usage: dict | None = None):
        super().__init__(message)
        # 已经调用过模型才失败的场景，token 仍要记账
        self.usage = usage or {}


def _clean(value) -> str:
    return " ".join(str(value or "").split())


_QUOTE_SYSTEM_PROMPT = """你是机加工/钣金制造企业的报价助手。用户导入了一张「报价记录单」，里面只有物料信息没有价格，请替业务员逐条预估含税人民币单价（元/件）。

用户消息是一个 JSON：
{"items": [{"item_id": 1, "category": "物料类别", "material_no": "物料号", "product": "品名", "model": "规格型号", "quantity": 10, "unit": "件", "brand": "品牌/材质", "match": "exact|material_no|product|", "references": [{"accepted_date": "2026-12-01", "quantity": 5, "unit_price": 65.0}, ...]}]}

references 是该行物料对应的历史合同单价样本（只来自已确认接单的合同）：
- match="exact"：物料号、品名、规格型号三项完全相同；
- match="material_no"：只有物料号相同（品名/规格可能有差异）；
- match="product"：只有品名相同（仅作弱参考）；
- match="" / references 为空：没有可用历史参考。

要求：
1. 只输出 JSON，不要 markdown、不要解释文字。结构严格为：
{"items": [{"item_id": 1, "suggested_price": 65.5, "confidence": 0.8, "basis": "..."}], "summary": "整单一句话"}
2. items 必须与输入一一对应（不要漏、不要多、item_id 原样返回）。
3. suggested_price 是含税单价（元/件，保留 2 位小数）。有精确历史参考时贴近最近且数量最接近的历史价；用量明显大于历史时可在合理范围内考虑批量折扣。相似参考只能作为弱参考。
4. confidence 取 0~1。精确参考且样本一致给 0.7~0.9；只有相似参考或样本矛盾给 0.3~0.6。
5. 完全没有历史参考时：无法判断就把 suggested_price 设为 null，basis 写「无历史参考，需人工核价」；若按品类/材质/常见工艺只能给很粗的估计，则必须标 confidence ≤ 0.3 并在 basis 注明「无历史参考，模型估算，需人工核价」。
6. basis 控制在 60 字内，写清用了哪条参考（日期/单价）或为何无参考。"""


def _confirmed_rows(db: Session):
    """取所有已确认接单合同的历史明细。

    不按物料号/品名在 SQL 里过滤：库里历史数据可能带换行/多余空格（合同导入
    留下的脏数据），先归一化再在 Python 里匹配才不会漏样本。厂里合同量级很小，
    全量取没压力（与现有 /quotes/{id}/history 的查询口径一致）。
    """
    return (
        db.query(ContractItem, Order, OrderStep)
        .join(Order, Order.id == ContractItem.order_id)
        .outerjoin(
            OrderStep,
            (OrderStep.order_id == Order.id) & (OrderStep.sort_order == ACCEPT_STEP),
        )
        .filter(Order.current_step >= CONFIRMED_STEP)
        .all()
    )


def build_items_payload(items: list[QuoteItem], rows) -> list[dict]:
    """把报价明细拼成给模型的 items（带历史参考；不含任何价格/客户信息）。"""
    exact: dict[tuple, list[dict]] = {}
    by_mat: dict[str, list[dict]] = {}
    by_product: dict[str, list[dict]] = {}

    for contract_item, order, step in rows:
        price = float(contract_item.unit_price or 0)
        if price <= 0:
            continue
        accepted = step.time if step and step.time else order.create_date
        sample = {
            "accepted_date": str(accepted or ""),
            "quantity": int(contract_item.quantity or 0),
            "unit_price": round(price, 2),
        }
        mat = _clean(contract_item.material_no)
        product = _clean(contract_item.product)
        model = _clean(contract_item.model)
        if mat:
            exact.setdefault((mat, product, model), []).append(sample)
            by_mat.setdefault(mat, []).append(sample)
        if product:
            by_product.setdefault(product, []).append(sample)

    def _recent(samples: list[dict]) -> list[dict]:
        ordered = sorted(samples, key=lambda s: s["accepted_date"] or "", reverse=True)
        return ordered[:MAX_HISTORY]

    out: list[dict] = []
    for it in sorted(items, key=lambda i: (i.seq, i.id)):
        mat = _clean(it.material_no)
        product = _clean(it.product)
        model = _clean(it.model)
        refs: list[dict] = []
        match = ""
        if mat:
            cand = exact.get((mat, product, model))
            if cand:
                refs, match = _recent(cand), "exact"
        if not refs and mat:
            cand = by_mat.get(mat)
            if cand:
                refs, match = _recent(cand), "material_no"
        if not refs and product:
            cand = by_product.get(product)
            if cand:
                refs, match = _recent(cand), "product"
        out.append({
            "item_id": it.id,
            "category": _clean(it.category),
            "material_no": mat,
            "product": product,
            "model": model,
            "quantity": int(it.quantity or 0),
            "unit": _clean(it.unit),
            "brand": _clean(it.brand),
            "match": match,
            "references": refs,
        })
    return out


def _to_price(raw) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value <= 0 or value > 1e8:
        return None
    return round(value, 2)


def _run_estimate_items(
    db: Session, job, items: list[QuoteItem]
) -> tuple[dict, dict, list[dict]]:
    """对给定明细列表跑一次模型估价并写回单价。不提交事务，由 worker 统一提交。

    返回 (result, usage, audit_changes)；整单与单条共用，保证提示词和历史参考口径一致。
    """
    job.step = "正在整理报价明细与历史合同参考价…"
    db.flush()

    rows = _confirmed_rows(db)
    payload_items = build_items_payload(items, rows)

    job.step = "正在请求模型估价…"
    db.flush()

    messages = [
        {"role": "system", "content": _QUOTE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps({"items": payload_items}, ensure_ascii=False),
        },
    ]
    obj, usage = ai_client.chat_json(
        messages, model=settings.llm_model or "deepseek-chat", max_tokens=8192
    )

    suggestions = obj.get("items")
    if not isinstance(suggestions, list):
        raise AiJobError("模型返回结构异常：缺少 items 数组", usage=usage)
    by_id: dict[int, dict] = {}
    for row in suggestions:
        if not isinstance(row, dict):
            continue
        try:
            by_id[int(row.get("item_id"))] = row
        except (TypeError, ValueError):
            continue

    results: list[dict] = []
    audit_changes: list[dict] = []
    applied = 0
    for it in items:
        row = by_id.get(it.id) or {}
        suggested = _to_price(row.get("suggested_price"))
        try:
            confidence = max(0.0, min(1.0, float(row.get("confidence") or 0)))
        except (TypeError, ValueError):
            confidence = 0.0
        basis = _clean(row.get("basis"))[:200]
        applied_flag = False
        if suggested is not None:
            before = it.price
            it.price = suggested
            it.price_source = "ai"
            applied += 1
            applied_flag = True
            before_text = "未填" if before is None else f"{before:g}"
            if before is None or abs(float(before) - suggested) > 1e-9:
                label = f"#{it.seq} {_clean(it.product) or _clean(it.material_no)}".strip()
                audit_changes.append({
                    "field": label[:40],
                    "label": f"{label} 单价"[:60],
                    "before": before_text,
                    "after": f"{suggested:g}",
                })
        results.append({
            "item_id": it.id,
            "seq": it.seq,
            "product": _clean(it.product),
            "suggested_price": suggested,
            "confidence": round(confidence, 2),
            "basis": basis,
            "applied": applied_flag,
        })

    result = {
        "items": results,
        "summary": _clean(obj.get("summary"))[:300],
        "applied_count": applied,
        "total_count": len(items),
    }
    return result, usage, audit_changes


def estimate_quote(db: Session, job) -> dict:
    """执行一次整单估价。"""
    quote = (
        db.query(Quote)
        .options(joinedload(Quote.items))
        .filter(Quote.id == job.target_id)
        .first()
    )
    if not quote:
        raise AiJobError(f"报价记录单不存在: {job.target_id}")
    items = sorted(quote.items, key=lambda i: (i.seq, i.id))
    if not items:
        raise AiJobError("报价记录单没有明细")

    result, usage, audit_changes = _run_estimate_items(db, job, items)
    result["quote_id"] = quote.id
    return {"result": result, "usage": usage, "audit_changes": audit_changes}


# 单条明细任务的 target_id 形如 "<quote_id>#<item_id>"
ITEM_TARGET_SEP = "#"


def split_item_target(target_id: str) -> tuple[str, int]:
    quote_id, sep, raw = (target_id or "").rpartition(ITEM_TARGET_SEP)
    if not sep or not quote_id:
        raise AiJobError(f"单条估价任务目标格式错误: {target_id}")
    try:
        return quote_id, int(raw)
    except ValueError:
        raise AiJobError(f"单条估价任务目标格式错误: {target_id}")


def estimate_quote_item(db: Session, job) -> dict:
    """只给一条明细估价（与整单同口径：材料/数量 + 历史合同参考价）。"""
    quote_id, item_id = split_item_target(job.target_id or "")
    quote = (
        db.query(Quote)
        .options(joinedload(Quote.items))
        .filter(Quote.id == quote_id)
        .first()
    )
    if not quote:
        raise AiJobError(f"报价记录单不存在: {quote_id}")
    item = next((i for i in quote.items if i.id == item_id), None)
    if item is None:
        raise AiJobError(f"报价明细不存在: {item_id}")

    result, usage, audit_changes = _run_estimate_items(db, job, [item])
    result["quote_id"] = quote_id
    result["item_id"] = item.id
    result["seq"] = item.seq
    return {"result": result, "usage": usage, "audit_changes": audit_changes}
