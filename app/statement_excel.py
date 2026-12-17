"""客户月度对账单 Excel（xlsx）生成。

与 HTML 打印版（app/statement.py）同一套列、同一套金额口径：
  * 抬头三行：客户名 / 期间 / 供应商名称
  * 10 列：序号、物料号、产品名称、型号规格、品牌、数量、含税单价、含税总价、备注（订单号）、项目号
  * 合计两行：小写（数值，便于继续求和）+ 人民币大写
  * 末尾两处签字位置与送货单张数说明

按「甲方 + 月份」聚合，供客户对账、财务归档与邮件发送；打印版（HTML/PDF）保持原样。
"""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.statement import cn_amount

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HEADERS = [
    "序号",
    "物料号",
    "产品名称",
    "型号规格",
    "品牌",
    "数量（个）",
    "含税单价（元）",
    "含税总价（元）",
    "备注（订单号）",
    "项目号",
]

# Excel 字符宽度：型号/品名给够，避免打开后满屏折行；打印时再 fitToWidth 缩到 A4
COL_WIDTHS = [6, 14, 22, 38, 16, 11, 15, 16, 18, 16]

_THIN = Side(style="thin", color="000000")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=True)
_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
_HEAD_FILL = PatternFill("solid", fgColor="F2F2F2")


def statement_filename(customer_short: str, period: str) -> str:
    """文件名：苏州泰松-2026年12月对账单.xlsx"""
    return f"{customer_short or '客户'}-{period}对账单.xlsx"


def build_statement_xlsx(
    *,
    customer: str,
    supplier: str,
    period: str,
    rows: list[dict],
    total: float,
    ship_from: str = "",
    start_date: str = "",
    end_date: str = "",
    doc_count: int = 0,
) -> bytes:
    """生成一份对账单工作簿，返回 xlsx 字节。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "对账单"
    ws.sheet_view.showGridLines = False
    span = len(HEADERS)

    # 抬头三行（合并整行）
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=span)
    c = ws.cell(row=1, column=1, value=customer or "")
    c.font = Font(name="宋体", size=16, bold=True)
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=span)
    c = ws.cell(row=2, column=1, value=f"{period}对账单")
    c.font = Font(name="宋体", size=13, bold=True)
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 24

    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=span)
    c = ws.cell(row=3, column=1, value=f"供应商名称：{supplier or ''}")
    c.font = Font(name="宋体", size=10)
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[3].height = 20

    # 表头
    head_font = Font(name="宋体", size=10, bold=True)
    for col, title in enumerate(HEADERS, 1):
        c = ws.cell(row=4, column=col, value=title)
        c.font = head_font
        c.fill = _HEAD_FILL
        c.border = _BORDER
        c.alignment = _CENTER
    ws.row_dimensions[4].height = 30

    # 明细
    row_no = 5
    for idx, r in enumerate(rows, 1):
        values = [
            idx,
            r.get("material_no") or "",
            r.get("product") or "",
            r.get("model") or "",
            r.get("brand") or "",
            float(r.get("quantity") or 0),
            float(r.get("unit_price") or 0),
            float(r.get("amount") or 0),
            r.get("purchase_no") or "",
            r.get("project_no") or "",
        ]
        for col, value in enumerate(values, 1):
            c = ws.cell(row=row_no, column=col, value=value)
            c.font = Font(name="宋体", size=10)
            c.border = _BORDER
            if col == 6:
                c.alignment = _CENTER
                c.number_format = "0.##"
            elif col in (7, 8):
                c.alignment = _RIGHT
                c.number_format = "0.00" if col == 7 else "#,##0.00"
            else:
                c.alignment = _CENTER
        row_no += 1

    # 合计两行
    total_font = Font(name="宋体", size=10, bold=True)
    ws.merge_cells(start_row=row_no, start_column=1, end_row=row_no, end_column=5)
    c = ws.cell(row=row_no, column=1, value="合计（小写）")
    c.font = total_font
    c.alignment = Alignment(horizontal="right", vertical="center")
    c.border = _BORDER
    ws.merge_cells(start_row=row_no, start_column=6, end_row=row_no, end_column=span)
    c = ws.cell(row=row_no, column=6, value=round(float(total or 0), 2))
    c.font = total_font
    c.alignment = Alignment(horizontal="right", vertical="center")
    c.number_format = '¥#,##0.00'
    c.border = _BORDER
    row_no += 1

    ws.merge_cells(start_row=row_no, start_column=1, end_row=row_no, end_column=5)
    c = ws.cell(row=row_no, column=1, value="大写：")
    c.font = total_font
    c.alignment = Alignment(horizontal="right", vertical="center")
    c.border = _BORDER
    ws.merge_cells(start_row=row_no, start_column=6, end_row=row_no, end_column=span)
    c = ws.cell(row=row_no, column=6, value=cn_amount(total))
    c.font = total_font
    c.alignment = Alignment(horizontal="left", vertical="center")
    c.border = _BORDER
    row_no += 2

    # 说明行（对账期间 / 张数）
    note_parts = []
    if start_date and end_date:
        note_parts.append(f"对账期间：{start_date} 至 {end_date}")
    if doc_count:
        note_parts.append(f"共 {doc_count} 张送货单")
    if note_parts:
        ws.merge_cells(start_row=row_no, start_column=1, end_row=row_no, end_column=span)
        c = ws.cell(row=row_no, column=1, value=" · ".join(note_parts))
        c.font = Font(name="宋体", size=9, color="666666")
        c.alignment = Alignment(horizontal="left", vertical="center")
        row_no += 1

    # 签字行
    row_no += 1
    ws.merge_cells(start_row=row_no, start_column=1, end_row=row_no, end_column=5)
    c = ws.cell(row=row_no, column=1, value="供应商签字盖章：")
    c.font = Font(name="宋体", size=11)
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.merge_cells(start_row=row_no, start_column=6, end_row=row_no, end_column=span)
    c = ws.cell(row=row_no, column=6, value="付款方签字盖章：")
    c.font = Font(name="宋体", size=11)
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[row_no].height = 38

    # 列宽 + 冻结/打印设置
    for i, width in enumerate(COL_WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A5"
    ws.print_title_rows = "1:4"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.25
    ws.page_margins.right = 0.25
    ws.page_margins.top = 0.45
    ws.page_margins.bottom = 0.45
    ws.oddFooter.center.text = "第 &P 页 / 共 &N 页"
    ws.oddFooter.center.size = 9

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
