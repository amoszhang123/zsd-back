# -*- coding: utf-8 -*-
"""TMC1200-09M-A12-A 气缸固定板1 程序加工单（NX 范本版式，A4 竖向单页打印）。

版式（A4 portrait 1 页：内容宽 737 px ≈ 195 mm，边距 0.25"/0.25"，fitToWidth=1 + fitToHeight=1，
整体缩放 ≈0.91 → 正文 7.5pt 实印 ≈6.8pt，全部内容压进 1 张 A4 竖向）：
  Sheet1「程序加工单」（单页）：
    标题「CNC 程序加工单」+ 右上 3 条注意；表头信息网格 3 列字段（零件材质/工件名称/编程员 ·
    加工总时间/工件类型/工件层 · 工件尺寸/出单日期）；程序/坐标系；左「装夹基准」+ 右「工件设定」
    竖排标签框（X/Y/Z/装夹）；紧凑品字型三视图（view_sheet.make_sheet_view_plate 800×458：上前视 X-Z /
    下左俯视 X-Y / 下右轴测，按 737 px 宽嵌入）；紧接工步表（表头右上贴「注意｜下机前尺寸全检」印章框）；
    17 行工步单行紧凑（短备注）+ 总计用时 + NC/图档路径（第 1 页，共 1 页）。
  Sheet2「附页」：孔位表 / 工步详细备注（spec.jobs 反读）/ 首检清单 / 备注与确认项（A4 竖向自动分页）。
  Sheet3「孔位图」：img_views.png（A4 竖向 1 页）；Sheet4「刀具排布」（A4 竖向）。

2026-12-24 编程专家评审整改（两轮）：工步表刀补列「含R4.1/含R4.0」（外形刀心轨迹，不用 G41）、
备注/附页/首检同步「Φ5.5 改 D4精光螺旋铣留 0.10 底膜（Z-9.90，翻面倒角破膜贯穿）、真空吸盘装夹、内角留 R1.5 待客户确认、
沉孔粗末圈整圆、精孔中心下刀」，仍保持单页 A4。

用法：python3 xlsx/mk_xlsx_a12.py [<out.xlsx>] [--png img_views.png] [--step 客户.step]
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
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.page import PageMargins

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import xlsx_preview as _pv
from PIL import Image as _Img, ImageDraw as _IDraw

spec_path = os.path.join(HERE, "specs", "tmc1200_a12.py")
MS = importlib.util.spec_from_file_location("a12_spec", spec_path)
M = importlib.util.module_from_spec(MS)
MS.loader.exec_module(M)
BOARD = M.SPEC

args = sys.argv[1:]
_out = os.path.expanduser(
    "~/Downloads/程序/TMC1200-09M-A12-A_气缸固定板1_20261223/程序加工单_气缸固定板1.xlsx")
_png = None
_step = os.environ.get(
    "CNC_STEP",
    "/Users/amos.zhang/Downloads/加工件/TMC1200-09M-A12-A 气缸固定板1.step")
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
    else:
        _out = args[i]
        i += 1
if _png is None:
    _png = os.path.join(os.path.dirname(_out), "img_views.png")
if "_view_png" not in globals():
    _view_png = os.path.join(os.path.dirname(_out), "img_sheet_view.png")
if _step and os.path.exists(_step):
    import view_sheet
    _FCAP = "2×M5-6H↧10 / Φ4.2↧12.4（两端面对称：+Y 实线 / -Y 翻面同位置）"
    view_sheet.make_sheet_view_plate(BOARD, _step, _view_png, front_cap=_FCAP)
elif not os.path.exists(_view_png):
    raise SystemExit("缺视图 STEP（--step <客户.step>）无法生成前视/俯视/轴测视图")

FN = "微软雅黑"
TH = Side("thin", color="FF999999")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
HAND = PatternFill("solid", fgColor="FFFDEADA")

MARG = PageMargins(left=0.25, right=0.25, top=0.25, bottom=0.25, header=0.1, footer=0.1)

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
# A4 竖向 14 列：A..N 合计 95.0 字符宽 ≈ 737 px ≈ 195 mm；B 刀具名称 11.4 / J 夹持器 10.4（各单行）/ L 刀补 5.8（D8=4.1）/ N 备注 16.8（短备注单行）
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


MED = Side("medium", color="FF000000")


def _stamp(r, c1, c2, text, sz1, c3, c4, text2, sz2):
    """「注意｜下机前尺寸全检」红框印章：贴表头右上方（合并双格 + 中粗外框/内竖线）。"""
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    ws.merge_cells(start_row=r, start_column=c3, end_row=r, end_column=c4)
    for a, b, t, sz in ((c1, c2, text, sz1), (c3, c4, text2, sz2)):
        cell = ws.cell(r, a, t)
        cell.font = Font(name=FN, sz=sz, bold=True, color="000000")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
        for c in range(a, b + 1):
            cc = ws.cell(r, c)
            cc.border = Border(
                left=MED if c == a else Side(),
                right=MED if c == b else Side(),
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


def _autofit(r, cols, base=12.5, min_h=15.0):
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


# 现场刀库习惯名（按刀号；T18 = D8倒角刀、T24 大飞刀、T25 分中棒；T16/17 库空 → ZT5.5 按 ZT+直径习惯）
HABIT = {1: "D6 中心钻", 2: "D3开粗", 3: "D3精光", 4: "D4开粗", 5: "D4精光",
         6: "D6开粗", 7: "D6精光", 8: "D8开粗", 9: "D8精光", 10: "D10开粗",
         11: "D10精光", 12: "ZT2.5", 13: "ZT3.3", 14: "ZT4.2", 15: "ZT5",
         17: "ZT5.5", 18: "D8倒角刀", 23: "M5 丝锥", 24: "大飞刀", 25: "分中棒"}


def _tool_name(op):
    """刀具名称列：优先按刀号取现场刀库习惯称呼，其余退回 spec 刀具名。"""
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
    if k.startswith("cbore"):
        return "粗铣" if "rough" in k else "精铣"
    if k.startswith("profile"):
        return "粗铣" if "rough" in k else "精铣"
    if k.startswith("corner"):
        return "精铣"
    if k.startswith("cham"):
        return "倒角"
    if k.startswith("tap"):
        return "攻丝"
    return "—"


BLADE = {
    "face_d10": "≥12", "spot": "—", "drill55": "≥16", "mill55": "≥12",
    "cbore_rough_d6": "≥8", "cbore_finish_d6": "≥8",
    "profile_rough_d8": "≥12", "profile_finish_d8": "≥12",
    "corner_clear_d3": "≥12", "chamfer": "≥2",
    "spot_py": "—", "spot_my": "—", "drill42_py": "≥16", "drill42_my": "≥16",
    "cham_py": "≥2", "cham_my": "≥2", "tap_m5_py": "—", "tap_m5_my": "—",
}
COMP = {"profile_rough_d8": "含R4.1", "profile_finish_d8": "含R4.0"}   # 刀心轨迹已把半径算进坐标（不用 G41）
SHORT_NOTE = {
    "face_d10": "行距8，余0.20/0.00",
    "spot": "4 处（见附页①）",
    "mill55": "D4螺旋铣，留 0.10 膜",
    "cbore_rough_d6": "0.5/层，末圈整圆",
    "cbore_finish_d6": "孔中心下刀，整圆+0.15",
    "profile_rough_d8": "刀心R4.1，余0.1/底0.3",
    "profile_finish_d8": "刀心R4.0，+0.15 重叠",
    "corner_clear_d3": "内角清根（留 R1.5）",
    "chamfer": "孔口整圆 + 轮廓顶边",
    "spot_py": "2 处（见附页②）",
    "spot_my": "2 处（见附页③）",
    "drill42_py": "圆柱段 12.4 + 钻尖",
    "drill42_my": "圆柱段 12.4 + 钻尖",
    "cham_py": "刀心 R2.1 整圆",
    "cham_my": "刀心 R2.1 整圆",
    "tap_m5_py": "手攻 M5-6H↧10",
    "tap_m5_my": "手攻 M5-6H↧10",
}

TOTAL_MIN = sum(o.time for j in BOARD.jobs for o in j.ops)
MANUAL_N = sum(1 for j in BOARD.jobs for o in j.ops if is_manual(o))
MANUAL_TXT = "、".join("%s" % o.key for j in BOARD.jobs for o in j.ops
                       if is_manual(o))

# ================================================================ 行 1：标题 + 右上 3 条注意（仿 NX 范本）
band(1, 1, 8, "CNC 程序加工单", 24, False, None, "center", color="404040")
band(1, 9, NCOL,
     "①. 请认真核对程序单，有疑问及时沟通\n"
     "②. 视图坐标的 0 位置就是取数点\n"
     "③. 首件试切适当调整转速、进给与刀补", 8, False, None, "left", color="333333")
_autofit(1, [1, 9], base=14.0, min_h=40)

# ================================================================ 表头信息网格（行 2..4，仿范本三列字段）+ 行 5
def _info(r, l1, v1, l2, v2, l3, v3):
    put(r, 1, l1, 7, True, GRAY)
    band(r, 2, 3, v1, 7.5, False, None, "left")
    put(r, 4, l2, 7, True, GRAY)
    band(r, 5, 9, v2, 7.5, False, None, "left")
    put(r, 10, l3, 7, True, GRAY)
    band(r, 11, NCOL, v3, 7.5, False, None, "left")


_info(2, "零件材质：", "6061 铝板", "工件名称：", "TMC1200-09M-A12-A 气缸固定板1", "编程员：", "—")
_info(3, "加工总时间：", "%.1f min（程控）" % TOTAL_MIN, "工件类型：", "板类（异形轮廓）",
      "工件层：", "1")
_info(4, "", "", "工件尺寸：", "50 × 182 × 10", "出单日期：", "2026-12-23")
put(5, 1, "程　序：", 7, True, GRAY)
band(5, 2, 9, "O0010 顶面（吸盘）/ O0020 +Y 端面（立装）/ O0030 -Y 端面（翻面）",
     7.5, False, None, "left")
put(5, 10, "坐标系：", 7, True, GRAY)
band(5, 11, NCOL, "G54 direct（X/Y 分中、Z 顶零）", 7.5, False, None, "left")
for _r in range(2, 6):
    _autofit(_r, range(1, NCOL + 1), base=12.2, min_h=16)

# ================================================================ 行 6..9：左 装夹基准（A~J）+ 右 工件设定竖排标签框（K~N，仿范本）
ws.merge_cells(start_row=6, start_column=1, end_row=9, end_column=1)
_c = ws.cell(6, 1, "装夹基准")
_c.font = Font(name=FN, sz=7.5, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
ws.merge_cells(start_row=6, start_column=2, end_row=9, end_column=10)
_c = ws.cell(6, 2, "O0010 真空吸盘吸附底面（Φ5.5 螺旋铣至 Z-9.90 留 0.10 底膜不漏真空）、顶面 Φ10 沉孔朝上；"
                   "O0020 立起 182 高、平口钳夹 10 厚两大面、+Y 端朝上；O0030 翻面（同夹）；"
                   "三支均 G54 X/Y 分中、Z 顶零（无宏无 G52）")
_c.font = Font(name=FN, sz=7.5)
_c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
ws.merge_cells(start_row=6, start_column=11, end_row=9, end_column=11)
_c = ws.cell(6, 11, "工\n件\n设\n定")       # 竖排标签（逐字竖列，预览/打印都稳）
_c.font = Font(name=FN, sz=8, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
SET_ROWS = [("X：", "分中"), ("Y：", "分中"), ("Z：", "顶为零"),
            ("装夹：", "真空吸盘（OP10）\n+ 平口钳立装（OP20/30）")]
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

# ================================================================ 视图区（行 10..25，16 行贴合图片高度；品字型三视图）
V0, V1 = 10, 25
TOTPX = sum(_colpx(v) for v in COLW.values())      # 737 px ≈ 195 mm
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

# ---- 单页：不再插入分页符；整页 A4 竖向 fitToWidth=1 + fitToHeight=1（缩放 ≈0.91）

# ================================================================ 工步表（第 2 页，行 24 起）
TL = V1 + 1             # 24 标签行
TH_R = V1 + 2           # 25 表头行
band(TL, 1, 8,
     "核对程序单后再加工，有疑问及时沟通；首件试切确认 S/F/刀补/孔深\n"
     "工步表（加粗＋淡橙底 = 人工手攻：不占刀号、不装刀、不计工时）",
     7.5, False, None, "left", va="center")
# 「注意｜下机前尺寸全检」印章框贴在工步表表头右上方（仿 NX 范本；不再画在视图里）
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

# 总计用时
TR = LAST_ROW + 1
band(TR, 1, 12, "总计用时（仅程控切削；人工攻丝 %d 项、装夹、去毛刺、首检不计入）" % MANUAL_N,
     8, True, SUM, "right")
put(TR, 13, "%.1f" % TOTAL_MIN, 9, True, SUM)
band(TR, 14, NCOL, "min", 8, False, SUM, "left")
_autofit(TR, range(1, NCOL + 1), base=12.4, min_h=24)
ws.row_dimensions[TR].height = max(ws.row_dimensions[TR].height or 0, 23)

# 底部：NC 路径 / 图档路径 / 页码
BR = TR + 1
band(BR, 1, NCOL,
     "NC 目录：~/Downloads/程序/TMC1200-09M-A12-A_气缸固定板1_20261223/（O0010/O0020/O0030.nc）　"
     "图档：同名 .pdf + 客户 .step　第 1 页，共 1 页",
     6.8, False, None, "left", color="555555")
_autofit(BR, [1], base=10.5, min_h=16)

# ---- A4 竖向打印设置（第 1、2 页自动按内容流，不压扁字号）
ws.print_area = "A1:%s%d" % (_gcl(NCOL), BR)
ws.page_setup.orientation = "portrait"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 1          # A4 竖向单页：全部内容缩放到 1 页（≈0.91）
ws.page_margins = MARG
ws.print_options.horizontalCentered = True

# ================================================================ 附页
ws2 = wb.create_sheet("附页")
ws2.sheet_view.showGridLines = False
for k, v in COLW.items():
    ws2.column_dimensions[k].width = v


def put2(r, c, v, sz=7.5, b=False, fill=None, al="left", va="center", wrap=True, bd=B_ALL,
         color="000000"):
    cell = ws2.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b, color=color)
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


def fit2(r, cols, base=11.0, min_h=15.0):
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


band2(1, 1, NCOL, "附页　TMC1200-09M-A12-A 气缸固定板1　—　孔位表 / 工步详细备注 / 首检清单 / 备注与确认项",
      10.5, True, HEAD)
ws2.row_dimensions[1].height = 26

rr = 3
band2(rr, 1, NCOL,
      "一、孔位表（G54 X/Y 分中、Z 顶零；OP10 顶视 X/Y 为图纸 50×182 向；OP20/OP30 装夹坐标 X=50 向、Y=10 厚向居中）",
      8, True, HEAD)
HOLES = [
    ("①", "顶面 +Z（OP10 吸盘）", "4×Φ5.5 贯穿 + ⌴Φ10 深 5.70（STEP R5.00 z4.30..10.00 / R2.75 z0..4.30）",
     "(-18.25, 11)、(3.75, 11)、(-18.25, -11)、(3.75, -11)（图纸 X 6.75/28.75、Y 102/80）；"
     "Φ5.5 不用钻头：D4精光螺旋铣（刀心 R0.75）到 Z-9.90 留 0.10 底膜（保吸盘真空），翻面倒角破膜贯穿；沉孔 Z-5.7；孔口 C0.5"),
    ("②", "+Y 端面（OP20 立装）", "2×M5-6H ↧10 / Φ4.20 ↧12.40",
     "装夹 (-2.5, 0)、(18.5, 0)（图纸 X 22.5/43.5、厚中线 Z5）；Φ4.2 圆柱段 12.4 + 钻尖 → Z-13.66；"
     "孔口 C0.5；攻丝人工（tap_m5_py）"),
    ("③", "-Y 端面（OP30 翻面）", "2×M5-6H ↧10 / Φ4.20 ↧12.40",
     "装夹 (-2.5, 0)、(18.5, 0)（翻面同坐标）；Φ4.2 圆柱段 12.4 + 钻尖 → Z-13.66；"
     "孔口 C0.5；攻丝人工（tap_m5_my）"),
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
band2(rr, 1, NCOL, "三、首检清单（首件试切后逐项打钩；6061 铝件按切削声/毛刺微调 S/F 与 D 值）",
      8, True, HEAD)
CHECK = [
    "① 毛坯：55×187×11 6061 板（单边 2.5、顶面留 1.0 见光）；吸盘吸附底面平整无毛刺，上机前擦净吸盘面"
    "（Φ5.5 留 0.10 底膜，不漏真空）。",
    "② 外形 50×182×10：长宽 ±0.1、厚 10±0.1；两端凸耳（X 10..50）与两缺口 10×10（X 0..10）对称，无过切残料。",
    "③ 8 处 C1×45°（外 4 角 + 缺口内 2 角 + 凸耳左 2 角）由轮廓折线带出：用卡尺/投影仪抽检 45° 斜面宽 1.0。",
    "④ 顶面 4×（Φ10 沉孔↧5.70 + Φ5.5 贯穿）：孔位 (-18.25/3.75, ±11)（图纸 X 6.75/28.75、Y 80/102）；"
    "Φ5.5 由 D4 螺旋铣到 Z-9.90 留 0.10 底膜（不铣穿）；翻面（背面）孔口倒角 C0.5 破膜后贯穿、去毛刺；"
    "沉孔底平、深 5.7±0.05、Φ10±0.05、同轴。",
    "⑤ 沉孔口/外轮廓顶边 C0.5：D8倒角刀（90°）刀尖 Z-0.5、刀心在棱边（R5.0 / 轮廓）成型；拆件后去毛刺、去膜。",
    "⑥ 端面 4×M5 底孔：孔径 Φ4.2、圆柱段深 12.4（钻尖 13.66）、坐标装夹 (-2.5,0)/(18.5,0)、厚中线 Y0±0.05；"
    "两端面对称（翻面后同坐标）。",
    "⑦ 端面孔口 C0.5 均匀（刀心 R2.1）；人工手攻 M5-6H 深 10（通止规、螺纹深 10、清牙）；攻前涂切削油。",
    "⑧ 平面度/平行度：顶面与底面 0.05；外形侧面对底面垂直 0.05（吸盘吸实、首件底面打表）；外形 50×182（刀心轨迹已含 R4.1/R4.0）。",
    "⑨ 人工/返修：缺口内角 D3 清根后留 R1.5 内圆角（需客户确认可接受）去毛刺；翻面孔口倒角 C0.5 破 Φ5.5 底膜；底面（吸盘面）棱边与孔口人工倒钝。",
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

# ================================================================ 刀具排布 sheet（A4 竖向）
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
for c, v in enumerate(["手", "M5 丝锥（手攻，本单不装刀）",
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
