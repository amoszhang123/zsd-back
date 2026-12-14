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
    return render_label(data, order_qr_image(order, box_size=1), transparent=True)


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
            if x1 <= x0 or y1 <= y0:
                continue
            # 整页级背景矩形忽略
            if (x1 - x0) > 0.9 * w and (y1 - y0) > 0.9 * h:
                continue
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


def _find_blank(w: float, h: float, boxes: list[tuple[float, float, float, float]],
                label_w: float, label_h: float):
    """在页面内找能放下标签的空白点，返回 (x, y, scale)；找不到返回 None。

    优先级：右上角 > 左上 > 右下 > 左下 > 上中 > 下中 > 正中 > 网格扫描。
    缩放从小到大试，尽量让二维码清晰。
    """
    occ = [(x0 - _PAD, y0 - _PAD, x1 + _PAD, y1 + _PAD) for x0, y0, x1, y1 in boxes]
    for step in range(len(_SCALE_STEPS)):
        scale = _SCALE_STEPS[step]
        lw, lh = label_w * scale, label_h * scale
        if lw > w - 2 * _MARGIN or lh > h - 2 * _MARGIN:
            continue
        anchors = [
            (w - lw - _MARGIN, h - lh - _MARGIN),   # 右上（工程图标题栏在右下，这里最常见空白）
            (_MARGIN, h - lh - _MARGIN),             # 左上
            (w - lw - _MARGIN, _MARGIN),             # 右下
            (_MARGIN, _MARGIN),                      # 左下
            ((w - lw) / 2, h - lh - _MARGIN),        # 上中
            ((w - lw) / 2, _MARGIN),                 # 下中
            ((w - lw) / 2, (h - lh) / 2),            # 正中
        ]
        # 网格扫描放在最后：内容稀松时也能找到更贴合的空白
        scan = [
            (gx, gy)
            for gy in range(0, int(h - lh) + 1, int(_GRID))
            for gx in range(0, int(w - lw) + 1, int(_GRID))
        ]
        for x, y in anchors + scan:
            x = max(0.0, min(float(x), w - lw))
            y = max(0.0, min(float(y), h - lh))
            if not _overlaps(x, y, lw, lh, occ):
                log.info("图纸空白定位：scale=%.2f pos=(%.0f,%.0f) page=(%.0f,%.0f)",
                         scale, x, y, w, h)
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
                    spot = _find_blank(pw, ph, boxes, base_w, base_w * _LABEL_RATIO)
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
