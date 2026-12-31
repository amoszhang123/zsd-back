"""合同文件解析：把客户发来的 xlsx / pdf 变成结构化数据。

为什么要搬到后端：
  1. 客户模板无穷，规则有限。硬编码别名永远追不上，需要一个能"理解列含义"的兜底。
  2. 兜底要调 AI，而 AI 的 Key 绝不能放在前端代码里（浏览器里谁都能看到）。
  3. PDF 里没有"表格"，只有散落的文字块加坐标，得靠 pdfplumber 按坐标还原行列。

三层策略（按顺序，命中即停）：
  L1 模板沉淀  —— 这个表头指纹以前解析成功过，直接用存下来的映射（0 成本）
  L2 规则引擎  —— 别名表 + 标签匹配（0 成本，覆盖大多数）
  L3 AI 兜底   —— 只发头部 10 行（抬头 + 表头），让模型判断列含义。
                  明细数据一条都不出去，价格和数量始终留在本地。

所有结果都带置信度：规则命中 1.0，AI 推断 0.7 左右，未识别 0。
前端据此高亮"拿不准的列"，而不是让人从头核对到尾。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import urllib.error
import urllib.request
from datetime import date

# ---------------------------------------------------------------- 字段映射

# 客户模板里的列名 → 内部字段。同一个含义的不同叫法都列上。
# 「单价 / 含税单价」目前都按含税理解 —— 系统没有税率字段，
# 若哪天拿到未税单价的表，金额会少一个税额且不会报错，导入预览里要留意。
ITEM_COLUMNS: dict[str, str] = {
    "序号": "seq", "序": "seq", "行号": "seq",
    "项目号": "project_no", "项目编号": "project_no",
    "品牌": "brand", "厂牌": "brand",
    "产品名称": "product", "商品名称": "product", "品名": "product",
    "名称": "product", "物料名称": "product", "产品": "product", "商品": "product",
    "物料号": "material_no", "商品编码": "material_no", "物料编码": "material_no",
    "料号": "material_no", "编码": "material_no", "货号": "material_no",
    "型号": "model", "规格型号": "model", "规格": "model", "规格/型号": "model",
    "产品型号": "model", "型号规格": "model",
    "单位": "unit", "计量单位": "unit",
    "数量": "quantity", "订购数量": "quantity", "采购数量": "quantity",
    "含税单价": "unit_price", "单价": "unit_price", "价格": "unit_price",
    "未税单价": "unit_price",
    "含税金额": "amount", "价税合计": "amount", "金额": "amount",
    "小计": "amount", "总价": "amount", "合计金额": "amount",
    "交期": "delivery", "交货日期": "delivery", "交货期": "delivery",
    "交付日期": "delivery", "要求交期": "delivery",
}

# 抬头/落款标签。顺序有意义：先匹配到的优先（甲方必须比"联系人"先试）。
HEADER_LABELS: list[tuple[list[str], str]] = [
    (["需方（甲方）", "需方(甲方)", "需方", "甲方", "客户", "客户名称",
      "购买方", "买方", "采购方", "订购方"], "party_a"),
    (["采购单号", "采购单编号", "订单号", "单据编号", "单号",
      "合同编号", "合同号", "订单编号"], "purchase_no"),
    (["签订时间", "签订日期", "签约日期", "合同日期", "单据日期",
      "订单日期", "下单日期"], "signed_at"),
    (["地址", "注册地址", "公司地址", "收货地址", "交货地址", "收方地址",
      "送货地址", "到货地址", "收件地址", "收货地点", "交货地点", "送货地点",
      "寄送地址", "收方地点"], "address"),
    (["开户行", "开户银行"], "bank_name"),
    (["账号", "帐号", "银行账号"], "bank_account"),
    (["税号", "纳税人识别号", "统一社会信用代码", "统一社会信用码"], "tax_no"),
    (["电话", "联系电话", "手机", "手机号"], "phone"),
]

LABEL_WORDS = {k for keys, _ in HEADER_LABELS for k in keys} | {
    "供方", "需方", "联系人", "经办人", "业务员", "签字/盖章", "总金额", "以下空白",
    "供应商", "采购方", "供货方",
} | set(ITEM_COLUMNS)

# 明细往下读到这些词就停（合计行、备注、签字区）
STOP_MARKERS = ("合计", "总金额", "以下空白", "备注", "总计", "小计合计")

REQUIRED_FIELDS = ("product", "quantity")

# 中文表头归一化后再算指纹，避免空格/全半角差异导致同一模板认不出来
_NORM_RE = re.compile(r"[\s\u3000]+")


def _norm(text: str) -> str:
    return _NORM_RE.sub("", str(text or "")).strip()


def _strip_colon(text: str) -> str:
    """去掉标签里的冒号。

    必须处理「单据编号：SIT20261127005」这种标签和值同格的情况：
    只去结尾冒号的话，整串不等于「单据编号」，标签永远匹配不上，
    值是空的而且不报错。客户模板里这种写法很常见。
    """
    return re.sub(r"[：:][\s\S]*$", "", str(text or "")).strip()


def _cell(cell) -> str:
    """单元格取文本：去首尾空白，并把单元格内的人工换行/制表符压成空格。

    Excel 单元格里手动换行的品名（"Tape Mounter\\nTable"）原样入库后，
    订单码标签渲染时 PIL 量不了多行文本会直接 500（见 order_label._one_line）。
    合同导入是这些字段的源头，在这里收口比在下游各模块分别兜底更稳；
    PDF 表格单元格同样经过这里。
    """
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return " ".join(str(cell).split())


def _num(cell):
    if cell is None:
        return None
    text = _cell(cell).replace(",", "").replace("￥", "").replace("¥", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _norm_date(text: str) -> str:
    """把各种写法的日期归一成 yyyy-mm-dd；认不出返回空串。"""
    s = _cell(text)
    if not s:
        return ""
    m = re.match(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s)
    if m:
        year = m.group(3) if len(m.group(3)) == 4 else f"20{m.group(3)}"
        return f"{year}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return ""


# ---------------------------------------------------------------- 读成网格

def grid_from_xlsx(content: bytes) -> tuple[list[list[str]], str]:
    from openpyxl import load_workbook

    # 不开 read_only：它依赖文件里记录的 dimension 元数据，而客户用各种工具
    # 生成的文件经常把 dimension 写错（实测某份表只标了 A1，于是一行都读不出来，
    # 报「认不出列结构」，看起来像解析器的问题）。合同文件就几十行，全读没有代价。
    wb = load_workbook(io.BytesIO(content), data_only=True)
    # 优先名字像合同的表；否则取第一个有内容的
    names = wb.sheetnames
    preferred = [n for n in names if any(k in n for k in ("合同", "订单", "采购", "明细"))]
    order = preferred + [n for n in names if n not in preferred]
    for name in order:
        ws = wb[name]
        rows = [[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(r)]
        if rows:
            return rows, name
    return [], names[0] if names else ""


def grid_from_pdf(content: bytes) -> tuple[list[list[str]], str]:
    """从文本型 PDF 抽表格，并把表格之外的文字一并带回来。

    PDF 里没有表格结构，pdfplumber 是按线段/文字坐标猜出来的。

    **只取表格是不够的**：客户的采购单大多把「单据编号 / 单据日期 / 客户名」
    印在表格上方，落款在表格下方。只返回 extract_tables() 的结果，明细是对的，
    但抬头会全空 —— 入库后合同缺客户名、缺单号，比解析失败更难发现。
    所以这里用 find_tables() 拿到表格 bbox，把 bbox 上方和下方的文字行按单格
    拼到网格里，位置关系不变：抬头在前、明细居中、落款在后。
    """
    try:
        import pdfplumber
    except ImportError as exc:  # 依赖没装时给出可操作的提示，而不是 500
        raise RuntimeError(
            "服务器缺少 PDF 解析组件（pdfplumber），请先部署最新镜像"
        ) from exc

    best: list[list[str]] = []
    above_rows: list[list[str]] = []
    below_rows: list[list[str]] = []
    text_parts: list[str] = []
    # 每页抽到的候选表，按出现顺序存下来：后面要判「是不是同一张表跨页续排」
    page_tables: list[tuple[int, list[list[str]], list[list[str]], list[list[str]]]] = []

    try:
        pdf_cm = pdfplumber.open(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001
        # 损坏 / 加密 / 伪装成 PDF 的文件：pdfminer 抛的是自己的异常类型，
        # 不接住就会变成 500，前端只看到「服务器错误」，不知道是文件的问题
        raise ValueError(
            "这个 PDF 打不开：可能已损坏、被加密，或者只是改了个后缀。"
            "请用原始 PDF（可先在其他软件里打开确认）后再导入"
        ) from exc

    with pdf_cm as pdf:
        for page_no, page in enumerate(pdf.pages[:5]):  # 合同一般不超过 5 页
            page_text = page.extract_text() or ""
            if page_text:
                text_parts.append(page_text)

            page_best: list[list[str]] = []
            page_bbox = None
            try:
                found = page.find_tables()
            except Exception:  # noqa: BLE001 版面乱时 find_tables 可能抛异常，退回老路
                found = []
            for table in found:
                rows = [[_cell(c) for c in row] for row in table.extract()]
                rows = [r for r in rows if any(r)]
                # 取"行数最多且列数≥3"的那张表：抬头区的小表格列数少，会被排除
                if len(rows) >= 2 and max((len(r) for r in rows), default=0) >= 3:
                    if len(rows) > len(page_best):
                        page_best, page_bbox = rows, table.bbox

            if not page_best:
                continue

            # 表格 bbox 之外的文字行：上方是抬头，下方是落款/条款
            try:
                lines = page.extract_text_lines() or []
            except Exception:  # noqa: BLE001
                lines = []
            page_above: list[list[str]] = []
            page_below: list[list[str]] = []
            if page_bbox and lines:
                top, bottom = page_bbox[1], page_bbox[3]
                tol = 2  # 坐标容差，避免贴着表格线的那行被误判
                page_above = [[ln["text"]] for ln in lines if ln["bottom"] <= top + tol]
                page_below = [[ln["text"]] for ln in lines if ln["top"] >= bottom - tol]

            page_tables.append((page_no, page_best, page_above, page_below))
            if len(page_best) > len(best):
                # 换页时同步换掉抬头/落款：不然上一页的文字会跑到这一页的表格前面
                best, above_rows, below_rows = page_best, page_above, page_below

    # 明细跨页：第 2 页往往是同一张表接着排（表头重复一次）。
    # 只取"行数最多的那一页"会直接吃掉后面几页的明细，而且不会报错 ——
    # 所以按表头文字判定是不是同一张表，是就续在后面，跳过重复表头行。
    if best:
        head_norm = [_norm(_strip_colon(c)) for c in best[0]] if best else []
        for page_no, rows, _above, _below in page_tables:
            if rows is best or not rows:
                continue
            if len(rows[0]) != len(head_norm):
                continue
            if [_norm(_strip_colon(c)) for c in rows[0]] != head_norm:
                continue
            for extra in rows[1:]:
                if any(extra):
                    best.append(extra)
    if best:
        return above_rows + best + below_rows, "PDF 表格"

    # 没有识别到表格：把文字按行切开当成网格（后续规则还能碰运气）
    text = "\n".join(text_parts)
    rows = [[line] for line in text.splitlines() if line.strip()]
    return rows, "PDF 文本"


# ---------------------------------------------------------------- 规则引擎

def find_header_row(grid: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    for r, row in enumerate(grid[:40]):
        mapping: dict[str, int] = {}
        for c, cell in enumerate(row):
            key = ITEM_COLUMNS.get(_norm(_strip_colon(cell)))
            if key and key not in mapping:
                mapping[key] = c
        # 表头行的判据是「映射后能凑齐品名和数量」，不是写死两个中文词 ——
        # 否则客户模板叫「商品名称」就直接认不出来。加别名不用动这里。
        if all(f in mapping for f in REQUIRED_FIELDS):
            return r, mapping
    return None


def find_header_value(row: list[str], keys: list[str]):
    """在一行里找标签对应的值。值可能在同一格（标签：值），也可能在右侧单元格。

    另外认「标签夹在句子中间」的写法：客户把收货地址写在条款里，形如
    `(3)收方地址:颜怡倩((SL原料仓库),13601570059苏州市工业园区圣爱路1号`。
    这种一格里有好几件事，抠不准，就整段填进表单让人改 ——
    空着的话，发货时要靠翻 PDF 找地址。
    """
    # 长标签优先：「收方地址」不能被「地址」抢先匹配到后半截
    ordered = sorted(keys, key=len, reverse=True)
    for c, raw in enumerate(row):
        text = _cell(raw)
        if not text:
            continue
        label = _strip_colon(text)
        if label in keys:
            # 同格带值
            inline = text[len(label):].lstrip("：: ").strip()
            if inline and _strip_colon(inline) not in LABEL_WORDS:
                return _clean_value(inline)
            # 向右找第一个"不是另一个标签"的单元格
            for k in range(c + 1, len(row)):
                val = _cell(row[k])
                if not val or _strip_colon(val) in LABEL_WORDS:
                    continue
                return _clean_value(val)
            continue

        # 标签在句子中间
        if "：" not in text and ":" not in text:
            continue
        for key in ordered:
            m = re.search(rf"{re.escape(key)}\s*[：:]", text)
            if not m:
                continue
            val = text[m.end():].strip()
            if val:
                return _clean_value(val)
    return None


def _clean_value(val: str) -> str:
    """去掉行尾的句号和多余空白；其他内容原样保留（含联系人和电话）。"""
    return re.sub(r"[\s\u3000]+$", "", str(val or "")).strip().rstrip("。；;，,")


_PARTY_BAD_PREFIX = re.compile(
    r"^(供应商|供方|需方|甲方|乙方|买方|卖方|客户|联系人|经办人|业务员|"
    r"地址|电话|手机|传真|税号|账号|帐号|开户行|开户银行|备注|单据|合同编号)"
)
_ORDER_TITLE_WORDS = ("采购订单", "采购单", "订购单", "订单", "合同")


def _looks_like_party(name: str) -> bool:
    """抬头里能当客户名的行：有实体字、不像标签、不像单据类型词。"""
    name = name.strip()
    if not (2 <= len(name) <= 60):
        return False
    if _PARTY_BAD_PREFIX.match(name):
        return False
    if "：" in name or ":" in name:  # 「单据编号：XXX」这类是标签行
        return False
    if name in _ORDER_TITLE_WORDS or name.startswith(_ORDER_TITLE_WORDS):
        return False
    # 「采购」「订单」这种残片不是客户名：懒匹配会把「采购订单」切成「采购」+「订单」
    if name.endswith(("采购", "订单", "合同", "单据", "单")):
        return False
    return True


def find_party_from_title(grid: list[list[str]], header_row: int) -> str:
    """从大标题里取客户名（有些模板没有「甲方」标签）。

    这类文件里常另有一行「供应商：苏州展晟达…」，那是**我方**，绝不能当客户 ——
    填反了工单 customer 和对账单抬头全是错的，而且不报错。

    两种排版都要认：
      ① 同一格：`星隆科技（江苏）有限公司 采购订单`
      ② 分两行：`星隆科技（江苏）有限公司` 换行 `采购订单`
         —— 客户用 Word 排的采购单基本都是这种，原来只认 ①，结果客户名永远为空
    """
    head = grid[:header_row]

    # ① 名称与单据类型在同一格：按「后缀是最长的那个单据词」切，不走懒匹配。
    #    懒匹配 `(.{2,60}?)(采购订单|订单)` 会把「采购订单」切成「采购」+「订单」。
    for row in head:
        for cell in row:
            text = _cell(cell).strip()
            if not text or text in _ORDER_TITLE_WORDS:
                continue
            for word in _ORDER_TITLE_WORDS:
                if text.endswith(word) and len(text) > len(word):
                    name = text[: -len(word)].strip()
                    if _looks_like_party(name):
                        return name

    # ② 单据类型独占一行：往上找最近的、像客户名的文本
    for idx, row in enumerate(head):
        for cell in row:
            text = _strip_colon(_cell(cell))
            if text not in _ORDER_TITLE_WORDS:
                continue
            for back in range(idx - 1, max(-1, idx - 4), -1):
                for prev in reversed(head[back]):
                    cand = _cell(prev)
                    if _looks_like_party(cand):
                        return cand.strip()
    return ""


def _join_wrapped_line(val: str, next_row: list[str]) -> str:
    """PDF 里地址常被折成两行：`…圣爱路1号1` + `号厂房东。`

    只在很窄的条件下续接：当前值没有句末标点、下一行是纯文本一小段、
    不带冒号（不是另一条标签）。宁可少接，不要把下一条条款拼进地址。
    """
    if not val or not next_row or val.endswith(("。", "；", ";", "，", ",")):
        return val
    nxt = _cell(next_row[0]) if len(next_row) == 1 else ""
    if not nxt or len(nxt) > 40:
        return val
    if "：" in nxt or ":" in nxt:
        return val
    if re.match(r"^[（(]?\d", nxt):  # 「4.付款方式」这类条款编号
        return val
    if any(nxt.startswith(m) for m in STOP_MARKERS):
        return val
    if _strip_colon(nxt) in LABEL_WORDS:
        return val
    return val + nxt


def parse_with_mapping(
    grid: list[list[str]], header_row: int, columns: dict[str, int]
) -> dict:
    """按已知的列映射抽明细与抬头。规则和 AI 两条路都汇到这里。"""
    items: list[dict] = []
    skipped: list[dict] = []

    file_total = None
    for r in range(header_row + 1, len(grid)):
        row = grid[r]
        first = _strip_colon(_cell(row[0]) if row else "")
        if any(first.startswith(m) for m in STOP_MARKERS):
            # 合计行：把文件上写的总额记下来，和明细加总对一次。
            # PDF 抽出来的合计常是「含税总额」或含运费，明细那边少一行也照样算得出来，
            # 不核对的话入库金额就这样错着走了
            idx = columns.get("amount")
            if idx is not None and idx < len(row):
                file_total = _num(_cell(row[idx]))
            break

        def pick(field):
            idx = columns.get(field)
            return row[idx] if idx is not None and idx < len(row) else None

        product = _cell(pick("product"))
        if not product:
            if any(_cell(c) for c in row):
                skipped.append({"row": r + 1, "reason": "缺少品名"})
            continue

        seq = _num(pick("seq"))
        if seq is None:
            # 序号不是数字的，多半是"合计/备注"这类行
            skipped.append({"row": r + 1, "reason": "序号不是数字，疑似非明细行"})
            continue

        qty = _num(pick("quantity")) or 0
        price = _num(pick("unit_price")) or 0
        amount = _num(pick("amount"))
        if amount is None and qty and price:
            # 「金额」列在部分模板是公式（=数量×单价），而生成工具可能只写公式
            # 不写缓存值，读出来是空。此时按 数量×单价 算，比留 0 准。
            amount = round(qty * price, 2)

        items.append({
            "seq": int(seq),
            "project_no": _cell(pick("project_no")),
            "brand": _cell(pick("brand")),
            "product": product,
            "material_no": _cell(pick("material_no")),
            "model": _cell(pick("model")),
            "unit": _cell(pick("unit")),
            "quantity": qty,
            "unit_price": price,
            "amount": amount or 0,
            "delivery": _norm_date(_cell(pick("delivery"))) or _cell(pick("delivery")),
        })

    contract = {
        "party_a": "", "purchase_no": "", "signed_at": None,
        "address": "", "bank_name": "", "bank_account": "", "tax_no": "", "phone": "",
        "total_amount": 0.0, "file_total": file_total, "items": items, "skipped": skipped,
    }

    # 抬头在表头之前，落款在明细之后（明细行不参与扫描，免得产品名被当成标签值）
    data_end = header_row + 1
    while data_end < len(grid):
        first = _strip_colon(_cell(grid[data_end][0]) if grid[data_end] else "")
        if any(first.startswith(m) for m in STOP_MARKERS):
            break
        data_end += 1
    scan = grid[:header_row] + grid[data_end:]

    for i, row in enumerate(scan):
        for keys, field in HEADER_LABELS:
            if contract[field]:
                continue
            val = find_header_value(row, keys)
            if not val:
                continue
            if field == "signed_at":
                contract[field] = _norm_date(val) or None
                continue
            if field == "address":
                val = _join_wrapped_line(val, scan[i + 1] if i + 1 < len(scan) else [])
            contract[field] = val

    # 地址里连着 7 位以上数字，多半混了电话/门牌挤在一行（客户把三样写在同一句里）
    contract["address_mixed"] = bool(
        contract["address"] and re.search(r"\d{7,}", contract["address"])
    )

    if not contract["party_a"]:
        contract["party_a"] = find_party_from_title(grid, header_row)

    # 没有「总金额」标签时用明细合计兜底：留 0 会让合同额看着像"没填"
    contract["total_amount"] = round(sum(i["amount"] or 0 for i in items), 2)
    return contract


# ---------------------------------------------------------------- AI 兜底

_AI_PROMPT = """你在帮一家机加工厂把客户发来的采购订单/合同转成结构化数据。
下面是一个表格文件的前几行（抬头区和表头，不含明细数据）。

请判断：哪一列是"产品名称"、哪一列是"数量"（这两列必须有），
以及是否还有"物料编码/型号/单位/单价/金额/交期"这些列。

只输出 JSON，不要解释：
{"columns": {"product": 列序号(从0开始), "quantity": 2, ...}, "confidence": 0.0-1.0, "reason": "一句话"}

列序号以 each row 数组的下标为准。如果某一列不存在就不要写这个键。
如果连"产品名称"或"数量"都判断不出来，columns 返回空对象。
"""


def ai_map_columns(head_rows: list[list[str]]) -> tuple[dict[str, int], float, str]:
    """让模型判断列含义。**只发头部行，明细数据不出网。**

    没配置 Key 时直接返回空 —— 上层就当作"认不出来"，让用户手工填，
    不会因为没配 AI 就整个功能不可用。
    """
    from app import ai_providers

    cfg = ai_providers.provider_config()
    if not cfg["api_key"]:
        return {}, 0.0, "未配置 AI，跳过兜底"

    payload = [[_cell(c) for c in row] for row in head_rows[:10]]
    body = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": _AI_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        f"{cfg['base_url'].rstrip('/')}/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg['api_key']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode())
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        cols = {
            k: int(v) for k, v in (parsed.get("columns") or {}).items()
            if k in ITEM_COLUMNS.values() and isinstance(v, (int, float))
        }
        return cols, float(parsed.get("confidence") or 0.6), str(parsed.get("reason") or "")
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as exc:
        return {}, 0.0, f"AI 兜底失败：{exc}"


# ---------------------------------------------------------------- 图片文字识别（扫描件/照片）

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

_VISION_CONTRACT_SYSTEM = """你是合同/采购订单图片识别助手。只输出一个 JSON 对象，不要 Markdown、不要解释。"""

_VISION_CONTRACT_PROMPT = """这是一张客户发来的采购订单/购销合同（可能是扫描件或照片）。请把关键信息识别成 JSON：

{
  "party_a": "需方/甲方/买方/客户名称（买零件付钱的一方）",
  "purchase_no": "采购单号/合同编号/订单号/单据编号",
  "signed_at": "YYYY-MM-DD 或 null",
  "address": "需方/甲方地址，或合同里的收货地址",
  "bank_name": "需方/甲方开户行",
  "bank_account": "需方/甲方银行账号",
  "tax_no": "需方/甲方税号/统一社会信用代码",
  "phone": "需方/甲方联系电话（没有就用收货人/联系人电话）",
  "total_amount": 合计总金额数字,
  "items": [
    {
      "seq": 1,
      "project_no": "项目号",
      "brand": "品牌/材质",
      "product": "产品名称/品名",
      "material_no": "物料号/物料编码/料号",
      "model": "型号/规格型号",
      "unit": "单位",
      "quantity": 数量数字,
      "unit_price": 含税单价数字,
      "amount": 含税金额数字,
      "delivery": "交期，尽量 YYYY-MM-DD；只有月日时按签订年份补全"
    }
  ],
  "confidence": 0.0-1.0,
  "warnings": ["不确定或有遮挡的字段说明"]
}

规则：
1. 必须区分买卖双方：需方/甲方/买方/客户是采购方（party_a）；供方/乙方/卖方（常见我方公司名，如苏州展晟达精密科技有限公司）不能填进 party_a，也不能把乙方开户行/账号/税号/电话填进 party_a 的字段。合同底部左右两栏时，只取"需方/甲方"那一栏的地址、开户行、账号、税号、电话。
2. 明细每条对应表格中的一行产品，不要漏行、不要重复表头/合计行/以下空白行。品名、数量、单价、金额、型号务必按原文读取；数字不要带千分位符号。
3. 没有的字段填 ""（字符串字段）或 null（日期），不要编造。
4. 总金额没有单独写就填 null。
5. 只输出 JSON。"""


def _pil_to_jpeg_bytes(image, max_width: int = 1800) -> bytes:
    from PIL import Image

    im = image
    if im.mode != "RGB":
        im = im.convert("RGB")
    if im.width > max_width:
        h = int(round(im.height * max_width / im.width))
        im = im.resize((max_width, h), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue()


def _pdf_page_images(content: bytes, max_pages: int = 5) -> list[bytes]:
    import pdfplumber

    try:
        pdf = pdfplumber.open(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            "这个 PDF 打不开：可能已损坏、被加密，或者只是改了个后缀。"
            "请用原始 PDF 后再导入"
        ) from exc
    out: list[bytes] = []
    with pdf:
        for page in pdf.pages[:max_pages]:
            try:
                image = page.to_image(resolution=200).original
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"PDF 转图片失败：{exc}") from exc
            out.append(_pil_to_jpeg_bytes(image))
    return out


def _single_image_jpegs(content: bytes) -> list[bytes]:
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(content))
        image.load()
    except Exception as exc:  # noqa: BLE001
        raise ValueError("这个图片打不开：请换 JPG / PNG 等常见格式原图") from exc
    return [_pil_to_jpeg_bytes(image)]


def _pdf_has_raster_images(content: bytes) -> bool:
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(content)) as pdf:
            return any(bool(page.images) for page in pdf.pages[:5])
    except Exception:  # noqa: BLE001
        return False


def _num_ocr(value) -> float | None:
    num = _num(value)
    if num is not None:
        return num
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(value or ""))
    if not m:
        return None
    return _num(m.group(0))


def _ocr_delivery(value: str, signed_at: str | None) -> str:
    """图片里交期常写「12月31日」「12/31」，按签订年份补全成 YYYY-MM-DD。"""
    s = _cell(value)
    if not s:
        return ""
    full = _norm_date(s)
    if full:
        return full
    m = re.match(r"^(\d{1,2})\s*[月/.\-]\s*(\d{1,2})\s*[日号]?$", s)
    if m:
        year = (signed_at or "")[:4] or str(date.today().year)
        return f"{year}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return s


def parse_contract_by_vision(filename: str, content: bytes, ext: str) -> dict:
    """图片 / 图片型（扫描）PDF 合同 → 视觉模型识别成结构化数据。

    识别结果与规则引擎输出保持同一结构，前端照常预览、人工核对后提交导入。
    不写入模板沉淀（图片每次版式可能不同，没有稳定的列指纹）。
    """
    from app import ai_client, ai_providers
    from app.config import settings

    if not ai_client.configured(ai_providers.PROVIDER_DEEPSEEK):
        raise RuntimeError(
            "合同图片文字识别需要配置视觉模型（DeepSeek）API Key，"
            "请在服务器 .env 配置 LLM_API_KEY 后重建容器"
        )

    images = _pdf_page_images(content) if ext == ".pdf" else _single_image_jpegs(content)
    if not images:
        raise ValueError("文件里没有可识别的页面")

    merged = {
        "party_a": "", "purchase_no": "", "signed_at": None,
        "address": "", "bank_name": "", "bank_account": "", "tax_no": "", "phone": "",
    }
    items: list[dict] = []
    skipped: list[dict] = []
    warnings: list[str] = []
    confs: list[float] = []
    model_total: float | None = None

    for idx, image_bytes in enumerate(images):
        page_suffix = ""
        if len(images) > 1:
            page_suffix = f"\n这是第 {idx + 1}/{len(images)} 页，只识别本页内容；明细跨页时不要重复表头。"
        prompt = _VISION_CONTRACT_PROMPT + page_suffix
        obj = None
        last_err = ""
        for attempt in range(2):
            try:
                obj, _usage = ai_client.chat_image_json(
                    base64.b64encode(image_bytes).decode("ascii"),
                    "image/jpeg",
                    prompt=prompt,
                    system=_VISION_CONTRACT_SYSTEM,
                    model=(settings.vision_model or "deepseek-flash").strip(),
                    temperature=0.0,
                    max_tokens=4096,
                    timeout=120,
                )
                break
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                if attempt == 0 and ("不是合法 JSON" in last_err or "响应结构异常" in last_err):
                    continue
                raise RuntimeError(f"合同图片文字识别失败：{last_err[:300]}") from exc
        if not isinstance(obj, dict):
            raise RuntimeError(f"合同图片文字识别失败：{last_err or '模型未返回有效结果'}")

        for key in ("party_a", "purchase_no", "address", "bank_name", "bank_account", "tax_no", "phone"):
            if not merged[key]:
                val = _clean_value(_cell(obj.get(key) or ""))
                if val:
                    merged[key] = val
        signed = _norm_date(str(obj.get("signed_at") or ""))
        if signed and not merged["signed_at"]:
            merged["signed_at"] = signed
        if model_total is None:
            t = _num_ocr(obj.get("total_amount"))
            if t is not None and t > 0:
                model_total = round(t, 2)
        try:
            confs.append(max(0.0, min(1.0, float(obj.get("confidence") or 0))))
        except (TypeError, ValueError):
            pass
        for w in obj.get("warnings") or []:
            text = _clean_value(_cell(w))
            if text and text not in warnings:
                warnings.append(text)

        for raw in obj.get("items") or []:
            if not isinstance(raw, dict):
                continue
            product = _clean_value(_cell(raw.get("product") or raw.get("name") or ""))
            if not product:
                skipped.append({"row": len(items) + 1, "reason": "缺少品名"})
                continue
            seq = _num_ocr(raw.get("seq"))
            qty_val = _num_ocr(raw.get("quantity"))
            qty = int(round(qty_val)) if qty_val is not None else 0
            price_val = _num_ocr(raw.get("unit_price"))
            price = round(price_val, 4) if price_val is not None else 0.0
            amount_val = _num_ocr(raw.get("amount"))
            if amount_val is None and qty and price:
                amount_val = round(qty * price, 2)
            amount = round(amount_val or 0, 2)
            items.append({
                "seq": int(seq) if seq is not None and seq > 0 else 0,
                "project_no": _clean_value(_cell(raw.get("project_no") or "")),
                "brand": _clean_value(_cell(raw.get("brand") or "")),
                "product": product,
                "material_no": _clean_value(_cell(raw.get("material_no") or "")),
                "model": _clean_value(_cell(raw.get("model") or "")),
                "unit": _clean_value(_cell(raw.get("unit") or "")),
                "quantity": qty,
                "unit_price": price,
                "amount": amount,
                "delivery": _ocr_delivery(raw.get("delivery") or "", merged.get("signed_at")),
            })

    if not items:
        raise ValueError("图片里没有识别到工件明细，请换更清晰的图片/PDF 或人工导入")

    # 多页时每页序号可能重新从 1 开始：有重复就整体顺排
    seqs = [i["seq"] for i in items]
    if len(set(seqs)) != len(seqs) or any(s <= 0 for s in seqs):
        for n, item in enumerate(items, start=1):
            item["seq"] = n

    item_total = round(sum(i["amount"] or 0 for i in items), 2)
    if model_total is not None and abs(model_total - item_total) > 0.5:
        warnings.append(
            f"图片上识别的总金额 ¥{model_total:,.2f} 与明细合计 ¥{item_total:,.2f} 不一致，导入前请核对"
        )
    warnings.insert(0, "这份合同是按图片文字识别（OCR）提取的，请重点核对抬头、明细数量、单价与金额后再导入")

    contract = {
        **merged,
        "total_amount": item_total,
        "file_total": model_total,
        "items": items,
        "skipped": skipped,
        "warnings": warnings,
        "sheet_name": "图片识别",
        "engine": "vision",
        "confidence": round(sum(confs) / len(confs), 2) if confs else 0.85,
        "fingerprint": "",
        "header_row": 0,
        "columns": {},
    }
    return contract


# ---------------------------------------------------------------- 模板沉淀

_DIGIT_RE = re.compile(r"\d")


def fingerprint(grid: list[list[str]], rows: int = 15) -> str:
    """文件头部指纹：前 15 行里**不含数字**的文字，归一化后排序拼接再哈希。

    不用 header_row 是因为"规则认不出表头"时也要能算指纹去查沉淀模板 ——
    而那正是最需要模板兜底的时候。

    为什么把含数字的格子剔掉：抬头里的「单据编号 SIT20261207001」「单据日期
    2026-12-07」和明细里的料号、数量、价格，每张单都不一样。带上它们，同一家
    客户的每一张采购单都会算出一个新指纹 —— 模板永远命中不了，还会把
    contract_templates 表撑成流水账。剔掉数字之后，指纹只由「客户名 + 列名 +
    条款文字」决定，这正是"模板长什么样"的部分。
    """
    texts = sorted(
        t
        for row in grid[:rows]
        for c in row
        if _cell(c) and not _DIGIT_RE.search(t := _norm(_strip_colon(_cell(c))))
    )
    return hashlib.sha1("|".join(texts).encode()).hexdigest()


# ---------------------------------------------------------------- 入口

def parse_contract_file(
    filename: str, content: bytes, lookup_template=None
) -> dict:
    """解析合同文件。

    lookup_template(fp) 返回之前沉淀的 {"header_row", "columns"}，没有则 None。
    由调用方注入，解析层不碰数据库（便于单测）。
    """
    lower = filename.lower()
    ext = "." + lower.rsplit(".", 1)[-1] if "." in lower else ""
    # 图片文件直接走视觉识别（照片/截图），不依赖 PDF 文本层
    if ext in _IMAGE_EXTS:
        return parse_contract_by_vision(filename, content, ext)
    if not lower.endswith(".pdf"):
        if lower.endswith((".xlsx", ".xlsm")):
            raise ValueError("合同导入仅支持 PDF 或图片文件，不再接受 Excel")
        if lower.endswith(".xls"):
            raise ValueError("不支持老式 .xls，合同导入支持 PDF 或图片文件")
        raise ValueError("合同导入只支持 PDF / JPG / PNG 等图片文件")

    grid, sheet = grid_from_pdf(content)
    text_chars = sum(len(str(c or "")) for row in grid for c in row)
    # 扫描件/图片型 PDF：几乎抽不出文字且页面里有图片 → 视觉模型识别
    if (not grid or text_chars < 200) and _pdf_has_raster_images(content):
        return parse_contract_by_vision(filename, content, ".pdf")
    if not grid:
        raise ValueError("文件里没有可读内容")

    warnings: list[str] = []
    engine = "rule"
    confidence = 1.0
    fp = fingerprint(grid)

    # L1 模板沉淀：这个文件头以前解析成功过，直接套当时的方案
    header = find_header_row(grid)
    if header is None and lookup_template is not None:
        saved = lookup_template(fp)
        if saved and saved.get("columns"):
            hr = int(saved.get("header_row") or 0)
            cols = saved["columns"]
            # 行号会随抬头行数变化（客户多加一行备注就整体下移），先用内容确认那一行还是表头
            probe = grid[hr] if 0 <= hr < len(grid) else []
            still_header = any(
                _norm(_strip_colon(_cell(c))) in ITEM_COLUMNS for c in probe
            )
            if not still_header:
                hr = max(0, _guess_header_row(grid, cols))
                warnings.append("命中历史模板，但表头位置变了（已按内容重新定位列）")
            else:
                warnings.append("命中历史模板，已自动套用上次的列映射")
            header = (hr, cols)
            engine = "template"

    # L2 规则
    if header is None:
        cols, conf, reason = ai_map_columns(grid)
        if not cols or not all(f in cols for f in REQUIRED_FIELDS):
            raise ValueError(
                "认不出这张表的列结构（找不到「产品名称」和「数量」）。"
                "请确认文件是采购订单/合同明细表，或先另存为 Excel 后手工确认。"
                + (f"（{reason}）" if reason else "")
            )
        header = (max(0, _guess_header_row(grid, cols)), cols)
        engine = "ai"
        confidence = conf
        warnings.append(f"规则无法识别，已用 AI 推断列结构（置信度 {conf:.0%}）：{reason}")

    header_row, columns = header
    contract = parse_with_mapping(grid, header_row, columns)
    contract.update({
        "sheet_name": sheet,
        "engine": engine,
        "confidence": confidence,
        "warnings": warnings,
        "fingerprint": fp,
        "header_row": header_row,
        "columns": columns,
    })

    if not contract["items"]:
        raise ValueError("没有解析到明细行，请检查文件里的表格是否完整")

    if contract.get("address_mixed"):
        warnings.append(
            "地址是从条款里整句取出来的，混着收货人和电话 —— 表单里可以直接改，"
            "改成纯地址再提交（送货单和对账单抬头用的是这一栏）"
        )

    file_total = contract.get("file_total")
    if file_total and abs(file_total - contract["total_amount"]) > 0.5:
        warnings.append(
            f"文件上的合计是 ¥{file_total:,.2f}，明细加总 ¥{contract['total_amount']:,.2f}，"
            "两者不一致（合计行可能含运费、税额，或明细漏了一行），导入前请核对"
        )
    return contract


def _guess_header_row(grid: list[list[str]], cols: dict[str, int]) -> int:
    """AI 只给了列号，没给表头行号 —— 找包含这些列名的那一行。"""
    for r, row in enumerate(grid[:40]):
        hit = sum(1 for c in cols.values() if c < len(row) and ITEM_COLUMNS.get(_norm(_strip_colon(row[c]))))
        if hit >= len(cols) // 2 + 1:
            return r
    return 0
