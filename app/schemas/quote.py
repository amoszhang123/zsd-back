from datetime import date, datetime

from pydantic import BaseModel, Field


class QuoteItemIn(BaseModel):
    seq: int = 0
    category: str = ""
    material_no: str = ""
    product: str
    model: str = ""
    quantity: int = Field(default=0, ge=0)
    unit: str = ""
    brand: str = ""
    price: float | None = Field(default=None, ge=0)
    delivery: str = ""


class QuoteImport(BaseModel):
    source_file: str = ""
    items: list[QuoteItemIn] = Field(min_length=1)


class MaterialPriceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    aliases: str = ""
    density: float = Field(default=0, ge=0)
    price_per_kg: float = Field(default=0, ge=0, description="材料单价 元/公斤")
    remark: str = ""
    active: bool = True


class MaterialPriceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    aliases: str | None = None
    density: float | None = Field(default=None, ge=0)
    price_per_kg: float | None = Field(default=None, ge=0, description="材料单价 元/公斤")
    remark: str | None = None
    active: bool | None = None


class MaterialPriceOut(BaseModel):
    id: int
    name: str = ""
    aliases: str = ""
    density: float = 0.0
    price_per_kg: float = 0.0
    remark: str = ""
    active: bool = True
    updated_at: datetime | None = None


class MaterialPriceAiIn(BaseModel):
    """AI 询价范围：ids 为空表示所有启用中的材质。"""

    ids: list[int] | None = None


class MaterialPriceAiItem(BaseModel):
    id: int
    name: str = ""
    before: float | None = None
    after: float | None = None
    range_low: float | None = None
    range_high: float | None = None
    confidence: float = 0.0
    basis: str = ""
    applied: bool = False
    reason: str = ""


class MaterialPriceAiOut(BaseModel):
    total: int = 0
    updated: int = 0
    model: str = ""
    market_date: str = ""
    summary: str = ""
    items: list[MaterialPriceAiItem] = []


class QuoteDrawingOut(BaseModel):
    id: int
    quote_id: str = ""
    item_id: int | None = None
    original_name: str = ""
    url: str = ""
    size: int = 0
    drawing_no: str = ""
    part_name: str = ""
    material: str = ""
    weight_value: float | None = None
    weight_unit: str = "g"
    # 零件成品尺寸（mm）
    part_length: float | None = None
    part_width: float | None = None
    part_thickness: float | None = None
    match_by: str = ""
    # pending=后台解析中（含 AI 读图），done=解析完成
    parse_state: str = "done"
    note: str = ""
    created_at: datetime | None = None
    # 按当前材质价格表 + 报价单上浮比例实时算出的展示值
    material_price_id: int | None = None
    material_name: str = ""
    density: float | None = None
    price_per_kg: float | None = None
    weight_kg: float | None = None
    # 原料尺寸（长宽=零件+5；厚度按板厚标准规格向上取最接近档）
    stock_length: float | None = None
    stock_width: float | None = None
    stock_thickness: float | None = None
    stock_weight_kg: float | None = None
    material_cost: float | None = None
    estimated_price: float | None = None
    block_reason: str = ""
    can_apply: bool = False


class QuoteDrawingUpdate(BaseModel):
    item_id: int | None = None
    material: str | None = None
    weight_value: float | None = None
    weight_unit: str | None = None
    drawing_no: str | None = None
    part_name: str | None = None
    # 零件外包络尺寸（mm）；null 表示清空
    part_length: float | None = None
    part_width: float | None = None
    part_thickness: float | None = None


class QuoteApplyIn(BaseModel):
    markup_percent: float = Field(default=5.0, ge=0, le=1000)
    drawing_ids: list[int] | None = None


class QuoteApplyOut(BaseModel):
    applied: int = 0
    total: int = 0
    markup_percent: float = 5.0
    skipped: list[dict] = []
    applied_items: list[int] = []


class QuoteItemUpdate(BaseModel):
    """手填字段：报价单价与交期。传 null 表示清空报价。"""

    price: float | None = Field(default=None, ge=0)
    delivery: str | None = None


class QuoteItemOut(BaseModel):
    id: int
    seq: int = 0
    category: str = ""
    material_no: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    unit: str = ""
    brand: str = ""
    price: float | None = None
    # "" / "ai" / "human" / "material"：前端据此显示来源标记
    price_source: str = ""
    total_price: float | None = None
    # 原料单价/原料总价：按该明细关联图纸的原料尺寸×密度×材料单价算出的原料成本
    # （不含上浮，展示用实时计算，不落库）；原料总价 = 原料单价 × 件数
    raw_material_price: float | None = None
    raw_material_total_price: float | None = None
    delivery: str = ""


class QuoteSummary(BaseModel):
    id: str
    source_file: str = ""
    created_at: datetime
    item_count: int = 0
    priced_count: int = 0
    total_amount: float = 0.0


class QuoteDetail(QuoteSummary):
    material_markup: float = 5.0
    items: list[QuoteItemOut] = []


class QuoteHistoryRow(BaseModel):
    order_id: str
    unit_price: float = 0.0
    accepted_date: date | None = None


class QuoteItemHistory(BaseModel):
    """一条报价明细的历史报价（物料号+品名+规格型号 三项全同、且已确认接单）。"""

    item_id: int
    material_no: str = ""
    product: str = ""
    model: str = ""
    history: list[QuoteHistoryRow] = []


class QuoteAttachmentOut(BaseModel):
    id: int
    quote_id: str = ""
    original_name: str = ""
    url: str = ""
    kind: str = "other"
    size: int = 0
    created_at: datetime | None = None


class QuoteArchiveBinding(BaseModel):
    rel_name: str
    # 仅 PDF：关联的报价明细 id；null 表示暂不关联（解析后可在材料估价里手选）
    item_id: int | None = None
    enabled: bool = True
    override_conflict: bool = False


class QuoteArchiveConfirmIn(BaseModel):
    upload_id: str
    bindings: list[QuoteArchiveBinding] = Field(default_factory=list)
    # 默认不勾选：只追加、同名跳过；勾选才清掉该报价单旧图纸与附件后整体替换
    replace_existing: bool = False


class QuoteArchiveConfirmOut(BaseModel):
    created_drawings: int = 0
    created_attachments: int = 0
    skipped: int = 0
    replaced_drawings: int = 0
    replaced_attachments: int = 0
    warnings: list[str] = Field(default_factory=list)
