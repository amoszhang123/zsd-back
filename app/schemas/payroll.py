"""工资接口出入参。"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.payroll import EMPLOYMENT_TYPES, PAY_MODES, SOCIAL_STATUSES


def _check_choice(value: str, allowed: tuple[str, ...], label: str) -> str:
    if value not in allowed:
        raise ValueError(f"{label}只能是：{' / '.join(allowed)}")
    return value


def _check_money(value: float | None) -> float | None:
    if value is not None and (value < 0 or value > 10_000_000):
        raise ValueError("金额必须在 0 到 10000000 之间")
    return value


class SalarySettingsIn(BaseModel):
    standard_hours: float = Field(gt=0, le=400, description="月标准工时")


class SalarySettingsOut(BaseModel):
    standard_hours: float = 260.0


class SalaryTemplateIn(BaseModel):
    position: str = Field(min_length=1, max_length=20)
    pay_mode: str = "monthly"
    hourly_rate: float = 0
    fixed_amount: float = 0
    base_salary: float = 0
    full_attendance: float = 0
    performance: float = 0
    social_security: float = 0
    rent: float = 0

    @field_validator("position")
    @classmethod
    def v_position(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("岗位不能为空")
        return v

    @field_validator("pay_mode")
    @classmethod
    def v_pay_mode(cls, v: str) -> str:
        return _check_choice(v, PAY_MODES, "计薪方式")

    @field_validator("hourly_rate", "fixed_amount", "base_salary",
                     "full_attendance", "performance", "social_security", "rent")
    @classmethod
    def v_money(cls, v: float) -> float:
        return _check_money(v) or 0.0


class SalaryTemplateOut(BaseModel):
    position: str
    configured: bool = False
    pay_mode: str = "monthly"
    hourly_rate: float = 0
    fixed_amount: float = 0
    base_salary: float = 0
    full_attendance: float = 0
    performance: float = 0
    social_security: float = 0
    rent: float = 0
    updated_at: datetime | None = None


class SalaryValuesOut(BaseModel):
    hourly_rate: float = 0
    fixed_amount: float = 0
    base_salary: float = 0
    full_attendance: float = 0
    performance: float = 0
    social_security: float = 0
    rent: float = 0


class SalaryOverrideOut(BaseModel):
    pay_mode: str | None = None
    hourly_rate: float | None = None
    fixed_amount: float | None = None
    base_salary: float | None = None
    full_attendance: float | None = None
    performance: float | None = None
    social_security: float | None = None
    rent: float | None = None


class SalaryProfileIn(BaseModel):
    employment_type: str = "正式工"
    social_status: str = "交"
    pay_mode: str | None = None
    hourly_rate: float | None = None
    fixed_amount: float | None = None
    base_salary: float | None = None
    full_attendance: float | None = None
    performance: float | None = None
    social_security: float | None = None
    rent: float | None = None

    @field_validator("employment_type")
    @classmethod
    def v_employment_type(cls, v: str) -> str:
        return _check_choice(v, EMPLOYMENT_TYPES, "用工性质")

    @field_validator("social_status")
    @classmethod
    def v_social_status(cls, v: str) -> str:
        return _check_choice(v, SOCIAL_STATUSES, "社保状态")

    @field_validator("pay_mode")
    @classmethod
    def v_pay_mode(cls, v: str | None) -> str | None:
        if v is not None:
            return _check_choice(v, PAY_MODES, "计薪方式")
        return v

    @field_validator("hourly_rate", "fixed_amount", "base_salary",
                     "full_attendance", "performance", "social_security", "rent")
    @classmethod
    def v_money(cls, v: float | None) -> float | None:
        return _check_money(v)


class SalaryProfileOut(BaseModel):
    employee_id: str
    name: str = ""
    position: str = ""
    status: str = ""
    profile_configured: bool = False
    template_configured: bool = False
    employment_type: str = "正式工"
    social_status: str = "交"
    pay_mode: str = "monthly"
    template_pay_mode: str = "monthly"
    effective: SalaryValuesOut = SalaryValuesOut()
    overrides: SalaryOverrideOut = SalaryOverrideOut()


class PayrollItemOut(BaseModel):
    id: int
    employee_id: str
    name: str = ""
    id_card: str = ""
    phone: str = ""
    position: str = ""
    employment_type: str = "正式工"
    social_status: str = "交"
    profile_configured: bool = False
    pay_mode: str = "monthly"
    hourly_rate: float = 0
    fixed_amount: float = 0
    work_hours: float = 0
    base_salary: float = 0
    full_attendance: float = 0
    performance: float = 0
    social_security: float = 0
    night_allowance: float = 0
    income_tax: float = 0
    subsidy: float = 0
    leave_deduct: float = 0
    rent: float = 0
    actual_salary: float = 0
    remark: str = ""
    attendance_ok: bool = True
    attendance_note: str = ""
    excluded: bool = False
    manual_fields: list[str] = []


class PayrollItemUpdate(BaseModel):
    work_hours: float | None = None
    base_salary: float | None = None
    full_attendance: float | None = None
    performance: float | None = None
    social_security: float | None = None
    night_allowance: float | None = None
    income_tax: float | None = None
    subsidy: float | None = None
    leave_deduct: float | None = None
    rent: float | None = None
    actual_salary: float | None = None
    remark: str | None = Field(default=None, max_length=200)
    excluded: bool | None = None

    @field_validator("work_hours", "base_salary", "full_attendance", "performance",
                     "social_security", "night_allowance", "income_tax", "subsidy",
                     "leave_deduct", "rent", "actual_salary")
    @classmethod
    def v_num(cls, v: float | None) -> float | None:
        if v is None:
            return v
        if v < -10_000_000 or v > 10_000_000:
            raise ValueError("数值超出范围")
        return v


class PayrollTotalsOut(BaseModel):
    headcount: int = 0
    excluded_count: int = 0
    unconfigured_count: int = 0
    work_hours: float = 0
    base_salary: float = 0
    full_attendance: float = 0
    performance: float = 0
    social_security: float = 0
    night_allowance: float = 0
    income_tax: float = 0
    subsidy: float = 0
    leave_deduct: float = 0
    rent: float = 0
    actual_salary: float = 0


class PayrollSheetOut(BaseModel):
    id: int
    month: str
    status: str = "draft"
    standard_hours: float = 260
    created_at: datetime
    updated_at: datetime
    locked_at: datetime | None = None
    locked_by: str = ""
    items: list[PayrollItemOut] = []
    totals: PayrollTotalsOut = PayrollTotalsOut()


class PayrollSheetSummary(BaseModel):
    id: int
    month: str
    status: str = "draft"
    headcount: int = 0
    updated_at: datetime


class PayrollSheetCreate(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
