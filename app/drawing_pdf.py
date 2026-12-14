"""把上传的图纸 PDF 变成「带订单二维码」的打印版 PDF。

接单机下载/打印的是这份新 PDF，不是原始图纸：工人扫右下角二维码就能把工单
加进开工单，和订单码标签、小程序扫码走的是同一份 order_qr_content。

原始 PDF 的每一页原样保留，只在页角叠一个不遮挡主体内容的二维码角标；
3D 源文件没法在浏览器里打印，首页清单里列出来，避免下载后以为漏了文件。
"""

from __future__ import annotations

import io
import logging

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from app.order_label import order_qr_image

log = logging.getLogger(__name__)

_FONT = "STSong-Light"


def _ensure_font() -> str:
    if _FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(_FONT))
    return _FONT


def _qr_png(order) -> ImageReader:
    buf = io.BytesIO()
    order_qr_image(order, box_size=8, border=2).save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def _cover_pdf(order, seq: str, drawings: list[dict]) -> bytes:
    """首页：工单信息 + 一个醒目的二维码 + 图纸清单。"""
    font = _ensure_font()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    left = 46
    right = w - 46

    c.setFillColorRGB(0.05, 0.15, 0.28)
    c.rect(0, h - 92, w, 92, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont(font, 19)
    c.drawString(left, h - 42, "加工图纸")
    c.setFont(font, 10)
    c.drawString(left, h - 68, "扫码加入开工单 · 图纸以本二维码对应工单为准")

    c.setFillColorRGB(0, 0, 0)
    y = h - 124
    rows = [
        ("工单号", order.id),
        ("订单号 / 采购单号", order.order_no or "—"),
        ("项目号", order.project_no or "—"),
        ("产品 / 型号", " ".join(x for x in (order.product, order.model) if x) or "—"),
        ("物料号", order.material_no or "—"),
        ("数量", str(order.quantity)),
        ("合同明细序号", seq or "—"),
        ("交期", order.deadline.strftime("%Y-%m-%d") if order.deadline else "—"),
    ]
    c.setFont(font, 10)
    for label, value in rows:
        c.setFillColorRGB(0.36, 0.40, 0.46)
        c.drawString(left, y, label)
        c.setFillColorRGB(0, 0, 0)
        c.drawString(left + 118, y, str(value)[:90])
        y -= 21

    qr = _qr_png(order)
    size = 92
    c.drawImage(qr, right - size, h - 250, width=size, height=size, mask="auto")
    c.setFillColorRGB(0.36, 0.40, 0.46)
    c.setFont(font, 8)
    c.drawCentredString(right - size / 2, h - 262, "订单二维码")

    y = min(y - 16, h - 286)
    c.setFillColorRGB(0.05, 0.15, 0.28)
    c.setFont(font, 12)
    c.drawString(left, y, f"随单资料（{len(drawings)} 个文件）")
    y -= 10
    c.setStrokeColorRGB(0.82, 0.85, 0.88)
    c.line(left, y, right, y)
    y -= 18

    c.setFont(font, 9)
    c.setFillColorRGB(0.36, 0.40, 0.46)
    c.drawString(left, y, "文件名")
    c.drawString(right - 150, y, "类型 / 来源")
    y -= 16
    c.setFillColorRGB(0, 0, 0)
    kind_label = {"pdf": "PDF 图纸", "3d": "3D 文件", "other": "图片/其他"}
    for idx, d in enumerate(drawings[:30], start=1):
        name = str(d.get("original_name") or "")[:52]
        c.drawString(left, y, f"{idx}. {name}")
        c.drawString(right - 150, y, f"{kind_label.get(d.get('kind'), '文件')} / {d.get('source', '本地')}")
        y -= 15
        if y < 60:
            break
    if len(drawings) > 30:
        c.setFillColorRGB(0.36, 0.40, 0.46)
        c.drawString(left, y, f"…… 另有 {len(drawings) - 30} 个文件，见系统内清单")
        y -= 15

    c.setFillColorRGB(0.36, 0.40, 0.46)
    c.setFont(font, 8)
    c.drawString(left, 34, "本页角标二维码与订单码标签同源；如与纸质图纸不一致，以系统内工单为准。")
    c.showPage()
    c.save()
    return buf.getvalue()


def _stamp_overlay(order, width: float, height: float, seq: str) -> PdfReader:
    """在原页右下角叠一个二维码角标，尽量不压住图纸主体。"""
    font = _ensure_font()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    box = 58
    pad = 10
    x = max(pad, width - box - pad)
    y = pad
    c.setFillAlpha(0.9)
    c.setFillColorRGB(1, 1, 1)
    c.roundRect(x - 4, y - 4, box + 8, box + 24, 4, stroke=0, fill=1)
    c.setFillAlpha(1)
    c.drawImage(
        _qr_png(order), x, y + 14, width=box, height=box, mask="auto"
    )
    c.setFillColorRGB(0, 0.1, 0.2)
    c.setFont(font, 7)
    text = f"{order.id}" + (f"  序号{seq}" if seq else "")
    c.drawCentredString(x + box / 2, y + 4, text[:28])
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf)


def build_order_pdf(order, seq: str, drawings: list[dict], resolver) -> tuple[bytes, list[str]]:
    """返回 (PDF 字节, 警告列表)。

    resolver(drawing) -> Path | None：按记录取本地文件；本地已清时由调用方从 OSS 拉回。
    某个 PDF 读不出来不会让整批失败 —— 首页清单里已经列了它，警告带回前端说明原因。
    """
    warnings: list[str] = []
    writer = PdfWriter()
    cover = PdfReader(io.BytesIO(_cover_pdf(order, seq, drawings)))
    for page in cover.pages:
        writer.add_page(page)

    for d in drawings:
        if d.get("kind") != "pdf":
            continue
        path = resolver(d)
        if not path:
            warnings.append(f"{d.get('original_name')}：本地与云端都取不到文件，仅列在首页清单")
            continue
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError("PDF 已加密")
            for page in reader.pages:
                box = page.mediabox
                overlay = _stamp_overlay(order, float(box.width), float(box.height), seq)
                # pypdf 7 起不允许对「还没挂到 writer 的 page」调 merge_page
                # （replace_contents 被移除），必须先 add_page 再在 writer 的页上叠加
                added = writer.add_page(page)
                added.merge_page(overlay.pages[0])
        except Exception as exc:
            warnings.append(f"{d.get('original_name')}：无法合并（{str(exc)[:80]}），仅列在首页清单")
            log.warning("合并图纸 PDF 失败 %s: %s", d.get("original_name"), exc)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), warnings
