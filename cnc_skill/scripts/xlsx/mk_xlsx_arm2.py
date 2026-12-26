# -*- coding: utf-8 -*-
"""清洗摆臂2（304 拉丝不锈钢 29×18×14，3 次装夹）程序加工单生成器。

用法：python3 xlsx/mk_xlsx_arm2.py [<out.xlsx>] [--png img_views.png]
工步表/装夹/工时/人工行从 spec.jobs 反读；孔位表/首检/备注本件专属文案。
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
_out = os.path.expanduser("~/Downloads/程序/清洗摆臂2_20261222/程序加工单_清洗摆臂2.xlsx")
_png = None
i = 0
while i < len(args):
    if args[i] == "--png" and i + 1 < len(args):
        _png = args[i + 1]
        i += 2
    else:
        _out = args[i]
        i += 1
if _png is None:
    _png = os.path.join(os.path.dirname(_out), "img_views.png")

FN = "微软雅黑"
TH = Side("thin", color="FF808080")
MD = Side("medium", color="FF404040")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
HAND = PatternFill("solid", fgColor="FFFDEADA")      # 人工行淡橙

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
COLW = {"A": 5.5, "B": 9.5, "C": 22.0, "D": 5.5, "E": 8.5, "F": 7.5, "G": 6.8,
        "H": 6.8, "I": 9.0, "J": 7.0, "K": 7.0, "L": 62.0}
for k, v in COLW.items():
    ws.column_dimensions[k].width = v
NCOL = len(COLW)


def put(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center", wrap=True, bd=B_ALL):
    cell = ws.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center", va="center"):
    if v is not None:
        put(r, c1, v, sz, b, fill, al, va)
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws.cell(r, c)
        cell.border = B_ALL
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


# ================================================================ 表头
band(1, 1, NCOL, "程序加工单　%s　%s" % (BOARD.title, BOARD.name), 16, True)
band(2, 1, 3, "材质：%s" % BOARD.material, 9, True, GRAY, "left")
band(2, 4, 7, "工件尺寸：%s × %s × %s" % (M._fmt(BOARD.L), M._fmt(BOARD.W), M._fmt(BOARD.T)), 9, True, GRAY, "left")
band(2, 8, 11, "来料：304 拉丝块 %s×%s×%s" % (M._fmt(BOARD.blank[0]), M._fmt(BOARD.blank[1]), M._fmt(BOARD.blank[2])), 9, True, GRAY, "left")
band(2, 12, NCOL, "出单日期：2026-12-22", 9, True, GRAY, "left")
band(3, 1, NCOL,
     "坐标系：G54 X/Y 分中 + Z 顶零、direct（无宏无 G52）　｜　程序：O0010 / O0020 / O0030（3 次装夹）"
     "　｜　说明：来料 304 拉丝成品块，不面铣/不铣外形；程序为钻孔+孔口倒角，螺纹全部人工手攻；"
     "未覆盖/确认项见备注", 8, False, None, "left")

# 装夹与 Z 基准（每支程序一行）
for k, j in enumerate(BOARD.jobs):
    r = 4 + k
    put(r, 1, j.prog, 8.5, True, GRAY)
    band(r, 2, NCOL, "【%s】装夹：%s ｜ Z：%s" % (j.title, j.setup, j.z0), 7.8, False, None, "left")

# 表头/装夹行高按实际断行自动适配
ws.row_dimensions[1].height = 30
_autofit(2, range(1, NCOL + 1))
_autofit(3, range(1, NCOL + 1))
for k in range(len(BOARD.jobs)):
    _autofit(4 + k, range(1, NCOL + 1))

# ================================================================ 工步表
HR = 4 + len(BOARD.jobs) + 1
band(HR - 1, 1, NCOL, "工　步　表（工序顺序 = 程序实际换刀顺序；加粗＋淡橙底 = 人工手攻）", 9, True, HEAD, "left")
heads = ["序", "程序", "刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
         "余量(侧/底)", "装刀长", "时间min", "备注"]
for c, h in enumerate(heads, 1):
    put(HR, c, h, 8, True, HEAD)

KIND = {"spot": "点孔", "drill": "钻孔", "cham": "倒角", "tap": "攻丝"}
BLADE = {"spot_m3": "—", "drill25": "≥16", "cham_m3": "≥2", "tap_m3": "—",
         "spot_rc": "—", "drill79": "≥16", "cham_rc": "≥2", "tap_rc": "—",
         "spot_m5": "—", "drill42": "≥14", "cham_m5": "≥2", "tap_m5": "—"}


def _zmin(op):
    zs = [float(x) for x in re.findall(r"\bZ(-?[\d.]+)", " ".join(op.lines))]
    return ("%.1f" % min(zs)) if zs else "—"


rows = []
for job in BOARD.jobs:
    for i, op in enumerate(job.ops):
        k = "攻丝" if op.key.startswith("tap") else KIND.get(op.key.split("_")[0], "—")
        rows.append(dict(op=op, prog=job.prog if i == 0 else "", kind=k,
                         zmin=_zmin(op), blade=BLADE.get(op.key, "—")))

for j, rw in enumerate(rows):
    r = HR + 1 + j
    op = rw["op"]
    man = is_manual(op)
    fill = HAND if man else None
    nm = op.name + ("【人工】" if man else "")
    vals = [j + 1, rw["prog"], nm, "手" if man else str(op.tool), rw["kind"],
            rw["zmin"], "—" if man else str(op.s), "—" if man else str(op.f),
            "—" if man else (op.stock or "—"), rw["blade"],
            "手" if man else "%.1f" % op.time, op.note or ""]
    for c, v in enumerate(vals, 1):
        put(r, c, v, 8, man or c == 3, fill, "left" if c in (3, 12) else "center",
            "center", bd=B_ALL)
    _autofit(r, range(1, NCOL + 1))

_rs = HR + 1 + len(rows)
_mach = sum(op.time for j in BOARD.jobs for op in j.ops if not is_manual(op))
band(_rs, 1, 9,
     "汇总：程控切削用时 = 工步时间列求和（人工攻丝 / 装夹 / 去毛刺 / 首检均不计入，现场按实际上浮）；"
     "本单为三装夹点钻孔+孔口倒角", 8, False, SUM, "right")
put(_rs, 10, "切削用时", 8, True, SUM)
band(_rs, 11, NCOL, "%.1f min/件（仅程控切削）" % _mach, 8.5, True, SUM, "left")
_autofit(_rs, range(1, NCOL + 1))

# ================================================================ 孔位表
r0 = _rs + 2
band(r0, 1, NCOL, "孔　位　表（G54 X/Y 分中、Z 顶零；OP10 用 STEP 顶视 X/Y；OP20/OP30 装夹坐标 X 同图纸长向 29、Y 为图纸 14 高度向）",
     8.5, True, HEAD, "left")
HOLES = [
    ("①", "顶面 +Z（OP10）", "2×M3-6H 完全贯穿 / 底孔 Φ2.50 完全贯穿",
     "(-8.5, -3)、(8.5, -3)（间距 17、距下边 6、居中）；G83 Z-14.4；孔口 C0.5；攻丝人工（tap_m3）"),
    ("②", "+Y 面（OP20 大孔面）", "1/8 Rc 锥管螺纹 / 底孔 Φ7.90 深 12（钻尖 Z-14.37）",
     "X=-1.5、高向 Z=7（距左 13、14 厚居中）→ 装夹坐标 (-1.5, 0)；G83 Q2 Z-14.37；孔口 C0.5；攻丝人工 Rc1/8"),
    ("③", "-Y 面（OP30 翻面）", "M5-6H ↧10 / 底孔 Φ4.20 ↧12.40",
     "X=-1.5、高向 Z=7（与 1/8 Rc 同轴）→ 装夹坐标 (-1.5, 0)；G83 Q1.5 Z-12.4；孔口 C0.5；攻丝人工 M5（深 10）"),
]
for k, (no, face, spec_, note) in enumerate(HOLES):
    r = r0 + 1 + k
    put(r, 1, no, 8.5, True)
    band(r, 2, 3, face, 8, True, None, "left")
    band(r, 4, 7, spec_, 8, False, None, "left")
    band(r, 8, NCOL, note, 8, False, None, "left")
    _autofit(r, range(1, NCOL + 1))

# ================================================================ 首检清单
r1 = r0 + 1 + len(HOLES) + 1
band(r1, 1, NCOL, "首　检　清　单（首件试切后逐项打钩；304 不锈钢首件按 S/F 微调）", 8.5, True, HEAD, "left")
CHECK = [
    "① 来料：304 拉丝块 29×18×14，拉丝面完好、无划痕碰伤；外形与四角 C0.3 符合 STEP（不加工）。",
    "② 顶面 2×Φ2.5：孔距 17±0.1、距下边 6±0.1、左右对称（X±8.5）、Φ2.5 完全贯穿 14 无毛刺。",
    "③ 顶面孔口 C0.5：90° 倒角刀倒角均匀（刀心棱边 R1.25、刀尖 Z-0.5）。",
    "④ +Y 面 Φ7.9：孔径 Φ7.9、圆柱段深 12（钻尖 14.37）、距左 13±0.1、厚向居中 Z7±0.1、孔口 C0.5。",
    "⑤ -Y 面 Φ4.2：孔径 Φ4.2、深 12.4、与 Φ7.9 同轴（X=-1.5、Z=7）、孔口 C0.5；与对侧孔贯通无偏。",
    "⑥ 人工攻丝：M3×2 通攻、Rc1/8（有效螺纹≥10、1:16 锥）、M5-6H 深 10；螺纹止规/通规检验，清牙去毛刺。",
    "⑦ 三装夹分中/顶零复核：每支程序 G54 X/Y 分中、Z 顶零对刀一致，首件留检。",
    "⑧ 未注倒角 0.5×45° 外轮廓棱边：本程序未倒（来料 C0.3 已有），按确认项人工倒钝或追加工序。",
]
for k, t in enumerate(CHECK):
    r = r1 + 1 + k
    band(r, 1, NCOL, t, 8, False, None, "left")
    _autofit(r, [1])

# ================================================================ 备注 / 确认项
r2 = r1 + 1 + len(CHECK) + 1
band(r2, 1, NCOL, "备　注 / 确　认　项（上机前逐条确认）", 8.5, True, HEAD, "left")
for k, t in enumerate(BOARD.conflicts):
    r = r2 + 1 + k
    band(r, 1, NCOL, "%d. %s" % (k + 1, t), 7.8, False, None, "left")
    _autofit(r, [1])

ws.print_area = "A1:%s%d" % (_gcl(NCOL), r2 + len(BOARD.conflicts))
ws.page_setup.orientation = "landscape"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 0

# ================================================================ 孔位图 sheet
if os.path.exists(_png):
    ws2 = wb.create_sheet("孔位图")
    ws2.sheet_view.showGridLines = False
    img = XImage(_png)
    ws2.add_image(img, "A1")
    iw, ih = _Img.open(_png).size
    colw = max(12.0, math.ceil((iw / 8.0 - 5) / 7.0 * 10) / 10.0)
    for col in "ABCDEFGH":
        ws2.column_dimensions[col].width = colw
    nrows = int(math.ceil(ih / (26 * 96 / 72.0))) + 1
    for r in range(1, nrows + 1):
        ws2.row_dimensions[r].height = 26
    ws2.print_area = "A1:H%d" % nrows
    ws2.page_setup.orientation = "portrait"
    ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
    ws2.sheet_properties.pageSetUpPr.fitToPage = True
    ws2.page_setup.fitToWidth = 1
    ws2.page_setup.fitToHeight = 1

# ================================================================ 刀具排布 sheet
ws3 = wb.create_sheet("刀具排布")
ws3.sheet_view.showGridLines = False
for k, v in {"A": 8, "B": 30, "C": 48, "D": 18, "E": 10}.items():
    ws3.column_dimensions[k].width = v
for c, h in enumerate(["刀号", "刀具", "对应工步", "夹持器", "时间min"], 1):
    cell = ws3.cell(1, c, h)
    cell.font = Font(name=FN, sz=8.5, bold=True)
    cell.fill = HEAD
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws3.row_dimensions[1].height = 22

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
    vals = ["T%d" % tn, d["cutter"], " / ".join(d["ops"]), d["holder"], "%.1f" % d["time"]]
    for c, v in enumerate(vals, 1):
        cell = ws3.cell(rr, c, v)
        cell.font = Font(name=FN, sz=8.5)
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                                   vertical="center", wrap_text=True)
    ws3.row_dimensions[rr].height = 24
    rr += 1
# 人工攻丝（本单不装刀）
mans = [(o.tool, o.cutter, o.key) for j in BOARD.jobs for o in j.ops if is_manual(o)]
vals = ["手", "手用丝锥（本单不装刀）", " / ".join("%s（%s）" % (k, c) for _, c, k in mans),
        "手用", "手"]
for c, v in enumerate(vals, 1):
    cell = ws3.cell(rr, c, v)
    cell.font = Font(name=FN, sz=8.5, bold=True)
    cell.fill = HAND
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left",
                               vertical="center", wrap_text=True)
ws3.row_dimensions[rr].height = 30
ws3.print_area = "A1:E%d" % rr
ws3.page_setup.orientation = "landscape"
ws3.page_setup.paperSize = ws3.PAPERSIZE_A4
ws3.sheet_properties.pageSetUpPr.fitToPage = True
ws3.page_setup.fitToWidth = 1

os.makedirs(os.path.dirname(_out), exist_ok=True)
wb.save(_out)
print("saved", _out, "rows", len(rows), "mach %.1f min" % _mach)
