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
import re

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
COL_WIDTHS = [6, 14, 34, 38, 16, 11, 15, 16, 18, 16]

_THIN = Side(style="thin", color="000000")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
_RIGHT = Alignment(horizontal="right", vertical="center", wrap_text=True)
_LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
# 产品名称列加宽后不换行（客户品名常带型号/规格，折行打印出来像两行物料）
_CENTER_NOWRAP = Alignment(horizontal="center", vertical="center", wrap_text=False)
_HEAD_FILL = PatternFill("solid", fgColor="F2F2F2")


def statement_filename(customer_short: str, period: str) -> str:
    """文件名：苏州泰松-2026年12月对账单.xlsx"""
    return f"{customer_short or '客户'}-{period}对账单.xlsx"


def _fill_statement_sheet(
    ws,
    *,
    customer: str,
    supplier: str,
    period: str,
    rows: list[dict],
    total: float,
) -> None:
    """把一份月度对账单写进给定工作表（单月/批量多月共用同一套版式与口径）。"""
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
            if col == 3:
                c.alignment = _CENTER_NOWRAP
            elif col == 6:
                c.alignment = _CENTER
                c.number_format = "0"
            elif col in (7, 8):
                c.alignment = _RIGHT
                c.number_format = "0.00" if col == 7 else "#,##0.00"
            else:
                c.alignment = _CENTER
        row_no += 1

    # 合计两行：整行每一格都描边框（合并单元格只给左上角设边框的话，
    # Excel 里只显示一个小方框，看起来像少了边框）
    def _bordered_merge(row: int, c1: int, c2: int, value, *,
                        align: str = "center", bold: bool = True,
                        number_format: str = "") -> None:
        if c2 > c1:
            ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
        cell = ws.cell(row=row, column=c1, value=value)
        cell.font = Font(name="宋体", size=10, bold=bold) if value is not None else Font(name="宋体", size=10)
        cell.alignment = Alignment(horizontal=align, vertical="center")
        if number_format:
            cell.number_format = number_format
        for cc in range(c1, c2 + 1):
            ws.cell(row=row, column=cc).border = _BORDER

    # 第 1 行：前 5 列留空（有边框）；「总金额（小写）」占「数量 + 含税单价」两列；
    # 总金额数值落在「含税总价」列；最后两列留空
    _bordered_merge(row_no, 1, 5, None)
    _bordered_merge(row_no, 6, 7, "总金额（小写）", align="right")
    _bordered_merge(row_no, 8, 8, round(float(total or 0), 2),
                    align="right", number_format="¥#,##0.00")
    _bordered_merge(row_no, 9, 10, None)
    row_no += 1

    # 第 2 行：同样整行完整边框；大写金额从含税总价列起占 3 列
    _bordered_merge(row_no, 1, 5, None)
    _bordered_merge(row_no, 6, 7, "大写：", align="right")
    _bordered_merge(row_no, 8, 10, cn_amount(total), align="left")
    row_no += 1

    # 签字行（合计后空一行）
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

    return None


def _sheet_title(text: str) -> str:
    """Excel Sheet 名：去掉非法字符并截到 31 字。"""
    clean = re.sub(r"[\[\]:*?/\\]", "", text or "").strip() or "对账单"
    return clean[:31]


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
    _fill_statement_sheet(
        ws, customer=customer, supplier=supplier, period=period,
        rows=rows, total=total,
    )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_batch_statement_xlsx(*, customer: str, sheets: list[dict]) -> bytes:
    """跨月批量对账单：每个月一个 Sheet（如 2026年11月 / 2026年12月），同一客户抬头。

    sheets: [{"period": "2026年11月", "supplier": "...", "rows": [...], "total": 0.0}]
    """
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for item in sheets:
        period = str(item.get("period") or "对账单")
        base = _sheet_title(period)
        title = base
        n = 2
        while title in used:
            suffix = f"_{n}"
            title = base[: 31 - len(suffix)] + suffix
            n += 1
        used.add(title)
        ws = wb.create_sheet(title=title)
        _fill_statement_sheet(
            ws,
            customer=customer,
            supplier=str(item.get("supplier") or ""),
            period=period,
            rows=item.get("rows") or [],
            total=float(item.get("total") or 0),
        )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
