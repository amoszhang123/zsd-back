from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Double, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped


class CostRecord(TenantScoped, Base):
    """成本支出记录。

    category 是自由文本：前端提供 刀具/油品/材料/劳保/备品/工具 预设，选「其他」时手输，
    所以后端不做枚举约束，只要求非空。金额不落库，一律按 单价 × 数量 实时算，
    与出货单、报价单的做法一致，避免改价后汇总对不上。

    继承 TenantScoped 是比较晚才补上的（原先只有 Base）：小程序对管理员开放成本管理后，
    测试账号（微信审核用）会直接看到真实工厂支出，而且它新建的记录会混进真实账目。
    补列由 ensure_schema() 完成，存量行默认 0 = 生产域，web 端行为不变。
    """

    __tablename__ = "cost_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(50), index=True)
    spec: Mapped[str] = mapped_column(String(200), default="")
    # 数量用 Double：油品/材料常有 2.5 升、1.5 公斤这类小数；
    # 默认的 Float 是单精度，录 1.2 会被存成 1.2000000476837158
    quantity: Mapped[float] = mapped_column(Double, default=0.0)
    unit_price: Mapped[float] = mapped_column(Double, default=0.0)
    supplier: Mapped[str] = mapped_column(String(200), default="", index=True)
    invoiced: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    remark: Mapped[str] = mapped_column(String(500), default="")
    purchase_date: Mapped[date] = mapped_column(Date, index=True)

    # —— 报销（2026-12 补）——
    # reimbursed：这笔支出是否已经报销过。财务按经办人筛选后逐笔勾销。
    # corporate：对公付款（走公司账户/月结），无需走个人报销流程。
    # 两个标记互斥：对公时 reimbursed 无意义，前端会把「已报销」置灰。
    # 都带 index：报销台账要按「未报销」「对公」筛，全表扫描在几百行就会慢。
    reimbursed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    corporate: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    # 属于哪张采购单。为空 = 改造前录入的单独一笔，列表里当单个物品展示。
    # 明细仍冗余存 supplier / purchase_date：所有筛选、统计、导出都是按明细行算的，
    # 只读批次的话这些 SQL 全部要改，而多存两个字段没有任何行为代价。
    batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    # 经办人 = 录入这条账的人（不是采购人去买的那个"经办"，是系统里的操作人）。
    # 存快照而不是每次 join 员工表：员工离职被删后，历史账上的人名不能跟着消失。
    created_by_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    created_by_name: Mapped[str] = mapped_column(String(50), default="")

    # —— 纳入物料库存（见 routers/materials.py 的 stock-in 接口）——
    # 入库的唯一来源就是这里：一条成本记录最多只能纳入一次，撤销后这三列清空。
    # stocked_qty 单独存而不是直接用 quantity：以后若允许「一条成本只纳一部分」，
    # 库存数量与成本数量就会分叉，提前留一列免得那时改表。
    material_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    stocked_qty: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    stocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class CostBatch(TenantScoped, Base):
    """一张采购单（批次）：一次买多个物品时，单头和发票挂这里，物品明细是 cost_records。

    为什么要有这一层：一张发票可能对应十几个物品，而 cost_invoices 原来挂的是
    单条 cost_record —— 买 10 个物品就要把同一张票传 10 次，或者只挂一条、
    另外 9 条显示"无票"。供应商和购买日期同理，本来是一次采购的属性，却被
    复制了 10 遍。

    历史记录不迁移：batch_id 为空的老数据仍然当"单个物品"展示，
    不动一行数据就没有算错账的风险。
    """

    __tablename__ = "cost_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 形如 CB20261203211605。用人眼能读出日期的格式，比自增 id 好沟通，
    # 也不用额外维护每日序号（并发下自增序号会撞）。
    batch_no: Mapped[str] = mapped_column(String(24), index=True, default="")

    supplier: Mapped[str] = mapped_column(String(200), default="", index=True)
    purchase_date: Mapped[date] = mapped_column(Date, index=True)
    remark: Mapped[str] = mapped_column(String(500), default="")

    # 发票上的金额，仅用于和明细合计对账（差额只提示不阻止：运费、折扣、
    # 分次开票都会造成差异，硬校验会挡住正常录入）。0 = 没填。
    invoice_amount: Mapped[float] = mapped_column(Double, default=0.0)
    invoiced: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    created_by_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    created_by_name: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class CostInvoice(TenantScoped, Base):
    """一张成本记录下的发票图片。

    做成独立表而不是在 cost_records 上挂一列：一笔采购经常是「专票 + 销货清单」
    两张，一张发票也可能对应多笔成本，一列装不下且以后没法加。

    is_test 跟父表一致（也继承 TenantScoped）：直接按 id 删某张票时，
    全局过滤器会自动带上数据域，测试账号不可能删到生产域的票。

    file_path 是相对 uploads 根的路径（invoices/2026/11/<uuid>.jpg），
    不存绝对路径 —— 换机器、换挂载点时库里的数据不用改。
    """

    __tablename__ = "cost_invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 老票挂在单条成本记录上，新票挂在采购单上 —— 两列并存，读的时候按批次优先。
    # 不做数据迁移：老票的 cost_id 仍然有效，迁移反而多一次出错机会。
    cost_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    file_path: Mapped[str] = mapped_column(String(200))
    filename: Mapped[str] = mapped_column(String(200), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    content_type: Mapped[str] = mapped_column(String(50), default="")

    # 是否正式发票（增值税专票/普票）。收据、送货单、小票不算。
    # 默认不是正式票：上传时没明确勾选「正式发票」的，一律按没有正式票处理，
    # 宁可让财务看到「缺正式票」去确认，也不能把收据误当成正式票蒙混过去。
    # 存量数据由 docs/sql/reset-invoice-formal-20261214.sql 一次性清零。
    is_formal: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), index=True
    )

    # 票种：'' 未标注 / 'special' 增值税专用发票 / 'general' 增值税普通发票。
    # 旧版只有 is_formal 布尔；新版保留 is_formal 兼容旧筛选，另记票种供展示与识别。
    invoice_kind: Mapped[str] = mapped_column(
        String(12), default="", server_default=text("''")
    )
    # 发票号码（数电票 20 位等）。只用于展示与重复票提示，不设唯一约束。
    invoice_no: Mapped[str] = mapped_column(
        String(40), default="", server_default=text("''")
    )
    # 开票日期（票面「开票日期」）。与 cost_records.purchase_date（业务/交易日期，
    # 月度成本归集口径）分开：跨月开票时成本按交易日期归属，发票按开票日期核对。
    # 老票没有这个信息，保持 NULL。
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # 谁传的：小程序记工号（可追责），web 端没有登录态只能记 "web"
    source: Mapped[str] = mapped_column(String(10), default="web")
    uploaded_by: Mapped[str] = mapped_column(String(50), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
