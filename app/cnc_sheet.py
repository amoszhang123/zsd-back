"""程序加工单 xlsx（通用版）。

cnc_skill 里的加工单生成器是按件手写文案的；AI 自动出程序不可能每件都写一份 xlsx
生成脚本，所以这里提供一张固定的 A4 横向工单版式，把 Agent 提交的工步表数据
（write_job_sheet 工具）+ 孔位图 img_views.png 排版成 xlsx。

口径（与 cnc_skill 一致）：
  * 「切削用时」只计程控工步的时间列求和；人工工步时间列打「手」且不计入合计；
  * 人工工步整行加粗 + 淡橙底 + 备注带【人工】；
  * 顶部显式标注「AI 生成，须编程员复核」。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

FONT = "微软雅黑"
THIN = Side(style="thin", color="FF808080")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="FFDCE6F1")
# 无边框：必须显式给四个 Side（openpyxl 的 Border() 四边是 None，重载后 xlsx_preview 会抛错）
NO_BORDER = Border(left=Side(style=None), right=Side(style=None),
                   top=Side(style=None), bottom=Side(style=None))
TOTAL_FILL = PatternFill("solid", fgColor="FFFFF2CC")
MANUAL_FILL = PatternFill("solid", fgColor="FFFCE4D6")

HEADERS = ["序号", "程序", "工步", "刀具", "刀号", "转速S", "进给F", "用时(min)", "备注"]
WIDTHS = {"A": 6, "B": 10, "C": 18, "D": 22, "E": 7, "F": 9, "G": 9, "H": 10, "I": 38}


def _text(value, limit: int = 200) -> str:
    return " ".join(str(value or "").split())[:limit]


def _style(cell, *, bold: bool = False, size: float = 9, fill=None,
           align: str = "center", wrap: bool = True):
    cell.font = Font(name=FONT, size=size, bold=bold)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=wrap)
    cell.border = BORDER
    if fill:
        cell.fill = fill


def build_sheet_xlsx(
    order,
    sheet: dict,
    views_png: Path | None,
    out_path: Path,
    *,
    model: str = "",
    job_id: int = 0,
) -> dict:
    """按 sheet 数据生成加工单；返回 {"total_minutes", "row_count"}。"""
    rows = sheet.get("rows") or []
    if not isinstance(rows, list) or not rows:
        raise ValueError("加工单缺少工步行 rows")

    total_minutes = 0.0
    for r in rows:
        if not isinstance(r, dict):
            continue
        if not r.get("manual"):
            try:
                total_minutes += max(0.0, float(r.get("minutes") or 0))
            except (TypeError, ValueError):
                pass
    total_minutes = round(total_minutes, 2)

    wb = Workbook()
    ws = wb.active
    ws.title = "程序加工单"
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    for col, width in WIDTHS.items():
        ws.column_dimensions[col].width = width

    title = f"{_text(getattr(order, 'product', '') or getattr(order, 'id', ''), 60)} 程序加工单"
    ws.merge_cells("A1:I1")
    ws["A1"] = title
    _style(ws["A1"], bold=True, size=16)
    ws["A1"].border = NO_BORDER
    ws.row_dimensions[1].height = 28

    # 第 2、3 行放抬头信息（每行 3 组：标签+值）
    r = 2
    entries = [
        ("工单号", _text(order.id, 30)),
        ("品名", _text(order.product, 40)),
        ("数量", str(order.quantity)),
        ("材质", _text(sheet.get("material") or "", 30)),
        ("毛坯", _text(sheet.get("blank") or "", 40)),
        ("来源", f"AI 生成（{model}），须编程员复核"),
    ]
    for i, (label, value) in enumerate(entries):
        row = 2 + (i // 3)
        c = 1 + (i % 3) * 3
        ws.cell(row, c, label)
        _style(ws.cell(row, c), bold=True)
        ws.merge_cells(start_row=row, start_column=c + 1, end_row=row, end_column=min(c + 2, 9))
        ws.cell(row, c + 1, value)
        _style(ws.cell(row, c + 1), align="left")
        for cc in range(c + 2, min(c + 2, 9) + 1):
            ws.cell(row, cc).border = BORDER

    # 装夹 / 基准
    extra = []
    if _text(sheet.get("setup")):
        extra.append(("装夹", _text(sheet.get("setup"), 120)))
    if _text(sheet.get("z0")):
        extra.append(("基准", _text(sheet.get("z0"), 80)))
    if extra:
        for i, (label, value) in enumerate(extra):
            row = 4 + i
            ws.cell(row, 1, label)
            _style(ws.cell(row, 1), bold=True)
            ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=9)
            ws.cell(row, 2, value)
            _style(ws.cell(row, 2), align="left")
            for cc in range(3, 10):
                ws.cell(row, cc).border = BORDER

    head_row = 5 + len(extra)
    ws.row_dimensions[head_row].height = 22
    for ci, h in enumerate(HEADERS, start=1):
        cell = ws.cell(head_row, ci, h)
        _style(cell, bold=True, fill=HEAD_FILL)

    data_row = head_row + 1
    for idx, row in enumerate(rows, start=1):
        manual = bool(row.get("manual"))
        note = _text(row.get("note"), 120)
        if manual:
            note = (note + " 【人工】").strip()
        values = [
            idx,
            _text(row.get("prog"), 20),
            _text(row.get("step") or row.get("name"), 40),
            _text(row.get("tool"), 40),
            row.get("t") if isinstance(row.get("t"), (int, float)) else "",
            row.get("s") if isinstance(row.get("s"), (int, float)) else "",
            row.get("f") if isinstance(row.get("f"), (int, float)) else "",
            "手" if manual else round(float(row.get("minutes") or 0), 2),
            note,
        ]
        for ci, v in enumerate(values, start=1):
            cell = ws.cell(data_row, ci, v)
            _style(cell, bold=manual, fill=MANUAL_FILL if manual else None,
                   align="left" if ci in (4, 9) else "center")
            if ci == 8 and not manual and isinstance(v, (int, float)):
                cell.number_format = "0.00"
        ws.row_dimensions[data_row].height = 22
        data_row += 1

    # 合计行
    ws.merge_cells(start_row=data_row, start_column=1, end_row=data_row, end_column=7)
    ws.cell(data_row, 1, "合计用时（只计程控切削，人工工步不计入）")
    _style(ws.cell(data_row, 1), bold=True, fill=TOTAL_FILL)
    for cc in range(2, 8):
        ws.cell(data_row, cc).border = BORDER
        ws.cell(data_row, cc).fill = TOTAL_FILL
    hcell = ws.cell(data_row, 8, total_minutes)
    hcell.number_format = "0.00"
    _style(hcell, bold=True, fill=TOTAL_FILL)
    est_hours = round(total_minutes / 48, 2)
    icell = ws.cell(data_row, 9, f"预估工时 ≈ {est_hours} h（工序程序口径）")
    _style(icell, bold=True, fill=TOTAL_FILL, align="left")
    data_row += 1

    # 备注
    notes = [_text(n, 200) for n in (sheet.get("notes") or []) if _text(n)]
    notes.insert(0, "本加工单由 AI 生成并经程序自检，须编程员复核毛坯/装夹/刀位/图纸与 3D 取舍后再上机。")
    ws.cell(data_row, 1, "备注")
    _style(ws.cell(data_row, 1), bold=True)
    data_row += 1
    for n in notes[:12]:
        ws.merge_cells(start_row=data_row, start_column=1, end_row=data_row, end_column=9)
        ws.cell(data_row, 1, n)
        _style(ws.cell(data_row, 1), align="left")
        for cc in range(2, 10):
            ws.cell(data_row, cc).border = BORDER
        data_row += 1

    # 孔位图
    img_row_end = data_row
    if views_png and Path(views_png).exists():
        data_row += 1
        ws.cell(data_row, 1, "孔位图")
        _style(ws.cell(data_row, 1), bold=True)
        data_row += 1
        try:
            img = XLImage(str(views_png))
            ratio = (img.height / img.width) if img.width else 1.0
            img.width = 420
            img.height = int(420 * ratio)
            ws.add_image(img, f"A{data_row}")
            img_row_end = data_row + int(img.height / 18) + 2
            data_row = img_row_end
        except Exception:  # noqa: BLE001 - 插图失败不阻断出单
            pass

    # xlsx_preview 会逐格读 border.left/right/top/bottom.style，缺任何一侧都会抛错；
    # 合并格与空格子也统一补上 Border 对象（标题行不带边框）。
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=9):
        for cell in row:
            b = cell.border
            if b is None or any(
                getattr(b, side, None) is None
                for side in ("left", "right", "top", "bottom")
            ):
                cell.border = NO_BORDER if cell.row == 1 else BORDER

    ws.print_area = f"A1:I{max(data_row, img_row_end)}"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    return {"total_minutes": total_minutes, "row_count": len(rows)}
