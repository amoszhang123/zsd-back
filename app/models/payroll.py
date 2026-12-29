"""工资：岗位工资模板、员工工资档案、月度工资表快照。

口径（与产品确认过）：
  * 每个岗位配一套工资构成模板；员工档案未手改的项跟随岗位模板，手改过的项保留。
  * 上班时间按当月开工日期（work_date）所在月份的已完工开工单分摊：
      每行工时 = 订单预估工时 × 本行完工数 ÷ 订单数量
    再按订单参与度（OrderContribution）分给员工；没有参与度记录时由该开工单负责人均分。
  * 全勤奖：当月无缺勤/迟到/早退/缺卡，且无扣薪假才发；不全勤时全勤奖列留应得金额，
    请假扣全勤列填同额（公式里 +全勤 −请假扣全勤 抵消），最终都能手改。
  * 月度工资表是快照，手改字段记录在 manual_fields，重新计算只刷新自动字段。
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped

PAY_MODE_MONTHLY = "monthly"
PAY_MODE_HOURLY = "hourly"
PAY_MODE_FIXED = "fixed"
PAY_MODES = (PAY_MODE_MONTHLY, PAY_MODE_HOURLY, PAY_MODE_FIXED)
PAY_MODE_LABELS = {
    PAY_MODE_MONTHLY: "月薪制",
    PAY_MODE_HOURLY: "时薪制",
    PAY_MODE_FIXED: "固定实发",
}

EMPLOYMENT_TYPE_FORMAL = "正式工"
EMPLOYMENT_TYPE_TEMP = "临时工"
EMPLOYMENT_TYPES = (EMPLOYMENT_TYPE_FORMAL, EMPLOYMENT_TYPE_TEMP)

SOCIAL_PAY = "交"
SOCIAL_STOP = "停"
SOCIAL_STATUSES = (SOCIAL_PAY, SOCIAL_STOP)

SHEET_STATUS_DRAFT = "draft"
SHEET_STATUS_LOCKED = "locked"


class SalarySettings(TenantScoped, Base):
    """工资全局设置（每个数据域一行）：月标准工时，默认 260。"""

    __tablename__ = "salary_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    standard_hours: Mapped[float] = mapped_column(Double, default=260.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class SalaryTemplate(TenantScoped, Base):
    """岗位工资构成模板。岗位名与 employees.position 对齐（自由文本）。"""

    __tablename__ = "salary_templates"
    __table_args__ = (
        UniqueConstraint("position", "is_test", name="uq_salary_template_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    position: Mapped[str] = mapped_column(String(20), index=True)

    pay_mode: Mapped[str] = mapped_column(String(16), default=PAY_MODE_MONTHLY)
    hourly_rate: Mapped[float] = mapped_column(Double, default=0.0)
    fixed_amount: Mapped[float] = mapped_column(Double, default=0.0)
    base_salary: Mapped[float] = mapped_column(Double, default=0.0)
    full_attendance: Mapped[float] = mapped_column(Double, default=0.0)
    performance: Mapped[float] = mapped_column(Double, default=0.0)
    social_security: Mapped[float] = mapped_column(Double, default=0.0)
    rent: Mapped[float] = mapped_column(Double, default=0.0)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class EmployeeSalaryProfile(TenantScoped, Base):
    """员工工资档案。

    金额列/计薪方式可空：空 = 跟随岗位模板（模板改动自动生效）；
    填了数字/值 = 覆盖模板（手改项，模板改动不覆盖）。
    """

    __tablename__ = "employee_salary_profiles"
    __table_args__ = (
        UniqueConstraint("employee_id", "is_test", name="uq_salary_profile_employee"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(String(10), index=True)

    employment_type: Mapped[str] = mapped_column(
        String(10), default=EMPLOYMENT_TYPE_FORMAL
    )
    social_status: Mapped[str] = mapped_column(String(4), default=SOCIAL_PAY)

    pay_mode: Mapped[str | None] = mapped_column(String(16), nullable=True, default=None)
    hourly_rate: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    fixed_amount: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    base_salary: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    full_attendance: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    performance: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    social_security: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)
    rent: Mapped[float | None] = mapped_column(Double, nullable=True, default=None)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class PayrollSheet(TenantScoped, Base):
    """月度工资表（快照）。每月一张，支持草稿编辑、重新计算、月结锁定。"""

    __tablename__ = "payroll_sheets"
    __table_args__ = (
        UniqueConstraint("month", "is_test", name="uq_payroll_sheet_month"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    month: Mapped[str] = mapped_column(String(7), index=True)
    status: Mapped[str] = mapped_column(String(10), default=SHEET_STATUS_DRAFT)
    # 生成/重算时的月标准工时快照，避免后面改设置把历史工资表算变形
    standard_hours: Mapped[float] = mapped_column(Double, default=260.0)

    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    locked_by: Mapped[str] = mapped_column(String(50), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class PayrollItem(TenantScoped, Base):
    """月度工资表的一行（一名员工）。

    actual_salary 等自动字段同样可手改；手改过的字段名记在 manual_fields（JSON 数组），
    重新计算保留手改值，只刷新没手改的自动字段。
    """

    __tablename__ = "payroll_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sheet_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("payroll_sheets.id"), index=True
    )
    employee_id: Mapped[str] = mapped_column(String(10), index=True)

    name: Mapped[str] = mapped_column(String(50), default="")
    id_card: Mapped[str] = mapped_column(String(18), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")
    position: Mapped[str] = mapped_column(String(20), default="")
    employment_type: Mapped[str] = mapped_column(
        String(10), default=EMPLOYMENT_TYPE_FORMAL
    )
    social_status: Mapped[str] = mapped_column(String(4), default=SOCIAL_PAY)

    # 是否建过工资档案（没建的人在表里标「未配置」提醒）
    profile_configured: Mapped[bool] = mapped_column(Boolean, default=False)

    pay_mode: Mapped[str] = mapped_column(String(16), default=PAY_MODE_MONTHLY)
    hourly_rate: Mapped[float] = mapped_column(Double, default=0.0)
    fixed_amount: Mapped[float] = mapped_column(Double, default=0.0)

    work_hours: Mapped[float] = mapped_column(Double, default=0.0)
    base_salary: Mapped[float] = mapped_column(Double, default=0.0)
    full_attendance: Mapped[float] = mapped_column(Double, default=0.0)
    performance: Mapped[float] = mapped_column(Double, default=0.0)
    social_security: Mapped[float] = mapped_column(Double, default=0.0)
    night_allowance: Mapped[float] = mapped_column(Double, default=0.0)
    income_tax: Mapped[float] = mapped_column(Double, default=0.0)
    subsidy: Mapped[float] = mapped_column(Double, default=0.0)
    leave_deduct: Mapped[float] = mapped_column(Double, default=0.0)
    rent: Mapped[float] = mapped_column(Double, default=0.0)
    actual_salary: Mapped[float] = mapped_column(Double, default=0.0)
    remark: Mapped[str] = mapped_column(String(200), default="")

    attendance_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    attendance_note: Mapped[str] = mapped_column(String(200), default="")

    # 本月剔除（不发薪）的行保留在表里但不参与合计/打印
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)

    manual_fields: Mapped[str] = mapped_column(Text, default="[]")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
