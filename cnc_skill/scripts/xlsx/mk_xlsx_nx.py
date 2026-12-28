# -*- coding: utf-8 -*-
"""通用 NX 范本式程序加工单生成器（任意 Board spec + sheet 数据）。

版式对齐 skill 交付范本（mk_xlsx_foot2.py）：A4 竖向单页 4 个工作表：
  Sheet1「程序加工单」：大标题 + 注意 + 三字段网格 + 程序/坐标系 + 左装夹基准 + 右工件设定 +
        品字三视图（俯视 X-Y / 前视 X-Z / 轴测 STEP）+ 工步表 + 总计 + NC 路径。
  Sheet2「附页」：孔位表 / 工步详细备注 / 首检清单 / 备注与确认项。
  Sheet3「孔位图」：img_views.png。
  Sheet4「刀具排布」。

数据来源：
  * spec：Board（尺寸/毛坯/材质/孔槽/features/conflicts）；
  * sheet.json（后端 write_job_sheet 提交的加工单数据，或 --sheet 指定）：
    rows 工步表（prog/step/tool/t/s/f/minutes/manual/note）+ setup/z0/blank/material/notes；
    缺 rows 时若 spec 是表驱动（Board.jobs）则从 jobs 反读。

用法：
  python3 xlsx/mk_xlsx_nx.py <out.xlsx> --spec <spec.py> [--sheet sheet.json]
      [--png img_views.png] [--step 客户.step] [--view img_sheet_view.png]
"""
import datetime
import importlib.util
import json
import math
import os
import re
import sys

import openpyxl
from openpyxl.drawing.image import Image as XImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as _gcl
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.page import PageMargins
from PIL import Image as _Img, ImageDraw as _IDraw

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import xlsx_preview as _pv
import view_sheet

FN = "微软雅黑"
TH = Side("thin", color="FF999999")
MED = Side("medium", color="FF000000")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
HAND = PatternFill("solid", fgColor="FFFDEADA")
MARG = PageMargins(left=0.25, right=0.25, top=0.25, bottom=0.25, header=0.05, footer=0.05)

# ---------------------------------------------------------------- 参数
args = sys.argv[1:]
_out = None
_spec = None
_sheet_json = None
_png = None
_step = None
_view_png = None
i = 0
while i < len(args):
    a = args[i]
    if a == "--spec" and i + 1 < len(args):
        _spec = args[i + 1]; i += 2
    elif a == "--sheet" and i + 1 < len(args):
        _sheet_json = args[i + 1]; i += 2
    elif a == "--png" and i + 1 < len(args):
        _png = args[i + 1]; i += 2
    elif a == "--step" and i + 1 < len(args):
        _step = args[i + 1]; i += 2
    elif a == "--view" and i + 1 < len(args):
        _view_png = args[i + 1]; i += 2
    else:
        _out = a; i += 1
if not _out:
    raise SystemExit("用法：python3 xlsx/mk_xlsx_nx.py <out.xlsx> --spec <spec.py> "
                     "[--sheet sheet.json] [--png img_views.png] [--step 客户.step]")
if not _spec or not os.path.isfile(_spec):
    raise SystemExit("缺少 --spec <spec.py>")

_ms = importlib.util.spec_from_file_location("nx_spec", _spec)
_M = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_M)
BOARD = _M.SPEC

if not _png:
    _png = os.path.join(os.path.dirname(_out), "img_views.png")
if not _view_png:
    _view_png = os.path.join(os.path.dirname(_out), "img_sheet_view.png")

sheet = {}
if _sheet_json and os.path.isfile(_sheet_json):
    with open(_sheet_json, encoding="utf-8") as fh:
        sheet = json.load(fh) or {}

# ---------------------------------------------------------------- 工步数据
raw_rows = list(sheet.get("rows") or [])
if not raw_rows:
    for j in getattr(BOARD, "jobs", None) or []:
        for op in j.ops:
            try:
                man = bool(BOARD.manual_hit(op.key)) if hasattr(BOARD, "manual_hit") else False
            except Exception:
                man = False
            raw_rows.append({
                "prog": j.prog, "step": op.name, "tool": op.cutter or ("T%s" % op.tool),
                "t": op.tool, "s": op.s, "f": op.f, "minutes": op.time,
                "manual": man, "note": op.note,
            })

ROWS = []
for r in raw_rows:
    if not isinstance(r, dict):
        continue
    man = bool(r.get("manual"))
    try:
        minutes = float(r.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0.0
    if man:
        minutes = 0.0
    ROWS.append({
        "prog": str(r.get("prog") or ""),
        "step": str(r.get("step") or r.get("name") or ""),
        "tool": str(r.get("tool") or ""),
        "t": r.get("t"),
        "s": r.get("s"),
        "f": r.get("f"),
        "minutes": minutes,
        "manual": man,
        "note": str(r.get("note") or ""),
    })
if not ROWS:
    raise SystemExit("没有工步数据：请传 --sheet sheet.json（含 rows）或使用表驱动 spec")

TOTAL_MIN = round(sum(r["minutes"] for r in ROWS if not r["manual"]), 2)
MANUAL_N = sum(1 for r in ROWS if r["manual"])

# ---------------------------------------------------------------- 头信息
L, W_, T = float(BOARD.L), float(BOARD.W), float(BOARD.T)
CORNER = float(getattr(BOARD, "corner", 0.0) or 0.0)
MAT = str(sheet.get("material") or getattr(BOARD, "material", "") or "—")
try:
    _bl = getattr(BOARD, "blank", None)
    BLANK = str(sheet.get("blank") or ("%g × %g × %g" % tuple(_bl) if _bl else "—"))
except Exception:
    BLANK = str(sheet.get("blank") or "—")
SETUP = str(sheet.get("setup") or "").strip()
if not SETUP:
    _jobs = getattr(BOARD, "jobs", None) or []
    SETUP = getattr(_jobs[0], "setup", "") if _jobs else "X/Y 分中、Z 顶零；按加工单要求装夹"
Z0_TXT = str(sheet.get("z0") or "").strip()
PROGS = []
for r in ROWS:
    p = r["prog"].strip()
    if p and p not in PROGS:
        PROGS.append(p)
PROG_TXT = " / ".join(PROGS) or "—"
_coord = str(getattr(BOARD, "coord", "") or "G54")
_ov = str(getattr(BOARD, "offset_via", "") or "direct")
if _ov == "direct":
    COORD_TXT = "%s direct（X/Y 分中、Z 顶零）" % _coord
elif _ov == "macro":
    COORD_TXT = "%s 宏偏置（%s + macro）" % (_coord, _coord)
else:
    COORD_TXT = "%s + %s 偏置" % (_coord, _ov)
TITLE = ("%s %s" % (BOARD.name, getattr(BOARD, "title", "") or "")).strip()
TODAY = datetime.date.today().strftime("%Y-%m-%d")
NOTES = []
for n in list(getattr(BOARD, "conflicts", None) or []) + list(sheet.get("notes") or []):
    n = str(n).strip()
    if n and n not in NOTES:
        NOTES.append(n)

# ---------------------------------------------------------------- 三视图
if _step and os.path.exists(_step):
    try:
        view_sheet.make_sheet_view_generic(BOARD, _step, _view_png)
    except Exception as exc:  # noqa: BLE001
        print("WARN: 三视图生成失败：%s" % exc)

# ---------------------------------------------------------------- 样式工具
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


def _kind(step):
    s = step or ""
    if "面铣" in s or "见光" in s:
        return "面铣"
    if "点孔" in s or "中心钻" in s:
        return "点孔"
    if "钻" in s:
        return "钻孔"
    if "攻丝" in s or "手攻" in s:
        return "攻丝"
    if "倒角" in s:
        return "倒角"
    if "粗铣" in s or "开粗" in s:
        return "粗铣"
    if "精铣" in s or "精修" in s or "精光" in s:
        return "精铣"
    if "铣" in s:
        return "铣削"
    if "铰" in s:
        return "铰孔"
    if "去毛刺" in s:
        return "去毛刺"
    return "—"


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


_info(2, "零件材质：", MAT, "工件名称：", TITLE, "编程员：", "—")
ws.cell(2, 5).font = Font(name=FN, sz=7.0)
_work_type = "板类" + ("（多工序）" if len(PROGS) > 1 else "")
_info(3, "加工总时间：", "%.1f min（程控）" % TOTAL_MIN, "工件类型：", _work_type,
      "工件层：", "1")
_info(4, "毛坯尺寸：", BLANK, "工件尺寸：", "%g × %g × %g" % (L, W_, T),
      "出单日期：", TODAY)
put(5, 1, "程　序：", 7, True, GRAY)
band(5, 2, 9, PROG_TXT, 7.5, False, None, "left")
put(5, 10, "坐标系：", 7, True, GRAY)
band(5, 11, NCOL, COORD_TXT, 7.5, False, None, "left")
for _r in range(2, 6):
    _autofit(_r, range(1, NCOL + 1), base=12.2, min_h=16)

# ================================================================ 行 6..9：装夹基准 + 工件设定
ws.merge_cells(start_row=6, start_column=1, end_row=9, end_column=1)
_c = ws.cell(6, 1, "装夹基准")
_c.font = Font(name=FN, sz=7.5, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
ws.merge_cells(start_row=6, start_column=2, end_row=9, end_column=10)
_c = ws.cell(6, 2, SETUP)
_c.font = Font(name=FN, sz=7.5)
_c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
ws.merge_cells(start_row=6, start_column=11, end_row=9, end_column=11)
_c = ws.cell(6, 11, "工\n件\n设\n定")
_c.font = Font(name=FN, sz=8, bold=True)
_c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
_c.fill = GRAY
SET_ROWS = [("X：", "分中"), ("Y：", "分中"), ("Z：", "顶为零"),
            ("基准：", (Z0_TXT or "Z0 顶面")[:44])]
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
for _r in range(6, 10):
    _autofit(_r, [13], base=12.2, min_h=16)
ws.row_dimensions[9].height = max(ws.row_dimensions[9].height or 16, 22)

# ================================================================ 视图区（行 10..25）
V0, V1 = 10, 25
TOTPX = sum(_colpx(v) for v in COLW.values())
if os.path.exists(_view_png):
    w0, h0 = _Img.open(_view_png).size
    # 三视图按紧凑尺寸等比显示：宽度不超过整表宽，高度封顶 340px（原来强行拉满整表宽
    # 会把小零件视图区撑成整页大块）；不占满整表宽时水平居中。
    VIEW_MAX_H = 340.0
    _scale = min(TOTPX / float(w0), VIEW_MAX_H / float(h0))
    disp_w = max(1, int(round(w0 * _scale)))
    disp_h = max(1, int(round(h0 * _scale)))
    _off_px = max(0, int(round((TOTPX - disp_w) / 2.0)))
    img = XImage(_view_png)
    img.width = disp_w
    img.height = disp_h
    img.anchor = OneCellAnchor(
        _from=AnchorMarker(col=0, colOff=pixels_to_EMU(_off_px), row=V0 - 1, rowOff=0),
        ext=XDRPositiveSize2D(pixels_to_EMU(disp_w), pixels_to_EMU(disp_h)),
    )
    ws.add_image(img)
    _vh = disp_h * 0.75 / float(V1 - V0 + 1)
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
     "工步表（加粗＋淡橙底 = 人工工步：不占刀号、不装刀、不计工时）",
     7.5, False, None, "left", va="center")
_stamp(TL, 9, 11, "注　意", 15, 12, 14, "下机前尺寸全检", 14)
ws.row_dimensions[TL].height = 38
heads = ["程序名称", "刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
         "余量（侧/底）", "装刀长", "夹持器名称", "备刀刀长", "刀补", "时间", "备注"]
for c, h in enumerate(heads, 1):
    put(TH_R, c, h, 7.5, True, HEAD)
_autofit(TH_R, range(1, NCOL + 1), base=12.4, min_h=22)

r = TH_R + 1
prog_start = {}
first_seen = set()
for row in ROWS:
    prog = row["prog"].strip()
    first = prog not in first_seen
    if first:
        first_seen.add(prog)
        prog_start[prog] = r
    man = row["manual"]
    fill = HAND if man else None
    t = row["t"]
    vals = [
        prog if first else "",
        row["tool"] or "—",
        "手" if man else (("T%s" % t) if t not in (None, "") else "—"),
        _kind(row["step"]),
        "—",
        "—" if man else (row["s"] if row["s"] not in (None, "") else "—"),
        "—" if man else (row["f"] if row["f"] not in (None, "") else "—"),
        "—",
        "—",
        "手用" if man else "—",
        "—",
        "—",
        "手" if man else "%.1f" % row["minutes"],
        row["note"] or row["step"],
    ]
    for c, v in enumerate(vals, 1):
        put(r, c, v, 7.5, man or c in (1, 2), fill, "left" if c in (2, 14) else "center")
    _autofit(r, range(1, NCOL + 1), base=12.4, min_h=16)
    r += 1
LAST_ROW = r - 1
# 合并同一程序号的「程序名称」列
for prog, r0 in prog_start.items():
    n = sum(1 for x in ROWS if x["prog"].strip() == prog)
    if n > 1:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r0 + n - 1, end_column=1)
        c = ws.cell(r0, 1, prog)
        c.font = Font(name=FN, sz=8, bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rr in range(r0, r0 + n):
            ws.cell(rr, 1).border = B_ALL

TR = LAST_ROW + 1
band(TR, 1, 12,
     "总计用时（仅程控切削；人工工步 %d 项、装夹、去毛刺、首检不计入）" % MANUAL_N,
     8, True, SUM, "right")
band(TR, 13, NCOL, "%.1f min" % TOTAL_MIN, 9, True, SUM, "left")
_autofit(TR, range(1, NCOL + 1), base=12.4, min_h=24)
ws.row_dimensions[TR].height = max(ws.row_dimensions[TR].height or 0, 23)

BR = TR + 1
band(BR, 1, NCOL,
     "NC 程序：%s　｜　图档：%s.pdf + 客户 STEP　｜　程序由 cnc_skill 生成，上机前须编程员复核"
     % (PROG_TXT, BOARD.name),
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


band2(1, 1, NCOL, "附页　%s　—　孔位表 / 工步详细备注 / 首检清单 / 备注与确认项" % TITLE,
      10.5, True, HEAD)
fit2(1, [1], base=13.5, min_h=26)
ws2.row_dimensions[1].height = max(ws2.row_dimensions[1].height or 0, 40)

rr = 3
band2(rr, 1, NCOL,
      "一、孔位表（%s；坐标以板中心为原点，X 向右、Y 向上）" % COORD_TXT,
      8, True, HEAD)
feats = view_sheet._generic_features(BOARD)
groups = []
seen = {}
for g in feats:
    k = g.get("kind")
    if k in ("hole", "cbore"):
        key = (k, round(float(g.get("d", 0.0)), 2), round(float(g.get("d2", 0.0) or 0.0), 2))
        if key not in seen:
            seen[key] = {"kind": k, "d": key[1], "d2": key[2], "pts": []}
        seen[key]["pts"].append((float(g.get("x", 0)), float(g.get("y", 0))))
    elif k in ("slot", "pocket"):
        key = (k, round(float(g.get("w", 0.0)), 2), round(float(g.get("l", 0.0)), 2),
               round(float(g.get("depth", 0.0) or 0.0), 2))
        if key not in seen:
            seen[key] = {"kind": k, "w": key[1], "l": key[2], "depth": key[3], "pts": []}
        seen[key]["pts"].append((float(g.get("x", 0)), float(g.get("y", 0))))
    elif k == "rect":
        key = ("rect", round(float(g.get("x0", 0)), 2), round(float(g.get("y0", 0)), 2),
               round(float(g.get("x1", 0)), 2), round(float(g.get("y1", 0)), 2))
        if key not in seen:
            seen[key] = {"kind": "rect", "x0": key[1], "y0": key[2], "x1": key[3], "y1": key[4],
                         "pts": [(float(g.get("x", 0)), float(g.get("y", 0)))]}
    elif k == "side":
        key = ("side", str(g.get("face", "")), round(float(g.get("d", 0.0)), 2))
        if key not in seen:
            seen[key] = {"kind": "side", "face": key[1], "d": key[2],
                         "pts": [(float(g.get("x", 0)), float(g.get("z", 0)))]}

idx = 0
for key, g in seen.items():
    idx += 1
    k = g["kind"]
    if k == "hole":
        spec = "%d×Φ%g 通孔" % (len(g["pts"]), g["d"])
    elif k == "cbore":
        spec = "%d×Φ%g 沉孔 / 底孔 Φ%g" % (len(g["pts"]), g["d"], g["d2"])
    elif k == "slot":
        spec = "%d×长槽 宽%g × 长%g" % (len(g["pts"]), g["w"], g["l"])
    elif k == "pocket":
        spec = "%d×沉窝 宽%g × 长%g 深%g" % (len(g["pts"]), g["w"], g["l"], g["depth"])
    elif k == "rect":
        spec = "%d×矩形 宽%g × 高%g" % (len(g["pts"]), g["x1"] - g["x0"], g["y1"] - g["y0"])
    else:
        spec = "%d×侧孔 %s 面 Φ%g" % (len(g["pts"]), g["face"], g["d"])
    coords = "、".join("(%g, %g)" % (round(px, 2), round(py, 2)) for px, py in g["pts"])
    rr += 1
    band2(rr, 1, 1, str(idx), 8, True, None, "center")
    band2(rr, 2, 3, "顶面 +Z" if k != "side" else "%s 面" % g["face"], 7.5, True)
    band2(rr, 4, 7, spec, 7.5, False)
    band2(rr, 8, NCOL, coords, 7.5, False)
    fit2(rr, range(1, NCOL + 1), base=12.4, min_h=20)
if idx == 0:
    rr += 1
    band2(rr, 1, NCOL, "（本件 spec 未登记孔/槽特征）", 7.5, False)

rr += 2
band2(rr, 1, NCOL, "二、工步详细备注（与 NC 程序同源）", 8, True, HEAD)
for row in ROWS:
    rr += 1
    man = row["manual"]
    band2(rr, 1, 2, "%s / %s%s" % (row["prog"], row["step"][:24], "【人工】" if man else ""),
          7.2, True, HAND if man else None)
    band2(rr, 3, NCOL, row["note"] or "", 7.5, False)
    fit2(rr, range(1, NCOL + 1), base=12.4, min_h=18)

rr += 2
band2(rr, 1, NCOL, "三、首检清单（首件试切后逐项打钩）", 8, True, HEAD)
CHECK = [
    "① 毛坯与装夹：%s；材质 %s；装夹按上方「装夹基准」，X/Y 分中、Z 顶零对刀后再运行。" % (BLANK, MAT),
    "② 外形：%g × %g × %g（公差按图纸）%s；去毛刺、锐边倒钝。"
    % (L, W_, T, ("；四角 C%g" % CORNER) if CORNER > 0 else ""),
    "③ 孔/槽/沉窝：数量、孔径、深度与「孔位表」一致；首件用卡尺/塞规抽检孔位与孔径。",
]
_man_list = [r["step"] for r in ROWS if r["manual"]]
if _man_list:
    CHECK.append("④ 人工工步：%s；按加工单标注由人工完成并自检，不计入程控工时。"
                 % "；".join(_man_list))
CHECK.append("%s 坐标/程序：%s；程序 %s，首件先单段/降单速确认刀路与安全高度。"
             % ("⑤" if _man_list else "④", COORD_TXT, PROG_TXT))
CHECK.append("%s 表面与后处理：按图纸技术要求与加工单备注执行；加工面不可划伤。"
             % ("⑥" if _man_list else "⑤"))
for t in CHECK:
    rr += 1
    band2(rr, 1, NCOL, t, 7.5, False)
    fit2(rr, [1], base=12.4, min_h=18)

rr += 2
band2(rr, 1, NCOL, "四、备注 / 确认项（上机前逐条确认）", 8, True, HEAD)
if NOTES:
    for k, t in enumerate(NOTES[:20]):
        rr += 1
        band2(rr, 1, NCOL, "%d. %s" % (k + 1, t), 7.3, False)
        fit2(rr, [1], base=12.0, min_h=18)
else:
    rr += 1
    band2(rr, 1, NCOL, "按图纸技术要求与加工程序执行；有疑问先与编程员确认。", 7.3, False)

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
for k, v in {"A": 6.5, "B": 22.0, "C": 46.0, "D": 14.0, "E": 7.5}.items():
    ws4.column_dimensions[k].width = v
for c, h in enumerate(["刀号", "刀具", "对应工步", "夹持器", "时间min"], 1):
    cell = ws4.cell(1, c, h)
    cell.font = Font(name=FN, sz=7.5, bold=True)
    cell.fill = HEAD
    cell.border = B_ALL
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws4.row_dimensions[1].height = 22
tools = {}
for row in ROWS:
    if row["manual"]:
        continue
    t = row["t"]
    key = t if t not in (None, "") else (row["tool"] or "—")
    d = tools.setdefault(key, dict(cutter=row["tool"] or "—", steps=[], time=0.0))
    if row["step"] and row["step"] not in d["steps"]:
        d["steps"].append(row["step"])
    d["time"] += row["minutes"]
rr4 = 2
for tn, d in sorted(tools.items(), key=lambda kv: str(kv[0])):
    label = ("T%s" % tn) if isinstance(tn, (int, float)) else str(tn)
    for c, v in enumerate([label, d["cutter"], " / ".join(d["steps"]), "—", "%.1f" % d["time"]], 1):
        cell = ws4.cell(rr4, c, v)
        cell.font = Font(name=FN, sz=7.5)
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 4, 5) else "left",
                                   vertical="center", wrap_text=True)
    ws4.row_dimensions[rr4].height = 24
    rr4 += 1
mars = [("%s（%s）" % (row["step"], row["tool"])) for row in ROWS if row["manual"]]
if mars:
    for c, v in enumerate(["手", "人工工步（本单不装刀）", " / ".join(mars), "手用", "手"], 1):
        cell = ws4.cell(rr4, c, v)
        cell.font = Font(name=FN, sz=7.5, bold=True)
        cell.fill = HAND
        cell.border = B_ALL
        cell.alignment = Alignment(horizontal="center" if c in (1, 4, 5) else "left",
                                   vertical="center", wrap_text=True)
    ws4.row_dimensions[rr4].height = 30
    rr4 += 1
ws4.print_area = "A1:E%d" % max(1, rr4 - 1)
ws4.page_setup.orientation = "portrait"
ws4.page_setup.paperSize = ws4.PAPERSIZE_A4
ws4.sheet_properties.pageSetUpPr.fitToPage = True
ws4.page_setup.fitToWidth = 1
ws4.page_setup.fitToHeight = 0
ws4.page_margins = MARG
ws4.print_options.horizontalCentered = True

os.makedirs(os.path.dirname(os.path.abspath(_out)), exist_ok=True)
wb.save(_out)
print("saved", _out, "| total %.1f min, rows %d, manual %d"
      % (TOTAL_MIN, len(ROWS), MANUAL_N))
