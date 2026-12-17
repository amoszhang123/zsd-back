"""报价材料成本：图纸 PDF 标题栏解析、材质价格匹配、按重量算价。

计算口径（2026-12-17 与用户确认）：
  * 图纸标题栏能直接读到「材质 + 重量」时，不再按图形估体积；
    材料成本(元) = 重量(吨) × 材料单价(元/吨)
    报价单价 = 材料成本 × (1 + 上浮%)（默认上浮 5%，每张报价单可调）
  * 密度仍维护在材质价格表里（用于展示/核对，也方便以后按体积算）；
  * 材质或重量缺失时不瞎猜：文件照样挂上，界面标红让人补；
  * PDF 没有文字层（扫描件/文字转曲）时给提示，允许手工填重量和材质。
"""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime

import pdfplumber
from sqlalchemy.orm import Session

from app.drawing_match import hint_seq, norm, strip_version
from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteDrawing

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 材质价格表
# 常见牌号密度默认值；材料单价（元/吨）留 0，由管理员在「材质价格」里维护。
# 不猜市场价：0 元在界面会明确提示「未维护单价」，避免拿错误价格去报价。
_DEFAULT_MATERIALS: list[tuple[str, str, float]] = [
    ("6061-T6", "6061,6061T6,AL6061,6061-T651,6061-T6", 2.70),
    ("6061", "AL6061,6061铝", 2.70),
    ("6063-T5", "6063,6063T5,AL6063", 2.70),
    ("7075-T6", "7075,7075T6,AL7075", 2.81),
    ("A5052", "5052,A5052,AL5052,5052-H32", 2.68),
    ("5083", "5083,5083-H116,AL5083", 2.66),
    ("SUS304", "304,SUS304,304SS,06Cr19Ni10,SUS304L", 7.93),
    ("SUS303", "303,SUS303,303SS", 7.93),
    ("SUS316", "316,SUS316", 7.98),
    ("SUS316L", "316L,SUS316L,316LS", 7.98),
    ("45#钢", "45#,45,45钢,45号钢,S45C", 7.85),
    ("Q235", "Q235A,Q235B,Q235钢", 7.85),
    ("Q345", "Q345B,Q355,Q355B", 7.85),
    ("40Cr", "40CR,40Cr钢", 7.85),
    ("C3604", "C3604BD,C3604易削黄铜", 8.50),
    ("H62", "H62黄铜,黄铜", 8.50),
    ("锡青铜", "QSn,锡青铜", 8.80),
    ("PTFE", "PTFE,铁氟龙,特氟龙,聚四氟乙烯,PTFE+CABON,PTFE+CARBON", 2.20),
    ("POM", "POM,赛钢,聚甲醛", 1.41),
    ("尼龙", "尼龙,PA,PA6,PA66,NYLON", 1.14),
    ("ABS", "ABS,ABS塑料", 1.05),
    ("亚克力", "亚克力,PMMA,有机玻璃", 1.19),
    ("碳钢", "碳钢,钢", 7.85),
    ("铝合金", "铝合金", 2.70),
]


def seed_material_prices(db: Session) -> int:
    """第一次启动且表为空时灌入常见材质密度默认值（单价 0 待维护）。幂等。"""
    if db.query(MaterialPrice).count() > 0:
        return 0
    now = datetime.now()
    for name, aliases, density in _DEFAULT_MATERIALS:
        db.add(
            MaterialPrice(
                name=name, aliases=aliases, density=density,
                price_per_ton=0.0, remark="", active=True, updated_at=now,
            )
        )
    db.commit()
    return len(_DEFAULT_MATERIALS)


def _compact(value) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


def material_aliases(mp: MaterialPrice) -> list[str]:
    raw = [mp.name] + re.split(r"[,，;；/|]+", mp.aliases or "")
    out: list[str] = []
    for item in raw:
        item = (item or "").strip()
        if item and item not in out:
            out.append(item)
    return out


def match_material_price(raw: str, prices: list[MaterialPrice]) -> MaterialPrice | None:
    """把图纸上的材质/牌号匹配到材质价格表：全名精确 > 别名精确 > 最长包含。"""
    key = _compact(raw)
    if not key:
        return None
    active = [p for p in prices if p.active]
    for p in active:
        if _compact(p.name) == key:
            return p
    exact_alias = None
    best = None
    best_len = 0
    for p in active:
        for alias in material_aliases(p):
            a = _compact(alias)
            if not a:
                continue
            if a == key and exact_alias is None:
                exact_alias = p
            elif len(a) >= 2 and (a in key or key in a) and len(a) > best_len:
                best = p
                best_len = len(a)
    return exact_alias or best


def canonical_material(raw: str, prices: list[MaterialPrice]) -> str:
    mp = match_material_price(raw, prices)
    return mp.name if mp else (raw or "").strip()


# ---------------------------------------------------------------- PDF 解析
_WEIGHT_LABEL_RE = re.compile(
    r"^(?:重量|單重|单重|淨重|净重|WEIGHT)(?:[（(]\s*(kg|g|千克|克|公斤)\s*[)）])?$", re.I
)
_MATERIAL_LABEL_RE = re.compile(
    r"^(?:材质|材質|材料|材质牌号|材質牌號|材料牌号|材質|牌号|牌號|MATERIAL)$", re.I
)
_DRAWING_LABEL_RE = re.compile(
    r"^(?:图号|圖號|图样代号|圖樣代號|零件号|零件號|型号|型號|DWGNO\.?|DRAWINGNO\.?)$", re.I
)
_NAME_LABEL_RE = re.compile(
    r"^(?:名称|名稱|零件名称|零件名稱|品名|零组件名称|零組件名稱)$", re.I
)

_WEIGHT_LINE_RE = re.compile(
    r"(?:重量|單重|单重|淨重|净重|WEIGHT)\s*"
    r"(?:[（(]\s*(kg|g|千克|克|公斤)\s*[)）])?\s*[:：]?\s*"
    r"([0-9]+(?:\.[0-9]+)?)\s*(kg|g|千克|克|公斤)?",
    re.I,
)
_DRAWING_LINE_RE = re.compile(
    r"(?:图号|圖號|图样代号|圖樣代號|零件号|零件號|型号|型號)\s*[:：]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9._\-/]{1,60})",
    re.I,
)
_NAME_LINE_RE = re.compile(
    r"(?:名称|名稱|零件名称|零件名稱)\s*[:：]?\s*([^\s:：]{1,40})"
)
_MATERIAL_LINE_RE = re.compile(
    r"(?:材质|材質|材料牌号|材質牌號|牌号|牌號)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9#+._/\-]{1,40})",
    re.I,
)


def _unit(value: str | None) -> str:
    v = (value or "").strip().lower()
    if v in ("kg", "千克", "公斤"):
        return "kg"
    if v in ("g", "克"):
        return "g"
    return ""


def _word_text(w: dict) -> str:
    return str(w.get("text") or "").strip()


def _same_row(a: dict, b: dict) -> bool:
    top = max(float(a.get("top") or 0), float(b.get("top") or 0))
    bot = min(float(a.get("bottom") or 0), float(b.get("bottom") or 0))
    height = min(
        float(a.get("bottom") or 0) - float(a.get("top") or 0),
        float(b.get("bottom") or 0) - float(b.get("top") or 0),
    )
    return height > 0 and (bot - top) > height * 0.35


def _label_values(words: list[dict], pattern: re.Pattern) -> list[tuple[str, re.Match]]:
    """找到标签词本身及同行右侧的相邻值，返回 [(value, match)]。"""
    out: list[tuple[str, re.Match]] = []
    for w in words:
        t = _word_text(w)
        if not t:
            continue
        m = pattern.match(t)
        if not m:
            continue
        inline = t[m.end():].lstrip(":： ").strip()
        if inline:
            out.append((inline, m))
            continue
        right = [
            v for v in words
            if v is not w and _same_row(w, v)
            and float(v.get("x0") or 0) >= float(w.get("x1") or 0) - 1
        ]
        right.sort(key=lambda v: float(v.get("x0") or 0))
        for cand in right:
            ct = _word_text(cand)
            if not ct:
                continue
            # 相邻格是另一个标签（该字段空值）时不要跨格拿别人的值
            if any(p.match(ct) for p in (_WEIGHT_LABEL_RE, _MATERIAL_LABEL_RE, _DRAWING_LABEL_RE, _NAME_LABEL_RE)):
                break
            out.append((ct, m))
            break
    return out


def _extract_from_words(
    words: list[dict], text: str, prices: list[MaterialPrice]
) -> dict:
    res = {
        "drawing_no": "", "part_name": "", "material": "",
        "weight_value": None, "weight_unit": "g", "note": "",
    }
    notes: list[str] = []

    # 重量：优先标签 + 同行数值
    for val, m in _label_values(words, _WEIGHT_LABEL_RE):
        wm = re.search(r"([0-9]+(?:\.[0-9]+)?)", val)
        if wm:
            res["weight_value"] = float(wm.group(1))
            unit = _unit(m.group(1)) or _unit(re.search(r"(kg|g|千克|克|公斤)", val, re.I).group(1) if re.search(r"(kg|g|千克|克|公斤)", val, re.I) else "")
            res["weight_unit"] = unit or "g"
            break
    if res["weight_value"] is None:
        m = _WEIGHT_LINE_RE.search(text)
        if m:
            res["weight_value"] = float(m.group(2))
            res["weight_unit"] = _unit(m.group(1)) or _unit(m.group(3)) or "g"
    if res["weight_value"] is None:
        notes.append("未识别重量")

    # 图号 / 名称
    for val, _m in _label_values(words, _DRAWING_LABEL_RE):
        cleaned = re.sub(r"[:：\s]+", "", val)
        if cleaned and not _DRAWING_LABEL_RE.match(cleaned):
            res["drawing_no"] = cleaned[:128]
            break
    if not res["drawing_no"]:
        m = _DRAWING_LINE_RE.search(text)
        if m:
            res["drawing_no"] = m.group(1).strip()[:128]

    for val, _m in _label_values(words, _NAME_LABEL_RE):
        cleaned = val.strip(" :：")
        if cleaned and not _NAME_LABEL_RE.match(cleaned):
            res["part_name"] = cleaned[:200]
            break
    if not res["part_name"]:
        m = _NAME_LINE_RE.search(text)
        if m:
            res["part_name"] = m.group(1).strip()[:200]

    # 材质：标签值 → 材质表别名全文匹配
    raw_material = ""
    for val, _m in _label_values(words, _MATERIAL_LABEL_RE):
        cleaned = val.strip(" :：")
        if cleaned and not any(p.match(cleaned) for p in (_WEIGHT_LABEL_RE, _MATERIAL_LABEL_RE, _DRAWING_LABEL_RE, _NAME_LABEL_RE)):
            raw_material = cleaned[:100]
            break
    if not raw_material:
        m = _MATERIAL_LINE_RE.search(text)
        if m:
            raw_material = m.group(1).strip()[:100]
    if raw_material:
        res["material"] = canonical_material(raw_material, prices) or raw_material
        if not prev_matched_material(raw_material, prices):
            notes.append(f"材质“{raw_material}”不在材质价格表中，请先维护价格")
    else:
        # 标题栏没有材质字段：用材质价格表的名称/别名在整页文字里找最长命中
        compact_text = _compact(text)
        best_name, best_len = "", 0
        for p in prices:
            if not p.active:
                continue
            for alias in material_aliases(p):
                a = _compact(alias)
                if len(a) >= 2 and a in compact_text and len(a) > best_len:
                    best_name, best_len = p.name, len(a)
        if best_name:
            res["material"] = best_name
        else:
            notes.append("未识别材质，请手选")

    if res["weight_value"] is not None and res["weight_unit"] == "g":
        # 只是提示，不强行改数值；界面可切成 kg
        pass
    res["note"] = "；".join(notes)[:500]
    return res


def prev_matched_material(raw: str, prices: list[MaterialPrice]) -> bool:
    return match_material_price(raw, prices) is not None


def parse_drawing_pdf(data: bytes, prices: list[MaterialPrice], filename: str = "") -> dict:
    """解析图纸 PDF 标题栏：材质、重量、图号、名称。失败不抛异常，返回 note。"""
    base = {
        "drawing_no": "", "part_name": "", "material": "",
        "weight_value": None, "weight_unit": "g", "note": "",
    }
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = pdf.pages[:10]
            if not pages:
                base["note"] = "PDF 没有页面"
                return base
            text_parts: list[str] = []
            all_words: list[dict] = []
            for page in pages:
                try:
                    text_parts.append(page.extract_text() or "")
                except Exception:  # noqa: BLE001
                    pass
                try:
                    all_words.extend(page.extract_words(keep_blank_chars=False) or [])
                except Exception:  # noqa: BLE001
                    pass
            text = "\n".join(text_parts)
            if not text.strip() and not all_words:
                base["note"] = "PDF 未提取到文字层（可能是扫描件或文字已转曲），请手工填写材质与重量"
                return base
            res = _extract_from_words(all_words, text, prices)
            if not res["drawing_no"] and filename:
                res["drawing_no"] = filename.rsplit(".", 1)[0][:128]
            return res
    except Exception as exc:  # noqa: BLE001
        log.warning("解析报价图纸 PDF 失败 %s: %s", filename, exc)
        base["note"] = f"PDF 解析失败：{str(exc)[:200]}"
        return base


# ---------------------------------------------------------------- 自动匹配明细
def match_quote_item(
    *,
    filename: str,
    drawing_no: str,
    part_name: str,
    items: list[QuoteItem],
    existing_counts: dict[int, int] | None = None,
) -> tuple[int | None, str, str]:
    """把一张图纸建议关联到报价明细，返回 (item_id, match_by, note)。

    级别：1 完整命中 model/物料号；2 去版本号命中；3 前缀命中；
    4 图纸名称=品名；5 文件名开头序号=明细序号；0 未命中（人工选）。
    """
    counts = existing_counts or {}
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    haystacks = [norm(stem), norm(drawing_no)]
    part_key = norm(part_name)
    seq_hint = hint_seq(filename)

    scored: list[tuple[int, int, int, int, str]] = []  # (level, -existing, seq, -id, match_by)
    for it in items:
        keys = []
        for raw in (it.model, it.material_no):
            k = norm(raw)
            if len(k) >= 4:
                keys.append(k)
        level = 0
        by = "none"
        if keys:
            for h in haystacks:
                if not h:
                    continue
                dh = norm(strip_version(h))
                for k in keys:
                    if k in h or (len(h) >= 4 and h in k):
                        level, by = 1, "exact"
                        break
                    if k in dh or (len(dh) >= 4 and dh in k):
                        level, by = 2, "deversion"
                        break
                if level:
                    break
            if not level:
                for h in haystacks:
                    if not h:
                        continue
                    for k in keys:
                        prefix = k[:6] if len(k) > 6 else k
                        if len(prefix) >= 4 and prefix in h:
                            level, by = 3, "prefix"
                            break
                    if level:
                        break
        if not level and part_key and norm(it.product) == part_key and len(part_key) >= 2:
            level, by = 4, "name"
        if not level and seq_hint and (it.seq or 0) == seq_hint:
            level, by = 5, "seq"
        if level:
            scored.append((level, -counts.get(it.id, 0), it.seq or 0, -it.id, by))

    if not scored:
        return None, "none", "未自动匹配到明细，请手动选择"
    scored.sort()
    best = scored[0]
    tied = [s for s in scored if s[0] == best[0]]
    # 同一最佳级别可能有多条；按已有图纸少、序号靠前选一条并提醒
    item = next((it for it in items if -it.id == best[3]), None)
    note = "命中多条明细，已选第一条，请确认" if len(tied) > 1 else ""
    return (item.id if item else None), best[4], note


# ---------------------------------------------------------------- 计算
def _weight_kg(d: QuoteDrawing) -> float | None:
    if d.weight_value is None:
        return None
    try:
        v = float(d.weight_value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    return v / 1000.0 if (d.weight_unit or "g") == "g" else v


def compute_drawing_row(
    d: QuoteDrawing,
    items_by_id: dict[int, QuoteItem],
    prices: list[MaterialPrice],
    markup_percent: float,
) -> dict:
    """给一张图纸算展示字段：匹配材质、重量(kg)、材料成本、预估价、阻塞原因。"""
    item = items_by_id.get(d.item_id) if d.item_id else None
    raw_material = (d.material or "").strip()
    if not raw_material and item is not None:
        raw_material = (item.brand or "").strip()
    mp = match_material_price(raw_material, prices)
    weight_kg = _weight_kg(d)
    density = mp.density if mp else None
    ton_price = mp.price_per_ton if mp else None
    material_cost = None
    estimated = None
    reason = ""
    if item is None:
        reason = "未关联报价明细"
    elif weight_kg is None:
        reason = "未识别到有效重量"
    elif mp is None:
        reason = f"材质“{raw_material or '未识别'}”不在材质价格表中"
    elif (mp.price_per_ton or 0) <= 0:
        reason = f"材质“{mp.name}”未维护材料单价（元/吨）"
    else:
        material_cost = round(weight_kg / 1000.0 * float(mp.price_per_ton), 4)
        estimated = round(material_cost * (1 + float(markup_percent or 0) / 100.0), 2)
    return {
        "material_price_id": mp.id if mp else None,
        "material_name": mp.name if mp else "",
        "density": density,
        "price_per_ton": ton_price,
        "weight_kg": round(weight_kg, 4) if weight_kg is not None else None,
        "material_cost": material_cost,
        "estimated_price": estimated,
        "block_reason": reason,
        "can_apply": not reason,
    }
