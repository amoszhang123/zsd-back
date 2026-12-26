# -*- coding: utf-8 -*-
"""清洗摆臂2 程序加工单（NX 范本版式）——参考 26485_TMC2400-A02-006-A-V2.0 惰轮固定板_step.pdf。

版式：
  Sheet1「程序加工单」：CNC 程序加工单 大标题 + 右上 3 条注意事项；表头信息块
    （零件材质/工件名称/工件类型/工件尺寸/加工总时间/出单日期/编程员/工件层/程序）
    + 右侧「工件设定」块；中区：孔位图（视图）+ 「注意 下机前尺寸全检」；14 列工步表
    （程序名称/刀具名称/刀号/加工类型/Z最深/转速/进给/余量(侧/底)/装刀长/夹持器名称/
    备刀刀长/刀补/时间/备注）；总计用时；NC 路径 / 图档路径 / 页码。
  Sheet2「附页」：孔位表、工步详细备注、首检清单、备注与确认项。
  Sheet3「孔位图」：img_views.png；Sheet4「刀具排布」。

用法：python3 xlsx/mk_xlsx_arm2_v2.py [<out.xlsx>] [--png img_views.png]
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

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import xlsx_preview as _pv
from PIL import Image as _Img, ImageDraw as _IDraw

spec_path = os.path.join(HERE, "specs", "arm2.py")
MS = importlib.util.spec_from_file_location("arm2_spec", spec_path)
M = importlib.util.module_from_spec(MS)
MS.loader.exec_module(M)
BOARD = M.SPEC

args = sys.argv[1:]
_out = os.path.expanduser("~/Downloads/程序/清洗摆臂2_20261222/程序加工单_清洗摆臂2_范本版.xlsx")
_png = None
_step = os.environ.get(
    "CNC_STEP",
    "/Users/amos.zhang/Library/Containers/com.tencent.xinWeChat/Data/Documents/"
    "xwechat_files/zhangbohui584337_5c2b/temp/drag/清洗摆臂2.STEP")
i = 0
while i < len(args):
    if args[i] == "--png" and i + 1 < len(args):
        _png = args[i + 1]
        i += 2
    elif args[i] == "--step" and i + 1 < len(args):
        _step = args[i + 1]
        i += 2
    else:
        _out = args[i]
        i += 1
if _png is None:
    _png = os.path.join(os.path.dirname(_out), "img_views.png")
_view_png = os.path.join(os.path.dirname(_out), "img_sheet_view.png")
if _step and os.path.exists(_step):
    import view_sheet
    view_sheet.make_sheet_view(BOARD, _step, _view_png)
elif os.path.exists(_view_png):
    pass
else:
    raise SystemExit("缺视图 STEP（--step <清洗摆臂2.STEP>）无法生成前视/俯视/轴测视图")

FN = "微软雅黑"
TH = Side("thin", color="FF999999")
MD = Side("medium", color="FF404040")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
HAND = PatternFill("solid", fgColor="FFFDEADA")

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
COLW = {"A": 9.5, "B": 18.0, "C": 5.2, "D": 8.0, "E": 7.0, "F": 6.5, "G": 6.5,
        "H": 12.5, "I": 6.5, "J": 13.0, "K": 7.0, "L": 6.0, "M": 6.2, "N": 42.0}
for k, v in COLW.items():
    ws.column_dimensions[k].width = v
NCOL = len(COLW)


def put(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center", wrap=True, bd=B_ALL, color="000000"):
    cell = ws.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b, color=color)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center", va="center", bd=B_ALL, color="000000"):
    if v is not None:
        put(r, c1, v, sz, b, fill, al, va, bd=bd, color=color)
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws.cell(r, c)
        if bd:
            cell.border = bd
        if fill:
            cell.fill = fill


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
        sz = cell.font.sz or 8.5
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
    ws.row_dimensions[r].height = max(min_h, round(mx * (base + 1.5) * 72 / 96 + 2, 1))


def is_manual(op):
    return BOARD.manual_hit(op.key)


def _short_cutter(s):
    return re.split(r"[（(]", s)[0].strip()


def _zmin(op):
    zs = [float(x) for x in re.findall(r"\bZ(-?[\d.]+)", " ".join(op.lines))]
    return ("%.1f" % min(zs)) if zs else "—"


KIND = {"spot": "点孔", "drill": "钻孔", "cham": "倒角", "tap": "攻丝"}
BLADE = {"spot_m3": "—", "drill25": "≥16", "cham_m3": "≥2", "tap_m3": "—",
         "spot_rc": "—", "drill79": "≥16", "cham_rc": "≥2", "tap_rc": "—",
         "spot_m5": "—", "drill42": "≥14", "cham_m5": "≥2", "tap_m5": "—"}
SHORT_NOTE = {
    "spot_m3": "点孔 2 处 (-8.5,-3)/(8.5,-3)，Z-2.0",
    "drill25": "M3 底孔 Φ2.5 完全贯穿；G83 Q1.0",
    "cham_m3": "孔口 C0.5（刀尖 Z-0.5、刀心 R1.25）",
    "tap_m3": "2×M3-6H 完全贯穿，人工手攻",
    "spot_rc": "1/8 Rc 底孔 1 处 (-1.5,0)，Z-2.0",
    "drill79": "底孔深 12 + 钻尖 2.37；G83 Q2.0",
    "cham_rc": "孔口 C0.5（刀尖 Z-0.5、刀心 R3.95）",
    "tap_rc": "1/8 Rc 锥管螺纹，人工手攻",
    "spot_m5": "M5 底孔 1 处 (-1.5,0)，Z-2.0",
    "drill42": "M5 底孔 Φ4.2 深 12.4；G83 Q1.5",
    "cham_m5": "孔口 C0.5（刀尖 Z-0.5、刀心 R2.1）",
    "tap_m5": "M5-6H 深 10，人工手攻",
}

# ================================================================ 行 1：标题 + 注意事项
ws.row_dimensions[1].height = 46
band(1, 1, 8, "CNC 程序加工单", 24, False, None, "center", color="404040")
band(1, 9, NCOL,
     "① 请认真核对程序单，有疑问及时沟通　② 视图坐标的 0 位置是取数点\n"
     "③ 首件试切适当调整转速、进给与刀补", 8, False, None, "left", color="333333")

# ================================================================ 表头信息块（行 2..7）
HR_INFO = 2
put(HR_INFO, 1, "零件材质", 8, True, GRAY)
band(HR_INFO, 2, 3, "304 拉丝不锈钢", 8, False, None, "left")
put(HR_INFO, 4, "工件名称", 8, True, GRAY)
band(HR_INFO, 5, 10, "清洗摆臂2（29×18×14 304 拉丝块）", 8, False, None, "left")
band(HR_INFO, 11, NCOL, "工　件　设　定", 8.5, True, GRAY)

put(3, 1, "工件类型", 8, True, GRAY)
band(3, 2, 3, "块料（来料成品）", 8, False, None, "left")
put(3, 4, "工件尺寸", 8, True, GRAY)
band(3, 5, 10, "29 × 18 × 14", 8, False, None, "left")
put(3, 11, "X", 8, True)
band(3, 12, NCOL, "分中", 8, False, None, "left")

put(4, 1, "加工总时间", 8, True, GRAY)
band(4, 2, 3, "2.1 min（程控切削）", 8, False, None, "left")
put(4, 4, "出单日期", 8, True, GRAY)
band(4, 5, 10, "2026-12-22", 8, False, None, "left")
put(4, 11, "Y", 8, True)
band(4, 12, NCOL, "分中", 8, False, None, "left")

put(5, 1, "编程员", 8, True, GRAY)
band(5, 2, 3, "—", 8, False, None, "left")
put(5, 4, "工件层", 8, True, GRAY)
band(5, 5, 10, "1", 8, False, None, "left")
put(5, 11, "Z", 8, True)
band(5, 12, NCOL, "顶为零", 8, False, None, "left")

put(6, 1, "程　序", 8, True, GRAY)
band(6, 2, 10, "O0010 顶面（+Z）/ O0020 +Y 面（大孔）/ O0030 -Y 面（翻面）", 8, False, None, "left")
put(6, 11, "装夹", 8, True)
band(6, 12, NCOL, "平口钳 + 平行垫铁（三次装夹）", 8, False, None, "left")

put(7, 1, "装夹基准", 8, True, GRAY)
band(7, 2, 10, "O0010 夹 18 宽、顶面朝上；O0020 夹 14 厚、+Y 面朝上；O0030 夹 14 厚、-Y 面朝上（翻面）；"
                  "三支均 G54 X/Y 分中、Z 顶零（无宏无 G52）", 8, False, None, "left")
put(7, 11, "坐标系", 8, True)
band(7, 12, NCOL, "G54 direct（X/Y 分中 + Z 顶零）", 8, False, None, "left")
for _r in range(2, 8):
    _autofit(_r, range(1, NCOL + 1), base=11.5, min_h=18)
ws.row_dimensions[7].height = max(ws.row_dimensions[7].height or 0, 32)

# ================================================================ 视图区（行 8..23）：前视+俯视+轴测（XYZ 轴）
V0, V1 = 8, 23
for _r in range(V0, V1 + 1):
    ws.row_dimensions[_r].height = 29
if os.path.exists(_view_png):
    img = XImage(_view_png)
    w0, h0 = _Img.open(_view_png).size
    img.width = 1064
    img.height = int(round(1064.0 * h0 / w0))
    ws.add_image(img, "A%d" % V0)

# ================================================================ 工步表（行 25 起）
TH_R = V1 + 2          # 25
band(TH_R - 1, 1, NCOL,
     "工步表（按程序分块；加粗＋淡橙底 = 人工手攻，不占刀号、不装刀、不计工时）",
     8, False, None, "left")
ws.row_dimensions[TH_R - 1].height = 17
heads = ["程序名称", "刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
         "余量（侧/底）", "装刀长", "夹持器名称", "备刀刀长", "刀补", "时间", "备注"]
for c, h in enumerate(heads, 1):
    put(TH_R, c, h, 8, True, HEAD)
ws.row_dimensions[TH_R].height = 27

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
            _short_cutter(op.cutter),
            "手" if man else str(op.tool),
            KIND.get(op.key.split("_")[0], "—"),
            "—" if man else _zmin(op),
            "—" if man else str(op.s),
            "—" if man else str(op.f),
            "—" if man else (op.stock or "—"),
            BLADE.get(op.key, "—"),
            "手用" if man else (op.holder or "—"),
            "—",
            "—",
            "手" if man else "%.1f" % op.time,
            SHORT_NOTE.get(op.key, "")]
    for c, v in enumerate(vals, 1):
        put(r, c, v, 8, man or c in (1, 2), fill, "left" if c in (2, 14) else "center")
    _autofit(r, range(1, NCOL + 1), base=11.5, min_h=21)
    r += 1
LAST_ROW = r - 1
# 程序名称列按程序合并（垂直居中，显示在块首）
for job in BOARD.jobs:
    r0 = prog_start[job.prog]
    n = len(job.ops)
    if n > 1:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r0 + n - 1, end_column=1)
        c = ws.cell(r0, 1, job.prog)
        c.font = Font(name=FN, sz=9, bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rr in range(r0, r0 + n):
            ws.cell(rr, 1).border = B_ALL

# 总计用时（对齐范本：时间列下方）
TR = LAST_ROW + 1
band(TR, 1, 12, "总计用时（仅程控切削；人工攻丝 3 项、装夹、去毛刺、首检不计入）", 8.5, True, SUM, "right")
put(TR, 13, "2.1", 9.5, True, SUM)
band(TR, 14, NCOL, "min", 8.5, False, SUM, "left")
_autofit(TR, range(1, NCOL + 1), base=11.5, min_h=20)
ws.row_dimensions[TR].height = max(ws.row_dimensions[TR].height or 0, 30)

# 底部：NC 路径 / 图档路径 / 页码
BR = TR + 1
band(BR, 1, NCOL,
     "NC 路径：~/Downloads/程序/清洗摆臂2_20261222/O0010.nc、O0020.nc、O0030.nc　　"
     "图档路径：清洗摆臂2.pdf + 清洗摆臂2.STEP　　第 1 页，总共 1 页",
     7.5, False, None, "left", color="555555")
ws.row_dimensions[BR].height = 30

ws.print_area = "A1:%s%d" % (_gcl(NCOL), BR)
ws.page_setup.orientation = "landscape"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 1

# ================================================================ 附页：孔位表 / 工步详细备注 / 首检 / 备注
ws2 = wb.create_sheet("附页")
ws2.sheet_view.showGridLines = False
for k, v in COLW.items():
    ws2.column_dimensions[k].width = v


def put2(r, c, v, sz=8.5, b=False, fill=None, al="left", va="center", wrap=True, bd=B_ALL, color="000000"):
    cell = ws2.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b, color=color)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band2(r, c1, c2, v, sz=8.5, b=False, fill=None, al="left"):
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


def fit2(r, cols, base=12.5, min_h=15.0):
    mx = 1
    for c in cols:
        cell = ws2.cell(r, c)
        v = cell.value
        if v is None or v == "":
            continue
        sz = cell.font.sz or 8.5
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
    ws2.row_dimensions[r].height = max(min_h, round(mx * (base + 1.5) * 72 / 96 + 2, 1))


band2(1, 1, NCOL, "附页　清洗摆臂2　—　孔位表 / 工步详细备注 / 首检清单 / 备注与确认项",
      12, True, HEAD)
ws2.row_dimensions[1].height = 24

rr = 3
band2(rr, 1, NCOL, "一、孔位表（G54 X/Y 分中、Z 顶零；OP10 用 STEP 顶视 X/Y；OP20/OP30 装夹坐标 X 同图纸 29 向、Y 为 14 高度向）",
      8.5, True, HEAD)
HOLES = [
    ("①", "顶面 +Z（OP10）", "2×M3-6H 完全贯穿 / 底孔 Φ2.50 完全贯穿",
     "(-8.5, -3)、(8.5, -3)（间距 17、距下边 6、居中）；G83 Z-14.4；孔口 C0.5；攻丝人工（tap_m3）"),
    ("②", "+Y 面（OP20 大孔面）", "1/8 Rc 锥管螺纹 / 底孔 Φ7.90 深 12（钻尖 Z-14.37）",
     "X=-1.5、高向 Z=7（距左 13、14 厚居中）→ 装夹坐标 (-1.5, 0)；G83 Q2 Z-14.37；孔口 C0.5；攻丝人工 Rc1/8"),
    ("③", "-Y 面（OP30 翻面）", "M5-6H ↧10 / 底孔 Φ4.20 ↧12.40",
     "X=-1.5、高向 Z=7（与 1/8 Rc 同轴）→ 装夹坐标 (-1.5, 0)；G83 Q1.5 Z-12.4；孔口 C0.5；攻丝人工 M5（深 10）"),
]
for no, face, sp, note in HOLES:
    rr += 1
    band2(rr, 1, 1, no, 8.5, True, None, "center")
    band2(rr, 2, 3, face, 8, True)
    band2(rr, 4, 7, sp, 8, False)
    band2(rr, 8, NCOL, note, 8, False)
    fit2(rr, range(1, NCOL + 1))

rr += 2
band2(rr, 1, NCOL, "二、工步详细备注（与 NC 程序同源，spec.jobs 反读）", 8.5, True, HEAD)
for job in BOARD.jobs:
    for op in job.ops:
        rr += 1
        man = is_manual(op)
        band2(rr, 1, 2, "%s / %s%s" % (job.prog, op.key, "【人工】" if man else ""),
              8, True, HAND if man else None)
        band2(rr, 3, NCOL, op.note or "", 8, False)
        fit2(rr, range(1, NCOL + 1))

rr += 2
band2(rr, 1, NCOL, "三、首检清单（首件试切后逐项打钩；304 不锈钢首件按 S/F 微调）", 8.5, True, HEAD)
CHECK = [
    "① 来料：304 拉丝块 29×18×14，拉丝面完好、无划痕碰伤；外形与四角 C0.3 符合 STEP（不加工）。",
    "② 顶面 2×Φ2.5：孔距 17±0.1、距下边 6±0.1、左右对称（X±8.5）、Φ2.5 完全贯穿 14 无毛刺。",
    "③ 顶面孔口 C0.5：90° 倒角刀倒角均匀（刀心棱边 R1.25、刀尖 Z-0.5）。",
    "④ +Y 面 Φ7.9：孔径 Φ7.9、底孔深 12（钻尖 14.37）、距左 13±0.1、厚向居中 Z7±0.1、孔口 C0.5。",
    "⑤ -Y 面 Φ4.2：孔径 Φ4.2、深 12.4、与 Φ7.9 同轴（X=-1.5、Z=7）、孔口 C0.5；与对侧孔贯通无偏。",
    "⑥ 人工攻丝：M3×2 通攻、Rc1/8（有效螺纹≥10、1:16 锥）、M5-6H 深 10；螺纹通止规检验，清牙去毛刺。",
    "⑦ 三装夹分中/顶零复核：每支程序 G54 X/Y 分中、Z 顶零对刀一致，首件留检。",
    "⑧ 未注倒角 0.5×45° 外轮廓棱边：本程序未倒（来料 C0.3 已有），按确认项人工倒钝或追加工序。",
]
for t in CHECK:
    rr += 1
    band2(rr, 1, NCOL, t, 8, False)
    fit2(rr, [1])

rr += 2
band2(rr, 1, NCOL, "四、备注 / 确认项（上机前逐条确认）", 8.5, True, HEAD)
for k, t in enumerate(BOARD.conflicts):
    rr += 1
    band2(rr, 1, NCOL, "%d. %s" % (k + 1, t), 7.8, False)
    fit2(rr, [1])

ws2.print_area = "A1:%s%d" % (_gcl(NCOL), rr)
ws2.page_setup.orientation = "landscape"
ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
ws2.sheet_properties.pageSetUpPr.fitToPage = True
ws2.page_setup.fitToWidth = 1
ws2.page_setup.fitToHeight = 0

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

# ================================================================ 刀具排布 sheet
ws4 = wb.create_sheet("刀具排布")
ws4.sheet_view.showGridLines = False
for k, v in {"A": 8, "B": 30, "C": 48, "D": 18, "E": 10}.items():
    ws4.column_dimensions[k].width = v
for c, h in enumerate(["刀号", "刀具", "对应工步", "夹持器", "时间min"], 1):
    cell = ws4.cell(1, c, h)
    cell.font = Font(name=FN, sz=8.5, bold=True)
    cell.fill = HEAD
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws4.row_dimensions[1].height = 22
tools = {}
for job in BOARD.jobs:
    for op in job.ops:
        if is_manual(op):
            continue
        d = tools.setdefault(op.tool, dict(cutter=op.cutter, holder=op.holder, ops=[], time=0.0))
        if op.key not in d["ops"]:
            d["ops"].append(op.key)
        d["time"] += op.time
rr = 2
for tn, d in sorted(tools.items()):
    for c, v in enumerate(["T%d" % tn, d["cutter"], " / ".join(d["ops"]), d["holder"],
                           "%.1f" % d["time"]], 1):
        cell = ws4.cell(rr, c, v)
        cell.font = Font(name=FN, sz=8.5)
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                                   vertical="center", wrap_text=True)
    ws4.row_dimensions[rr].height = 24
    rr += 1
mans = [(o.tool, o.cutter, o.key) for j in BOARD.jobs for o in j.ops if is_manual(o)]
for c, v in enumerate(["手", "手用丝锥（本单不装刀）",
                       " / ".join("%s（%s）" % (k, c) for _, c, k in mans), "手用", "手"], 1):
    cell = ws4.cell(rr, c, v)
    cell.font = Font(name=FN, sz=8.5, bold=True)
    cell.fill = HAND
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                               vertical="center", wrap_text=True)
ws4.row_dimensions[rr].height = 30
ws4.print_area = "A1:E%d" % rr
ws4.page_setup.orientation = "landscape"
ws4.page_setup.paperSize = ws4.PAPERSIZE_A4
ws4.sheet_properties.pageSetUpPr.fitToPage = True
ws4.page_setup.fitToWidth = 1

os.makedirs(os.path.dirname(_out), exist_ok=True)
wb.save(_out)
print("saved", _out)
