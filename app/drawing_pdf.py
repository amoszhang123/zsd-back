"""把上传的图纸 PDF 变成「带订单码信息」的打印版 PDF。

接单机下载/打印的就是这份新 PDF：
  - 不再插入首页清单，输出页 = 原始图纸页（原样保留，一页不少）；
  - 每页在**空白区域**叠一张完整的订单码标签，内容/样式与热敏打印的订单码
    100% 同源（同一份 LabelData + render_label + order_qr_content）；
  - 标签绝不能盖住原图纸内容：用 pdfplumber 量出该页所有字符/线条/矩形/
    曲线的包围盒，优先找右上角、左上、右下的空白区放标签；实在没有足够
    空白就缩放（二维码保持可扫），再不行就扩展页面画布，在新增白边上放。
  - 图面上带公司信息（标题栏的供应商/客户公司名）时用白框遮掉，公司名取自
    合同甲方（contracts.party_a），按文字层坐标精确定位，不盖住表格线。

坐标约定：pdfplumber 用「左上原点」(top/bottom)，reportlab overlay 用「左下
原点」(y 向上)。_content_boxes 统一换算到左下原点，overlay 直接在左下原点画。
图纸带 /Rotate 时先用 pypdf 的 transfer_rotation_to_content 把旋转固化到内容
再量，保证 pdfplumber 与 overlay 两套坐标一致。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
from pathlib import Path

import pdfplumber
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.order_label import LabelData, order_qr_image, render_label

log = logging.getLogger(__name__)

# render_label 输出 945×709 px（80×60mm @300dpi），宽高比固定
_LABEL_RATIO = 709 / 945

# 标签原始绘制尺寸（pt）：80mm ≈ 226.8pt。找不到空白时按比例缩到这个下限。
_LABEL_W_PT = 226.8
_MIN_SCALE = 0.46          # 再小二维码就难扫了
_SCALE_STEPS = (1.0, 0.85, 0.72, 0.6, 0.52, 0.46)
_PAD = 3.0                 # 内容包围盒外扩，避免标签贴着线条
_MARGIN = 10.0             # 标签离页边的最小留白
_GRID = 8.0                # 兜底扫描的网格步长(pt)
_REDACT_PAD = 1.0          # 白框比文字外接矩形外扩多少(pt)，只盖字不盖表格线


# 公司名的常见尾巴。标题栏常只写主体名（"苏州泰松智能科技"），
# 所以除了合同里存的全称，再派生一个去后缀的短词一起匹配。
_COMPANY_SUFFIXES = (
    "股份有限公司", "有限责任公司", "集团有限公司", "有限公司",
    "科技公司", "集团", "公司", "厂",
)


def company_keywords(*names: str) -> tuple[str, ...]:
    """把合同信息里的公司名变成要抹掉的关键词（无需任何配置）。

    返回 (去空白全称, 去后缀主体名)。主体名太短（<6 字）不派生，
    避免 "XX公司" 这种短词在图面上到处误命中。
    """
    out: list[str] = []
    for raw in names:
        s = "".join((raw or "").split())   # 匹配时也会忽略行内空格，这里先统一
        if len(s) < 4 or s in out:
            continue
        out.append(s)
        stem = s
        for suf in _COMPANY_SUFFIXES:
            if stem.endswith(suf) and len(stem) > len(suf):
                stem = stem[: -len(suf)]
                break
        if len(stem) >= 6 and stem not in out:
            out.append(stem)
    return tuple(out)


def _hide_cache_tag(keywords: tuple[str, ...]) -> str:
    """公司名塞进落点缓存 key：不同合同的图纸、合同改名后旧缓存自动失效。"""
    return hashlib.sha1("|".join(keywords).encode("utf-8")).hexdigest()[:12]


def _merge_rects(rects: list[tuple[float, float, float, float]]):
    """合并相交/相接的白框，避免同一行反复叠画。"""
    out: list[list[float]] = []
    for x0, y0, x1, y1 in sorted(rects):
        for r in out:
            if x0 <= r[2] and r[0] <= x1 and y0 <= r[3] and r[1] <= y1:
                r[0], r[1], r[2], r[3] = min(r[0], x0), min(r[1], y0), max(r[2], x1), max(r[3], y1)
                break
        else:
            out.append([x0, y0, x1, y1])
    return [tuple(r) for r in out]


def _redact_rects(page, keywords: tuple[str, ...]) -> list[tuple[float, float, float, float]]:
    """按文字层定位关键词，返回左下原点的白框矩形。

    只依赖 page.objects['char'] 的原始字符（不触发版面分析），按 top 聚成行后
    拼串做子串匹配；命中字符的外接矩形外扩 1pt，刚好盖住字、不碰表格线。
    行内空格会被忽略再匹配一次（CAD 标题栏常在字间插空格）。
    """
    if not keywords:
        return []
    objs = getattr(page, "objects", None)
    chars = (objs.get("char") or []) if isinstance(objs, dict) else page.chars
    if not chars:
        return []
    h = float(page.height)
    rows: dict[int, list] = {}
    for ch in chars or []:
        if not ch.get("text"):
            continue
        try:
            key = round(float(ch["top"]) / 2.0)  # 2pt 容差：同一行字形 top 常有几分之一 pt 抖动
        except (KeyError, TypeError, ValueError):
            continue
        rows.setdefault(key, []).append(ch)
    rects: list[tuple[float, float, float, float]] = []
    for row in rows.values():
        row.sort(key=lambda c: float(c["x0"]))
        text = "".join(c["text"] for c in row)
        # (去空白后的串 → 原串索引) 映射，用来兼容「苏 州 泰 松」这类排版
        compact, idx_map = [], []
        for i, ch in enumerate(text):
            if not ch.isspace():
                compact.append(ch)
                idx_map.append(i)
        compact_text = "".join(compact)
        hits: list[tuple[int, int]] = []
        for kw in keywords:
            for source, mapping in ((text, None), (compact_text, idx_map)):
                start = 0
                while True:
                    i = source.find(kw, start)
                    if i < 0:
                        break
                    if mapping is None:
                        hits.append((i, i + len(kw)))
                    else:
                        hits.append((mapping[i], mapping[i + len(kw) - 1] + 1))
                    start = i + len(kw)
        for a, b in hits:
            hit = row[a:b]
            if not hit:
                continue
            try:
                x0 = min(float(c["x0"]) for c in hit)
                x1 = max(float(c["x1"]) for c in hit)
                y1 = h - min(float(c["top"]) for c in hit)
                y0 = h - max(float(c["bottom"]) for c in hit)
            except (KeyError, TypeError, ValueError):
                continue
            rects.append((x0 - _REDACT_PAD, y0 - _REDACT_PAD,
                          x1 + _REDACT_PAD, y1 + _REDACT_PAD))
    return _merge_rects(rects)


def _label_png(order, seq: str) -> bytes:
    """渲染图纸用的订单码标签：透明底、不印交期。

    与纸质订单码同一套版式与数据，只有两点不同：
      * deadline 留空 —— 图纸随单长期流转，印上日期容易被误读成图上的日期；
      * transparent=True —— 底色透明，万一位置不够理想，底下的图纸内容还能透出来。
    """
    deadline = ""
    data = LabelData(
        order_no=order.order_no or "",
        project_no=order.project_no or "",
        model=order.model or "",
        material_no=order.material_no or "",
        product=order.product or "",
        quantity=int(order.quantity or 0),
        seq=seq or "",
        deadline=deadline,
    )
    # box_size=1：模块图交给 render_label 按整数倍放大，扫码稳定
    return render_label(
        data, order_qr_image(order, box_size=1),
        transparent=True, deadline_slot=True, enlarge_numbers=True,
    )


def _content_boxes(page) -> list[tuple[float, float, float, float]]:
    """把一页里所有「实体内容」转成左下原点的 (x0,y0,x1,y1)。

    过滤覆盖整页的大矩形（有些 CAD 导出会带一张整页白底矩形），否则整页
    都被判成占用，找不到任何空白。
    """
    h = float(page.height)
    w = float(page.width)
    boxes: list[tuple[float, float, float, float]] = []
    # 用 page.objects 而不是 page.chars/lines/...：
    # 后者会触发 pdfminer 的版面分析（把字符合并成「单词/行」），
    # 一张 1.7 万字 + 3 千条线的图纸光这一步就要 0.3s；本来只需要外接矩形，
    # 原始对象里已经有 x0/x1/top/bottom，省掉的正是最贵的那段。
    objs = getattr(page, "objects", None)
    if isinstance(objs, dict):
        sources = [
            objs.get("char") or [],
            objs.get("line") or [],
            objs.get("rect") or [],
            objs.get("curve") or [],
        ]
    else:  # pdfplumber 老版本兜底
        sources = [page.chars, page.lines, page.rects, page.curves]
    for objs_of_kind in sources:
        for obj in objs_of_kind:
            try:
                x0, x1 = float(obj["x0"]), float(obj["x1"])
                y0 = h - float(obj["bottom"])
                y1 = h - float(obj["top"])
            except (KeyError, TypeError, ValueError):
                continue
            if x1 < x0 or y1 < y0:
                continue
            # 整页级背景矩形 / 图框线忽略：它们不是「内容障碍」，
            # 留着会把整页判成被占满（原来只滤 90%，内图框 92%×89% 就漏了）
            if (x1 - x0) > 0.85 * w and (y1 - y0) > 0.85 * h:
                continue
            # 水平/垂直线条的 top==bottom，高度为 0 会被当成「不占地方」而全部漏掉，
            # 结果是图纸上明明画满线也能找到「空白」。给一个最小厚度当成障碍。
            if y1 - y0 < 0.5:
                y0 -= 0.5
                y1 += 0.5
            if x1 - x0 < 0.5:
                x0 -= 0.5
                x1 += 0.5
            boxes.append((x0, y0, x1, y1))
    images = (objs.get("image") if isinstance(objs, dict) else None) or getattr(page, "images", []) or []
    for obj in images:
        try:
            x0, x1 = float(obj["x0"]), float(obj["x1"])
            y0 = h - float(obj["bottom"])
            y1 = h - float(obj["top"])
        except (KeyError, TypeError, ValueError):
            continue
        if x1 > x0 and y1 > y0:
            boxes.append((x0, y0, x1, y1))
    return boxes


def _overlaps(x: float, y: float, w: float, h: float,
              boxes: list[tuple[float, float, float, float]]) -> bool:
    bx1, by1 = x + w, y + h
    for ox0, oy0, ox1, oy1 in boxes:
        if x < ox1 and ox0 < bx1 and y < oy1 and oy0 < by1:
            return True
    return False


def _frame_region(page) -> tuple[float, float, float, float] | None:
    """找图纸的外图框（最大的那个非整页矩形），返回左下原点的 (x0,y0,x1,y1)。

    标签要放在「图框线内侧」—— 图框外的页边距虽然更空，但那是装订/裁切区，
    标签跑出去会压住框线、打印时还可能被裁掉。找不到像样的图框就返回 None
    （退回整页找空白）。
    """
    h = float(page.height)
    w = float(page.width)
    best = None
    best_area = 0.0
    candidates: list[tuple[float, float, float, float]] = []
    for obj in getattr(page, "rects", []) or []:
        try:
            x0, x1 = float(obj["x0"]), float(obj["x1"])
            y0 = h - float(obj["bottom"])
            y1 = h - float(obj["top"])
        except (KeyError, TypeError, ValueError):
            continue
        bw, bh = x1 - x0, y1 - y0
        if bw <= 0 or bh <= 0:
            continue
        # 整页白底矩形（CAD 导出常见）不是图框
        if bw > 0.98 * w and bh > 0.98 * h:
            continue
        # 至少覆盖半页才算图框，标题栏那种小格子不算
        if bw < 0.5 * w or bh < 0.5 * h:
            continue
        area = bw * bh
        candidates.append((x0, y0, x1, y1))
        if area > best_area:
            best_area = area
            best = (x0, y0, x1, y1)
    # 有的 CAD 导出把图框画成四条独立线段而不是 rect，这里再试一次：
    # 找「横跨 85% 页面宽的两条横线」和「纵贯 85% 高的两条竖线」围出的框。
    if not best:
        hlines, vlines = [], []
        for obj in getattr(page, "lines", []) or []:
            try:
                x0, x1 = float(obj["x0"]), float(obj["x1"])
                top, bottom = float(obj["top"]), float(obj["bottom"])
            except (KeyError, TypeError, ValueError):
                continue
            if (x1 - x0) >= 0.85 * w and abs(bottom - top) < 1.5:
                hlines.append(top)
            elif (bottom - top) >= 0.85 * h and abs(x1 - x0) < 1.5:
                vlines.append(x0)
        if len(hlines) >= 2 and len(vlines) >= 2:
            top, bottom = min(hlines), max(hlines)
            left, right = min(vlines), max(vlines)
            best = (left, h - bottom, right, h - top)

    if not best:
        return None
    # 有些图纸有内外两道框（外=裁切线，内=图框）。夹在两条线之间会被当成压框，
    # 所以只要存在「几乎占满整页」的候选，就取其中面积最小的那个当内框。
    inner = [
        f for f in candidates
        if (f[2] - f[0]) >= 0.85 * w and (f[3] - f[1]) >= 0.85 * h
    ]
    if inner:
        best = min(inner, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
    # 内缩 3pt：贴着框线放视觉上会「压线」，留一点呼吸
    inset = 3.0
    x0, y0, x1, y1 = best
    return (x0 + inset, y0 + inset, x1 - inset, y1 - inset)


_CELL = 6.0  # 占用栅格的格子边长(pt)：6pt ≈ 2.1mm，比标签上的最小字还细


def _occupancy(boxes: list[tuple[float, float, float, float]], w: float, h: float):
    """把包围盒画进一张粗栅格，返回 (gw, gh, 前缀和)。

    原来每个候选位置都要跟全部包围盒比一遍：一张 2 万对象的图纸 × 1.5 万个候选点
    = 3 亿次比较，光定位就要 0.3s 以上（整批几十张就是十几秒）。
    栅格化后，任意矩形是否压到内容变成 4 次查表，候选点再多也是线性的。
    """
    gw = max(1, int(w / _CELL) + 1)
    gh = max(1, int(h / _CELL) + 1)
    mask = bytearray(gw * gh)
    for x0, y0, x1, y1 in boxes:
        gx0 = max(0, int(x0 / _CELL))
        gx1 = min(gw - 1, int(x1 / _CELL))
        gy0 = max(0, int(y0 / _CELL))
        gy1 = min(gh - 1, int(y1 / _CELL))
        for gy in range(gy0, gy1 + 1):
            base = gy * gw
            for gx in range(gx0, gx1 + 1):
                mask[base + gx] = 1
    # 二维前缀和：sum(矩形) 一次减法搞定
    stride = gw + 1
    ps = [0] * ((gw + 1) * (gh + 1))
    for gy in range(gh):
        row_sum = 0
        mrow = gy * gw
        prow = (gy + 1) * stride
        prev = gy * stride
        for gx in range(gw):
            row_sum += mask[mrow + gx]
            ps[prow + gx + 1] = ps[prev + gx + 1] + row_sum
    return gw, gh, ps


def _page_grid(boxes: list[tuple[float, float, float, float]], w: float, h: float):
    """把内容包围盒（外扩 _PAD）栅格化成占用图。同一页试多个标签尺寸时可复用。"""
    return _occupancy(
        [(x0 - _PAD, y0 - _PAD, x1 + _PAD, y1 + _PAD) for x0, y0, x1, y1 in boxes], w, h
    )


def _find_blank(w: float, h: float, boxes: list[tuple[float, float, float, float]],
                label_w: float, label_h: float,
                region: tuple[float, float, float, float] | None = None,
                grid: tuple[int, int, list[int]] | None = None):
    """在页面内找能放下标签的空白点，返回 (x, y, scale)；找不到返回 None。

    region 给定（图框内侧）时就只在框内找：候选点按框边排布，网格也在框内扫。
    优先级：右上角 > 左上 > 右下 > 左下 > 上中 > 下中 > 正中 > 网格扫描。
    缩放从大到小试，尽量让二维码清晰。

    grid：已算好的占用栅格（见 `_page_grid`）。同一页要试多个标签尺寸时传进来，
    省掉重复栅格化的开销（2 万对象的图纸栅格化约 0.05s/次）。
    """
    rx0, ry0, rx1, ry1 = region if region else (0.0, 0.0, w, h)
    rw, rh = rx1 - rx0, ry1 - ry0
    if grid is None:
        grid = _page_grid(boxes, w, h)
    gw, gh, ps = grid
    stride = gw + 1

    def _free(x: float, y: float, lw: float, lh: float) -> bool:
        gx0 = max(0, int(x / _CELL))
        gx1 = min(gw - 1, int((x + lw) / _CELL))
        gy0 = max(0, int(y / _CELL))
        gy1 = min(gh - 1, int((y + lh) / _CELL))
        if gx1 < gx0 or gy1 < gy0:
            return True
        total = (
            ps[(gy1 + 1) * stride + gx1 + 1]
            - ps[gy0 * stride + gx1 + 1]
            - ps[(gy1 + 1) * stride + gx0]
            + ps[gy0 * stride + gx0]
        )
        return total == 0
    for step in range(len(_SCALE_STEPS)):
        scale = _SCALE_STEPS[step]
        lw, lh = label_w * scale, label_h * scale
        if lw > rw - 2 * _MARGIN or lh > rh - 2 * _MARGIN:
            continue
        anchors = [
            (rx1 - lw - _MARGIN, ry1 - lh - _MARGIN),   # 右上（工程图标题栏在右下，这里最常见空白）
            (rx0 + _MARGIN, ry1 - lh - _MARGIN),         # 左上
            (rx1 - lw - _MARGIN, ry0 + _MARGIN),         # 右下
            (rx0 + _MARGIN, ry0 + _MARGIN),              # 左下
            (rx0 + (rw - lw) / 2, ry1 - lh - _MARGIN),   # 上中
            (rx0 + (rw - lw) / 2, ry0 + _MARGIN),        # 下中
            (rx0 + (rw - lw) / 2, ry0 + (rh - lh) / 2),  # 正中
        ]
        # 网格扫描放在最后：内容稀松时也能找到更贴合的空白
        scan = [
            (rx0 + gx, ry0 + gy)
            for gy in range(0, int(rh - lh) + 1, int(_GRID))
            for gx in range(0, int(rw - lw) + 1, int(_GRID))
        ]
        for x, y in anchors + scan:
            x = max(rx0, min(float(x), rx1 - lw))
            y = max(ry0, min(float(y), ry1 - lh))
            if _free(x, y, lw, lh):
                log.info("图纸空白定位：scale=%.2f pos=(%.0f,%.0f) region=(%.0f,%.0f,%.0f,%.0f)",
                         scale, x, y, rx0, ry0, rx1, ry1)
                return (x, y, scale)
    return None


def _label_overlay(png: bytes, x: float, y: float, w: float, h: float,
                   page_w: float, page_h: float, redacts=()) -> PdfReader:
    """生成叠加页：先画遮盖白框，再画透明底的订单码标签。"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
    if redacts:
        c.setFillColorRGB(1, 1, 1)
        for x0, y0, x1, y1 in redacts:
            c.rect(x0, y0, x1 - x0, y1 - y0, fill=1, stroke=0)
    c.drawImage(ImageReader(io.BytesIO(png)), x, y, width=w, height=h, mask="auto")
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf)


def merge_pdfs(parts: list[bytes]) -> bytes:
    """把多份 PDF 按顺序拼成一份（批量打印图纸用）。"""
    writer = PdfWriter()
    for part in parts:
        for page in PdfReader(io.BytesIO(part)).pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# ---------------- 落点缓存 ----------------
# 同一张图纸会被反复打印（重打、多人打、不同工单共用一张图）。而每次定位都要
# 用 pdfplumber 解析整页对象，单页 0.3~1s，一张图翻来覆去解析纯属浪费。
# 这里把「这页标签放哪」按 (文件 mtime+size, 标签尺寸, 页码) 缓存到磁盘，
# 命中就完全跳过解析，只剩 pypdf 合并（约 0.1s）。

def _layout_cache_file(path, base_w: float, keywords: tuple[str, ...]) -> Path | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    raw = (f"{Path(path).resolve()}|{st.st_mtime_ns}|{st.st_size}|{base_w:.2f}"
           f"|{_hide_cache_tag(keywords)}")
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    folder = _cache_root() / "layout"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def _cache_root() -> Path:
    from app import drawing_storage  # 避免循环导入
    return drawing_storage.ensure_root() / "_cache"


def _load_layout_cache(path, base_w: float, keywords: tuple[str, ...]) -> dict[int, dict]:
    f = _layout_cache_file(path, base_w, keywords)
    if not f or not f.exists():
        return {}
    try:
        raw = json.loads(f.read_text("utf-8"))
        return {int(k): v for k, v in raw.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001  缓存坏了就当没有
        return {}


def _save_layout_cache(path, base_w: float, decisions: dict[int, dict],
                       total: int, keywords: tuple[str, ...]) -> None:
    f = _layout_cache_file(path, base_w, keywords)
    if not f or len(decisions) < total:
        return
    try:
        # 原子写：先落临时文件再 rename。上传后台预热和用户点打印可能同时写同一份，
        # 直接 write_text 有可能让另一个进程读到写了一半的 json（读侧会当没缓存重算，
        # 不至于出错，但白跑一次解析）。
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({str(k): v for k, v in decisions.items()}), "utf-8")
        tmp.replace(f)
        # 别让缓存目录无限长：超过 3000 个就按修改时间清掉最老的一半
        files = sorted(f.parent.glob("*.json"), key=lambda x: x.stat().st_mtime)
        if len(files) > 3000:
            for old in files[: len(files) // 2]:
                old.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        log.info("写落点缓存失败（不影响出图）：%s", exc)


def _decide_from(pw: float, ph: float,
                 boxes: list[tuple[float, float, float, float]],
                 region: tuple[float, float, float, float] | None,
                 base_w: float,
                 grid: tuple[int, int, list[int]] | None = None,
                 redacts: list[tuple[float, float, float, float]] | None = None) -> dict:
    """给定一页的内容包围盒与图框，算出标签落点与遮盖框。纯数据、可缓存。"""
    # 先在图纸外框线内侧找位置（框外是装订/裁切区，标签不该跑出去）；
    # 框内实在放不下，再退回整页找空白，最后才扩展页边。
    spot = _find_blank(pw, ph, boxes, base_w, base_w * _LABEL_RATIO,
                       region=region, grid=grid)
    if spot is None and region is not None:
        spot = _find_blank(pw, ph, boxes, base_w, base_w * _LABEL_RATIO,
                           region=None, grid=grid)
    extra = 0.0
    if spot is None:
        # 整页内容铺满：扩展右侧画布，把标签放在新增白边上，绝不覆盖原内容
        extra = base_w * 0.62 + 2 * _MARGIN
        spot = (pw + _MARGIN, (ph - base_w * 0.52 * _LABEL_RATIO) / 2, 0.52)
    return {"pw": pw, "ph": ph, "x": spot[0], "y": spot[1],
            "scale": spot[2], "extra": extra, "redact": redacts or []}


def _decide_layout(page, base_w: float, keywords: tuple[str, ...]) -> dict:
    """算出一页的标签落点与遮盖框。结果可缓存，所以只返回纯数据。"""
    return _decide_from(
        float(page.width), float(page.height),
        _content_boxes(page), _frame_region(page), base_w,
        redacts=_redact_rects(page, keywords),
    )


def _scale_base_w(label_scale: float) -> float:
    """尺寸系数 → 标签基准宽度(pt)。夹在合理区间，和 build_order_pdf 同一口径。"""
    return _LABEL_W_PT * max(0.35, min(1.4, float(label_scale or 0.7)))


# 前端图纸弹窗的三个档位（小/中/大）。预热就按这三档各存一份，
# 用户切档位时也直接命中，不用等实时解析。
PREWARM_SCALES = (0.5, 0.7, 1.0)


def prewarm_layout_cache(path, scales=PREWARM_SCALES, max_pages: int = 80,
                         keywords: tuple[str, ...] = ()) -> int:
    """预热一张图纸的落点缓存，返回本次新算出的「页×档」数。

    放在上传确认后的后台任务里跑：用户传完资料，解析的活儿在后台付掉，
    之后第一次点打印就已经是缓存命中的速度（0.44s → 0.03s）。

    要点：
      * 只打开一次 pdfplumber，每页的包围盒/图框也只算一次；
      * 占用栅格同样只栅格化一次，三档共用（栅格只跟内容有关，跟标签尺寸无关）；
      * 已有的档位缓存整份跳过，重复调用（重传同一张图）几乎零成本；
      * 页数超过 max_pages 就放弃：上百页的装配图预热要几十秒，占着后台线程不值。
    """
    try:
        path = Path(path)
        if path.suffix.lower() != ".pdf" or not path.exists():
            return 0
        with path.open("rb") as fh:
            total = len(PdfReader(fh).pages)
    except Exception as exc:  # noqa: BLE001  预热失败绝不能影响上传结果
        log.info("预热跳过（读不了页数）%s：%s", path, exc)
        return 0
    if total <= 0 or total > max_pages:
        if total > max_pages:
            log.info("预热跳过（%d 页超过上限 %d）：%s", total, max_pages, path)
        return 0

    # 每档先看缓存缺哪些页；全都齐了就不用开 pdfplumber
    pending: dict[float, dict[int, dict]] = {}
    for s in scales:
        base_w = _scale_base_w(s)
        cached = _load_layout_cache(path, base_w, keywords)
        if len(cached) < total:
            pending[base_w] = cached
    if not pending:
        return 0

    computed = 0
    try:
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages):
                if idx >= total:
                    break
                missing = [b for b, d in pending.items() if idx not in d]
                if not missing:
                    continue
                pw, ph = float(page.width), float(page.height)
                boxes = _content_boxes(page)
                region = _frame_region(page)
                grid = _page_grid(boxes, pw, ph)
                redacts = _redact_rects(page, keywords)
                for base_w in missing:
                    pending[base_w][idx] = _decide_from(pw, ph, boxes, region, base_w, grid,
                                                        redacts=redacts)
                    computed += 1
    except Exception as exc:  # noqa: BLE001
        log.info("预热解析失败 %s：%s", path, exc)
        return computed

    for base_w, decisions in pending.items():
        if len(decisions) >= total:
            _save_layout_cache(path, base_w, decisions, total, keywords)
    return computed


def build_order_pdf(
    order, seq: str, drawings: list[dict], resolver, label_scale: float = 0.7,
    hide_texts: tuple[str, ...] = (),
) -> tuple[bytes, list[str]]:
    """返回 (PDF 字节, 警告列表)。

    输出页 = 原始图纸逐页（不带首页清单），每页空白处叠一张完整订单码标签。
    label_scale：标签基准尺寸系数（1.0 = 80mm 宽，即热敏标签原尺寸）。
    图纸上默认 0.7（约 56mm），够看清又不占太多图面。
    resolver(drawing) -> Path | None：按记录取本地文件；本地已清时由调用方从 OSS 拉回。
    hide_texts：合同里取到的公司名（甲方/客户），用来遮掉图面标题栏的公司信息。
    某个 PDF 读不出来不会让整批失败，警告带回前端说明原因。
    """
    warnings: list[str] = []
    writer = PdfWriter()
    label = _label_png(order, seq)  # 同一张标签，所有页复用
    keywords = company_keywords(*hide_texts)
    # 用户可调的基准尺寸。夹在合理区间：太小二维码扫不出，太大必然压住图面
    base_w = _scale_base_w(label_scale)

    pdfs = [d for d in drawings if d.get("kind") == "pdf"]
    others = [d for d in drawings if d.get("kind") != "pdf"]
    if others:
        names = "、".join(str(d.get("original_name") or "")[:40] for d in others[:5])
        warnings.append(f"{len(others)} 个非 PDF 资料（{names}）无法打印，请在系统内查看")

    for d in pdfs:
        name = str(d.get("original_name") or "")
        path = resolver(d)
        if not path:
            warnings.append(f"{name}：本地与云端都取不到文件，已跳过")
            continue
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError("PDF 已加密")

            # 先把 /Rotate 固化到内容，再量坐标，保证 pdfplumber 与 overlay 一致
            tmp = PdfWriter()
            for p in reader.pages:
                added = tmp.add_page(p)
                added.transfer_rotation_to_content()
            staged = io.BytesIO()
            tmp.write(staged)
            staged.seek(0)

            num_pages = len(tmp.pages)
            decisions = _load_layout_cache(path, base_w, keywords)
            decisions = {i: d for i, d in decisions.items() if 0 <= i < num_pages}
            if len(decisions) < num_pages:
                # 只有缓存没命中才解析；命中后连 pdfplumber 都不开
                with pdfplumber.open(staged) as pdf:
                    for idx, page in enumerate(pdf.pages):
                        if idx in decisions:
                            continue
                        decisions[idx] = _decide_layout(page, base_w, keywords)
                _save_layout_cache(path, base_w, decisions, num_pages, keywords)

            if keywords:
                hidden = sum(len(x.get("redact") or []) for x in decisions.values())
                if hidden:
                    log.info("图纸 %s 已按合同公司名 %s 遮盖 %d 处",
                             name, "/".join(keywords), hidden)
                else:
                    # CAD 把文字转成曲线/图片时 pdfplumber 取不到字符，只能提示，
                    # 不能按固定区域乱盖（各家标题栏位置不一样，会误伤图面）。
                    log.info("图纸 %s 未命中合同公司名 %s（可能是矢量/图片图纸）",
                             name, "/".join(keywords))

            for idx in range(num_pages):
                d = decisions[idx]
                pw, ph = d["pw"], d["ph"]
                extra_w = d.get("extra") or 0.0
                if extra_w:
                    warnings.append(f"{name} 第{idx + 1}页无空白区，标签放在扩展页边上")
                lw = base_w * d["scale"]
                lh = lw * _LABEL_RATIO
                redacts = d.get("redact") or []
                overlay = _label_overlay(label, d["x"], d["y"], lw, lh,
                                         pw + extra_w, ph, redacts=redacts)

                added = writer.add_page(tmp.pages[idx])
                if extra_w:
                    # reportlab overlay 与扩展后的 mediabox 对齐
                    mb = added.mediabox
                    mb.upper_right = (float(mb.left) + pw + extra_w,
                                      float(mb.bottom) + ph)
                # pypdf 7：必须先挂到 writer 才能 merge_page
                writer.pages[-1].merge_page(overlay.pages[0])
        except Exception as exc:
            warnings.append(f"{name}：无法合并（{str(exc)[:80]}），已跳过")
            log.warning("合并图纸 PDF 失败 %s: %s", name, exc)

    if not writer.pages:
        raise ValueError("没有可用的图纸 PDF（原始 PDF 读取失败或该工单只有非 PDF 资料）")

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), warnings
