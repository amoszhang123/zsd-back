"""AI 报价：按图纸原料尺寸 × 材质单价(元/公斤)计算每条明细的建议单价（不参考历史报价）。

口径（2026-12-18 调整）：
  * 不再读取/参考历史合同报价；来源只认「该明细关联的图纸 + 材质价格表」；
  * 原料单价 = 图纸零件长/宽/厚 → 原料长宽 +5mm、厚度取标准规格 → × 密度 × 元/公斤
    （与 quote_material.compute_drawing_row 的 material_cost 同口径，不含上浮）；
  * 建议单价 = 原料（材料）成本 × (1 + 报价单上浮%，默认 5%)；
  * 逐条写回 quote_items.price，price_source='ai'（人工改价后由 PATCH 改为 'human'）；
  * 缺少图纸 / 长宽厚 / 材质密度 / 材料单价时不给建议价（null），basis 写明原因，
    由业务员补资料或手工核价，不拿历史价兜底。
"""

from __future__ import annotations

from sqlalchemy.orm import Session, joinedload

from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteDrawing
from app.quote_material import compute_drawing_row


class AiJobError(Exception):
    """可预期的业务失败：原因直接展示给用户。"""

    def __init__(self, message: str, usage: dict | None = None):
        super().__init__(message)
        # 已经调用过模型才失败的场景，token 仍要记账（纯原料计算不耗 token）
        self.usage = usage or {}


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def _fmt(value) -> str:
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return "—"


def _load_drawing_map(db: Session, quote_id: str) -> dict[int, QuoteDrawing]:
    """该报价单每个明细关联的最早一张图纸（与图纸材料估价 apply 的第一张口径一致）。"""
    drawings = (
        db.query(QuoteDrawing)
        .filter(QuoteDrawing.quote_id == quote_id, QuoteDrawing.item_id.isnot(None))
        .order_by(QuoteDrawing.id)
        .all()
    )
    picked: dict[int, QuoteDrawing] = {}
    for d in drawings:
        picked.setdefault(int(d.item_id), d)
    return picked


def _run_estimate_items(db: Session, quote: Quote, job, items: list[QuoteItem]) -> tuple[dict, dict, list[dict]]:
    """对给定明细列表按原料计算建议单价并写回。不提交事务，由 worker 统一提交。"""
    job.step = "正在读取图纸原料尺寸与材质价格…"
    db.flush()

    prices = db.query(MaterialPrice).order_by(MaterialPrice.id).all()
    drawing_map = _load_drawing_map(db, quote.id)
    items_by_id = {it.id: it for it in items}
    markup = float(quote.material_markup if quote.material_markup is not None else 5.0)

    job.step = "正在按图纸原料尺寸计算建议单价…"
    db.flush()

    results: list[dict] = []
    audit_changes: list[dict] = []
    applied = 0
    for it in items:
        d = drawing_map.get(it.id)
        if d is None:
            calc = None
            reason = "未上传并关联该明细的图纸，无法按原料计算"
        else:
            calc = compute_drawing_row(d, items_by_id, prices, markup)
            reason = calc.get("block_reason") or "无法计算原料成本"

        if calc is not None and calc.get("can_apply"):
            suggested = calc.get("estimated_price")
            confidence = 0.9
            basis = (
                f"图纸原料 {_fmt(calc.get('stock_length'))}×{_fmt(calc.get('stock_width'))}"
                f"×{_fmt(calc.get('stock_thickness'))}mm × {_fmt(calc.get('density'))}g/cm³"
                f" @ {_fmt(calc.get('price_per_kg'))}元/公斤 → 材料成本 "
                f"{float(calc.get('material_cost') or 0):.4f} × (1+{markup:g}%) = "
                f"{_fmt(suggested)}"
            )[:200]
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
        else:
            suggested = None
            confidence = 0.0
            applied_flag = False
            basis = _clean(reason)[:200]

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
        "summary": (
            f"按图纸原料尺寸与材质单价（元/公斤）计算，不参考历史报价（上浮 {markup:g}%）"
        ),
        "applied_count": applied,
        "total_count": len(items),
    }
    return result, {}, audit_changes


def estimate_quote(db: Session, job) -> dict:
    """执行一次整单估价（按图纸原料计算）。"""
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

    result, usage, audit_changes = _run_estimate_items(db, quote, job, items)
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
    """只给一条明细按图纸原料计算建议单价。"""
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

    result, usage, audit_changes = _run_estimate_items(db, quote, job, [item])
    result["quote_id"] = quote_id
    result["item_id"] = item.id
    result["seq"] = item.seq
    return {"result": result, "usage": usage, "audit_changes": audit_changes}
