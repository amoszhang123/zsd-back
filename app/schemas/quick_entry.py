"""小程序经营管理「拍照识别记账」接口模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class QuickEntryItemOut(BaseModel):
    category: str = "其他"
    spec: str = ""
    quantity: float = 1.0
    unit_price: float = 0.0


class QuickEntryDraftOut(BaseModel):
    """识别后给前端预览填单的草稿。所有字段都可编辑，确认后才真正入账。"""

    doc_type: str                     # vat_special/vat_general/tax_certificate/order/receipt/payroll/other
    doc_type_label: str = ""          # 中文类型名，用于预览顶部展示
    target: Literal["cost", "cash"]   # 成本支出（采购单）/ 费用收支
    confidence: float = 0.0
    # 成本支出（专票/普票）
    invoice_kind: str = ""            # special / general / ''
    invoice_no: str = ""
    supplier: str = ""
    purchase_date: str = ""
    invoice_amount: float = 0.0
    items: list[QuickEntryItemOut] = []
    duplicate_invoice: bool = False
    # 费用收支（网购订单/小票/工资单/完税证明等）
    category: str = ""
    amount: float = 0.0
    entry_date: str = ""
    counterparty: str = ""
    remark: str = ""


class QuickEntryStatusOut(BaseModel):
    enabled: bool = False
    configured: bool = False
    model: str = ""
    reason: str = ""


class InvoiceDuplicateOut(BaseModel):
    invoice_no: str = ""
    exists: bool = False
