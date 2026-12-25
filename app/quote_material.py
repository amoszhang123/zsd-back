"""报价材料成本：图纸 PDF 解析（标题栏 + AI 读图外形尺寸）、材质价格匹配、按原料规格算价。

计算口径（2026-12-18 与用户确认）：
  * 从图纸取零件成品外包络尺寸：长、宽、厚度（mm）；AI 读图识别，可人工改；
  * 原料长 = 零件长 + 5mm，原料宽 = 零件宽 + 5mm；
  * 原料厚度按常用板厚规格「向上取最接近规格」：
      - 10 以内：每个整数都有（1..10）
      - 10~20：每个偶数都有（12,14,16,18,20）
      - 20~30：20、22、25、28、30
      - 30 以上：每 +5 一个规格（35、40、45…）
  * 原料重量(kg) = 原料长×宽×厚(mm³) × 密度(g/cm³) / 1e6；
  * 材料成本(元) = 原料重量(kg) × 材料单价(元/公斤)；
  * 报价单价 = 材料成本 × (1 + 上浮%)（默认上浮 5%，每张报价单可调）。
  * 尺寸/材质缺失时不瞎猜：文件照样挂上，界面标红让人补。
"""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
from datetime import datetime

import pdfplumber
from sqlalchemy.orm import Session

from app import ai_client
from app.config import settings
from app.drawing_match import hint_seq, norm, strip_version
from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteDrawing

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 材质价格表
# 常见牌号密度默认值；材料单价（元/公斤）留 0，由管理员在「材质价格」里维护。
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


def migrate_material_price_unit_to_kg(db: Session) -> int:
    """把历史材质单价从 元/吨 换算成 元/公斤（÷1000），幂等。

    只处理 price_unit 不是 'kg' 的行（旧列 price_per_ton 里的值是元/吨）；
    换算后写入 price_unit='kg' 标记，后续启动不会重复 ÷1000。
    返回本次迁移的行数。
    """
    from sqlalchemy import or_

    rows = (
        db.query(MaterialPrice)
        .filter(
            or_(
                MaterialPrice.price_unit.is_(None),
                MaterialPrice.price_unit != "kg",
            )
        )
        .all()
    )
    for p in rows:
        value = float(p.price_per_kg or 0)
        if value:
            p.price_per_kg = round(value / 1000.0, 4)
        p.price_unit = "kg"
    if rows:
        db.commit()
    return len(rows)


def seed_material_prices(db: Session) -> int:
    """第一次启动且表为空时灌入常见材质密度默认值（单价 0 待维护）。幂等。"""
    if db.query(MaterialPrice).count() > 0:
        return 0
    now = datetime.now()
    for name, aliases, density in _DEFAULT_MATERIALS:
        db.add(
            MaterialPrice(
                name=name, aliases=aliases, density=density,
                price_per_kg=0.0, price_unit="kg", remark="", active=True,
                updated_at=now,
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
        "weight_value": None, "weight_unit": "g",
        "part_length": None, "part_width": None, "part_thickness": None,
        "note": "",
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
        "weight_value": None, "weight_unit": "g",
        "part_length": None, "part_width": None, "part_thickness": None,
        "note": "",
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


# ---------------------------------------------------------------- 材质市场价（AI 行情）
_MARKET_PRICE_SYSTEM_PROMPT = (
    "你是大宗金属与工程塑料的采购行情分析助手。根据你掌握的最新市场行情，"
    "为给定材质牌号给出当前中国市场的参考采购价（含税，元/吨）。"
    "只输出严格 JSON，不要 Markdown 或解释文字，不要编造离谱价格；"
    "无法确定时给保守中间值并降低置信度。"
)


def _market_price_prompt(today: str, materials: list[dict]) -> str:
    payload = json.dumps(materials, ensure_ascii=False)
    return f"""今天是 {today}。请给出下列材质当前中国市场的最新参考采购价（元/吨，含税，普通批量采购价），返回 JSON：
{{
  "prices": [
    {{"id": 1, "name": "材质牌号", "price_per_ton": 0, "range_low": 0, "range_high": 0,
      "confidence": 0.0, "basis": "依据说明"}}
  ],
  "summary": "一句话行情摘要",
  "market_date": "YYYY-MM-DD"
}}

材质列表（id/name/别名/密度 g/cm³/当前维护单价元/吨，已由元/公斤×1000 换算供参考）：
{payload}

要求：
1. prices 必须与输入材质一一对应，id 原样返回，name 原样返回，不要漏不要多。
2. price_per_ton 为含税市场参考价（元/吨，数字，保留 2 位小数）；range_low/range_high 为合理价格区间。
3. confidence 取 0~1；对牌号明确的大宗金属可 0.5~0.8，对工程塑料/特殊牌号不确定时降低到 0.2~0.5。
4. 只按材质牌号判断市场价，不要因为某张报价单当前单价而改变判断（current 只作参考）。
5. basis 控制 60 字内，写清行情依据（如「铝锭价 + 加工费」），读不到实时行情时在 basis 注明「模型行情估算，仅供参考」。"""


def _to_market_price(raw) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = float(str(raw).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0 or value > 2_000_000:
        return None
    return round(value, 2)


def _to_confidence(raw) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(1.0, value)), 2)


def estimate_market_prices(
    materials: list[dict], *, today: str
) -> tuple[list[dict], str, str, dict]:
    """调用文本模型获取材质市场参考价。

    返回 (prices 列表, summary, market_date, usage)。模型调用失败抛 ai_client.LlmError。
    """
    prompt = _market_price_prompt(today, materials)
    obj, usage = ai_client.chat_json(
        [
            {"role": "system", "content": _MARKET_PRICE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        model=settings.llm_model or "deepseek-chat",
        temperature=0.2,
        max_tokens=4096,
    )
    rows = obj.get("prices")
    if not isinstance(rows, list):
        raise ai_client.LlmError("模型返回结构异常：缺少 prices 数组", usage=usage)
    out: list[dict] = []
    def _ton_to_kg(value):
        """模型按元/吨返回，落库与前端统一为 元/公斤（÷1000）。"""
        return round(value / 1000.0, 4) if value is not None else None

    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            row_id = int(row.get("id"))
        except (TypeError, ValueError):
            row_id = None
        out.append({
            "id": row_id,
            "name": _clean_text(row.get("name"))[:100],
            # 注意：模型输出的 price_per_ton 是元/吨；这里换成元/公斤的 price_per_kg
            "price_per_kg": _ton_to_kg(_to_market_price(row.get("price_per_ton"))),
            "range_low": _ton_to_kg(_to_market_price(row.get("range_low"))),
            "range_high": _ton_to_kg(_to_market_price(row.get("range_high"))),
            "confidence": _to_confidence(row.get("confidence")),
            "basis": _clean_text(row.get("basis"))[:200],
        })
    summary = _clean_text(obj.get("summary"))[:300]
    market_date = _clean_text(obj.get("market_date"))[:20]
    return out, summary, market_date, usage


# ---------------------------------------------------------------- 图纸外形尺寸（AI 读图）
_VISION_SYSTEM_PROMPT = (
    "你是机械加工零件图纸的报价助手。你只负责从工程图纸中读取零件的外形尺寸，"
    "输出严格 JSON；不要输出 Markdown 或解释文字。只填图纸上能确定的值，读不到就填 null。"
)

_VISION_USER_PROMPT = """这是一张零件工程图纸（可能是三视图/剖视图，带尺寸标注和标题栏）。
请读取零件「成品」的对外包络尺寸（不要自己加加工余量），严格输出如下 JSON：
{
  "part_length_mm": null,
  "part_width_mm": null,
  "part_thickness_mm": null,
  "drawing_no": "",
  "part_name": "",
  "material": "",
  "confidence": 0.0,
  "note": ""
}

读取规则：
1. 单位按图纸标题栏（一般「單位 mm」），数值只填数字，单位 mm。
2. part_length_mm：零件最大外形尺寸（主视图/俯视图里最长的外形尺寸）。
3. part_width_mm：与长度垂直方向的最大外形尺寸（同一视图里的第二外形尺寸）。
4. part_thickness_mm：板厚取侧视图/剖视图中**两个外表面之间的总厚度**（或主视图/侧视图外轮廓总宽）；
   注意区分「孔中心到某一面的距离 / 沉头深度 / 台阶高度」（例如侧视图里标 5 可能只是孔中心偏距，
   板的总厚度是另一侧的 10）；轴类/圆柱类零件取外径，长度取轴向长度。
5. 只取「外形轮廓」尺寸，不要把孔径、孔距、倒角、螺纹、公差带、表面粗糙度当成外形尺寸。
6. 不要自己加 5mm 余量，不要估算原料尺寸；读不到对应尺寸就填 null，不要编造。
7. note 用一句话说明尺寸取自哪些标注/视图（30 字内）；confidence 取 0~1。"""


def _positive_mm(value, *, lo: float = 0.1, hi: float = 20000.0) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(str(value).strip().lower().rstrip("mm").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < lo or num > hi:
        return None
    return round(num, 2)


def _render_pdf_first_page_png(data: bytes, resolution: int = 140) -> bytes | None:
    """把 PDF 第一页渲染成 PNG，给视觉模型读外形尺寸。失败返回 None。"""
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if not pdf.pages:
                return None
            image = pdf.pages[0].to_image(resolution=resolution).original
            buf = io.BytesIO()
            image.save(buf, format="PNG", optimize=True)
            return buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        log.warning("PDF 渲染缩略图失败: %s", exc)
        return None


_PT_PER_MM = 72.0 / 25.4


def _nice_dim(value: float) -> float | int:
    """尺寸值收整：线坐标换算会有 ±0.2mm 级噪声，离整数 ≤0.25 收成整数；
    真正的半毫米尺寸（如 35.5、51.5）离整数 0.5，保持 1 位小数。"""
    v = float(value)
    nearest = round(v)
    tol = 0.25 if v >= 2.0 else 0.08
    if abs(v - nearest) <= tol:
        return int(nearest)
    return round(v, 1)


def _merge_axis_segments(
    segs: list[tuple[float, float, float]], gap: float = 1.2
) -> list[tuple[float, float, float]]:
    """合并同一坐标线上的分段粗线（CAD 导出常把一条边拆成多段）。

    segs: (固定坐标, 起, 止) → 返回合并后的 (固定坐标, 起, 止)，坐标保留 0.1pt。
    """
    groups: dict[float, list[tuple[float, float]]] = {}
    for pos, a, b in segs:
        key = round(pos, 1)
        # 0.1pt 抖动合并到邻近线
        hit = None
        for k in groups:
            if abs(k - pos) <= 0.3:
                hit = k
                break
        groups.setdefault(hit if hit is not None else key, []).append((min(a, b), max(a, b)))
    out: list[tuple[float, float, float]] = []
    for pos, spans in groups.items():
        spans.sort()
        cur_a, cur_b = spans[0]
        for a, b in spans[1:]:
            if a <= cur_b + gap:
                cur_b = max(cur_b, b)
            else:
                out.append((pos, cur_a, cur_b))
                cur_a, cur_b = a, b
        out.append((pos, cur_a, cur_b))
    return out


def _extract_pdf_view_dimensions(data: bytes) -> tuple[dict, str]:
    """从 CAD 导出的矢量 PDF 提取外形尺寸（不依赖视觉模型）。

    适用典型三视图机械图纸：
      * 粗线（线宽明显大于尺寸/引线）是零件轮廓，细线是尺寸线与表格；
      * 主视图外轮廓 → 长、宽（按标题栏「比例 1:2」换算成实际 mm）；
      * 侧视图/俯视图的薄矩形短边 → 厚度（避开「孔中心到面 5」这类尺寸）。
    提取不到返回 None，由视觉模型兜底。
    """
    out: dict = {
        "part_length": None, "part_width": None, "part_thickness": None,
    }
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if not pdf.pages:
                return out, ""
            page = pdf.pages[0]
            pw, ph = float(page.width), float(page.height)

            # 比例：标题栏里的 1:2 / 2:1（true = paper * b / a）
            scale = None
            words = page.extract_words() or []
            for w in words:
                m = re.fullmatch(
                    r"\s*(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)\s*",
                    str(w.get("text") or ""),
                )
                if m:
                    a, b = float(m.group(1)), float(m.group(2))
                    if a > 0 and b > 0 and 0.05 <= a / b <= 20:
                        scale = b / a
                        break
            if scale is None:
                m = re.search(
                    r"(\d+(?:\.\d+)?)\s*[:：]\s*(\d+(?:\.\d+)?)",
                    page.extract_text() or "",
                )
                if m:
                    a, b = float(m.group(1)), float(m.group(2))
                    if a > 0 and b > 0 and 0.05 <= a / b <= 20:
                        scale = b / a
            if scale is None:
                return out, ""

            raw_lines = [
                l for l in page.lines
                if (l.get("linewidth") or 0) > 0
            ]
            if not raw_lines:
                return out, ""
            widths = [float(l.get("linewidth") or 0) for l in raw_lines]
            max_w, min_w = max(widths), min(widths)
            # 线宽没区分（轮廓/尺寸同粗）时不敢猜，交给视觉模型
            if max_w - min_w < 0.05:
                return out, ""
            cut = max_w - (max_w - min_w) * 0.2

            def _keep_region(xa: float, xb: float, ya: float, yb: float) -> bool:
                # 去掉页边框/图框（贴页面 32pt 内）与标题栏/公差表/修订表
                if xa < 32 or xb > pw - 32 or ya < 32 or yb > ph - 32:
                    return False
                if ya >= 440 and xb >= 340:
                    return False
                if ya >= 375 and xb >= 580:
                    return False
                return True

            raw_h: list[tuple[float, float, float]] = []
            raw_v: list[tuple[float, float, float]] = []
            # 短粗斜线＝倒角/斜边（如 2:1 比例下的 C2 倒角长 16pt）：只用于聚类连通，
            # 不参与轴向长度统计；长斜线（轴测图边）不收，避免把轴测图拼成大块
            raw_diag: list[tuple[float, float, float, float]] = []
            long_diag: list[tuple[float, float, float, float]] = []
            for l in raw_lines:
                if float(l.get("linewidth") or 0) < cut:
                    continue
                x0, y0, x1, y1 = (
                    float(l["x0"]), float(l["top"]), float(l["x1"]), float(l["bottom"])
                )
                xa, xb = min(x0, x1), max(x0, x1)
                ya, yb = min(y0, y1), max(y0, y1)
                # 去掉页边框/图框（贴页面 32pt 内）与标题栏/公差表/修订表
                if not _keep_region(xa, xb, ya, yb):
                    continue
                if abs(y1 - y0) < 1.0 and (xb - xa) >= 2:
                    raw_h.append(((y0 + y1) / 2.0, xa, xb))
                elif abs(x1 - x0) < 1.0 and (yb - ya) >= 2:
                    raw_v.append(((x0 + x1) / 2.0, ya, yb))
                elif math.hypot(x1 - x0, y1 - y0) <= 30.0:
                    raw_diag.append((xa, xb, ya, yb))
                else:
                    # 长斜边（梯形/异形件外轮廓）单独收集，稍后按端点把对应视图簇合并
                    long_diag.append((x0, y0, x1, y1))
            merged_h = _merge_axis_segments(raw_h)
            merged_v = _merge_axis_segments(raw_v)
            hs: list[tuple[float, float, float, float]] = []
            vs: list[tuple[float, float, float, float]] = []
            for y, xa, xb in merged_h:
                if xb - xa >= 40:
                    hs.append((xa, xb, y, xb - xa))
            for x, ya, yb in merged_v:
                if yb - ya >= 40:
                    vs.append((x, ya, yb, yb - ya))
            # 不再因 hs/vs 为空提前返回：小比例图纸（如 1:3）的轮廓边在纸面上
            # 可能都短于 40pt（50mm 宽画出来只有 47pt，且被内部线分段），
            # 但连通轮廓聚类仍能给出完整外接框；后面按聚类结果兜底。

            # ---- 厚度候选：侧视/俯视薄矩形（两条长粗线 + 小间距）
            thick_cands: list[tuple[float, float]] = []  # (gap_real_mm, 重叠长度pt)
            for i in range(len(hs)):
                for j in range(i + 1, len(hs)):
                    a, b = hs[i], hs[j]
                    overlap = min(a[1], b[1]) - max(a[0], b[0])
                    min_len = min(a[3], b[3])
                    if min_len <= 0 or overlap < 0.7 * min_len:
                        continue
                    gap_real = abs(a[2] - b[2]) / _PT_PER_MM * scale
                    if 0.5 <= gap_real <= 300:
                        thick_cands.append((gap_real, overlap))
            for i in range(len(vs)):
                for j in range(i + 1, len(vs)):
                    a, b = vs[i], vs[j]
                    overlap = min(a[2], b[2]) - max(a[1], b[1])
                    min_len = min(a[3], b[3])
                    if min_len <= 0 or overlap < 0.6 * min_len:
                        continue
                    gap_real = abs(a[0] - b[0]) / _PT_PER_MM * scale
                    if 0.5 <= gap_real <= 300:
                        thick_cands.append((gap_real, overlap))

            # ---- 长/宽：主视图外框（上下粗线 + 两侧粗竖线，端点对齐容忍圆角）
            best = None  # (area, width_pt, height_pt)
            for i in range(len(hs)):
                for j in range(i + 1, len(hs)):
                    a, b = hs[i], hs[j]
                    overlap = min(a[1], b[1]) - max(a[0], b[0])
                    max_len = max(a[3], b[3])
                    if max_len <= 0 or overlap < 0.8 * max_len:
                        continue
                    ylo, yhi = sorted((a[2], b[2]))
                    height = yhi - ylo
                    if height < 40:
                        continue
                    tol = max(8.0, height * 0.06)
                    x_min_span = min(a[0], b[0]) - 20
                    x_max_span = max(a[1], b[1]) + 20
                    ends: list[float] = []
                    for vx, vy0, vy1, vlen in vs:
                        if vx < x_min_span or vx > x_max_span:
                            continue
                        if vlen < height * 0.5:
                            continue
                        near_top = min(abs(vy0 - ylo), abs(vy1 - ylo)) <= tol
                        near_bot = min(abs(vy0 - yhi), abs(vy1 - yhi)) <= tol
                        if near_top and near_bot:
                            ends.append(vx)
                    if len(ends) < 2:
                        continue
                    width = max(ends) - min(ends)
                    if width < 40:
                        continue
                    hspan = max(a[1], b[1]) - min(a[0], b[0])
                    if not (0.7 * hspan <= width <= 1.3 * hspan):
                        continue
                    area = width * height
                    if best is None or area > best[0]:
                        best = (area, width, height)

            # ---- 粗轮廓聚类：兜底识别异形主视图 + 语义识别「薄视图」的厚度 ----
            prims: list[tuple[float, float, float, float]] = []
            for y, xa, xb in merged_h:
                prims.append((xa, xb, y, y))
            for x, ya, yb in merged_v:
                prims.append((x, x, ya, yb))
            for c in page.curves:
                if float(c.get("linewidth") or 0) < cut:
                    continue
                cx0 = float(c.get("x0") or 0)
                cy0 = float(c.get("top") or 0)
                cx1 = float(c.get("x1") or 0)
                cy1 = float(c.get("bottom") or 0)
                if not _keep_region(cx0, cx1, cy0, cy1):
                    continue
                prims.append((cx0, cx1, cy0, cy1))
            prims.extend(raw_diag)
            n = len(prims)
            parent = list(range(n))

            def _find(i: int) -> int:
                while parent[i] != i:
                    parent[i] = parent[parent[i]]
                    i = parent[i]
                return i

            # 容差要覆盖倒角（如 4-C3 的斜边端点间隔约 4.3pt），
            # 否则倒角会把同一条外轮廓断成两块、高度算少
            tol = 8.0
            for i in range(n):
                ax0, ax1, ay0, ay1 = prims[i]
                for j in range(i + 1, n):
                    bx0, bx1, by0, by1 = prims[j]
                    if (ax1 + tol < bx0 or bx1 + tol < ax0
                            or ay1 + tol < by0 or by1 + tol < ay0):
                        continue
                    ri, rj = _find(i), _find(j)
                    if ri != rj:
                        parent[rj] = ri
            boxes: dict[int, list[float]] = {}
            for i, (px0, px1, py0, py1) in enumerate(prims):
                root = _find(i)
                box = boxes.get(root)
                if box is None:
                    boxes[root] = [px0, px1, py0, py1]
                else:
                    box[0] = min(box[0], px0)
                    box[1] = max(box[1], px1)
                    box[2] = min(box[2], py0)
                    box[3] = max(box[3], py1)

            # 长斜边（如梯形两侧斜边）不在正交/短斜聚类里，按端点合并它连接的两个视图簇。
            # 端点允许一定间隙（倒角/圆角让斜边端点与直线端不完全贴合）。
            if long_diag and boxes:
                blist = [list(b) for b in boxes.values()]
                nb = len(blist)
                bparent = list(range(nb))

                def _bfind(i: int) -> int:
                    while bparent[i] != i:
                        bparent[i] = bparent[bparent[i]]
                        i = bparent[i]
                    return i

                dtol = 20.0
                for x0, y0, x1, y1 in long_diag:
                    hits0 = [
                        k for k, b in enumerate(blist)
                        if b[0] - dtol <= x0 <= b[1] + dtol and b[2] - dtol <= y0 <= b[3] + dtol
                    ]
                    hits1 = [
                        k for k, b in enumerate(blist)
                        if b[0] - dtol <= x1 <= b[1] + dtol and b[2] - dtol <= y1 <= b[3] + dtol
                    ]
                    if not hits0 or not hits1:
                        continue
                    k0, k1 = hits0[0], hits1[0]
                    if k0 == k1:
                        continue
                    b0, b1 = blist[k0], blist[k1]
                    # 只合并「同宽上下叠放」或「同高左右并排」且间隔不大的两块：
                    # 同一视图被两条斜边切出来的上下/左右半块满足；轴测图斜边碰到的
                    # 零散小块不满足，避免把无关小块和主视图拼在一起
                    w0, h0 = b0[1] - b0[0], b0[3] - b0[2]
                    w1, h1 = b1[1] - b1[0], b1[3] - b1[2]
                    ovx = min(b0[1], b1[1]) - max(b0[0], b1[0])
                    ovy = min(b0[3], b1[3]) - max(b0[2], b1[2])
                    gap_x = max(b0[0] - b1[1], b1[0] - b0[1], 0.0)
                    gap_y = max(b0[2] - b1[3], b1[2] - b0[3], 0.0)
                    stacked = gap_x == 0 and gap_y > 0 and ovx >= 0.8 * min(w0, w1) and gap_y <= 80
                    side_by_side = gap_y == 0 and gap_x > 0 and ovy >= 0.8 * min(h0, h1) and gap_x <= 80
                    if not (stacked or side_by_side):
                        continue
                    r0, r1 = _bfind(k0), _bfind(k1)
                    if r0 != r1:
                        bparent[r1] = r0
                merged: dict[int, list[float]] = {}
                for k, b in enumerate(blist):
                    r = _bfind(k)
                    mb = merged.get(r)
                    if mb is None:
                        merged[r] = b[:]
                    else:
                        mb[0] = min(mb[0], b[0])
                        mb[1] = max(mb[1], b[1])
                        mb[2] = min(mb[2], b[2])
                        mb[3] = max(mb[3], b[3])
                boxes = {k: v for k, v in enumerate(merged.values())}

            # 统计每个框里包含的长斜线数量：轴测图由大量斜边构成（≥4），
            # 合并后的轴测图框不能当主视图；正视/背视斜边件一般只有 1~2 条长斜边
            diag_counts: dict[int, int] = {}
            for k, b in boxes.items():
                diag_counts[k] = sum(
                    1 for x0, y0, x1, y1 in long_diag
                    if b[0] - 2 <= (x0 + x1) / 2 <= b[1] + 2
                    and b[2] - 2 <= (y0 + y1) / 2 <= b[3] + 2
                )

            # 主视图外框：优先取「连通粗轮廓外接框」里面积最大的视图。
            # 不能只信上下/左右粗线的矩形配对：轮廓带台阶、凸台、圆角或倒角时，
            # 内部完整竖线也会和顶底边围出一个较窄的矩形（如轴承座 66×40），
            # 会把真实外包络（87×40）盖掉。轮廓聚类得到的就是各视图真实外接框。
            cluster_best = None
            for k, (bx0, bx1, by0, by1) in enumerate(boxes.values()):
                if diag_counts.get(k, 0) >= 4:
                    continue
                w_pt = bx1 - bx0
                h_pt = by1 - by0
                if w_pt < 8 or h_pt < 8:
                    continue
                # 细长条（780×20 立柱、1265×30 连接板）长宽比可达 40+，不能按比例过滤；
                # 面积最大的连通轮廓就是主视图外包络
                area = w_pt * h_pt
                if cluster_best is None or area > cluster_best[0]:
                    cluster_best = (area, w_pt, h_pt)
            if cluster_best is not None:
                best = cluster_best

            # ---- 厚度：优先找「薄视图」——长边与主视图某一边等长、短边即厚度。
            # 不能只按线间距取众数：带台阶/凸台/退刀槽的零件侧视图内部有多条线
            # （如 8mm 基板 + 2mm 凸台），内部小间距 1mm 出现次数反而更多。
            thickness = None
            if best is not None:
                main_w_pt, main_h_pt = best[1], best[2]
                main_min_pt = min(main_w_pt, main_h_pt)
                main_max_pt = max(main_w_pt, main_h_pt)

                def _near_main(value: float, ref: float) -> bool:
                    return abs(value - ref) <= max(2.0, min(8.0, 0.12 * ref))

                thin_mms: list[float] = []
                for bk, (bx0, bx1, by0, by1) in enumerate(boxes.values()):
                    if diag_counts.get(bk, 0) >= 4:
                        continue
                    w_pt = bx1 - bx0
                    h_pt = by1 - by0
                    # 大比例细长板（1:10 时 12mm 板厚只画 3.4pt 宽）也要能识别薄视图
                    if w_pt < 2.5 or h_pt < 2.5:
                        continue
                    # 与主视图等大的连通框（正视图/背视图/主视图本身）不是薄视图
                    if _near_main(w_pt, main_w_pt) and _near_main(h_pt, main_h_pt):
                        continue
                    long_pt = max(w_pt, h_pt)
                    short_pt = min(w_pt, h_pt)
                    # 薄视图必须有一条边与主视图某边等长，另一边比主视图短边还小
                    # （较厚零件如 87×40×28，28 也大于 0.6×40，不能只按比例筛）
                    # 细长件（长宽比≥5）只认「长边与主视图长边等长」的条状俯/侧视图，
                    # 否则小圆/轴测碎片只要一边凑巧≈主视图短边（如 20×8.6）会被误当厚度
                    if main_max_pt / main_min_pt >= 5:
                        if not _near_main(long_pt, main_max_pt):
                            continue
                    elif not (
                        _near_main(long_pt, main_w_pt)
                        or _near_main(long_pt, main_h_pt)
                    ):
                        continue
                    if short_pt >= main_min_pt - 0.5:
                        continue
                    short_mm = _nice_dim(short_pt / _PT_PER_MM * scale)
                    if 0.5 <= short_mm <= 300:
                        thin_mms.append(short_mm)
                if thin_mms:
                    # 正交薄视图（侧视/俯视）会给出相同厚度；轴测图的零散圆弧簇
                    # 偶尔尺寸碰巧落在容差内但只出现一次，所以按出现次数取众数
                    # （并列取较小值），避免轴测图伪候选盖过真实侧视厚度。
                    thin_counts: dict[float, int] = {}
                    for mm in thin_mms:
                        thin_counts[mm] = thin_counts.get(mm, 0) + 1
                    thickness = sorted(
                        thin_counts.items(), key=lambda kv: (-kv[1], kv[0])
                    )[0][0]

            # 方料/方棒：各视图一样大（如 780×20×20），没有独立薄视图，
            # 长细比很大时第三边就是主视图短边
            if thickness is None and best is not None:
                if max(best[1], best[2]) / min(best[1], best[2]) >= 5:
                    thickness = _nice_dim(min(best[1], best[2]) / _PT_PER_MM * scale)

            # ---- 没有可识别薄视图时，退回按长粗线间距众数估计厚度
            if thickness is None and thick_cands:
                main_min_pt = min(best[1], best[2]) if best is not None else None
                usable = [
                    gap for gap, span in thick_cands
                    if main_min_pt is None or span >= 0.4 * main_min_pt
                ]
                if not usable:
                    usable = [gap for gap, _ in thick_cands]
                snapped = [_nice_dim(v) for v in usable]
                counts: dict[float, int] = {}
                for v in snapped:
                    counts[v] = counts.get(v, 0) + 1
                # 取出现次数最多的；并列取更小的（薄板更常见，且避开异常大间距）
                thickness = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

            notes: list[str] = []
            if best is not None:
                w_mm = _nice_dim(best[1] / _PT_PER_MM * scale)
                h_mm = _nice_dim(best[2] / _PT_PER_MM * scale)
                if 1 <= w_mm <= 20000 and 1 <= h_mm <= 20000:
                    out["part_length"] = max(w_mm, h_mm)
                    out["part_width"] = min(w_mm, h_mm)
                    notes.append(f"轮廓 {w_mm}×{h_mm}mm")
            if thickness is not None:
                th = _nice_dim(thickness)
                if out["part_width"] is not None and th > out["part_width"] * 1.05:
                    th = None
                if th is not None:
                    out["part_thickness"] = th
                    notes.append(f"侧视厚度 {out['part_thickness']}mm")
            note = ("按图纸矢量" + "、".join(notes)) if notes else ""
            return out, note
    except Exception as exc:  # noqa: BLE001
        log.info("图纸矢量尺寸提取失败，交给视觉模型: %s", exc)
        return out, ""


def recognize_drawing_dimensions(data: bytes) -> tuple[dict, str]:
    """读取图纸外形尺寸（长/宽/厚）。返回 (字段, 提示)。

    优先用矢量 PDF 的轮廓几何提取（不依赖模型）：主视图外轮廓 → 长宽，薄侧视图 → 厚度，
    能避开「孔中心到面 5」被误当板厚；视觉模型（deepseek-flash）作为补充/兜底，
    两者都有时几何尺寸覆盖模型的尺寸（材质/图号/名称仍可用模型补充），
    模型偶发返回空 JSON 会重试一次；任何失败都不阻断图纸上传。
    """
    geom, geom_note = _extract_pdf_view_dimensions(data)
    geom_dims = {
        k: geom.get(k)
        for k in ("part_length", "part_width", "part_thickness")
        if geom.get(k) is not None
    }

    def _geom_only(note: str = "") -> tuple[dict, str]:
        return {
            **geom_dims,
            "drawing_no": "",
            "part_name": "",
            "material": "",
            "confidence": 0.95 if len(geom_dims) == 3 else 0.85,
            "note": (note or geom_note or "已按图纸矢量轮廓识别尺寸")[:120],
            "hint": "",
        }, ""

    if not settings.ai_enabled or not ai_client.configured():
        if geom_dims:
            return _geom_only()
        return {}, "未开启 AI 读图，长/宽/厚请手动填写"
    png = _render_pdf_first_page_png(data)
    if not png:
        if geom_dims:
            return _geom_only()
        return {}, "PDF 转图片失败，长/宽/厚请手动填写"

    obj = None
    ai_err = ""
    for attempt in range(2):
        try:
            obj, _usage = ai_client.chat_image_json(
                base64.b64encode(png).decode("ascii"),
                "image/png",
                prompt=_VISION_USER_PROMPT,
                system=_VISION_SYSTEM_PROMPT,
                model=settings.vision_model or "deepseek-flash",
                temperature=0.0,
                max_tokens=1200,
                timeout=45,
            )
            break
        except Exception as exc:  # noqa: BLE001
            ai_err = str(exc)
            log.warning("图纸尺寸 AI 识别失败（第 %d 次）: %s", attempt + 1, exc)
            # 模型偶发返回空 content / 非 JSON 时重试一次；超时/网络类不重试
            if attempt == 0 and ("不是合法 JSON" in ai_err or "响应结构异常" in ai_err):
                continue
            obj = None
            break
    if not isinstance(obj, dict):
        if geom_dims:
            return _geom_only()
        return {}, f"图纸尺寸未自动识别（{ai_err[:80]}），请手动填写长/宽/厚"

    def pick(*keys):
        for key in keys:
            value = _positive_mm(obj.get(key))
            if value is not None:
                return value
        return None

    ai_dims = {
        "part_length": pick("part_length_mm", "part_length", "length_mm", "length"),
        "part_width": pick("part_width_mm", "part_width", "width_mm", "width"),
        "part_thickness": pick(
            "part_thickness_mm", "part_thickness", "thickness_mm", "thickness"
        ),
    }
    # 矢量几何优先（主视图外轮廓 / 侧视薄边），几何缺的才用模型
    dims = {
        key: (geom_dims[key] if geom_dims.get(key) is not None else ai_dims.get(key))
        for key in ("part_length", "part_width", "part_thickness")
    }
    ai_note = _clean_text(obj.get("note"))
    note = geom_note or ai_note[:80]
    if geom_note and ai_note and geom_note not in ai_note:
        note = f"{geom_note}；{ai_note}"[:120]
    if not any(dims.values()):
        return {}, "图纸尺寸未识别到（长/宽/厚），请手动填写"
    missing = [
        label
        for label, key in (("长", "part_length"), ("宽", "part_width"), ("厚", "part_thickness"))
        if dims[key] is None
    ]
    hint = ""
    if missing:
        hint = f"未识别到{'/'.join(missing)}，请手动补充"
    return {
        **dims,
        "drawing_no": _clean_text(obj.get("drawing_no"))[:128],
        "part_name": _clean_text(obj.get("part_name"))[:200],
        "material": _clean_text(obj.get("material"))[:100],
        "confidence": 0.95 if geom_dims else obj.get("confidence"),
        "note": note[:120],
        "hint": hint,
    }, ""


def _clean_text(value) -> str:
    return " ".join(str(value or "").split())


# ---------------------------------------------------------------- 原料尺寸与算价
# 板厚标准规格：10 以内逐 1mm；10~20 逐 2mm（偶数）；20~30 固定 20/22/25/28/30；
# 30 以上每 5mm 一档。零件厚度取 ≥ 它的最小规格（原料必须包得住成品）。
_THICKNESS_20_30 = (20.0, 22.0, 25.0, 28.0, 30.0)
SIDE_ALLOWANCE_MM = 5.0


def select_stock_thickness(part_thickness: float | None) -> float | None:
    """把零件厚度映射到最接近（≥ 零件厚）的标准原料厚度规格。"""
    if part_thickness is None:
        return None
    try:
        t = float(part_thickness)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(t) or t <= 0:
        return None
    if t <= 10:
        return float(max(1, math.ceil(t - 1e-9)))
    if t <= 20:
        return float(math.ceil(t / 2.0 - 1e-9) * 2)
    if t <= 30:
        for spec in _THICKNESS_20_30:
            if spec + 1e-9 >= t:
                return spec
        return 30.0
    return float(math.ceil(t / 5.0 - 1e-9) * 5)


def select_stock_size(
    part_length: float | None,
    part_width: float | None,
    part_thickness: float | None,
) -> dict:
    """零件尺寸 → 原料尺寸（长宽 +5mm，厚度取标准板厚规格）。"""
    length = _positive_mm(part_length)
    width = _positive_mm(part_width)
    thickness = _positive_mm(part_thickness)
    stock_length = round(length + SIDE_ALLOWANCE_MM, 2) if length else None
    stock_width = round(width + SIDE_ALLOWANCE_MM, 2) if width else None
    stock_thickness = select_stock_thickness(thickness)
    return {
        "stock_length": stock_length,
        "stock_width": stock_width,
        "stock_thickness": stock_thickness,
    }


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
    """标题栏零件重量（保留用于核对，不再参与材料成本计算）。"""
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
    """给一张图纸算展示字段：零件尺寸→原料尺寸→原料重量/材料成本→预估价。

    材料成本 = 原料长×宽×厚(mm³) × 密度(g/cm³) / 1e6 → kg，
              × 材料单价(元/公斤)。
    预估价 = 材料成本 × (1 + 上浮%)。
    """
    item = items_by_id.get(d.item_id) if d.item_id else None
    raw_material = (d.material or "").strip()
    if not raw_material and item is not None:
        raw_material = (item.brand or "").strip()
    mp = match_material_price(raw_material, prices)
    density = float(mp.density or 0) if mp else None
    kg_price = float(mp.price_per_kg or 0) if mp else None

    stock = select_stock_size(d.part_length, d.part_width, d.part_thickness)
    stock_length = stock["stock_length"]
    stock_width = stock["stock_width"]
    stock_thickness = stock["stock_thickness"]

    stock_weight_kg = None
    material_cost = None
    estimated = None
    reason = ""

    if item is None:
        reason = "未关联报价明细"
    elif (
        stock_length is None
        or stock_width is None
        or stock_thickness is None
        or d.part_length is None
        or d.part_width is None
        or d.part_thickness is None
    ):
        missing = []
        if d.part_length is None:
            missing.append("长")
        if d.part_width is None:
            missing.append("宽")
        if d.part_thickness is None:
            missing.append("厚")
        reason = (
            f"缺少零件尺寸（{'/'.join(missing)}），请填写长/宽/厚(mm)"
            if missing
            else "零件尺寸无效，请填写大于 0 的长/宽/厚(mm)"
        )
    elif mp is None:
        reason = f"材质“{raw_material or '未识别'}”不在材质价格表中"
    elif not density or density <= 0:
        reason = f"材质“{mp.name}”未维护密度(g/cm³)"
    else:
        # mm³ × g/cm³ → g：体积(cm³)=mm³/1000，再 × 密度；kg = g/1000
        weight_g = stock_length * stock_width * stock_thickness / 1000.0 * density
        stock_weight_kg = round(weight_g / 1000.0, 4)
        if not kg_price or kg_price <= 0:
            reason = f"材质“{mp.name}”未维护材料单价（元/公斤）"
        else:
            # 重量 g → kg（÷1000）× 元/公斤
            material_cost = round(weight_g / 1000.0 * kg_price, 4)
            estimated = round(
                material_cost * (1 + float(markup_percent or 0) / 100.0), 2
            )

    row = {
        "material_price_id": mp.id if mp else None,
        "material_name": mp.name if mp else "",
        "density": density,
        "price_per_kg": kg_price,
        "weight_kg": round(_weight_kg(d), 4) if _weight_kg(d) is not None else None,
        **stock,
        "stock_weight_kg": stock_weight_kg,
        "material_cost": material_cost,
        "estimated_price": estimated,
        "block_reason": reason,
        "can_apply": not reason,
    }
    return row


def item_raw_material_costs(
    db: Session, quote_id: str, items: list[QuoteItem]
) -> dict[int, float]:
    """按明细关联的图纸算原料成本（未上浮，元/件），供报价记录单「原料单价」列展示。

    同一明细有多张图纸时取最早关联且能算出的一面向（与 apply 的第一张口径一致）。
    缺少图纸/尺寸/材质单价时不返回该明细，前端显示「—」并可看图纸估价面板原因。
    """
    if not items:
        return {}
    items_by_id = {it.id: it for it in items}
    drawings = (
        db.query(QuoteDrawing)
        .filter(
            QuoteDrawing.quote_id == quote_id,
            QuoteDrawing.item_id.isnot(None),
        )
        .order_by(QuoteDrawing.id)
        .all()
    )
    if not drawings:
        return {}
    prices = db.query(MaterialPrice).order_by(MaterialPrice.id).all()
    out: dict[int, float] = {}
    for d in drawings:
        item_id = int(d.item_id)
        if item_id not in items_by_id or item_id in out:
            continue
        calc = compute_drawing_row(d, items_by_id, prices, 0)
        if calc["material_cost"] is not None:
            out[item_id] = round(float(calc["material_cost"]), 4)
    return out
