"""小程序「财务管理」接口模型（仅管理身份可访问）。"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class FinanceCategoryStat(BaseModel):
    category: str = ""
    amount: float = 0.0
    percent: float = 0.0


class FinancePartyStat(BaseModel):
    name: str = ""
    count: int = 0
    amount: float = 0.0


class FinanceOverviewOut(BaseModel):
    month: str = ""
    # 收入（按收入所属月份）
    revenue_amount: float = 0.0
    revenue_count: int = 0
    # 成本支出（按交易/购买日期）
    cost_amount: float = 0.0
    cost_count: int = 0
    # 费用收支（按发生日期）
    expense_amount: float = 0.0
    expense_count: int = 0
    other_income_amount: float = 0.0
    other_income_count: int = 0
    # 订单收入 + 费用收入 - 成本支出 - 费用支出
    balance_amount: float = 0.0
    # 待办
    pending_revenue_amount: float = 0.0
    pending_revenue_count: int = 0
    outstanding_amount: float = 0.0
    outstanding_count: int = 0
    missing_invoice_count: int = 0
    pending_reimburse_amount: float = 0.0
    pending_reimburse_count: int = 0
    # 分类分布（当月）
    cost_categories: list[FinanceCategoryStat] = []
    expense_categories: list[FinanceCategoryStat] = []
    # 对账归集（当月成本）
    by_operator: list[FinancePartyStat] = []
    by_supplier: list[FinancePartyStat] = []


class FinanceInvoiceOut(BaseModel):
    id: int
    cost_id: int = 0
    batch_id: int | None = None
    batch_no: str = ""
    filename: str = ""
    url: str = ""
    content_type: str = ""
    is_formal: bool = False
    invoice_kind: str = ""
    invoice_no: str = ""
    invoice_date: date | None = None
    source: str = ""
    uploaded_by: str = ""
    created_at: datetime
    # 归属业务上下文（采购单或单条成本记录）
    amount: float = 0.0
    supplier: str = ""
    purchase_date: date | None = None
    operator: str = ""
    category: str = ""
    spec: str = ""
    item_count: int = 0


class FinanceInvoiceListOut(BaseModel):
    rows: list[FinanceInvoiceOut] = []
    total: int = 0
    page: int = 1
    page_size: int = 20
    has_more: bool = False


class FinanceInvoiceUpdate(BaseModel):
    is_formal: bool | None = None
    invoice_kind: str | None = None
    invoice_no: str | None = Field(default=None, max_length=40)
    invoice_date: str | None = None
