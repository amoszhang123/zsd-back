"""订单码标签渲染（佳博热敏条码打印机用）。

版式照 /Users/amos.zhang/Downloads/code.jpg 干净重绘，而不是往那张照片上叠字：
原图是手机拍的屏幕，带摩尔纹、反光和 Excel 标签页，直接当底图会把瑕疵一起
打印到热敏纸上。这里只借用它的版面与配色。

版面（80×60mm，300 DPI）：
    ┌────────┬────────────────────────────┬────────┐
    │  ZSD   │ 订单号：xxx                │   121  │  ← 右上角=合同序号
    │ 展晟达 ├────────────────────────────┤        │
    │        │ 项目号：xxx                │        │
    ├────────┴────────────────────────────┤        │
    │ 型    号：xxx                        │        │
    ├──────────────────────────────┬──────┤        │
    │ 物料编码：xxx                │ ▓▓▓  │  ← 二维码跨物料编码/名称两行
    ├──────────────────────────────┤ ▓▓▓  │
    │ 物料名称：xxx                │ ▓▓▓  │
    ├──────────────────────────────┴──────┤        │
    │ 数量：3 pcs                9月22日  │  ← 右下角=交期
    └─────────────────────────────────────┴────────┘
"""
from dataclasses import dataclass
import os

import qrcode
from PIL import Image, ImageDraw, ImageFont

# 80×60mm @ 300 DPI（全厂热敏标签统一规格）
DPI = 300
LABEL_W = round(80 / 25.4 * DPI)   # 945
LABEL_H = round(60 / 25.4 * DPI)   # 709
MARGIN = round(2 / 25.4 * DPI)     # 2mm 静区，热敏头边缘打不到

# 版式最初是按 100mm 宽设计的。换成 80mm 后所有字号、内边距按同一比例缩，
# 否则 92px 的右上角序号会把左边的订单号挤掉。
_DESIGN_W = 1181
S = LABEL_W / _DESIGN_W


def _px(design_px: int) -> int:
    """把 100mm 版面上的像素值换算到当前标签宽度。"""
    return max(1, round(design_px * S))


# 从模板照片采样的感知色（照片偏暗，这里取屏幕上看到的颜色）。
# 热敏打印是单色，彩色只影响预览观感。
PURPLE = (74, 26, 94)     # 订单号值 / 右上角序号 / 右下角交期
TEAL = (21, 112, 137)     # 项目号值 / 数量值
BLACK = (0, 0, 0)         # 标签文字与黑白值：纯黑，热敏/激光打印都更实（原 26,26,26 偏灰）
WHITE = (255, 255, 255)

# 表格线必须纯黑 + 够粗，不能沿用设计稿的浅灰细线：
# 打印链路会把 945px 的图降到热敏头的 640 点（203dpi）再二值化抖动，
# 120 灰 + 2px 的线降采样后只剩零星几个黑点，整条边框会「断续甚至消失」
# （现场反馈：文字都在，格子线几乎看不到）。
# 4px @300dpi = 0.34mm ≈ 203dpi 下 2.7 个点，缩一半也还剩 1 个完整点。
BORDER = (0, 0, 0)
LINE_W = 4

# 中文字体候选，按优先级取第一个存在的。
# macOS 开发机与 Linux 生产容器（python:3.12-slim）都要能命中，所以两边的
# 常见路径都列上：生产镜像里由 dockerfile 的 fonts-wqy-microhei 提供，
# 少了这一项，容器里渲染标签会直接抛「找不到可用中文字体」。机台码、物料码
# 也复用这个 _font()，字体缺失是三个标签一起挂。
_FONT_CANDIDATES = [
    # Linux（生产容器；wqy 由 dockerfile 安装）
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    # macOS（本机开发）
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]

_font_cache: dict[int, ImageFont.FreeTypeFont] = {}


def _font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _font_cache:
        # 允许用环境变量指定字体，现场换字体不用改代码重打镜像
        candidates = [os.environ["ZSD_LABEL_FONT"]] if os.environ.get("ZSD_LABEL_FONT") else []
        candidates += _FONT_CANDIDATES
        last_err = None
        for path in candidates:
            try:
                _font_cache[size] = ImageFont.truetype(path, size)
                break
            except OSError as e:
                last_err = e
        else:
            raise RuntimeError(
                "找不到可用中文字体，标签无法渲染。请在容器内安装中文字体"
                "（dockerfile 已装 fonts-wqy-microhei），或用环境变量 ZSD_LABEL_FONT "
                f"指定字体文件路径。候选：{candidates}"
            ) from last_err
    return _font_cache[size]


def _one_line(value) -> str:
    """把合同/Excel 单元格带进来的换行、制表符压成单个空格。

    PIL 的 draw.textlength 遇到 "\\n" 会抛
    "can't measure length of multiline text"，而标签是逐行排版，多行文本既量不了
    也不该画。合同导入（PDF/Excel 单元格内换行）出现过
    product="Tape Mounter\\nTable"，导致这张单的订单码直接 500。
    """
    return "" if value is None else " ".join(str(value).split())


@dataclass
class LabelData:
    order_no: str
    project_no: str
    model: str
    material_no: str
    product: str
    quantity: int
    seq: str        # 合同明细序号，右上角大字
    deadline: str   # 交期，右下角大字，如「9月22日」

    def __post_init__(self):
        # 在数据源头收口：所有构造点（web 预览、批量出图、图纸叠加标签）共用，
        # 免得每个调用方都要记得洗一遍。
        for field in ("order_no", "project_no", "model", "material_no",
                      "product", "seq", "deadline"):
            setattr(self, field, _one_line(getattr(self, field)))


def order_qr_content(order) -> str:
    """订单二维码内容。web 端 /orders/{id}/qrcode 与标签共用这一份，避免两处漂移。"""
    import json
    return json.dumps({
        "workOrderNo": order.id,
        "orderNo": _one_line(order.order_no),
        "projectNo": _one_line(order.project_no),
    }, ensure_ascii=False)


def order_qr_image(order, box_size: int = 10, border: int = 2) -> Image.Image:
    qr = qrcode.QRCode(version=1, box_size=box_size, border=border)
    qr.add_data(order_qr_content(order))
    qr.make(fit=True)
    return qr.make_image(fill_color="#001529", back_color="white").convert("RGB")


def _text(draw, xy, s, size, color, bold=False, anchor="la"):
    # 热敏纸分辨率低，粗体用描边模拟，比换字体文件可靠
    draw.text(xy, s, font=_font(size), fill=color, anchor=anchor,
              stroke_width=2 if bold else 0, stroke_fill=color if bold else None)


def render_label(data: LabelData, qr: Image.Image, transparent: bool = False,
                 deadline_slot: bool = False, enlarge_numbers: bool = False) -> bytes:
    """渲染一张订单码标签。

    transparent=True 用于叠在工程图纸上：底色透明，只有表格线、文字和二维码
    是不透明的。万一没找到完全空白的位置，底下的图纸内容还能透出来，
    不会出现一整块白底糊住图纸。热敏打印仍走默认 False（白底）。

    交期（右下角大字）为空时不画 —— 图纸版刻意不印日期：
    图纸是随单长期流转的，印上「12月24日」以后容易被误当成图上的日期。

    deadline_slot=True：图纸版用「交期：____」占位，右侧留白给现场手写日期。

    enlarge_numbers=True 仅给「图纸上的标签」用：数量行（「数量：」+ 数字 + pcs）
    统一按行高/可用宽度放大到尽量大；普通打印标签（默认 False）保持原字号版式。
    两种标签版式独立，互不影响。
    """
    import io

    bg = (255, 255, 255, 0) if transparent else WHITE
    img = Image.new("RGBA" if transparent else "RGB", (LABEL_W, LABEL_H), bg)
    draw = ImageDraw.Draw(img)

    x0, y0 = MARGIN, MARGIN
    x1, y1 = LABEL_W - MARGIN, LABEL_H - MARGIN
    iw, ih = x1 - x0, y1 - y0

    # 六行高度占比，合计 1.0
    fr = [0.17, 0.13, 0.16, 0.17, 0.17, 0.20]
    ys = [y0]
    for f in fr:
        ys.append(ys[-1] + round(f * ih))
    ys[-1] = y1

    logo_w = round(iw * 0.24)
    logo_x = x0 + logo_w

    pad = _px(12)
    val = _px(46)
    gap = _px(30)

    # 二维码跨「物料编码 / 物料名称」两行贴右侧，**尽量吃满这两行的高度**：
    # 只留 2px 的线距，不再用 pad（原来四边各留 12，实际只剩 164px，扫码很吃力）。
    # D/E 之间的横线改成画到二维码左边缘截止，所以二维码可以贴满上下两道边线。
    qr_side = (ys[5] - ys[3]) - 4
    # 传进来的 qr 是 box_size=1 的模块图（宽 = 模块数），按整数倍放大：
    # 直接 resize 到任意边长会让模块在 5px/6px 之间跳，便宜的扫码枪会挑片，
    # 和物料条码、机台码是同一个坑。
    n = qr.width
    box = max(1, qr_side // n)
    side = n * box
    qr = qr.resize((side, side), Image.NEAREST)
    qr_x = x1 - pad - side
    qr_y = ys[3] + ((ys[5] - ys[3]) - side) // 2
    val_right = qr_x - pad   # 物料编码/名称的值不得压到二维码

    # 表格线。logo 是合并单元格（ZSD/展晟达 之间无横线），所以 A/B 分隔线只画右半；
    # D/E 分隔线在二维码左侧截止
    draw.rectangle([x0, y0, x1, y1], outline=BORDER, width=LINE_W)
    draw.line([(logo_x, ys[1]), (x1, ys[1])], fill=BORDER, width=LINE_W)
    # ys[3] / ys[5] 是二维码的上下边界线：只画到二维码左边，留出一个「凹槽」
    draw.line([(x0, ys[2]), (x1, ys[2])], fill=BORDER, width=LINE_W)
    draw.line([(x0, ys[3]), (qr_x, ys[3])], fill=BORDER, width=LINE_W)
    draw.line([(x0, ys[5]), (qr_x, ys[5])], fill=BORDER, width=LINE_W)
    draw.line([(x0, ys[4]), (val_right, ys[4])], fill=BORDER, width=LINE_W)
    draw.line([(logo_x, y0), (logo_x, ys[2])], fill=BORDER, width=LINE_W)

    # logo 合并单元格：ZSD / 展晟达 在整格里上下居中
    cx = x0 + logo_w // 2
    mid_logo = (y0 + ys[2]) // 2
    _text(draw, (cx, mid_logo - _px(42)), "ZSD", _px(54), BLACK, anchor="mm")
    _text(draw, (cx, mid_logo + _px(46)), "展晟达", _px(50), BLACK, anchor="mm")

    # 右上角序号 / 右下角交期先量宽度，左边的值才知道要让到哪里。
    # 缺数据时留空而不是画「—」：92px 的破折号加描边看着像一根实心条，
    # 「没填交期 / 无合同序号」的提示改由前端预览弹窗负责。
    seq_w = _bold_width(draw, data.seq, _px(92))
    dl_w = _bold_width(draw, data.deadline, _px(76))
    if data.seq:
        _text(draw, (x1 - pad, (ys[0] + ys[1]) // 2), data.seq, _px(92), PURPLE,
              bold=True, anchor="rm")

    # 图纸版：右下角不印日期，改成「交期：______」——后面留出手写位置。
    # slot_w 按「12月24日」那种 5 个字的手写宽度留（约标签宽度的 1/4），
    # 留窄了现场写不下，等于没写。
    slot_w = _px(360) if deadline_slot else 0
    slot_label_w = _px(44) * 3 if deadline_slot else 0  # 「交期：」约三个字宽
    if deadline_slot:
        base_y = ys[6] - _px(22)
        # 加粗会把中文描成一团、打印发糊，这里只用纯黑（不加粗）
        _text(draw, (x1 - pad - slot_w, (ys[5] + ys[6]) // 2), "交期：",
              _px(48), (0, 0, 0), bold=False, anchor="rm")
        # 手写基线：透明底上只画这一条细线，方便对齐
        draw.line([(x1 - pad - slot_w, base_y), (x1 - pad, base_y)],
                  fill=(0, 0, 0), width=3)
        dl_w = slot_w + slot_label_w
    elif data.deadline:
        _text(draw, (x1 - pad, (ys[5] + ys[6]) // 2), data.deadline, _px(76), PURPLE,
              bold=True, anchor="rm")

    # 行 A：订单号（logo 右侧起），值不得压到右上角序号
    _lv(draw, logo_x + pad, (ys[0] + ys[1]) // 2, "订单号：", data.order_no or "—",
        val + _px(4), PURPLE, True, gap, x1 - pad - seq_w - _px(24))

    # 行 B：项目号
    _lv(draw, logo_x + pad, (ys[1] + ys[2]) // 2, "项目号：", data.project_no or "—",
        val, TEAL, True, gap, x1 - pad)

    # 行 C：型号
    _lv(draw, x0 + pad, (ys[2] + ys[3]) // 2, "型    号：", data.model or "—",
        val, BLACK, False, gap, x1 - pad)

    # 行 D / E：物料编码、物料名称（值宽度让位给二维码）
    _lv(draw, x0 + pad, (ys[3] + ys[4]) // 2, "物料编码：", data.material_no or "—",
        val, BLACK, False, gap, val_right)
    _lv(draw, x0 + pad, (ys[4] + ys[5]) // 2, "物料名称：", data.product or "—",
        val, BLACK, False, gap, val_right)

    # 行 F：数量，值不得压到右下角交期
    if enlarge_numbers:
        # 图纸上的标签：数量行三部分同字号放大到尽量大（普通打印标签不走这里）
        _draw_quantity(
            draw, x0 + pad, (ys[5] + ys[6]) // 2, data.quantity,
            x1 - pad - dl_w - _px(24), ys[5], ys[6],
        )
    else:
        _lv(draw, x0 + pad, (ys[5] + ys[6]) // 2, "数量：", f"{data.quantity} pcs",
            val, TEAL, True, gap, x1 - pad - dl_w - _px(24))

    # 二维码必须保持白底：透明底上直接印黑白模块，扫不出来。
    # 所以二维码区域是整张标签里唯一不透明的一块，其余全部透出原图。
    img.paste(qr.convert("RGBA"), (qr_x, qr_y))

    buf = io.BytesIO()
    if transparent:
        # 透明底必须存 RGBA，不能转调色板（会丢掉 alpha）
        img.save(buf, format="PNG")
        return buf.getvalue()

    # 32 色调色板 PNG：紫色/青色/黑/白 + 文字抗锯齿一共十几种颜色，32 色量化后
    # 与 RGB 版肉眼无差（已比对样张），体积却只有 1/3（55KB → 19KB）。
    # 一批 88 张 = 4.8MB → 1.6MB，现场 0.5MB/s 的带宽下这一条就是十几秒的差别。
    img.convert("P", palette=Image.ADAPTIVE, colors=32, dither=Image.NONE).save(
        buf, format="PNG"
    )
    return buf.getvalue()


def _bold_width(draw, s, size):
    """带描边粗体的实际占宽。描边每侧约 2px，留 8px 余量；空串返回 0。"""
    return draw.textlength(s, font=_font(size)) + 8 if s else 0


def _draw_quantity(draw, x, ymid, quantity, right_limit, row_top, row_bottom):
    """数量行：「数量：」、数字、单位 pcs 统一取能放下的最大同字号（尽量大）。

    三个部分同字号，靠行高（约 2/3 行）与可用宽度（让出右侧交期/手写槽）双向约束，
    二分找最大字号；数字或字段很长时自动缩小，极端放不下再退回原版 _draw_fit。
    """
    label = "数量："
    num = str(quantity)
    unit = "pcs"
    avail_total = right_limit - x
    lo = _px(24)
    hi = max(_px(46), int((row_bottom - row_top) * 0.68))

    top_lim = row_top + LINE_W // 2 + _px(8)
    bot_lim = row_bottom - LINE_W // 2 - _px(8)

    def label_gap(size: int) -> int:
        return max(_px(30), round(size * 0.5))

    def unit_gap(size: int) -> int:
        return max(_px(20), round(size * 0.28))

    def fits(size: int) -> bool:
        f = _font(size)
        total = (
            draw.textlength(label, font=f)
            + label_gap(size)
            + draw.textlength(num, font=f) + 8
            + unit_gap(size)
            + draw.textlength(unit, font=f) + 8
        )
        if total > avail_total:
            return False
        # 中文字形最高（数字/英文更矮）：拿标签与数字一起核对上下不碰边框线
        for txt in (label, num):
            b = draw.textbbox((x, ymid), txt, font=f, anchor="lm", stroke_width=2)
            if b[1] < top_lim or b[3] > bot_lim:
                return False
        return True

    if not fits(lo):
        _draw_fit(draw, (x, ymid), f"{label}{num} {unit}", _px(44), BLACK,
                  right_limit, bold=False)
        return

    left, right = lo, hi
    while left < right:
        mid = (left + right + 1) // 2
        if fits(mid):
            left = mid
        else:
            right = mid - 1
    size = left
    _text(draw, (x, ymid), label, size, BLACK, anchor="lm")
    vx = x + draw.textlength(label, font=_font(size)) + label_gap(size)
    _text(draw, (vx, ymid), num, size, TEAL, bold=True, anchor="lm")
    num_w = draw.textlength(num, font=_font(size)) + 8
    _text(draw, (vx + num_w + unit_gap(size), ymid), unit, size, TEAL,
          bold=True, anchor="lm")


def _lv(draw, x, ymid, label, value, vsize, vcolor, vbold, gap, right_limit=None):
    """画「标签：值」一行，值紧跟标签宽度排布；right_limit 给定时超宽自动缩字号。"""
    _text(draw, (x, ymid), label, _px(44), BLACK, anchor="lm")
    vx = x + draw.textlength(label, font=_font(_px(44))) + gap
    if right_limit is not None:
        _draw_fit(draw, (vx, ymid), value, vsize, vcolor, right_limit, bold=vbold)
    else:
        _text(draw, (vx, ymid), value, vsize, vcolor, bold=vbold, anchor="lm")


def _draw_fit(draw, xy, s, size, color, right_limit, bold=False):
    """值太长先缩字号；缩到下限仍放不下就截断加省略号，宁可少字也不能画出标签外。"""
    x, y = xy
    avail = right_limit - x
    font = _font(size)
    while size > _px(24) and draw.textlength(s, font=font) > avail:
        size -= 2
        font = _font(size)
    if draw.textlength(s, font=font) > avail:
        while len(s) > 1 and draw.textlength(s + "…", font=font) > avail:
            s = s[:-1]
        s += "…"
    draw.text((x, y), s, font=font, fill=color, anchor="lm",
              stroke_width=2 if bold else 0, stroke_fill=color if bold else None)
