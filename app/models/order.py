from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import (
    String, Integer, Double, Date, DateTime, Text, ForeignKey, UniqueConstraint,
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
import enum

from app.database import Base, TenantScoped


class StepStatus(str, enum.Enum):
    waiting = "waiting"
    processing = "processing"
    completed = "completed"
    rejected = "rejected"


# 订单类型：接单时选定，接单后不可修改
ORDER_TYPE_SELF = "自主"
ORDER_TYPE_FULL_OUTSOURCE = "全外协"
ORDER_TYPE_HALF_OUTSOURCE = "半外协"
ORDER_TYPES = (ORDER_TYPE_SELF, ORDER_TYPE_FULL_OUTSOURCE, ORDER_TYPE_HALF_OUTSOURCE)


class Order(TenantScoped, Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(50), index=True, default="")
    project_no: Mapped[str] = mapped_column(String(50), index=True, default="")
    material_no: Mapped[str] = mapped_column(String(50), default="")
    customer: Mapped[str] = mapped_column(String(100), default="")
    product: Mapped[str] = mapped_column(String(200), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    estimated_hours: Mapped[float] = mapped_column(Double, default=0)
    # 加工时长（分钟），只在「程序」阶段填写；NULL 表示尚未填写（与填 0 区分）
    machining_minutes: Mapped[float | None] = mapped_column(Double, nullable=True)
    # 加工时长来源："" 未标注（历史数据）、"ai" AI 出程序写入、"human" 人工填写/修改
    machining_source: Mapped[str] = mapped_column(String(10), default="")
    priority: Mapped[str] = mapped_column(String(10), default="普通")
    order_type: Mapped[str] = mapped_column(
        String(20), default=ORDER_TYPE_SELF, index=True
    )
    # 外协信息：半外协 / 全外协批量接单时必填，接单成功按「外协单价 × 数量」
    # 在费用收支（cash_entries）里自动记一笔「外协」支出。
    outsource_vendor: Mapped[str] = mapped_column(String(200), default="")
    outsource_unit_price: Mapped[float | None] = mapped_column(Double, nullable=True)
    current_step: Mapped[int] = mapped_column(Integer, default=0)
    create_date: Mapped[date] = mapped_column(Date, default=datetime.now)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    # 全量出货时间（累计出货数量 ≥ 工单数量）。NULL = 还没出完。
    # 流水线只有 8 步（step7 就是出货），没有"完结"这一步，所以完结只能靠这个时间戳表达；
    # 部分出货不算完结，订单不会因为"出过一张送货单"就从待出货里消失。
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    steps: Mapped[list["OrderStep"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    materials: Mapped[list["OrderMaterial"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    quality_results: Mapped[list["QualityResult"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )


STEP_KEYS = ["order", "material", "program", "production", "quality1", "surface", "quality2", "shipping"]
STEP_LABELS = ["接单", "备料", "程序", "投产", "质检1", "表处", "质检2", "出货"]
ORDER_STATUS_LABELS = ["待确认", "备料中", "齐备", "待生产", "质检中", "表处中", "终检中", "待出货"]
# 生产阶段(step 3)有两个显示状态：
#   待生产 = ORDER_STATUS_LABELS[3]，接单后的默认状态
#   生产中 = 有员工的开工单包含该订单，且那张开工单尚未完工
# 「生产中」不落库，由开工单实时判定 —— 否则开工、完工、返工退回三处
# 都得记得同步它，漏一处状态就说谎。
ORDER_STATUS_WAITING_PRODUCTION = "待生产"
ORDER_STATUS_IN_PRODUCTION = "生产中"
# 已完结 = 累计出货数量已够数（orders.fulfilled_at 非空）。出货阶段里它是
# 「待出货」之后的第三个说法，只有它才算这张单真的做完了。
ORDER_STATUS_FULFILLED = "已完结"

# 投产阶段的下标：开工只能选处于该阶段的订单，质检打回也退回到这里
PRODUCTION_STEP = STEP_KEYS.index("production")
# 各质检阶段下标：完工推进到质检1，每阶段判定合格后推进到下一阶段
QUALITY1_STEP = STEP_KEYS.index("quality1")
SURFACE_STEP = STEP_KEYS.index("surface")
QUALITY2_STEP = STEP_KEYS.index("quality2")
SHIPPING_STEP = STEP_KEYS.index("shipping")
# 程序阶段下标：只有这一步能填加工时长
PROGRAM_STEP = STEP_KEYS.index("program")
# 备料阶段下标：批量接单不跳过备料时停在这里（与单张接单 confirm_order 一致）
MATERIAL_STEP = STEP_KEYS.index("material")

# 预估工时 × 80% = 加工时长，80% 是加工占整个工时的比例。
# 加工时长单位是分钟、estimated_hours 单位是小时，所以还要除以 60：
#   estimated_hours = machining_minutes ÷ 60 ÷ 0.8 = machining_minutes ÷ 48
MACHINING_RATIO = 0.8
MINUTES_PER_HOUR = 60
_HOURS_DIVISOR = Decimal(str(MINUTES_PER_HOUR)) * Decimal(str(MACHINING_RATIO))
_HOURS_QUANTUM = Decimal("0.01")


def hours_from_machining_minutes(minutes: float) -> float:
    """加工时长（分钟）→ 预估工时（小时），四舍五入保留 2 位小数。

    这里必须用 Decimal + ROUND_HALF_UP，不能用内置 round()：round() 是银行家舍入，
    6 分钟 = 0.125 小时会被舍成 0.12，而前端预览用 JS 的 Math.round 算出 0.13，
    两边对不上，用户看到的预览就和实际存进去的值不一致。
    """
    hours = Decimal(str(minutes)) / _HOURS_DIVISOR
    return float(hours.quantize(_HOURS_QUANTUM, rounding=ROUND_HALF_UP))


# 备料环节总开关。
#
# False = 现阶段不需要备料：接单（单张 / 批量）后一律直接进「程序」阶段，
#         备料节点标记为已完成。备料管理菜单保留但只显示空状态提示，
#         「一键领料」接口与页面都还在，恢复后立即可用。
# True  = 恢复「接单 → 备料 → 程序」老流程。
#
# 这是唯一开关：单张接单、批量接单都读它；web 端通过 GET /api/orders/flow-config
# 拿到同一份值来决定界面（勾选框显示与否、提示文案），所以恢复备料只需要把这里
# 改回 True，前端零改动。
MATERIAL_PREP_ENABLED = False


def confirm_target_step() -> int:
    """单张接单后工单落到的阶段。

    历史行为是恒进备料(step 1)，不按订单类型分流（全外协走厂内流程的兜底）；
    总开关关闭时直接进程序(step 2)，语义仍是「备料已完成」。
    """
    return MATERIAL_STEP if MATERIAL_PREP_ENABLED else PROGRAM_STEP


def batch_confirm_target_step(order_type: str, skip_material: bool = True) -> int:
    """批量接单后工单落到的阶段。

    全外协不在厂内生产，恒进质检1，skip_material 对它无效。

    自主 / 半外协：
      总开关关闭         → 恒进程序阶段，skip_material 不再生效（前端也不再给这个勾选框）；
      跳过备料（默认勾选）→ 停在程序阶段，备料标记为已完成，等编程人员填加工时长；
      不跳过备料          → 停在备料阶段，与单张接单一致，领料后再往下流转。
    """
    if order_type == ORDER_TYPE_FULL_OUTSOURCE:
        return QUALITY1_STEP
    if not MATERIAL_PREP_ENABLED:
        return PROGRAM_STEP
    return PROGRAM_STEP if skip_material else MATERIAL_STEP


def resolve_order_status(order: "Order", in_production_ids: set[str] | None = None) -> str:
    """工单显示状态。

    只有生产阶段(step 3)需要细分：被未完工的开工单包含 → 生产中，否则 → 待生产。
    in_production_ids 由 app.models.production.in_production_order_ids 批量算出，
    调用方一次查询、整批复用，不要逐条查。
    """
    if order.current_step == PRODUCTION_STEP and order.id in (in_production_ids or set()):
        return ORDER_STATUS_IN_PRODUCTION
    return ORDER_STATUS_LABELS[order.current_step]


class OrderStep(TenantScoped, Base):
    __tablename__ = "order_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    step_key: Mapped[str] = mapped_column(String(20))
    step_label: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="waiting")
    operator: Mapped[str | None] = mapped_column(String(50), nullable=True)
    time: Mapped[date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    order: Mapped["Order"] = relationship(back_populates="steps")


class OrderMaterial(TenantScoped, Base):
    __tablename__ = "order_materials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    stock: Mapped[int] = mapped_column(Integer, default=0)
    required: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ready")

    order: Mapped["Order"] = relationship(back_populates="materials")


class QualityResult(TenantScoped, Base):
    """质检结果。stage 区分首检(quality1)与终检(quality2)，同一订单每阶段各一行。"""

    __tablename__ = "quality_results"
    __table_args__ = (
        UniqueConstraint("order_id", "stage", name="uq_quality_result_order_stage"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    stage: Mapped[str] = mapped_column(String(20), default="quality1")
    pass_count: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    rate: Mapped[float] = mapped_column(Double, default=0)
    qc_status: Mapped[str] = mapped_column(String(20), default="pass")
    remark: Mapped[str] = mapped_column(String(500), default="")

    order: Mapped["Order"] = relationship(back_populates="quality_results")
