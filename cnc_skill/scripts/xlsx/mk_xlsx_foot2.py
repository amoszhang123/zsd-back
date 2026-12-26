# -*- coding: utf-8 -*-
"""TMC2400-09M-A01-002-003-B 脚杯座2 程序加工单（NX 范本版式，A4 竖向单页打印）。

版式（A4 portrait 单页：内容宽 737 px ≈ 195 mm，边距 0.25"，fitToWidth=1 + fitToHeight=1）：
  Sheet1「程序加工单」：大标题 + 右上 3 条注意；三列字段网格；程序/坐标系；左装夹基准 +
        右「工件设定」竖排框；品字三视图（view_sheet.make_sheet_view_wide 800×470：左上俯视 X-Y /
        左下前视 X-Z / 右上轴测 + XYZ 轴）；紧接工步表（表头右上贴「注意｜下机前尺寸全检」印章）；
        12 行工步（10 机加 + 2 人工：手攻 M8/M16）+ 总计 + NC/图档路径。
  Sheet2「附页」：孔位表 / 工步详细备注（spec.jobs 反读）/ 首检清单 / 备注与确认项。
  Sheet3「孔位图」：img_views.png；Sheet4「刀具排布」。

用法：python3 xlsx/mk_xlsx_foot2.py [<out.xlsx>] [--png img_views.png] [--step 客户.step] [--view img_sheet_view.png]
"""
import os
import sys
import importlib.util
import math
import re

import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter as _gcl
from openpyxl.drawing.image import Image as XImage
from openpyxl.worksheet.page import PageMargins

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import xlsx_preview as _pv
from PIL import Image as _Img, ImageDraw as _IDraw

args = sys.argv[1:]
# --spec：用指定的 spec 文件（后端 AI 出程序时 spec 在任务目录 workdir/specs 下，
# 不一定叫 foot2.py；不传则用内置样例 specs/foot2.py）。必须先于下方 load spec 解析。
_spec_arg = None
for _i, _a in enumerate(args[:-1]):
    if _a == "--spec":
        _spec_arg = args[_i + 1]
spec_path = os.path.abspath(os.path.expanduser(_spec_arg)) if _spec_arg \
    else os.path.join(HERE, "specs", "foot2.py")
MS = importlib.util.spec_from_file_location("foot2_spec", spec_path)
M = importlib.util.module_from_spec(MS)
MS.loader.exec_module(M)
BOARD = M.SPEC

_out = os.path.expanduser("~/Downloads/程序/TMC2400-09M-A01-002-003-B_脚杯座2_20261226/程序加工单_脚杯座2.xlsx")
_png = None
_step = os.environ.get("CNC_STEP",
                       "/Users/amos.zhang/Downloads/TMC2400-09M-A01-002-003-B 脚杯座2.step")
_view_png = None
i = 0
while i < len(args):
    if args[i] == "--png" and i + 1 < len(args):
        _png = args[i + 1]
        i += 2
    elif args[i] == "--step" and i + 1 < len(args):
        _step = args[i + 1]
        i += 2
    elif args[i] == "--view" and i + 1 < len(args):
        _view_png = args[i + 1]
        i += 2
    elif args[i] == "--spec" and i + 1 < len(args):
        i += 2
    else:
        _out = args[i]
        i += 1
if _png is None:
    _png = os.path.join(os.path.dirname(_out), "img_views.png")
if _view_png is None:
    _view_png = os.path.join(os.path.dirname(_out), "img_sheet_view.png")
if _step and os.path.exists(_step):
    import view_sheet
    view_sheet.make_sheet_view_wide(
        BOARD, _step, _view_png,
        front_cap="OP10 沉孔面朝上（3×Φ11↓6.8 + 3×Φ6.6 + 4×Φ6.8 + Φ14）"
                  "→ 拆件翻面 OP20 去膜倒角 + 手攻 M8/M16")
elif not os.path.exists(_view_png):
    raise SystemExit("缺视图 STEP（--step <客户.step>）且无 img_sheet_view.png")

FN = "微软雅黑"
TH = Side("thin", color="FF999999")
MED = Side("medium", color="FF000000")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
HAND = PatternFill("solid", fgColor="FFFDEADA")
MARG = PageMargins(left=0.25, right=0.25, top=0.25, bottom=0.25, header=0.05, footer=0.05)

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
COLW = {"A": 8.4, "B": 11.4, "C": 3.4, "D": 7.0, "E": 4.8, "F": 4.4, "G": 4.4,
        "H": 7.6, "I": 3.8, "J": 10.4, "K": 3.4, "L": 5.8, "M": 3.4, "N": 16.8}
for k, v in COLW.items():
    ws.column_dimensions[k].width = v
NCOL = len(COLW)


def put(r, c, v, sz=7.5, b=False, fill=None, al="center", va="center", wrap=True, bd=B_ALL,
        color="000000"):
    cell = ws.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b, color=color)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band(r, c1, c2, v=None, sz=7.5, b=False, fill=None, al="center", va="center", bd=B_ALL,
         color="000000"):
    if v is not None:
        put(r, c1, v, sz, b, fill, al, va, bd=bd, color=color)
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws.cell(r, c)
        if bd:
            cell.border = bd
        if fill:
            cell.fill = fill


def _stamp(r, c1, c2, text, sz1, c3, c4, text2, sz2):
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    ws.merge_cells(start_row=r, start_column=c3, end_row=r, end_column=c4)
    for a, b, t, sz in ((c1, c2, text, sz1), (c3, c4, text2, sz2)):
        cell = ws.cell(r, a, t)
        cell.font = Font(name=FN, sz=sz, bold=True, color="000000")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
        for c in range(a, b + 1):
            ws.cell(r, c).border = Border(
                left=MED if c == a else Side(), right=MED if c == b else Side(),
                top=MED, bottom=MED)


_dd = _IDraw.Draw(_Img.new("RGB", (1, 1)))


def _tw(s, sz):
    return _dd.textlength(s, font=_pv.font(sz))


def _colpx(w):
    return _pv.colpx(w)


def _merged_wpx(r, c):
    for m in ws.merged_cells.ranges:
        if m.min_row == r and m.min_col == c:
            return sum(_colpx(ws.column_dimensions[_gcl(cc)].width)
                       for cc in range(m.min_col, m.max_col + 1)) - 6
    return _colpx(ws.column_dimensions[_gcl(c)].width) - 6


def _autofit(r, cols, base=12.4, min_h=15.0):
    mx = 1
    for c in cols:
        cell = ws.cell(r, c)
        v = cell.value
        if v is None or v == "":
            continue
        sz = cell.font.sz or 7.5
        cw = _merged_wpx(r, c)
        nl = 0
        for seg in str(v).split("\n"):
            cur = ""
            nl += 1
            for ch in seg:
                if cur == "" or _tw(cur + ch, sz) <= cw:
                    cur += ch
                else:
                    nl += 1
                    cur = ch
        mx = max(mx, nl)
    ws.row_dimensions[r].height = max(min_h, round(mx * (base + 1.5) * 72 / 96 + 3.5, 1))


def is_manual(op):
    return BOARD.manual_hit(op.key)


def _short_cutter(s):
    return re.split(r"[（(]", s)[0].strip()


HABIT = {1: "D6 中心钻", 2: "D3开粗", 3: "D3精光", 4: "D4开粗", 5: "D4精光",
         6: "D6开粗", 7: "D6精光", 8: "D8开粗", 9: "D8精光", 10: "D10开粗",
         11: "D10精光", 12: "ZT2.5", 13: "ZT3.3", 14: "ZT4.2", 15: "ZT5",
         17: "ZT5.5", 18: "D8倒角刀", 23: "M5 丝锥", 24: "大飞刀", 25: "分中棒"}


def _tool_name(op):
    if is_manual(op):
        return _short_cutter(op.cutter)
    return HABIT.get(op.tool, _short_cutter(op.cutter))


def _zmin(op):
    zs = [float(x) for x in re.findall(r"\bZ(-?[\d.]+)", " ".join(op.lines))]
    return ("%.1f" % min(zs)) if zs else "—"


def _kind(op):
    k = op.key
    if k.startswith("face"):
        return "面铣"
    if k.startswith("spot"):
        return "点孔"
    if k.startswith("drill"):
        return "钻孔"
    if k.startswith("mill"):
        return "铣孔"
    if k.startswith("rough"):
        return "粗铣"
    if k.startswith("finish"):
        return "精铣"
    if k.startswith("profile"):
        return "粗铣" if "rough" in k else "精铣"
    if k.startswith("cham"):
        return "倒角"
    if k.startswith("tap"):
        return "攻丝"
    return "—"


BLADE = {"face_top": "—", "spot": "—", "mill_small": "≥16", "rough_d8": "≥16",
         "finish_d8": "≥16", "profile_rough": "≥16", "profile_finish": "≥16",
         "cham_top": "≥4", "face_back": "—", "cham_back": "≥4",
         "tap_m8": "—", "tap_m16": "—"}
COMP = {"profile_rough": "含R5.2", "profile_finish": "含R5.0"}
SHORT_NOTE = {
    "face_top": "去1.0，3行",
    "spot": "8 孔定心 Z-2.0",
    "mill_small": "Φ6.6/6.8 螺旋铣留0.3",
    "rough_d8": "沉孔+Φ14，余0.10",
    "finish_d8": "沉孔-6.8/Φ14-12.7",
    "profile_rough": "刀心R5.2，4层留0.3",
    "profile_finish": "刀心R5.0，2层+0.15",
    "cham_top": "孔口C0.5；Φ14 C1",
    "face_back": "去1.0，去膜全通",
    "cham_back": "背面孔口 C0.5/C1",
    "tap_m8": "手攻 4×M8-6H 通",
    "tap_m16": "手攻 1×M16 通",
}
TOTAL_MIN = sum(o.time for j in BOARD.jobs for o in j.ops)
MANUAL_N = sum(1 for j in BOARD.jobs for o in j.ops if is_manual(o))

# ================================================================ 行 1：标题 + 3 条注意
band(1, 1, 8, "CNC 程序加工单", 24, False, None, "center", color="404040")
band(1, 9, NCOL,
     "①. 请认真核对程序单，有疑问及时沟通\n"
     "②. 视图坐标的 0 位置就是取数点\n"
     "③. 首件试切适当调整转速、进给与刀补", 8, False, None, "left", color="333333")
_autofit(1, [1, 9], base=14.0, min_h=40)


def _info(r, l1, v1, l2, v2, l3, v3):
    put(r, 1, l1, 7, True, GRAY)
    band(r, 2, 3, v1, 7.5, False, None, "left")
    put(r, 4, l2, 7, True, GRAY)
    band(r, 5, 9, v2, 7.5, False, None, "left")
    put(r, 10, l3, 7, True, GRAY)
    band(r, 11, NCOL, v3, 7.5, False, None, "left")


_info(2, "零件材质：", "SUS303 不锈钢", "工件名称：", "TMC2400-09M-A01-002-003-B 脚杯座2",
      "编程员：", "—")
ws.cell(2, 5).font = Font(name=FN, sz=7.0)      # 长图号+名称单行容纳（E:I 195px）
_info(3, "加工总时间：", "%.1f min（程控）" % TOTAL_MIN, "工件类型：", "板类（双面加工）",
      "工件层：", "1")
_info(4, "毛坯尺寸：", "220 × 70 × 14", "工件尺寸：", "215 × 65 × 12",
      "出单日期：", "2026-12-26")
put(5, 1, "程　序：", 7, True, GRAY)
band(5, 2, 9, "O0010 顶面（沉孔面）/ O0020 翻面（背面）", 7.5, False, None, "left")
put(5, 10, "坐标系：", 7, True, GRAY)
band(5, 11, NCOL, "G54 direct（X/Y 分中、Z 顶零）", 7.5, False, None, "left")
for _r in range(2, 6):
    _autofit(_r, range(1, NCOL + 1), base=12.2, min_h=16)

# ================================================================ 行 6..9：装夹基准 + 工件设定
ws.merge_cells(start_row=6, start_column=1, end_row=9, end_column=1)
_c = ws.cell(6, 1, "装夹基准")
_c.font = Font(name=FN, sz=7.5, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
ws.merge_cells(start_row=6, start_column=2, end_row=9, end_column=10)
_c = ws.cell(6, 2, "O0010 真空吸盘吸底面、顶面沉孔朝上（外形/通孔留 0.30 底膜，不切穿保真空）；"
                   "O0020 拆件后翻面（绕 X 轴）、平口钳夹 65 宽两侧垫铜皮、垫平行铁使工件高出钳口 ≥5mm，"
                   "背面朝上（Y 轴镜像）；两支均 G54 X/Y 分中、Z 顶零（无宏无 G52）")
_c.font = Font(name=FN, sz=7.5)
_c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
ws.merge_cells(start_row=6, start_column=11, end_row=9, end_column=11)
_c = ws.cell(6, 11, "工\n件\n设\n定")
_c.font = Font(name=FN, sz=8, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
SET_ROWS = [("X：", "分中"), ("Y：", "分中"), ("Z：", "顶为零"),
            ("装夹：", "真空吸盘（OP10）\n+ 平口钳翻面（OP20）")]
for _i, (_k, _v) in enumerate(SET_ROWS):
    _r = 6 + _i
    _kc = ws.cell(_r, 12, _k)
    _kc.font = Font(name=FN, sz=7.5, bold=True)
    _kc.alignment = Alignment(horizontal="center", vertical="center")
    _kc.fill = GRAY
    ws.merge_cells(start_row=_r, start_column=13, end_row=_r, end_column=14)
    _vc = ws.cell(_r, 13, _v)
    _vc.font = Font(name=FN, sz=7.5)
    _vc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
for _r in range(6, 10):
    ws.row_dimensions[_r].height = 22 if _r == 9 else 16
    for _c in range(1, NCOL + 1):
        ws.cell(_r, _c).border = B_ALL

# ================================================================ 视图区（行 10..25，贴合图片高度）
V0, V1 = 10, 25
TOTPX = sum(_colpx(v) for v in COLW.values())
if os.path.exists(_view_png):
    img = XImage(_view_png)
    w0, h0 = _Img.open(_view_png).size
    img.width = TOTPX
    img.height = int(round(TOTPX * float(h0) / float(w0)))
    ws.add_image(img, "A%d" % V0)
    _vh = img.height * 0.75 / float(V1 - V0 + 1)
    for _r in range(V0, V1 + 1):
        ws.row_dimensions[_r].height = round(_vh, 1)
else:
    for _r in range(V0, V1 + 1):
        ws.row_dimensions[_r].height = 20

# ================================================================ 工步表
TL = V1 + 1
TH_R = V1 + 2
band(TL, 1, 8,
     "核对程序单后再加工，有疑问及时沟通；首件试切确认 S/F/刀补/孔深\n"
     "工步表（加粗＋淡橙底 = 人工手攻：不占刀号、不装刀、不计工时）",
     7.5, False, None, "left", va="center")
_stamp(TL, 9, 11, "注　意", 15, 12, 14, "下机前尺寸全检", 14)
ws.row_dimensions[TL].height = 38
heads = ["程序名称", "刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
         "余量（侧/底）", "装刀长", "夹持器名称", "备刀刀长", "刀补", "时间", "备注"]
for c, h in enumerate(heads, 1):
    put(TH_R, c, h, 7.5, True, HEAD)
_autofit(TH_R, range(1, NCOL + 1), base=12.4, min_h=22)

rows = []
for job in BOARD.jobs:
    for i, op in enumerate(job.ops):
        rows.append((job, i == 0, op))

r = TH_R + 1
prog_start = {}
for job, first, op in rows:
    man = is_manual(op)
    if first:
        prog_start[job.prog] = r
    fill = HAND if man else None
    vals = [job.prog if first else "",
            _tool_name(op),
            "手" if man else str(op.tool),
            _kind(op),
            "—" if man else _zmin(op),
            "—" if man else str(op.s),
            "—" if man else str(op.f),
            "—" if man else (op.stock or "—"),
            BLADE.get(op.key, "—"),
            "手用" if man else (op.holder or "—"),
            "—",
            "—" if man else COMP.get(op.key, "—"),
            "手" if man else "%.1f" % op.time,
            SHORT_NOTE.get(op.key, "")]
    for c, v in enumerate(vals, 1):
        put(r, c, v, 7.5, man or c in (1, 2), fill, "left" if c in (2, 14) else "center")
    _autofit(r, range(1, NCOL + 1), base=12.4, min_h=16)
    r += 1
LAST_ROW = r - 1
for job in BOARD.jobs:
    r0 = prog_start[job.prog]
    n = len(job.ops)
    if n > 1:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r0 + n - 1, end_column=1)
        c = ws.cell(r0, 1, job.prog)
        c.font = Font(name=FN, sz=8, bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rr in range(r0, r0 + n):
            ws.cell(rr, 1).border = B_ALL

TR = LAST_ROW + 1
band(TR, 1, 12, "总计用时（仅程控切削；人工攻丝 %d 项、装夹、去膜、去毛刺、首检不计入）" % MANUAL_N,
     8, True, SUM, "right")
band(TR, 13, NCOL, "%.1f min" % TOTAL_MIN, 9, True, SUM, "left")
_autofit(TR, range(1, NCOL + 1), base=12.4, min_h=24)
ws.row_dimensions[TR].height = max(ws.row_dimensions[TR].height or 0, 23)

BR = TR + 1
band(BR, 1, NCOL,
     "NC 目录：~/Downloads/程序/TMC2400-09M-A01-002-003-B_脚杯座2_20261226/（O0010/O0020.nc）　"
     "图档：同名 .pdf + 客户 .step　第 1 页，共 1 页",
     6.8, False, None, "left", color="555555")
_autofit(BR, [1], base=10.5, min_h=16)

ws.print_area = "A1:%s%d" % (_gcl(NCOL), BR)
ws.page_setup.orientation = "portrait"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 1
ws.page_margins = MARG
ws.print_options.horizontalCentered = True

# ================================================================ 附页
ws2 = wb.create_sheet("附页")
ws2.sheet_view.showGridLines = False
for k, v in COLW.items():
    ws2.column_dimensions[k].width = v


def put2(r, c, v, sz=7.5, b=False, fill=None, al="left", va="center", wrap=True, bd=B_ALL):
    cell = ws2.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band2(r, c1, c2, v, sz=7.5, b=False, fill=None, al="left"):
    put2(r, c1, v, sz, b, fill, al)
    ws2.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws2.cell(r, c)
        cell.border = B_ALL
        if fill:
            cell.fill = fill


def wpx2(r, c):
    for m in ws2.merged_cells.ranges:
        if m.min_row == r and m.min_col == c:
            return sum(_colpx(ws2.column_dimensions[_gcl(cc)].width)
                       for cc in range(m.min_col, m.max_col + 1)) - 6
    return _colpx(ws2.column_dimensions[_gcl(c)].width) - 6


def fit2(r, cols, base=12.4, min_h=15.0):
    mx = 1
    for c in cols:
        cell = ws2.cell(r, c)
        v = cell.value
        if v is None or v == "":
            continue
        sz = cell.font.sz or 7.5
        cw = wpx2(r, c)
        nl = 0
        for seg in str(v).split("\n"):
            cur = ""
            nl += 1
            for ch in seg:
                if cur == "" or _tw(cur + ch, sz) <= cw:
                    cur += ch
                else:
                    nl += 1
                    cur = ch
        mx = max(mx, nl)
    ws2.row_dimensions[r].height = max(min_h, round(mx * (base + 1.5) * 72 / 96 + 3.5, 1))


band2(1, 1, NCOL, "附页　TMC2400-09M-A01-002-003-B 脚杯座2　—　孔位表 / 工步详细备注 / 首检清单 / 备注与确认项",
      10.5, True, HEAD)
ws2.row_dimensions[1].height = 26

rr = 3
band2(rr, 1, NCOL,
      "一、孔位表（G54 X/Y 分中、Z 顶零；OP10 顶视为图纸 X 215 向、Y 65 向；OP20 翻面绕 X 轴，Y 取反）",
      8, True, HEAD)
HOLES = [
    ("①", "顶面 +Z（OP10 沉孔面）", "3×Φ6.60 贯穿 + 沉孔 Φ11 ↧6.80",
     "(-92.5, 22.5)、(-27.5, -17.5)、(97.5, -17.5)（图纸 X15/80/205、Y55/15/15）；"
     "Φ6.6 由 D6精光螺旋铣（刀心 R0.3）至 Z-12.70 留 0.30 底膜；Φ11 沉孔 D8 粗/精至 Z-6.80；"
     "顶面 Φ11 口 C0.5（刀心 R5.5）、背面 Φ6.6 口 C0.5（R3.3）；OP20 面铣 1.0 去膜后全通"),
    ("②", "顶面 +Z（OP10 沉孔面）", "4×M8-6H 贯穿 / 底孔 Φ6.80 贯穿",
     "(5.5, -24)、(5.5, 21)、(78.5, -24)、(78.5, 21)（图纸 X113/186、Y8.5/53.5）；"
     "Φ6.8 由 D6精光螺旋铣（刀心 R0.4）至 Z-12.70 留 0.30 底膜；两面孔口 C0.5（R3.4）；"
     "OP20 面铣去膜后全通；M8-6H 攻丝人工（4 处，O0020 tap_m8）"),
    ("③", "顶面 +Z（OP10 沉孔面）", "1×M16-6H 贯穿 / 底孔 Φ14 贯穿 + 两端 C1",
     "(-77.5, -17.5)（图纸 X30、Y15）；Φ14 由 D8 粗（刀心 R2.9）/精（R3.0）至 Z-12.70 留 0.30 底膜；"
     "顶面/背面 Φ14 口 C1（刀心 R7.0、刀尖 Z-1.0）；OP20 面铣去膜后全通；M16-6H 攻丝人工（O0020 tap_m16）"),
]
for no, face, sp, note in HOLES:
    rr += 1
    band2(rr, 1, 1, no, 8, True, None, "center")
    band2(rr, 2, 3, face, 7.5, True)
    band2(rr, 4, 7, sp, 7.5, False)
    band2(rr, 8, NCOL, note, 7.5, False)
    fit2(rr, range(1, NCOL + 1), base=12.4, min_h=20)

rr += 2
band2(rr, 1, NCOL, "二、工步详细备注（与 NC 程序同源，spec.jobs 反读）", 8, True, HEAD)
for job in BOARD.jobs:
    for op in job.ops:
        rr += 1
        man = is_manual(op)
        band2(rr, 1, 2, "%s / %s%s" % (job.prog, op.key, "【人工】" if man else ""),
              7.2, True, HAND if man else None)
        band2(rr, 3, NCOL, op.note or "", 7.5, False)
        fit2(rr, range(1, NCOL + 1), base=12.4, min_h=18)

rr += 2
band2(rr, 1, NCOL, "三、首检清单（首件试切后逐项打钩；SUS303 按断屑/刀具磨损微调 S/F）",
      8, True, HEAD)
CHECK = [
    "① 毛坯：SUS303 220×70×14（单边 2.5、上下各留 1.0 见光）；底面平整无毛刺、擦净吸盘面；"
    "OP10 吸盘吸实（外形/通孔留 0.30 底膜，不漏真空）。",
    "② 外形 215×65×12：长宽 ±0.1、厚 12±0.1；四角 C2×45° 均匀（刀心轨迹 R5.2/R5.0 包络），"
    "无过切/残料；平面度、平行度、侧面对底面垂直度 0.05（首件底面打表）。",
    "③ 3×Φ6.6 贯穿 + Φ11 沉孔↧6.80：孔位 (-92.5,22.5)/(-27.5,-17.5)/(97.5,-17.5)；"
    "Φ11 沉孔深 6.80±0.05、底平、同轴；Φ6.6 在 OP20 面铣去膜后全通。",
    "④ 4×M8 底孔 Φ6.8 贯穿：孔位 (5.5/78.5, -24/21)；两面孔口 C0.5 均匀；"
    "手攻 M8-6H 用通止规检验（螺纹贯穿、清牙、无烂牙）。",
    "⑤ 1×M16 底孔 Φ14 贯穿 + 两端 C1：孔位 (-77.5,-17.5)；两端 C1×45°（刀心 R7.0、刀尖 Z-1.0）；"
    "手攻 M16-6H 通止规检验（螺距 2.0，贯穿），攻前涂切削油分次排屑。",
    "⑥ 孔口倒角：Φ11/Φ6.8/Φ6.6 口 C0.5、Φ14 口 C1；用卡尺/投影仪抽检 45° 斜面宽；"
    "沉孔内台阶 Φ11×Φ6.6 交线未倒 → 人工去毛刺。",
    "⑦ OP20 翻面：背面面铣去 1.0 到 Z0，成品厚 12.0；所有通孔全开、0.30 底膜去净、无残留圆片。",
    "⑧ 人工攻丝：M8-6H ×4、M16-6H ×1；攻前孔口倒角已做、底孔已通；攻后去毛刺、清洗。",
    "⑨ 表面钝化后处理；所有表面不可划伤；未注公差按图纸缺省公差（≤10±0.08 … >120-250±0.25）。",
    "⑩ 坐标/翻面复核：两支程序均 G54 X/Y 分中、Z 顶零；OP20 Y 轴与 OP10 相反（镜像），首件留检。",
]
for t in CHECK:
    rr += 1
    band2(rr, 1, NCOL, t, 7.5, False)
    fit2(rr, [1], base=12.4, min_h=18)

rr += 2
band2(rr, 1, NCOL, "四、备注 / 确认项（上机前逐条确认）", 8, True, HEAD)
for k, t in enumerate(BOARD.conflicts):
    rr += 1
    band2(rr, 1, NCOL, "%d. %s" % (k + 1, t), 7.3, False)
    fit2(rr, [1], base=12.0, min_h=18)

ws2.print_area = "A1:%s%d" % (_gcl(NCOL), rr)
ws2.page_setup.orientation = "portrait"
ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
ws2.sheet_properties.pageSetUpPr.fitToPage = True
ws2.page_setup.fitToWidth = 1
ws2.page_setup.fitToHeight = 0
ws2.page_margins = MARG
ws2.print_options.horizontalCentered = True

# ================================================================ 孔位图 sheet
if os.path.exists(_png):
    ws3 = wb.create_sheet("孔位图")
    ws3.sheet_view.showGridLines = False
    img2 = XImage(_png)
    ws3.add_image(img2, "A1")
    iw, ih = _Img.open(_png).size
    colw = max(12.0, math.ceil((iw / 8.0 - 5) / 7.0 * 10) / 10.0)
    for col in "ABCDEFGH":
        ws3.column_dimensions[col].width = colw
    nrows = int(math.ceil(ih / (26 * 96 / 72.0))) + 1
    for r_ in range(1, nrows + 1):
        ws3.row_dimensions[r_].height = 26
    ws3.print_area = "A1:H%d" % nrows
    ws3.page_setup.orientation = "portrait"
    ws3.page_setup.paperSize = ws3.PAPERSIZE_A4
    ws3.sheet_properties.pageSetUpPr.fitToPage = True
    ws3.page_setup.fitToWidth = 1
    ws3.page_setup.fitToHeight = 1
    ws3.page_margins = MARG
    ws3.print_options.horizontalCentered = True

# ================================================================ 刀具排布 sheet
ws4 = wb.create_sheet("刀具排布")
ws4.sheet_view.showGridLines = False
for k, v in {"A": 6.5, "B": 20.0, "C": 40.0, "D": 14.0, "E": 7.5}.items():
    ws4.column_dimensions[k].width = v
for c, h in enumerate(["刀号", "刀具", "对应工步", "夹持器", "时间min"], 1):
    cell = ws4.cell(1, c, h)
    cell.font = Font(name=FN, sz=7.5, bold=True)
    cell.fill = HEAD
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws4.row_dimensions[1].height = 22
tools = {}
for job in BOARD.jobs:
    for op in job.ops:
        if is_manual(op):
            continue
        d = tools.setdefault(op.tool, dict(cutter=_tool_name(op), holder=op.holder, ops=[],
                                           time=0.0))
        if op.key not in d["ops"]:
            d["ops"].append(op.key)
        d["time"] += op.time
rr = 2
for tn, d in sorted(tools.items()):
    for c, v in enumerate(["T%d" % tn, d["cutter"], " / ".join(d["ops"]), d["holder"],
                           "%.1f" % d["time"]], 1):
        cell = ws4.cell(rr, c, v)
        cell.font = Font(name=FN, sz=7.5)
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                                   vertical="center", wrap_text=True)
    ws4.row_dimensions[rr].height = 24
    rr += 1
mans = [(o.tool, _tool_name(o), o.key) for j in BOARD.jobs for o in j.ops if is_manual(o)]
for c, v in enumerate(["手", "M8/M16 丝锥（手攻，本单不装刀）",
                       " / ".join("%s（%s）" % (k, cu) for _, cu, k in mans), "手用", "手"], 1):
    cell = ws4.cell(rr, c, v)
    cell.font = Font(name=FN, sz=7.5, bold=True)
    cell.fill = HAND
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                               vertical="center", wrap_text=True)
ws4.row_dimensions[rr].height = 30
ws4.print_area = "A1:E%d" % rr
ws4.page_setup.orientation = "portrait"
ws4.page_setup.paperSize = ws4.PAPERSIZE_A4
ws4.sheet_properties.pageSetUpPr.fitToPage = True
ws4.page_setup.fitToWidth = 1
ws4.page_setup.fitToHeight = 0
ws4.page_margins = MARG
ws4.print_options.horizontalCentered = True

os.makedirs(os.path.dirname(_out), exist_ok=True)
wb.save(_out)
print("saved", _out, "| total %.1f min, rows %d" % (TOTAL_MIN, len(rows)))
