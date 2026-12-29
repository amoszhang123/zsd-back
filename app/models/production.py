from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.database import Base, TenantScoped, scoped


# 员工属性（用工形式）：直属 / 外包。新建时默认直属，
# 外包需要显式选择 —— 存量员工也都按直属落库，见
# migrations/20261009_employees_employee_type.sql。
EMPLOYEE_TYPE_DIRECT = "直属员工"
EMPLOYEE_TYPE_OUTSOURCED = "外包员工"
EMPLOYEE_TYPES = (EMPLOYEE_TYPE_DIRECT, EMPLOYEE_TYPE_OUTSOURCED)

# 岗位。以下四个岗位参与代码判定：
#   编程   → 小程序「我的订单」看待编程订单，可填程序时间
#   质检   → 小程序「我的订单」看待质检订单，可做质检判定
#   管理员 → 小程序解锁「报价管理」模块（报价单 + 合同全是商务数据）
# 操作工 / 编程 / 质检三个岗位共用小程序「快捷扫码」模块：扫订单码后按岗位分流
# （操作工加进开工单、编程跳程序时间、质检跳质检判定）。
POSITION_OPERATOR = "操作工"
POSITION_PROGRAMMER = "编程"
POSITION_QC = "质检"
POSITION_ADMIN = "管理员"
# 超级管理员：继承管理员的全部数据权限，另外多一项「操作记录」（审计日志）的查看权。
# 之所以单列一个岗位而不是给管理员加个布尔标记：权限是按「工种」配置的，
# 用布尔标记会让权限矩阵多一个维度，而且 web 账号绑定的是工种，天然就能区分。
POSITION_SUPER_ADMIN = "超级管理员"

# 「管理员级」岗位。凡是要判断「这个职位能不能看全厂数据 / 操作开工单」的地方，
# 都应该用这个元组而不是单独比 POSITION_ADMIN —— 否则新增一个更高权限的岗位时，
# 得把散落在各处的 15 个判断挨个找一遍，漏一个就是权限错配。
ADMIN_POSITIONS = (POSITION_ADMIN, POSITION_SUPER_ADMIN)


class Employee(TenantScoped, Base):
    __tablename__ = "employees"

    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    gender: Mapped[str] = mapped_column(String(4), default="男")
    id_card: Mapped[str] = mapped_column(String(18), default="")
    phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="在职")
    position: Mapped[str] = mapped_column(String(20), default="操作工")
    employee_type: Mapped[str] = mapped_column(String(10), default=EMPLOYEE_TYPE_DIRECT)
    # —— 班次覆盖（考勤用）——
    # 空字符串 / -1 表示「跟在职全厂设置走」：只有保洁、门卫这类和车间不同点的人
    # 才需要单独填，其余人留空。存字符串而非 Time：MySQL 的 TIME 列在跨库同步时
    # 时区处理很烦，而这里只需要 "HH:MM" 给人看和拼日期。
    work_start: Mapped[str] = mapped_column(String(5), default="")
    work_end: Mapped[str] = mapped_column(String(5), default="")
    rest_minutes: Mapped[int] = mapped_column(Integer, default=-1)

    # ---- web 后台登录（默认谁都不能登，由超管逐个授权）----
    # 用手机号 + 密码登录，与 .env 里的 WEB_USERS 并存。
    # 空串 = 没有后台权限，这是默认值：新员工不该因为"是管理员工种"就自动能进后台。
    web_password: Mapped[str] = mapped_column(String(200), default="")
    # 超管标记：独立于 position。
    # 不能直接把人岗位改成「超级管理员」—— position 只有一个值，改了工种就丢了
    # 小程序里操作工/质检该有的权限。这是个叠加的授权，不是身份替换。
    is_super_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # ---- 小程序 openid 静默登录 ----
    # 员工在微信里用「手机号快捷登录」成功后写入自己的 openid；之后 token 过期时
    # 小程序调 wx.login 拿 code，后端换到 openid 命中这一列即可静默签发会话，
    # 不用每天再点一次手机号授权。一个 openid 只挂在一个人身上：同一微信换绑
    # 到别的员工时会先把旧员工上的清掉；「退出登录」也会清空这一列。
    wx_openid: Mapped[str] = mapped_column(String(64), default="", index=True)


class MpSession(Base):
    """小程序登录会话（token 落库）。

    以前小程序 token 和 web 共用容器里 /tmp/zsd_tokens.json：有效期写死 24 小时，
    而且每次重建容器 /tmp 就清空，全员被踢回登录页。现在单独落表：
      * 30 天滑动有效期：每次请求检查，剩余不足 29 天时续到 now+30 天；
      * 重建容器/部署不丢；退出登录可按当前 token 精确吊销；
      * 显式带 is_test（不继承 TenantScoped）：会话校验发生在数据域判定之前，
        不能让全局 is_test 过滤器把自己的会话行过滤掉。
    """

    __tablename__ = "mp_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    employee_id: Mapped[str] = mapped_column(String(10), default="", index=True)
    phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    name: Mapped[str] = mapped_column(String(50), default="")
    # 签发/绑定时用的微信 openid（无则空串）：退出登录只解除这一个微信的绑定
    openid: Mapped[str] = mapped_column(String(64), default="")
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_used_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)


class Machine(TenantScoped, Base):
    """加工机台。

    id 由系统生成（MC0001 递增），不再由人填 —— 机台上贴的静态二维码里装的就是
    这一串，改号就等于换码，所以编号只读。停用的机台扫不进、web 也选不到，
    但不做硬删除：历史开工单的订单行还指着它。
    """

    __tablename__ = "machines"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(50), default="")
    model: Mapped[str] = mapped_column(String(50), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class WorkOrder(TenantScoped, Base):
    """开工单（派工单）：可含多名负责员工、多个订单。

    同一名员工名下同时只能有一张**未完工**的开工单（必须完工结单才能开下一张），
    但一天开几张不限 —— 原先的「一人一天一张」已放开，
    见 migrations/20261008_drop_employee_work_date_unique.sql。
    """

    __tablename__ = "work_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 工单号：14 位「开单日期时间戳」，如 20261110151301 = 2026-11-10 15:13:01。
    # 建单时由 app/work_order_code.py 生成并落库，历史行由启动时的回填补齐。
    # 界面上一律显示它；id 只对内（URL 参数、外键），因为自增 id 会断号，当单号用不了。
    # 长度留 20 是给「同秒 +n 秒」和以后可能的前缀留余量。
    code: Mapped[str] = mapped_column(String(20), default="")
    work_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(10), default="开工", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    employees: Mapped[list["WorkOrderEmployee"]] = relationship(
        back_populates="work_order", cascade="all, delete-orphan"
    )
    items: Mapped[list["WorkOrderItem"]] = relationship(
        back_populates="work_order", cascade="all, delete-orphan"
    )


class WorkOrderEmployee(TenantScoped, Base):
    __tablename__ = "work_order_employees"
    __table_args__ = (
        UniqueConstraint("work_order_id", "employee_id", name="uq_work_order_employee"),
        # work_date 冗余自父表，只用于按日期查询。
        # 这里原先还有 UNIQUE(employee_id, work_date) 硬保证「一人一天一张」，
        # 该规则已放开（改为「名下没有未完工的单就能再开」，由应用层保证），
        # 约束也随之删除，见 migrations/20261008_drop_employee_work_date_unique.sql。
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_order_id: Mapped[int] = mapped_column(Integer, ForeignKey("work_orders.id"))
    # 普通索引，外键 employee_id → employees.id 要靠它支撑。
    # 原先这个活是 UNIQUE(employee_id, work_date) 顶着的，那条约束已删除
    # （一人一天可开多张），所以必须显式补一个，否则 DROP INDEX 会报 1553。
    employee_id: Mapped[str] = mapped_column(
        String(10), ForeignKey("employees.id"), index=True
    )
    work_date: Mapped[date] = mapped_column(Date)

    work_order: Mapped["WorkOrder"] = relationship(back_populates="employees")
    employee: Mapped["Employee"] = relationship()


class WorkOrderItem(TenantScoped, Base):
    __tablename__ = "work_order_items"
    __table_args__ = (UniqueConstraint("work_order_id", "order_id", name="uq_work_order_order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_order_id: Mapped[int] = mapped_column(Integer, ForeignKey("work_orders.id"))
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    # 加工机台挂在订单行，而不是开工单单头：一张单可能同时做几个订单，
    # 人可能在 A 台做甲、B 台做乙。为空 = 走老链路（直接扫订单码开工）没关联机台。
    machine_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("machines.id"), nullable=True, index=True
    )
    completed_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)

    work_order: Mapped["WorkOrder"] = relationship(back_populates="items")
    order: Mapped["Order"] = relationship()
    machine: Mapped["Machine | None"] = relationship()


class OrderContribution(TenantScoped, Base):
    """订单参与度：一个订单由多名员工分多个开工单接力完成时，记录各自占比。

    由把订单做到全量完成的那名员工在完工时统一填写，合计必须为 100%。
    只在全量完成那一刻写一次，因此 (order_id, employee_id) 唯一。
    """

    __tablename__ = "order_contributions"
    __table_args__ = (
        UniqueConstraint("order_id", "employee_id", name="uq_order_contribution"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String(20), ForeignKey("employees.id"), index=True)
    percent: Mapped[int] = mapped_column(Integer, default=0)
    # 谁在哪张开工单上填的，便于事后追溯
    work_order_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("work_orders.id"), nullable=True
    )
    filled_by: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    order: Mapped["Order"] = relationship()
    employee: Mapped["Employee"] = relationship()


class OrderProgrammer(TenantScoped, Base):
    """订单 ↔ 编程人。

    一张订单可能被多名编程员工先后接手（改刀路、补工序、返工重编），所以用关联表
    而不是在 orders 上放一个 programmer_id —— 那样换人接手就会把前一个人抹掉。

    谁保存过程序时间（orders.machining_minutes），就在这里记一行，
    小程序「我的订单」里「我参与的已编程订单」靠它查。
    """

    __tablename__ = "order_programmers"
    __table_args__ = (
        UniqueConstraint("order_id", "employee_id", name="uq_order_programmer"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(20), ForeignKey("orders.id"), index=True)
    employee_id: Mapped[str] = mapped_column(String(20), ForeignKey("employees.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    order: Mapped["Order"] = relationship()
    employee: Mapped["Employee"] = relationship()


from app.models.order import Order  # noqa: E402

# 开工单状态只有这两个取值（见 app/routers/production.py 的 start_work / complete_work）
WORK_ORDER_STATUS_OPEN = "开工"
WORK_ORDER_STATUS_DONE = "完工"


def in_production_order_ids(db: Session, order_ids: list[str] | None = None) -> set[str]:
    """处于「生产中」的工单 id 集合。

    满足任一条件即算生产中：
      1. 被某张**未完工**的开工单包含；
      2. 已有完成进度（任一开工单明细 completed_qty > 0）—— 即使那张开工单已完工，
         只要订单还在投产阶段且做过一部分（或做到全量但还未流到质检），也算生产中，
         不能因为开工单结单就退回「待生产」。

    返工/维修退回投产阶段但历史没有任何完成数的单，仍显示「待生产」。
    order_ids 传 None 表示不限范围（整库）；传空列表直接返回空集，避免 IN ()。
    """
    if order_ids is not None and not order_ids:
        return set()
    open_query = (
        db.query(WorkOrderItem.order_id)
        .join(WorkOrder, WorkOrder.id == WorkOrderItem.work_order_id)
        .filter(
            WorkOrder.status != WORK_ORDER_STATUS_DONE,
            scoped(db, WorkOrderItem),
            scoped(db, WorkOrder),
        )
    )
    progress_query = db.query(WorkOrderItem.order_id).filter(
        WorkOrderItem.completed_qty.isnot(None),
        WorkOrderItem.completed_qty > 0,
        scoped(db, WorkOrderItem),
    )
    if order_ids is not None:
        open_query = open_query.filter(WorkOrderItem.order_id.in_(order_ids))
        progress_query = progress_query.filter(WorkOrderItem.order_id.in_(order_ids))
    return {row[0] for row in open_query.all()} | {row[0] for row in progress_query.all()}
