"""小程序「生产大盘」响应模型。"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class BoardStatusCount(BaseModel):
    status: str
    count: int


class BoardContractOut(BaseModel):
    id: str
    purchase_no: str = ""
    party_a: str = ""
    signed_at: date | None = None
    order_count: int = 0
    completed_count: int = 0
    # 实际完成度 = 已完成（已完结）订单数 / 订单总数 * 100（四舍五入取整）
    progress: int = 0
    # 未完结订单里最早的交期（用于卡片展示与排序；没有未完结单或都没填交期时为 null）
    earliest_deadline: date | None = None
    # 只列非零状态，按工序顺序排
    status_counts: list[BoardStatusCount] = []
    # 合同内出现过的品名（去重排序），供大盘搜索「产品」用
    products: list[str] = []


class BoardSummaryOut(BaseModel):
    contract_count: int = 0
    order_count: int = 0
    completed_count: int = 0
    progress: int = 0


class BoardOverviewOut(BaseModel):
    summary: BoardSummaryOut
    contracts: list[BoardContractOut] = []


class BoardOrderOut(BaseModel):
    id: str
    order_no: str = ""
    seq: int = 0
    product: str = ""
    model: str = ""
    material_no: str = ""
    quantity: int = 0
    deadline: date | None = None
    # 原状态文案（可能带「已出 x/y」）。展示一律用它，不再做五段归并
    status: str = ""
    # 聚合/筛选用的标准状态键（"待出货（已出 1/2）" → "待出货"）
    status_key: str = ""
    # 订单自身进度：仅「生产中」有值（已完成件数/总数，0-100 取整）；其它状态为 null
    progress: int | None = None
    # 生产中已完成件数（WorkOrderItem.completed_qty 累计），其它状态为 0
    completed_qty: int = 0
    current_step: int = 0


class BoardContractDetailOut(BoardContractOut):
    orders: list[BoardOrderOut] = []
