"""小程序经营管理：拍照识别单据 → 自动分类 + 填单草稿。

定位：只做「看图提取字段」，不直接入账。识别结果返回前端预览，用户确认后
仍走现有 成本支出（创建采购单 + 传发票）或 费用收支（创建支出 + 传凭证）接口，
由那两条路径继续做权限、字段校验、审计与数据域隔离。

图片只在本次请求内发送给视觉模型，不落盘；确认入账时才由前端走现有上传接口
存原图（与手动补票同一条路径）。
"""

from __future__ import annotations

import base64
import json
import logging
import re
from datetime import date, datetime

from sqlalchemy.orm import Session

from app import ai_client
from app.ai_schedule import is_peak
from app.database import scoped
from app.invoice_storage import probe_image
from app.models.ai import AiJob
from app.models.cost import CostInvoice
from app.schemas.cost import CostBillDraftOut, CostBillItemDraft
from app.schemas.quick_entry import QuickEntryDraftOut, QuickEntryItemOut

log = logging.getLogger("ai_ocr")

COST_CATEGORIES = ["刀具", "油品", "材料", "劳保", "备品", "工具", "其他"]
CASH_OUT_CATEGORIES = [
    "房租", "水电", "工资", "社保", "运费", "外协", "差旅", "办公", "税费", "其他",
]
MAX_ITEMS = 50


class OcrError(Exception):
    """可预期的识别失败：消息直接展示给用户。"""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


_DOC_LABELS = {
    "vat_special": "增值税专用发票",
    "vat_general": "增值税普通发票",
    "tax_certificate": "税收完税证明",
    "order": "网购订单",
    "receipt": "小票 / 收据",
    "payroll": "工资单",
    "other": "其他单据",
}

_DOC_ALIASES = {
    "vat_special": "vat_special",
    "special": "vat_special",
    "增值税专用发票": "vat_special",
    "电子发票（增值税专用发票）": "vat_special",
    "vat_general": "vat_general",
    "general": "vat_general",
    "增值税普通发票": "vat_general",
    "普通发票": "vat_general",
    "电子发票（普通发票）": "vat_general",
    "tax_certificate": "tax_certificate",
    "税收完税证明": "tax_certificate",
    "完税证明": "tax_certificate",
    "order": "order",
    "网购订单": "order",
    "订单": "order",
    "receipt": "receipt",
    "小票": "receipt",
    "收据": "receipt",
    "工资单": "payroll",
    "工资表": "payroll",
    "payroll": "payroll",
    "other": "other",
    "其他": "other",
    "unknown": "unknown",
}

_SYSTEM_PROMPT = """你是工厂财务单据识别助手。你的唯一任务是从图片中提取财务单据字段，输出一个 JSON 对象，供小程序自动填充录入表单。

要求：
- 只输出 JSON，不要输出 Markdown 代码块、解释或多余文字。
- 只使用图片上真实可见的信息，不要编造或猜测缺失字段；确实没有的数字填 null 或 0，文本填空字符串。
- 所有金额用人民币数字（去掉 ¥、￥、元、千分位逗号），保留 2 位小数。
- 日期一律输出 YYYY-MM-DD。
"""

_USER_PROMPT = """请识别这张图片里的单据，严格返回如下结构的 JSON：
{
  "doc_type": "vat_special | vat_general | tax_certificate | order | receipt | payroll | other | unknown",
  "confidence": 0.0,
  "invoice_no": "",
  "invoice_date": "",
  "date": "",
  "counterparty": "",
  "invoice_amount": null,
  "items": [
    {"category": "", "spec": "", "quantity": 1, "unit_price": 0}
  ],
  "amount": null,
  "category": "",
  "remark": ""
}

一、先判断单据类型 doc_type：
1. 票面标题含「增值税专用发票」（含「电子发票（增值税专用发票）」）→ "vat_special"。
2. 票面标题含「增值税普通发票」「普通发票」「电子发票（普通发票）」→ "vat_general"。
3. 税收完税证明（「中华人民共和国税收完税证明」）→ "tax_certificate"。
4. 网购订单/电商订单截图（淘宝、京东、拼多多、1688、苏宁等）→ "order"。
5. 线下超市小票、收据、送货单、普通付款小票 → "receipt"。
6. 工资单/工资表 → "payroll"。
7. 其他财务相关单据 → "other"；完全不是财务单据、看不清无法识别 → "unknown"。

二、成本支出类（doc_type 为 vat_special 或 vat_general，填发票字段）：
- invoice_no：填发票号码（右上角「发票号码」，不含「发票号码：」字样），纯数字/字母。
- invoice_date：填票面「开票日期」（发票上印制的日期）。
- date：填实际交易/消费日期。优先从票面备注/订单信息里读取明确的交易、下单或支付时间
  （例如备注「…: 2026-11-16 08:09:16」→ "2026-11-16"）；票面没有明确交易日期就留空字符串，
  不要拿开票日期代替。这个日期用作成本归属月份，开票日期只做发票台账核对。
- counterparty：填销售方名称（「销售方信息」里的名称；不要填购买方）。
- invoice_amount：填「价税合计（小写）」金额（含税总额）。
- items：按票面「货物或应税劳务、服务名称」逐行提取，最多 50 行：
  * category：只能从「刀具、油品、材料、劳保、备品、工具、其他」里选一个：
    刀具=铣刀/刀片/刀柄/筒夹/钻头/丝锥等切削刀具及配件；
    油品=润滑油/切削液/防锈油等；
    材料=金属/塑料/板材等原材料；
    劳保=手套/口罩/防护用品等；
    备品=设备备件/轴承/气缸/电机等；
    工具=扳手/量具/电动工具等；
    其他=无法归入以上。
  * spec：物品名称（去掉项目名称前面的「*类别*」前缀）+ 规格型号，例如「数控刀柄 BT40」「筒夹 ER32」「米家 电动剃须刀S100黑色MSX20」；最多 200 字。
  * quantity：票面数量；quantity 为空或 0 时填 1。
  * unit_price：**含税单价**，必须按 (该行金额 + 该行税额) ÷ 数量 计算，保留 2 位小数。
    注意：专票票面的「单价」通常是不含税价，不要直接照抄；例如金额929.20、税额120.80、数量10 → unit_price=105.00。
  * 票面出现负数折扣/优惠行（金额为负）时：不要把它单独作为 item；把它并入对应上一行，数量不变，用扣减后的（金额+税额）÷数量 重算上一行的含税 unit_price。例如原行 87.19 + 税额 11.34、折扣行 -21.88 + 税额 -2.85、数量 1 → 最终 unit_price=73.80，invoice_amount=73.80。
- amount、category 留空（填 null / ""），remark 可填「发票备注」的简短摘要或留空。

三、费用收支类（doc_type 为 tax_certificate / order / receipt / payroll / other，填费用字段）：
- category：只能从「房租、水电、工资、社保、运费、外协、差旅、办公、税费、其他」里选一个。
  * tax_certificate 固定填「税费」。
  * payroll 固定填「工资」。
  * order / receipt：按商品或服务内容判断，日用品/办公用品→办公，快递/运输→运费，餐饮/住宿/车票→差旅，水电→水电，其余→其他。
- amount：实际支付/实缴/实发金额（含税合计）。
  * 工资单：如果是多人工资表，只填 1 个汇总金额（实发合计；没有实发合计就用应发合计），不要按员工拆成多条；多人的明细放进 remark 摘要。
  * 完税证明：填「实缴（退）金额」合计。
  * 网购订单：填「实付款/实付金额」；超市小票/收据：填「合计/实收」。
- date：事实发生日期。
  * 工资单：优先发放日期/制表日期；没有就取工资所属月份的最后一天。
  * 网购订单：下单或支付日期；小票/收据：交易日期。
  * 完税证明：入（退）库日期，没有就用填发日期。
- counterparty：对方名称（收款方/开票方/销售方/店铺名/平台名/超市名）；工资单填「员工工资」；完税证明填「税务机关」。
- remark：简短摘要，最多 200 字，包含品名/事由、期数、人数、订单号、原凭证号等识别到的关键信息。
  * 工资单写清楚「N 人，所属月份/发放月份」，多人时把「姓名 实发」摘要放进来。
  * 完税证明写清税种、品目、税款所属期、原凭证号。
- invoice_no 留空，items 为空数组，invoice_amount 为 null。

四、confidence 填 0~1 的数字，表示对整体识别分类与关键字段的把握。"""


def _clean_text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _to_num(value) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return 0.0
        return round(v, 2) if v == v and abs(v) != float("inf") else 0.0
    s = str(value).replace(",", "").replace("，", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return 0.0
    try:
        return round(float(m.group(0)), 2)
    except ValueError:
        return 0.0


def _parse_date_str(value) -> str:
    """从识别结果里取 YYYY-MM-DD；没有可识别日期返回空串（不拿今天兜底）。"""
    s = str(value or "").strip()
    m = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
    if not m:
        m = re.search(r"(\d{4})(\d{2})(\d{2})", s)
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 2000 <= y <= 2100:
                return date(y, mo, d).isoformat()
        except ValueError:
            pass
    return ""


def _to_date_str(value) -> str:
    return _parse_date_str(value) or date.today().isoformat()


def _pick_category(value, allowed: list[str], default: str = "其他") -> str:
    v = _clean_text(value, 50)
    if v in allowed:
        return v
    for c in allowed:
        if c != "其他" and c and c in v:
            return c
    return default


def _clean_invoice_no(value) -> str:
    s = str(value or "").strip()
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[^0-9A-Za-z-]", "", s)
    return s[:40]


def _normalize_doc_type(value) -> str:
    v = _clean_text(value, 40)
    if v in _DOC_ALIASES:
        return _DOC_ALIASES[v]
    low = v.lower()
    if low in _DOC_ALIASES:
        return _DOC_ALIASES[low]
    return "unknown"


def _record_job(
    db: Session,
    *,
    ok: bool,
    usage: dict | None,
    model: str,
    doc_type: str,
    item_count: int,
    actor_id: str,
    actor_name: str,
    started_at: datetime,
    error: str = "",
    target_id: str = "quick-entry",
    created_by_kind: str = "mp",
) -> None:
    """把本次识别记入 ai_jobs（kind=ocr，状态直接 done/failed，不入队列）。

    用途：token 用量纳入 /api/ai/status 与每日额度统计；排障能看到每次识别
    的模型、token 与失败原因。result_json 只存摘要，不存票据/工资明细。
    """
    try:
        now = datetime.now()
        u = usage or {}
        summary = json.dumps(
            {"doc_type": doc_type, "items": int(item_count)}, ensure_ascii=False
        ) if ok else ""
        db.add(
            AiJob(
                kind="ocr",
                target_id=target_id,
                status="done" if ok else "failed",
                step="已完成" if ok else "失败",
                result_json=summary,
                error=(error or "")[:480],
                attempts=1,
                model=model,
                prompt_tokens=int(u.get("prompt_tokens") or 0),
                completion_tokens=int(u.get("completion_tokens") or 0),
                cache_hit_tokens=int(u.get("cache_hit_tokens") or 0),
                is_peak=is_peak(),
                created_by=(actor_name or "")[:60],
                created_by_id=(actor_id or "")[:60],
                created_by_kind=created_by_kind,
                created_at=now,
                started_at=started_at,
                finished_at=now,
            )
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 记账失败不能掩盖真正的识别结果
        db.rollback()
        log.warning("记录 OCR 用量失败: %s", exc)


def _build_draft(db: Session, obj: dict, doc_type: str) -> QuickEntryDraftOut:
    confidence = _to_num(obj.get("confidence"))
    # 提示词约定 0~1；越界直接截到 [0,1]，不把 1.5 误当成 1.5%
    confidence = max(0.0, min(1.0, confidence))
    date_str = _to_date_str(obj.get("date"))
    counterparty = _clean_text(obj.get("counterparty") or obj.get("seller"), 200)
    remark = _clean_text(obj.get("remark"), 500)

    if doc_type in ("vat_special", "vat_general"):
        invoice_kind = "special" if doc_type == "vat_special" else "general"
        invoice_no = _clean_invoice_no(obj.get("invoice_no"))
        # 交易/消费日期（记账归属）与开票日期分开：备注/订单里有实际交易时间时
        # 成本计到交易月份，避免 11 月消费 12 月开票的票全部挤进 12 月。
        invoice_date_str = _parse_date_str(obj.get("invoice_date"))
        trans_date_str = _parse_date_str(obj.get("date"))
        purchase_date_str = trans_date_str or invoice_date_str or date.today().isoformat()
        invoice_date_str = invoice_date_str or purchase_date_str
        items_out: list[QuickEntryItemOut] = []
        for raw in (obj.get("items") or [])[:MAX_ITEMS]:
            if not isinstance(raw, dict):
                continue
            spec = _clean_text(raw.get("spec") or raw.get("name"), 200)
            spec = re.sub(r"^(\s*\*[^*]+\*)+\s*", "", spec).strip()[:200]
            qty = _to_num(raw.get("quantity"))
            if qty <= 0:
                qty = 1.0
            unit_price = _to_num(raw.get("unit_price"))
            if unit_price < 0:
                unit_price = 0.0
            if not spec and unit_price <= 0:
                continue
            items_out.append(
                QuickEntryItemOut(
                    category=_pick_category(raw.get("category"), COST_CATEGORIES),
                    spec=spec or "发票项目",
                    quantity=qty,
                    unit_price=unit_price,
                )
            )
        invoice_amount = _to_num(obj.get("invoice_amount"))
        if invoice_amount <= 0:
            invoice_amount = round(
                sum(it.quantity * it.unit_price for it in items_out), 2
            )
        if not items_out and invoice_amount > 0:
            items_out = [
                QuickEntryItemOut(
                    category="其他",
                    spec="发票金额",
                    quantity=1.0,
                    unit_price=round(invoice_amount, 2),
                )
            ]
        duplicate = False
        if invoice_no:
            duplicate = (
                db.query(CostInvoice.id)
                .filter(scoped(db, CostInvoice), CostInvoice.invoice_no == invoice_no)
                .first()
                is not None
            )
        return QuickEntryDraftOut(
            doc_type=doc_type,
            doc_type_label=_DOC_LABELS.get(doc_type, doc_type),
            target="cost",
            confidence=round(confidence, 2),
            invoice_kind=invoice_kind,
            invoice_no=invoice_no,
            supplier=counterparty,
            purchase_date=purchase_date_str,
            invoice_date=invoice_date_str,
            invoice_amount=round(invoice_amount, 2),
            items=items_out,
            duplicate_invoice=duplicate,
            remark=remark,
        )

    # 费用收支
    if doc_type == "tax_certificate":
        category = "税费"
    elif doc_type == "payroll":
        category = "工资"
    else:
        category = _pick_category(obj.get("category"), CASH_OUT_CATEGORIES)
    amount = _to_num(obj.get("amount"))
    if amount < 0:
        amount = abs(amount)
    return QuickEntryDraftOut(
        doc_type=doc_type,
        doc_type_label=_DOC_LABELS.get(doc_type, doc_type),
        target="cash",
        confidence=round(confidence, 2),
        category=category,
        amount=round(amount, 2),
        entry_date=date_str,
        counterparty=counterparty,
        remark=remark,
    )


def recognize_image(
    db: Session,
    data: bytes,
    *,
    filename: str = "",
    actor_id: str = "",
    actor_name: str = "",
) -> QuickEntryDraftOut:
    """校验图片 → deepseek-flash 识图 → 规范化草稿。失败抛 OcrError（带状态码）。"""
    started_at = datetime.now()
    _ext, mime = probe_image(data)  # 非法图片直接抛 HTTPException(400/413)
    model = settings_vision_model()
    b64 = base64.b64encode(data).decode("ascii")

    try:
        obj, usage = ai_client.chat_image_json(
            b64,
            mime,
            prompt=_USER_PROMPT,
            system=_SYSTEM_PROMPT,
            model=model,
            temperature=0.1,
            max_tokens=4096,
        )
    except ai_client.LlmError as exc:
        usage = getattr(exc, "usage", None) or {}
        _record_job(
            db, ok=False, usage=usage, model=model, doc_type="", item_count=0,
            actor_id=actor_id, actor_name=actor_name, started_at=started_at,
            error=str(exc),
        )
        raise OcrError(f"AI 识别失败：{exc}", 503) from exc

    doc_type = _normalize_doc_type(obj.get("doc_type"))
    if doc_type == "unknown":
        _record_job(
            db, ok=False, usage=usage, model=model, doc_type="unknown", item_count=0,
            actor_id=actor_id, actor_name=actor_name, started_at=started_at,
            error="无法识别为财务单据",
        )
        raise OcrError(
            "无法识别这张图片（可能不是发票、订单、小票或工资单，或照片太模糊），"
            "请重拍清晰完整的照片，或改用手动填写。",
            422,
        )

    draft = _build_draft(db, obj, doc_type)
    _record_job(
        db, ok=True, usage=usage, model=model, doc_type=doc_type,
        item_count=len(draft.items),
        actor_id=actor_id, actor_name=actor_name, started_at=started_at,
    )
    return draft


def settings_vision_model() -> str:
    from app.config import settings

    return (settings.vision_model or "deepseek-flash").strip() or "deepseek-flash"


# ============================================================ 手写账单 → 采购单草稿
#
# 与上面的「拍照记账」分开一套提示词：成本支出里要填的是「新增采购单」表单
# （供应商、购买日期、多行物品：类别/规格/数量/单价），而送货单/收据在拍照记账
# 那套里会被归到费用收支（只要一个总金额），明细就丢了。所以专门做一套：
# 只提取字段返回草稿，不落库不记账；前端回填表单由用户核对修改后再走建单接口。

_COST_BILL_SYSTEM_PROMPT = """你是工厂采购/财务的单据识别助手，从手写送货单、收据、小票、账单照片中提取采购明细，输出 JSON 供填写「新增采购单」表单。

要求：
- 只输出 JSON，不要输出 Markdown 代码块、解释或多余文字。
- 图片可能是横拍、倒置、倾斜、有阴影的，请先按文字方向正确阅读表格。
- 手写体连笔看不清时，要结合「数量 × 单价 = 金额」以及合计（大写/小写）互相校验推断；
  仍不确定就填最可能的值，并在 notes 里注明「哪一项不确定」。
- 只使用图片上真实可见的信息，不要编造不存在的明细行；空行、斜线划掉的行跳过。
- 金额为人民币数字（去掉 ¥、元、千分位逗号），保留 2 位小数；日期输出 YYYY-MM-DD。
"""

_COST_BILL_PROMPT = """请识别这张手写单据，严格返回如下结构的 JSON：
{
  "doc_type": "delivery_note | receipt | invoice | other",
  "confidence": 0.0,
  "supplier": "",
  "doc_no": "",
  "bill_date": "",
  "items": [
    {"category": "", "spec": "", "quantity": 1, "unit_price": 0, "amount": 0}
  ],
  "total_amount": null,
  "remark": "",
  "notes": []
}

规则：
1. supplier：单据抬头/店名/单位名（如「XX五金商行」「XX金属制品经营部」），去掉「送货单」「销货清单」「收据」等字样；抬头没有就看印章/落款。没有填 ""。
2. doc_no：单据右上角 No./编号 的数字（如 0089396、No.0004808 → 0004808），没有填 ""。
3. bill_date：单据上的日期，统一 YYYY-MM-DD。两位年份按 20xx（如「26年12月23日」→ 2026-12-23）；没有填 ""。
4. items：把表格里每一行有字的物品提成一项：
   - category：只能从「刀具、油品、材料、劳保、备品、工具、其他」选一个：
     刀具=铣刀/钻头/丝锥/刀片/刀杆等切削刀具及配件；油品=润滑油/切削液/防锈油等；
     材料=铝材/钢材/铜材/板材/型材等原材料；劳保=手套/口罩/防护用品等；
     备品=螺丝/螺母/轴承/气缸/电机等标准件与设备备件；工具=扳手/量具/电动工具等；
     其余→其他。
   - spec：品名 + 规格（例如「G710 不锈钢铣刀」「4×20 不锈钢螺丝」「铝件型材」）；字迹不太清楚时给出最可能的读法。
   - quantity：数量；空着或 0 时填 1（单位列是「件/个/把/支」等也不要把单位写进数量）。
   - unit_price：票面单价；票面只有金额没有单价时用 金额 ÷ 数量 算出（如 金额 15、数量 1 → 15）。
   - amount：该行金额；没有就填 quantity × unit_price。
   - 续行（品名栏空白但数量/单价/金额有值）也要单独成一项，spec 留空字符串。
5. total_amount：单据底部「合计」的小写金额；没有小写就按大写换算；都没有就填各 item 的 amount 之和；items 也为空时填 null。
6. remark：简短摘要（≤150 字），含单据号、票面合计（小写/大写）等；例如「单号 0089396，票面合计 11 元」。
7. notes：字符串数组，列出识别不确定的地方（例如「第2行数量 8 字迹偏淡，请核对」「供应商手写体有 1 字不确定」）；都确定就 []。
8. confidence：0~1 的数字，表示对整体识别结果的把握。
"""


def _parse_bill_date(value) -> str:
    """手写日期 → YYYY-MM-DD；支持两位年份（26年12月23日 → 2026-12-23），解析不了返回空串。"""
    s = str(value or "").strip()
    if not s:
        return ""
    full = _parse_date_str(s)
    if full:
        return full
    m = re.search(r"(\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
    if m:
        try:
            y, mo, d = 2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))
            return date(y, mo, d).isoformat()
        except ValueError:
            return ""
    return ""


def recognize_cost_bill(
    db: Session,
    data: bytes,
    *,
    filename: str = "",
    actor_id: str = "",
    actor_name: str = "",
) -> CostBillDraftOut:
    """手写账单/送货单照片 → 新增采购单草稿（供应商、日期、物品明细、票面合计）。

    与 recognize_image 一样只提取字段不落盘不入账；失败抛 OcrError（带状态码）。
    """
    started_at = datetime.now()
    _ext, mime = probe_image(data)  # 非法图片直接抛 HTTPException(400/413)
    model = settings_vision_model()
    b64 = base64.b64encode(data).decode("ascii")

    try:
        obj, usage = ai_client.chat_image_json(
            b64,
            mime,
            prompt=_COST_BILL_PROMPT,
            system=_COST_BILL_SYSTEM_PROMPT,
            model=model,
            temperature=0.1,
            max_tokens=4096,
        )
    except ai_client.LlmError as exc:
        usage = getattr(exc, "usage", None) or {}
        _record_job(
            db, ok=False, usage=usage, model=model, doc_type="cost_bill", item_count=0,
            actor_id=actor_id, actor_name=actor_name, started_at=started_at,
            error=str(exc), target_id="cost-bill", created_by_kind="web",
        )
        raise OcrError(f"AI 识别失败：{exc}", 503) from exc

    confidence = max(0.0, min(1.0, _to_num(obj.get("confidence"))))
    supplier = _clean_text(obj.get("supplier") or obj.get("counterparty"), 200)
    doc_no = _clean_invoice_no(obj.get("doc_no") or obj.get("invoice_no"))
    # 手写票常写「No.0004824」/「NO 0004824」：去标点后还会剩 No 前缀
    doc_no = re.sub(r"^[Nn][Oo](?=\d)", "", doc_no)
    bill_date = _parse_bill_date(obj.get("bill_date") or obj.get("date"))
    total_amount = _to_num(obj.get("total_amount"))

    items_out: list[CostBillItemDraft] = []
    prev_spec = ""
    for raw in (obj.get("items") or [])[:MAX_ITEMS]:
        if not isinstance(raw, dict):
            continue
        spec = _clean_text(raw.get("spec") or raw.get("name"), 200)
        raw_qty = _to_num(raw.get("quantity"))
        price = _to_num(raw.get("unit_price"))
        amount = _to_num(raw.get("amount"))
        # 空行：品名、数量、单价、金额都没有才跳过；续行（品名空白但有数量/金额）保留
        if not spec and raw_qty <= 0 and price <= 0 and amount <= 0:
            continue
        if not spec and prev_spec:
            # 续行（品名栏空白）：沿用上一行品名，不丢这一行的数量和金额
            spec = prev_spec
        qty = raw_qty if raw_qty > 0 else 1.0
        if price <= 0 and amount > 0:
            price = round(amount / qty, 2)
        if amount <= 0 and price > 0:
            amount = round(qty * price, 2)
        if not spec and price <= 0 and amount <= 0:
            continue
        if spec:
            prev_spec = spec
        items_out.append(
            CostBillItemDraft(
                category=_pick_category(raw.get("category"), COST_CATEGORIES),
                spec=spec or "手写账单项目",
                quantity=qty,
                unit_price=round(max(price, 0.0), 2),
                amount=round(max(amount, 0.0), 2),
            )
        )

    if total_amount <= 0:
        total_amount = round(sum(it.amount for it in items_out), 2) if items_out else 0.0

    remarks = _clean_text(obj.get("remark"), 300)
    if not remarks:
        bits = []
        if doc_no:
            bits.append(f"单号 {doc_no}")
        if total_amount > 0:
            bits.append(f"票面合计 {total_amount:g} 元")
        remarks = "，".join(bits)
    raw_notes = obj.get("notes")
    notes = [
        _clean_text(n, 120)
        for n in (raw_notes if isinstance(raw_notes, list) else [])[:10]
        if str(n or "").strip()
    ]

    if not items_out and not supplier and not bill_date and total_amount <= 0:
        _record_job(
            db, ok=False, usage=usage, model=model, doc_type="cost_bill", item_count=0,
            actor_id=actor_id, actor_name=actor_name, started_at=started_at,
            error="未识别到单据内容", target_id="cost-bill", created_by_kind="web",
        )
        raise OcrError(
            "没能从这张图片里识别出账单内容（可能不是送货单/收据，或照片太模糊），"
            "请换一张清晰完整的照片，或手动填写。",
            422,
        )

    draft = CostBillDraftOut(
        supplier=supplier,
        purchase_date=bill_date,
        doc_no=doc_no,
        items=items_out,
        total_amount=round(total_amount, 2) if total_amount > 0 else None,
        remark=remarks[:500],
        confidence=round(confidence, 2),
        notes=notes,
        model=model,
    )
    _record_job(
        db, ok=True, usage=usage, model=model, doc_type="cost_bill",
        item_count=len(items_out),
        actor_id=actor_id, actor_name=actor_name, started_at=started_at,
        target_id="cost-bill", created_by_kind="web",
    )
    return draft
