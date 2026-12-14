"""把上传的图纸 PDF 变成「带订单码信息」的打印版 PDF。

接单机下载/打印的就是这份新 PDF：
  - 不再插入首页清单，输出页 = 原始图纸页（原样保留，一页不少）；
  - 每页在**空白区域**叠一张完整的订单码标签，内容/样式与热敏打印的订单码
    100% 同源（同一份 LabelData + render_label + order_qr_content）；
  - 标签绝不能盖住原图纸内容：用 pdfplumber 量出该页所有字符/线条/矩形/
    曲线的包围盒，优先找右上角、左上、右下的空白区放标签；实在没有足够
    空白就缩放（二维码保持可扫），再不行就扩展页面画布，在新增白边上放。

坐标约定：pdfplumber 用「左上原点」(top/bottom)，reportlab overlay 用「左下
原点」(y 向上)。_content_boxes 统一换算到左下原点，overlay 直接在左下原点画。
图纸带 /Rotate 时先用 pypdf 的 transfer_rotation_to_content 把旋转固化到内容
再量，保证 pdfplumber 与 overlay 两套坐标一致。
"""

from __future__ import annotations

import io
import logging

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
        transparent=True, deadline_slot=True,
    )


def _content_boxes(page) -> list[tuple[float, float, float, float]]:
    """把一页里所有「实体内容」转成左下原点的 (x0,y0,x1,y1)。

    过滤覆盖整页的大矩形（有些 CAD 导出会带一张整页白底矩形），否则整页
    都被判成占用，找不到任何空白。
    """
    h = float(page.height)
    w = float(page.width)
    boxes: list[tuple[float, float, float, float]] = []
    for kind in ("chars", "lines", "rects", "curves"):
        for obj in getattr(page, kind, []) or []:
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
    for obj in getattr(page, "images", []) or []:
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


def _find_blank(w: float, h: float, boxes: list[tuple[float, float, float, float]],
                label_w: float, label_h: float,
                region: tuple[float, float, float, float] | None = None):
    """在页面内找能放下标签的空白点，返回 (x, y, scale)；找不到返回 None。

    region 给定（图框内侧）时就只在框内找：候选点按框边排布，网格也在框内扫。
    优先级：右上角 > 左上 > 右下 > 左下 > 上中 > 下中 > 正中 > 网格扫描。
    缩放从大到小试，尽量让二维码清晰。
    """
    rx0, ry0, rx1, ry1 = region if region else (0.0, 0.0, w, h)
    rw, rh = rx1 - rx0, ry1 - ry0
    occ = [(x0 - _PAD, y0 - _PAD, x1 + _PAD, y1 + _PAD) for x0, y0, x1, y1 in boxes]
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
            if not _overlaps(x, y, lw, lh, occ):
                log.info("图纸空白定位：scale=%.2f pos=(%.0f,%.0f) region=(%.0f,%.0f,%.0f,%.0f)",
                         scale, x, y, rx0, ry0, rx1, ry1)
                return (x, y, scale)
    return None


def _label_overlay(png: bytes, x: float, y: float, w: float, h: float,
                   page_w: float, page_h: float) -> PdfReader:
    """生成一张只含订单码标签的透明页，尺寸与（可能扩展后的）页面一致。"""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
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


def build_order_pdf(
    order, seq: str, drawings: list[dict], resolver, label_scale: float = 0.7
) -> tuple[bytes, list[str]]:
    """返回 (PDF 字节, 警告列表)。

    输出页 = 原始图纸逐页（不带首页清单），每页空白处叠一张完整订单码标签。
    label_scale：标签基准尺寸系数（1.0 = 80mm 宽，即热敏标签原尺寸）。
    图纸上默认 0.7（约 56mm），够看清又不占太多图面。
    resolver(drawing) -> Path | None：按记录取本地文件；本地已清时由调用方从 OSS 拉回。
    某个 PDF 读不出来不会让整批失败，警告带回前端说明原因。
    """
    warnings: list[str] = []
    writer = PdfWriter()
    label = _label_png(order, seq)  # 同一张标签，所有页复用
    # 用户可调的基准尺寸。夹在合理区间：太小二维码扫不出，太大必然压住图面
    base_w = _LABEL_W_PT * max(0.35, min(1.4, float(label_scale or 0.7)))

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

            with pdfplumber.open(staged) as pdf:
                for idx, page in enumerate(pdf.pages):
                    pw, ph = float(page.width), float(page.height)
                    boxes = _content_boxes(page)
                    # 先在图纸外框线内侧找位置（框外是装订/裁切区，标签不该跑出去）；
                    # 框内实在放不下，再退回整页找空白，最后才扩展页边。
                    region = _frame_region(page)
                    spot = _find_blank(
                        pw, ph, boxes, base_w, base_w * _LABEL_RATIO, region=region
                    )
                    if spot is None and region is not None:
                        spot = _find_blank(
                            pw, ph, boxes, base_w, base_w * _LABEL_RATIO, region=None
                        )
                    extra_w = 0.0
                    if spot is None:
                        # 整页内容铺满：扩展右侧画布，把标签放在新增白边上，绝不覆盖原内容
                        extra_w = base_w * 0.62 + 2 * _MARGIN
                        spot = (pw + _MARGIN, (ph - base_w * 0.52 * _LABEL_RATIO) / 2, 0.52)
                        warnings.append(f"{name} 第{idx + 1}页无空白区，标签放在扩展页边上")
                    x, y, scale = spot
                    lw = base_w * scale
                    lh = lw * _LABEL_RATIO
                    overlay = _label_overlay(label, x, y, lw, lh, pw + extra_w, ph)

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
