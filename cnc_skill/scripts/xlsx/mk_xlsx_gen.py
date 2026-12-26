# -*- coding: utf-8 -*-
"""通用表驱动件（prt 初稿）程序加工单生成器。

用法：python3 mk_xlsx_gen.py <spec.py> <out.xlsx> [--png img_views.png]
工步表/刀排从 spec.jobs 反读；备注来自 spec.conflicts；孔位图页嵌入 img_views.png。
"""
import os
import sys
import importlib.util
import math
import re

import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.drawing.image import Image as XImage

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import xlsx_preview as _pv
from PIL import Image as _Img, ImageDraw as _IDraw

_spec_path = sys.argv[1]
_out = sys.argv[2]
_png = _out
for i, a in enumerate(sys.argv):
    if a == '--png' and i + 1 < len(sys.argv):
        _png = sys.argv[i + 1]
if _png == _out:
    _png = os.path.join(os.path.dirname(_out), 'img_views.png')

_ms = importlib.util.spec_from_file_location('gen_spec', _spec_path)
_m = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_m)
BOARD = _m.SPEC

FN = "微软雅黑"
TH = Side("thin", color="FF808080")
MD = Side("medium", color="FF404040")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
B_L = Border(left=MD, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
COLW = {"A": 5.5, "B": 13.0, "C": 21.0, "D": 5.5, "E": 10.0, "F": 8.0, "G": 7.0,
        "H": 7.5, "I": 11.0, "J": 7.5, "K": 7.0, "L": 62.0}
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


def _text_w(s, sz):
    return _dd.textlength(s, font=_pv.font(sz))


def _colpx(w):
    return _pv.colpx(w)


def _merged_wpx(r, c):
    for m in ws.merged_cells.ranges:
        if m.min_row == r and m.min_col == c:
            return sum(_colpx(ws.column_dimensions[openpyxl.utils.get_column_letter(cc)].width)
                       for cc in range(m.min_col, m.max_col + 1)) - 6
    return _colpx(ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width) - 6


def _autofit(r, cols, base=12.5):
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
                if cur == "" or _text_w(cur + ch, sz) <= cw:
                    cur += ch
                else:
                    nl += 1
                    cur = ch
        mx = max(mx, nl)
    ws.row_dimensions[r].height = round(mx * (base + 1.5) * 72 / 96 + 2, 1)


# ================================================================ 表头
band(1, 1, NCOL, "程序加工单　%s %s" % (BOARD.name, BOARD.title), 16, True)
band(2, 1, 3, "材料：%s" % BOARD.material, 9, True, GRAY, "left")
band(2, 4, 6, "工件尺寸：%s × %s × %s" % (BOARD.L, BOARD.W, BOARD.T), 9, True, GRAY, "left")
band(2, 7, 9, "毛坯：%s × %s × %s" % (BOARD.blank[0], BOARD.blank[1], BOARD.blank[2]), 9, True, GRAY, "left")
band(2, 10, NCOL, "出单日期：2026-12-22", 9, True, GRAY, "left")
_off = ("G54 直接分中（吸盘/X分中/Y分中/Z顶零）" if (BOARD.offset_via or "") == "direct"
        else "%s + %s 偏置" % (BOARD.coord, BOARD.offset_via))
band(3, 1, NCOL, "坐标系：%s　｜　程序：%s　｜　说明：NX .prt→STEP 几何编译·第二版（吸盘留膜/标准刀具参数/"
     "粗精铣/沉孔/大孔/外形）；未自动覆盖特征见备注，上机前按图纸与 3D 复核"
     % (_off, "/".join(j.prog for j in BOARD.jobs)), 7.5, False, None, "left")

# 装夹与 Z 基准（来自 job；同一装夹的多支程序合并为一行，避免行覆盖）
_jl = list(BOARD.jobs)
if len(_jl) > 1 and all(j.setup == _jl[0].setup and j.z0 == _jl[0].z0 for j in _jl):
    band(4, 1, 2, "%s~%s 装夹" % (_jl[0].prog, _jl[-1].prog), 8, True, GRAY)
    band(4, 3, 8, _jl[0].setup, 7.5, False, None, "left")
    band(4, 9, NCOL, _jl[0].z0, 7.5, False, None, "left")
    band(5, 1, 2, "程序", 8, True, GRAY)
    band(5, 3, NCOL, " / ".join("%s（%s）" % (j.prog, j.title) for j in _jl), 7.5, False, None, "left")
else:
    for j in BOARD.jobs:
        r = 4 if j is _jl[0] else 5
        band(r, 1, 2, "%s 装夹" % j.prog, 8, True, GRAY)
        band(r, 3, 8, j.setup, 7.5, False, None, "left")
        band(r, 9, NCOL, j.z0, 7.5, False, None, "left")

# 表头行高按实际断行算
for _r in range(2, 6):
    ws.row_dimensions[_r].height = 40
ws.row_dimensions[1].height = 28
for _r in (2, 3, 4, 5):
    _autofit(_r, range(1, NCOL + 1), base=12.5)
    ws.row_dimensions[_r].height = max(ws.row_dimensions[_r].height or 0, 26)

# ================================================================ 工步表
HR = 6
heads = ["序", "程序", "刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
         "余量(侧/底)", "装刀长", "时间min", "备注"]
for c, h in enumerate(heads, 1):
    put(HR, c, h, 8, True, HEAD)


def _zmin(op):
    zs = [float(x) for x in re.findall(r"\bZ(-?[\d.]+)", " ".join(op.lines))]
    return ("%.1f" % min(zs)) if zs else "—"


KIND = {"face": "面铣", "spot": "点孔", "drill": "钻孔",
        "cbore_rough": "粗铣", "cbore_finish": "精铣",
        "bore_rough": "粗铣", "bore_finish": "精铣",
        "profile_rough": "粗铣", "profile_finish": "精铣",
        "rib_clear": "粗铣", "base_clear": "粗铣",
        "rib_finish": "精铣", "base_finish": "精铣",
        "chamfer": "倒角"}


def _key_kind(k):
    if k.startswith("face"):
        return "面铣"
    for pre, lab in (("spot", "点孔"), ("drill", "钻孔"), ("cbore_rough", "粗铣"),
                     ("cbore_finish", "精铣"), ("bore_rough", "粗铣"), ("bore_finish", "精铣"),
                     ("profile_rough", "粗铣"), ("profile_finish", "精铣"),
                     ("rib_clear", "粗铣"), ("base_clear", "粗铣"),
                     ("rib_finish", "精铣"), ("base_finish", "精铣"), ("chamfer", "倒角")):
        if k.startswith(pre):
            return lab
    return "—"


def _blade(op):
    k = op.key
    if k.startswith(("profile_", "rib_", "base_")):
        return "≥%d" % max(1, int(math.ceil(BOARD.T + 1)))
    if k.startswith("bore_"):
        return "≥%d" % max(1, int(math.ceil(BOARD.T + 1)))
    if k.startswith("cbore_"):
        return "≥%d" % max(6, int(math.ceil(BOARD.T + 1)))
    if k.startswith("chamfer"):
        return "≥2"
    if k.startswith("drill"):
        return "≥%d" % max(15, int(math.ceil(BOARD.T + 3)))
    return "—"


def _comp(op):
    k = op.key
    if k.startswith(("profile_", "rib_finish", "base_finish")):
        return "G41 D%d" % op.tool
    return "—"


rows = []
for job in BOARD.jobs:
    for i, op in enumerate(job.ops):
        k = _key_kind(op.key)
        blade = _blade(op)
        cnote = op.note or ""
        cp = _comp(op)
        if cp != "—":
            cnote = "刀补 %s；%s" % (cp, cnote)
        rows.append([i + 1, job.prog if i == 0 else "", op.cutter, str(op.tool),
                     k, _zmin(op), str(op.s), str(op.f),
                     op.stock or "—", blade, "%.1f" % op.time, cnote])
for j, rw in enumerate(rows):
    r = HR + 1 + j
    for c, v in enumerate(rw, 1):
        put(r, c, v, 8, c == 3, None, "left" if c in (3, 12) else "center", "center", bd=B_L if c == 1 else B_ALL)
    _autofit(r, range(1, NCOL + 1))

_rs = HR + 1 + len(rows)
_mach = sum(op.time for j in BOARD.jobs for op in j.ops)
band(_rs, 1, 9, "汇总：程控切削用时=工步时间列求和（装夹/去毛刺/首检/手攻不计，现场按实际上浮）；"
     "二版对齐标准工艺，未覆盖确认项见备注", 8, False, SUM, "right")
put(_rs, 10, "切削用时", 8, True, SUM)
band(_rs, 11, NCOL, "%.1f min/件（仅程控切削）" % _mach, 8.5, True, SUM, "left")
_autofit(_rs, range(1, NCOL + 1))

# ================================================================ 备注
nr = _rs + 1
band(nr, 1, NCOL, "备注 / 确认项", 9, True, HEAD, "left")
for i, t in enumerate(BOARD.conflicts):
    r = nr + 1 + i
    band(r, 1, NCOL, "%d. %s" % (i + 1, t), 7.5, False, None, "left", "center")
    _autofit(r, [1], base=12.5)
    # merged A:N width => use merged width for wrap calc
    ws.row_dimensions[r].height = round(
        max(1, math.ceil(_text_w("      " + str(t), 7.5) / (_merged_wpx(r, 1)))) * 12.0 * 72 / 96 + 3, 1)

# 页面设置
ws.print_area = "A1:%s%d" % (openpyxl.utils.get_column_letter(NCOL), nr + len(BOARD.conflicts))
ws.page_setup.orientation = "landscape"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 0

# ================================================================ 孔位图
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

# ================================================================ 刀具排布
ws3 = wb.create_sheet("刀具排布")
ws3.sheet_view.showGridLines = False
for k, v in {"A": 8, "B": 30, "C": 42, "D": 44, "E": 10}.items():
    ws3.column_dimensions[k].width = v
for c, h in enumerate(["刀号", "刀具", "对应工步", "夹持器", "时间min"], 1):
    cell = ws3.cell(1, c, h)
    cell.font = Font(name=FN, sz=8.5, bold=True)
    cell.fill = HEAD
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
tools = {}
for job in BOARD.jobs:
    for op in job.ops:
        d = tools.setdefault(op.tool, dict(cutter=op.cutter, ops=[], holder=op.holder, time=0.0))
        d['ops'].append(op.key)
        d['time'] += op.time
for i, (tn, d) in enumerate(sorted(tools.items()), 2):
    for c, v in enumerate([tn, d['cutter'], " / ".join(d['ops']), d['holder'], "%.1f" % d['time']], 1):
        cell = ws3.cell(i, c, v)
        cell.font = Font(name=FN, sz=8)
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 5) else "left", vertical="center", wrap_text=True)
    ws3.row_dimensions[i].height = 22

os.makedirs(os.path.dirname(_out), exist_ok=True)
wb.save(_out)
print("saved", _out, "steps", len(rows), "mach %.1f min" % _mach)
