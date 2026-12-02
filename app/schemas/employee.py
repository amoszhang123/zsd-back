import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel

PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")


def _validate_phone(value: str | None) -> str | None:
    if value is None:
        return None
    phone = value.strip()
    if phone and not PHONE_PATTERN.fullmatch(phone):
        raise ValueError("手机号格式不正确，应为 11 位中国大陆手机号")
    return phone


Phone = Annotated[str, AfterValidator(_validate_phone)]

# 员工属性只有这两种取值，用 Literal 挡住手滑写进来的脏数据。
# 与 app/models/production.py 的 EMPLOYEE_TYPES 一致（那边是常量，这边是校验）。
EmployeeType = Literal["直属员工", "外包员工"]


class EmployeeResponse(BaseModel):
    id: str
    name: str
    gender: str = "男"
    id_card: str = ""
    phone: str = ""
    hire_date: date | None = None
    status: str = "在职"
    position: str = "操作工"
    employee_type: EmployeeType = "直属员工"
    # 后台权限现状：弹窗打开时要知道"现在是什么状态"，否则只能瞎猜
    can_login: bool = False
    is_super_admin: bool = False

    model_config = {"from_attributes": True}

    @classmethod
    def from_employee(cls, emp) -> "EmployeeResponse":
        """密码哈希不能出接口 —— can_login 是"有没有设密码"的布尔，不是密码本身。"""
        return cls(
            id=emp.id, name=emp.name, gender=emp.gender, id_card=emp.id_card,
            phone=emp.phone, hire_date=emp.hire_date, status=emp.status,
            position=emp.position, employee_type=emp.employee_type,
            can_login=bool(emp.web_password),
            is_super_admin=bool(emp.is_super_admin),
        )


class EmployeeCreate(BaseModel):
    id: str
    name: str
    gender: str = "男"
    id_card: str = ""
    phone: Phone = ""
    hire_date: date | None = None
    status: str = "在职"
    position: str = "操作工"
    employee_type: EmployeeType = "直属员工"


class EmployeeUpdate(BaseModel):
    name: str | None = None
    gender: str | None = None
    id_card: str | None = None
    phone: Phone | None = None
    hire_date: date | None = None
    status: str | None = None
    position: str | None = None
    employee_type: EmployeeType | None = None


class EmployeeWebAccessIn(BaseModel):
    """给员工开/关 web 后台权限。

    password 为空表示"不改密码"（只调整超管开关时不必重设）；
    传 enabled=False 则一律收回（清空密码哈希）。
    """

    enabled: bool = True
    is_super_admin: bool = False
    password: str = ""


class EmployeeWebAccessOut(BaseModel):
    employee_id: str
    can_login: bool
    is_super_admin: bool
