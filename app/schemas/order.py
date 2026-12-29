from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class StepSchema(BaseModel):
    key: str
    label: str
    status: str
    operator: str | None = None
    time: date | None = None


class MaterialSchema(BaseModel):
    name: str
    stock: int = 0
    required: int = 0
    status: str = "ready"


class QualityResultSchema(BaseModel):
    stage: str = "quality1"
    pass_count: int = 0
    fail_count: int = 0
    rate: float = 0
    qc_status: str = "pass"
    remark: str = ""


class OrderWorkOrderOut(BaseModel):
    """工单详情「当前流程详情」用：该订单归属的开工单信息。"""

    id: int
    code: str = ""
    status: str = "开工"
    work_date: date
    employees: list[str] = []
    created_at: datetime
    completed_at: datetime | None = None
    completed_qty: int = 0
    quantity: int = 0
    progress_percent: float = 0


class OrderResponse(BaseModel):
    id: str
    order_no: str = ""
    project_no: str = ""
    material_no: str = ""
    customer: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    estimated_hours: float = 0
    # 加工时长（分钟），只在程序阶段填写；None 表示尚未填写
    machining_minutes: float | None = None
    # "" / "ai" / "human"：前端据此显示加工时长的「AI」来源标记
    machining_source: str = ""
    priority: str = "普通"
    order_type: str = "自主"
    # 外协方 / 外协单价（元/件）：半外协、全外协接单时填写
    outsource_vendor: str = ""
    outsource_unit_price: float | None = None
    current_step: int = 0
    status: str = ""
    contract_id: str = ""
    # 所属合同的状态（正常/暂停/取消/结案）。非「正常」时该工单不能接单，前端据此置灰。
    contract_status: str = ""
    # 合同明细序号（合同上的「序号」列）。与订单码标签右上角的数字同源，
    # 同一单命中多条明细时取最小的 seq —— 和标签保持一致
    contract_seq: str = ""
    # 已挂到这张工单的图纸/资料文件数。接单管理据此显示「图纸」下载入口；
    # 0 也允许生成带二维码的 PDF（首页信息页），避免没传资料就没法扫码开工单。
    drawing_count: int = 0
    # 其中能打印的 PDF 图纸数：3D 文件也算 drawing_count，但打印不出东西。
    # 批量打印图纸只认这个值，避免把「只有 STEP」的工单也勾进去。
    drawing_pdf_count: int = 0
    # 这张单是在「历史补偿模式」下绕过终检出的货，详情页据此标「历史补录」
    qc_override_shipped: bool = False
    create_date: date | None = None
    deadline: date | None = None
    steps: list[StepSchema] = []
    materials: list[MaterialSchema] = []
    quality_results: list[QualityResultSchema] = []

    model_config = {"from_attributes": True}


class OrderCreate(BaseModel):
    order_no: str = ""
    project_no: str = ""
    material_no: str = ""
    # 必填且不能是空串。web 与小程序的表单都在前端拦了，但直接调接口能绕过，
    # 而一张没有品名的工单在列表、送货单、扫码解析里全是「—」，等于废数据。
    product: str = Field(min_length=1)
    model: str = ""
    # 不能为负：下游的累计完工数、质检待检数量都拿它当基数，负数会算出负的待检量。
    quantity: int = Field(default=0, ge=0)
    # 不再接受 estimated_hours：预估工时只能由程序阶段填的加工时长算出
    priority: str = "普通"


class OrderUpdate(BaseModel):
    order_no: str | None = None
    project_no: str | None = None
    material_no: str | None = None
    # None 表示「这次不改这个字段」（update_order 用 exclude_unset），
    # 所以约束只在真的传了值时生效：传空串 / 负数一样要被挡下来。
    product: str | None = Field(default=None, min_length=1)
    model: str | None = None
    quantity: int | None = Field(default=None, ge=0)
    # 同上，预估工时不从这里改
    priority: str | None = None
    # 接单类型：接单后仍可在编辑工单里修改；非自主类型必须同时有外协方与外协单价
    order_type: Literal["自主", "全外协", "半外协"] | None = None
    outsource_vendor: str | None = Field(default=None, max_length=200)
    outsource_unit_price: float | None = Field(default=None, ge=0)


class MachiningUpdate(BaseModel):
    """填写加工时长（分钟）。预估工时由后端按 ÷60÷0.8 算出，不接受前端传入。"""

    machining_minutes: float = Field(ge=0, le=10_000_000)


class OrderImportRow(BaseModel):
    material_no: str = ""
    product: str
    model: str = ""
    quantity: int = 0


class BatchConfirmRequest(BaseModel):
    order_ids: list[str] = Field(min_length=1)
    # 整批一个订单类型。目标阶段由类型 + skip_material 共同决定，
    # 见 batch_confirm_target_step。
    order_type: Literal["自主", "全外协", "半外协"] = "自主"
    # 默认 True：跳过备料，工单停在程序阶段（备料标记为已完成）。
    # False：不跳过，停在备料阶段，与单张接单一致。
    # 前端两处（web OrderList / 小程序 orderIntake）都是默认勾选。
    # 注意：备料总开关 MATERIAL_PREP_ENABLED 关闭时本参数不参与判定，一律进程序，
    # 前端也不会再渲染这个勾选框（见 GET /api/orders/flow-config）。
    # 全外协忽略此参数，恒进质检1。
    skip_material: bool = True
    # 半外协 / 全外协必填：外协方、外协单价（元/件）。
    # 接单成功后按「外协单价 × 该工单数量」在费用收支里自动生成「外协」支出。
    outsource_vendor: str = Field(default="", max_length=200)
    outsource_unit_price: float | None = Field(default=None, ge=0)


class BatchConfirmSkipped(BaseModel):
    order_id: str
    reason: str


class BatchConfirmResponse(BaseModel):
    success: bool
    message: str
    target_status: str
    confirmed: list[str] = []
    skipped: list[BatchConfirmSkipped] = []
    missing: list[str] = []


class QuickProductionRequest(BaseModel):
    """快速投产：按合同把「齐备」工单批量推进到「待生产」。"""

    contract_id: str = Field(min_length=1, max_length=40)


class QuickProductionResponse(BaseModel):
    contract_id: str
    target_status: str = "待生产"
    advanced: list[str] = []
    message: str = ""


class UndoConfirmResponse(BaseModel):
    """撤销接单结果：工单退回待确认，并清掉自动生成的外协支出。"""

    message: str
    order: OrderResponse
    deleted_cash_count: int = 0
    deleted_cash_total: float = 0.0


# 单次批量出图上限。和 web 端的 pageSize 上限一致（100），日常合同 20~60 张都在区内；
# 100 张 base64 后约 7MB，一次响应还稳，再多隐藏 iframe 里同时解码就会卡。
LABEL_BATCH_MAX = 100


class OrderLabelRequest(BaseModel):
    order_ids: list[str] = Field(min_length=1, max_length=LABEL_BATCH_MAX)


class OrderLabelPagesOut(BaseModel):
    """80×60 热敏一页一张，前端按页插分页符连着打（与机台/物料的同名结构一致）。"""

    pages: list[str] = []


class DashboardStats(BaseModel):
    today_orders: int = 0
    in_production: int = 0
    today_ship: int = 0
    # 没有任何质检批次时为 None，前端显示「—」，不要用假默认值冒充良品率
    quality_rate: float | None = None
    quality_sample: int = 0
    alert_count: int = 0
    completion_rate: float = 0.0


class DashboardAlert(BaseModel):
    """工作台异常预警条目。

    kind: overdue(超期) / due_soon(临期) / pending_doc(待处理返工维修单) / shortage(缺料)
    level: danger / warning，决定前端配色
    """

    kind: str
    level: str
    title: str
    detail: str = ""
    order_id: str | None = None
    doc_type: str | None = None
    doc_id: int | None = None


class EmployeePerfRow(BaseModel):
    """员工效能看板的一行。

    hours       投产工时 = Σ(订单预估工时 × 该员工参与度)，订单以「质检1首次合格」的月份归属
    order_count 计入工时的订单数
    output_qty  当月完工产出件数（该员工参与的已完工开工单明细合计）
    defect_qty  当月记录的返工件数（返工 + 报废 + 维修，按异常单负责人归属）
    good_rate   良品率 = (产出 − 不良) / 产出，无产出时为 None（前端显示「—」）
    """

    employee_id: str
    employee_name: str = ""
    position: str = ""
    employee_type: str = ""
    status: str = ""
    hours: float = 0.0
    order_count: int = 0
    output_qty: int = 0
    defect_qty: int = 0
    rework_qty: int = 0
    scrap_qty: int = 0
    repair_qty: int = 0
    good_rate: float | None = None
    # 占本月全员投产工时的比例，前端画条形图用
    hours_share: float = 0.0


class EmployeePerfBoard(BaseModel):
    month: str
    rows: list[EmployeePerfRow] = []
    total_hours: float = 0.0
    total_output: int = 0
    total_defect: int = 0
    good_rate: float | None = None
    employee_count: int = 0
    order_count: int = 0
    # 本月质检1合格、但预估工时没填（为 0）的订单数 —— 这些订单对工时贡献为 0，
    # 要在看板上明说，否则用户会以为工时统计少算了。
    missing_hours_orders: int = 0
