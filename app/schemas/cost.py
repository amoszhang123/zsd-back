from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

# 前端预设类别；选「其他」时由用户手输，故后端不强制校验取值范围
PRESET_CATEGORIES = ["刀具", "油品", "材料", "劳保", "备品", "工具", "其他"]


def _clean_category(value: str) -> str:
    # 必须去空格：否则「刀具」和「刀具 」会被按类别统计当成两类
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("类别不能为空")
    return cleaned


class CostRecordIn(BaseModel):
    category: str = Field(max_length=50)
    spec: str = Field(default="", max_length=200)
    quantity: float = Field(gt=0)
    unit_price: float = Field(ge=0)
    supplier: str = Field(default="", max_length=200)
    invoiced: bool = False
    # 报销：reimbursed=已报销；corporate=对公付款（无需个人报销）。
    # 对公时后端把 reimbursed 强制为 False，避免出现「对公又已报销」的矛盾状态。
    reimbursed: bool = False
    corporate: bool = False
    remark: str = Field(default="", max_length=500)
    purchase_date: date

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        return _clean_category(v)

    @field_validator("spec", "supplier", "remark")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()


class CostRecordUpdate(BaseModel):
    """全部可选，未传的字段保持原值（用 exclude_unset 区分「没传」和「传了空」）。"""

    category: str | None = Field(default=None, max_length=50)
    spec: str | None = Field(default=None, max_length=200)
    quantity: float | None = Field(default=None, gt=0)
    unit_price: float | None = Field(default=None, ge=0)
    supplier: str | None = Field(default=None, max_length=200)
    invoiced: bool | None = None
    reimbursed: bool | None = None
    corporate: bool | None = None
    remark: str | None = Field(default=None, max_length=500)
    purchase_date: date | None = None

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str | None) -> str | None:
        return None if v is None else _clean_category(v)

    @field_validator("spec", "supplier", "remark")
    @classmethod
    def strip_text(cls, v: str | None) -> str | None:
        return None if v is None else v.strip()


class CostInvoiceOut(BaseModel):
    """一张发票图。url 直接给前端当 <img src>，同源、不用再拼前缀。"""

    id: int
    filename: str = ""
    size: int = 0
    content_type: str = ""
    url: str = ""
    source: str = ""
    uploaded_by: str = ""
    # 正式发票（增值税专票/普票）。false = 收据/送货单/小票，财务不认账的那种。
    # 「无正式票」筛选现在是「没有任何一张正式发票」。
    is_formal: bool = False
    # 票种：'' 未标注 / special 专票 / general 普票；invoice_no 发票号码
    invoice_kind: str = ""
    invoice_no: str = ""
    # 开票日期（票面日期）；老票或未填为空。与 purchase_date（业务/交易日期）分开
    invoice_date: date | None = None
    created_at: datetime


class CostInvoiceUpdate(BaseModel):
    """给已上传的票改「正式 / 非正式」。传错标记时不用删了重传。"""

    is_formal: bool


class CostReimburseIn(BaseModel):
    """批量报销：一次把一批「待报销 + 有正式票」的支出标记为已报销。"""

    ids: list[int] = Field(min_length=1)


class CostReimburseOut(BaseModel):
    updated: int = 0
    skipped: int = 0
    total: float = 0
    warnings: list[str] = []


class CostRecordOut(BaseModel):
    id: int
    # 所属采购单。为空 = 改造前录入的单独一笔（列表里当单个物品展示）
    batch_id: int | None = None
    batch_no: str = ""
    batch_invoice_amount: float = 0
    # 经办人（录入人）。历史记录可能为空 —— 这两列是后加的，老账没法准确补
    created_by_id: str = ""
    created_by_name: str = ""
    category: str
    spec: str = ""
    quantity: float = 0.0
    unit_price: float = 0.0
    amount: float = 0.0
    supplier: str = ""
    invoiced: bool = False
    # 报销状态。corporate=true 时无需报销，reimbursed 固定 false。
    reimbursed: bool = False
    corporate: bool = False
    remark: str = ""
    purchase_date: date
    # 纳入库存后的回填：material_id 为空 = 还没入库
    material_id: int | None = None
    material_code: str = ""
    material_name: str = ""
    stocked_qty: float | None = None
    stocked_at: datetime | None = None
    # 发票图（0~9 张）。invoice_missing 由后端算好，前端不用重复判断：
    # 「已开票」但没有一张图 = 纸质票还没拍，正是「后补」要找的那批。
    invoices: list[CostInvoiceOut] = []
    invoice_missing: bool = False
    created_at: datetime
    updated_at: datetime


class CostBatchIn(BaseModel):
    """建一张采购单：单头 + 若干物品明细。"""

    supplier: str = Field(default="", max_length=200)
    purchase_date: date
    remark: str = Field(default="", max_length=500)
    # 发票上的金额，仅用于对账提示；0 = 没填
    invoice_amount: float = Field(default=0, ge=0)
    items: list[CostRecordIn] = Field(min_length=1)


class CostBatchOut(BaseModel):
    """一张采购单。items 单独由明细接口给，这里只带单头、汇总和发票。"""

    id: int
    batch_no: str
    supplier: str = ""
    purchase_date: date
    remark: str = ""
    invoice_amount: float = 0
    total_amount: float = 0
    item_count: int = 0
    created_by_id: str = ""
    created_by_name: str = ""
    invoices: list[CostInvoiceOut] = []


class CostBillItemDraft(BaseModel):
    """手写账单识别出来的一行物品（对应新增采购单的一行明细）。"""

    category: str = "其他"
    spec: str = ""
    quantity: float = 1.0
    unit_price: float = 0.0
    amount: float = 0.0


class CostBillDraftOut(BaseModel):
    """手写账单（送货单/收据/小票）识别草稿，供新增采购单表单回填。

    只做字段提取、不落库不记账；用户确认（修改）后仍走 POST /api/costs/batches。
    """

    supplier: str = ""
    # 单据日期 YYYY-MM-DD；识别不到为空字符串，由前端保留默认日期
    purchase_date: str = ""
    doc_no: str = ""
    items: list[CostBillItemDraft] = []
    # 票面合计 / 合计金额（小写），用于与明细合计对账
    total_amount: float | None = None
    remark: str = ""
    confidence: float = 0
    # 模型主动标出的不确定/提醒项（如「数量字迹像 8，请核对」）
    notes: list[str] = []
    model: str = ""


class CostBillOcrStatusOut(BaseModel):
    enabled: bool = False
    model: str = ""
    reason: str = ""


# ==================== 服务端筛选 / 分组分页 / 统计（P0 性能改造） ====================
# 前端原来的显示单位是「组」：一张采购单（含所有物品明细）或一条散单。
# 服务端按同样的组分页，返回的字段名刻意与前端 allGroups 的结构对齐，
# web 的 snake→camel 拦截器、小程序直接读 snake 都能不改模板。

class CostCursor(BaseModel):
    before_date: date
    before_key: int


class CostGroupOut(BaseModel):
    key: str                       # 'b<batchId>' 或 'r<recordId>'
    batch: CostBatchOut | None = None
    rows: list[CostRecordOut] = []
    total: float = 0
    mismatch: bool = False


class CostGroupsOut(BaseModel):
    groups: list[CostGroupOut] = []
    next_cursor: CostCursor | None = None
    has_more: bool = False
    total_groups: int = 0
    total_rows: int = 0            # 当前筛选命中的明细行数（统计/导出口径）


class CostCategoryStat(BaseModel):
    category: str
    amount: float = 0
    percent: float = 0


class CostStatsOut(BaseModel):
    month_amount: float = 0
    month_count: int = 0
    all_amount: float = 0
    all_count: int = 0
    filtered_amount: float = 0
    filtered_count: int = 0
    total_groups: int = 0
    category_stats: list[CostCategoryStat] = []
    missing_count: int = 0
    category_options: list[str] = []
    operator_options: list[str] = []


class CostReimbursePreviewOut(BaseModel):
    by: str = ""
    rows: list[CostRecordOut] = []
    total: float = 0
    count: int = 0
    operator_options: list[str] = []
