"""工资计算：工时（按开工单完成度×参与度）、全勤判定、工资各项与合计。

放在独立模块而不是 router 里，生成、重算、单行修改、测试共用同一套口径。
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.orm import Session

from app import attendance_calc as att_calc
from app.models.attendance import (
    AttendanceRecord,
    AttendanceSettings,
    LeaveRequest,
    LeaveType,
)
from app.models.order import Order
from app.models.payroll import (
    EMPLOYMENT_TYPE_FORMAL,
    PAY_MODE_FIXED,
    PAY_MODE_HOURLY,
    PAY_MODE_MONTHLY,
    SOCIAL_PAY,
    EmployeeSalaryProfile,
    PayrollItem,
    SalarySettings,
    SalaryTemplate,
)
from app.models.production import (
    WORK_ORDER_STATUS_DONE,
    Employee,
    OrderContribution,
    WorkOrder,
    WorkOrderEmployee,
    WorkOrderItem,
)

MONEY_Q = Decimal("0.01")


def round2(value) -> float:
    """四舍五入保留 2 位小数（用 Decimal，避免浮点 0.005 舍入误差）。"""
    try:
        dec = Decimal(str(value if value is not None else 0))
    except Exception:
        dec = Decimal("0")
    return float(dec.quantize(MONEY_Q, rounding=ROUND_HALF_UP))


def month_bounds(month: str) -> tuple[date, date]:
    y, m = int(month[:4]), int(month[5:7])
    start = date(y, m, 1)
    end = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
    return start, end


# ------------------------------------------------------------------ 设置 / 档案


def get_salary_settings(db: Session) -> SalarySettings | None:
    return db.query(SalarySettings).order_by(SalarySettings.id).first()


def standard_hours_of(db: Session) -> float:
    row = get_salary_settings(db)
    return float(row.standard_hours) if row and row.standard_hours else 260.0


def get_or_create_settings(db: Session) -> SalarySettings:
    row = get_salary_settings(db)
    if row is None:
        row = SalarySettings(standard_hours=260.0)
        db.add(row)
        db.flush()
    return row


def templates_map(db: Session) -> dict[str, SalaryTemplate]:
    return {t.position: t for t in db.query(SalaryTemplate).all()}


def profiles_map(db: Session) -> dict[str, EmployeeSalaryProfile]:
    return {p.employee_id: p for p in db.query(EmployeeSalaryProfile).all()}


def active_employees(db: Session) -> list[Employee]:
    return (
        db.query(Employee)
        .filter(Employee.status == "在职")
        .order_by(Employee.id)
        .all()
    )


def pick_value(profile: EmployeeSalaryProfile | None,
               template: SalaryTemplate | None, field: str, default=0.0):
    """员工档案有值用员工值（手改覆盖），否则用岗位模板值，再否则默认值。"""
    if profile is not None:
        v = getattr(profile, field)
        if v is not None:
            return v
    if template is not None:
        v = getattr(template, field)
        if v is not None:
            return v
    return default


def effective_profile(profile: EmployeeSalaryProfile | None,
                      template: SalaryTemplate | None) -> dict:
    pay_mode = pick_value(profile, template, "pay_mode", PAY_MODE_MONTHLY)
    if pay_mode not in (PAY_MODE_MONTHLY, PAY_MODE_HOURLY, PAY_MODE_FIXED):
        pay_mode = PAY_MODE_MONTHLY
    return {
        "pay_mode": pay_mode,
        "hourly_rate": float(pick_value(profile, template, "hourly_rate", 0.0) or 0),
        "fixed_amount": float(pick_value(profile, template, "fixed_amount", 0.0) or 0),
        "base_salary": float(pick_value(profile, template, "base_salary", 0.0) or 0),
        "full_attendance": float(pick_value(profile, template, "full_attendance", 0.0) or 0),
        "performance": float(pick_value(profile, template, "performance", 0.0) or 0),
        "social_security": float(pick_value(profile, template, "social_security", 0.0) or 0),
        "rent": float(pick_value(profile, template, "rent", 0.0) or 0),
    }


def employee_meta(profile: EmployeeSalaryProfile | None) -> tuple[str, str]:
    if profile is None:
        return EMPLOYMENT_TYPE_FORMAL, SOCIAL_PAY
    return (
        profile.employment_type or EMPLOYMENT_TYPE_FORMAL,
        profile.social_status or SOCIAL_PAY,
    )


# ------------------------------------------------------------------ 工时


def work_hours_by_employee(db: Session, month: str) -> dict[str, float]:
    """当月开工日期所在月份的已完工开工单，按「订单预估工时 × 完工数/订单数量」，
    再按订单参与度（OrderContribution）分摊给员工；无参与度记录时同单负责人均分。
    """
    start, end = month_bounds(month)
    wos = (
        db.query(WorkOrder)
        .filter(
            WorkOrder.status == WORK_ORDER_STATUS_DONE,
            WorkOrder.work_date >= start,
            WorkOrder.work_date < end,
        )
        .all()
    )
    if not wos:
        return {}
    wo_ids = [w.id for w in wos]
    items = (
        db.query(WorkOrderItem)
        .filter(WorkOrderItem.work_order_id.in_(wo_ids))
        .all()
    )
    if not items:
        return {}
    order_ids = list({i.order_id for i in items})
    orders = {o.id: o for o in db.query(Order).filter(Order.id.in_(order_ids)).all()}
    contribs: dict[str, list[tuple[str, float]]] = {}
    for c in (
        db.query(OrderContribution)
        .filter(OrderContribution.order_id.in_(order_ids))
        .all()
    ):
        contribs.setdefault(c.order_id, []).append((c.employee_id, float(c.percent or 0)))
    owners: dict[int, list[str]] = {}
    for link in (
        db.query(WorkOrderEmployee)
        .filter(WorkOrderEmployee.work_order_id.in_(wo_ids))
        .all()
    ):
        owners.setdefault(link.work_order_id, []).append(link.employee_id)

    items_by_wo: dict[int, list[WorkOrderItem]] = {}
    for it in items:
        items_by_wo.setdefault(it.work_order_id, []).append(it)

    hours: dict[str, float] = {}
    for wo in wos:
        for item in items_by_wo.get(wo.id, []):
            order = orders.get(item.order_id)
            if order is None or not order.quantity or order.quantity <= 0:
                continue
            est = float(order.estimated_hours or 0)
            if est <= 0:
                continue
            done = max(0.0, float(item.completed_qty or 0))
            ratio = min(1.0, done / float(order.quantity))
            alloc = est * ratio
            if alloc <= 0:
                continue
            cs = contribs.get(order.id)
            if cs:
                for eid, pct in cs:
                    hours[eid] = hours.get(eid, 0.0) + alloc * pct / 100.0
            else:
                emps = owners.get(wo.id, [])
                if emps:
                    share = alloc / len(emps)
                    for eid in emps:
                        hours[eid] = hours.get(eid, 0.0) + share
    return {eid: round2(v) for eid, v in hours.items()}


# ------------------------------------------------------------------ 全勤


def attendance_for_month(
    db: Session, month: str, employees: list[Employee]
) -> dict[str, tuple[bool, str]]:
    """返回 {employee_id: (本月是否全勤, 原因说明)}。

    规则：当月无缺勤/迟到/早退/缺卡，且没有扣薪假（LeaveType.deduct_pay=True）。
    考勤未启用或该员工当月没有任何打卡记录时按全勤处理（避免上线前/未打卡员工
    被一刀切扣光全勤奖；最终仍可在工资表里手改）。
    """
    if not employees:
        return {}
    start, end = month_bounds(month)
    start_d, end_d = start, end.fromordinal(end.toordinal() - 1)
    settings_row = (
        db.query(AttendanceSettings).order_by(AttendanceSettings.id).first()
    )
    settings = att_calc.settings_dict(settings_row)
    workdays = att_calc.parse_workdays(settings["workdays"])
    enabled_from = settings.get("enabled_from")

    emp_ids = [e.id for e in employees]
    recs = (
        db.query(AttendanceRecord)
        .filter(
            AttendanceRecord.employee_id.in_(emp_ids),
            AttendanceRecord.work_date >= start_d,
            AttendanceRecord.work_date <= end_d,
        )
        .all()
    )
    recs_by_emp: dict[str, dict[date, AttendanceRecord]] = {}
    for r in recs:
        recs_by_emp.setdefault(r.employee_id, {})[r.work_date] = r

    types = {t.id: t for t in db.query(LeaveType).all()}
    leaves = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.employee_id.in_(emp_ids),
            LeaveRequest.status == "approved",
            LeaveRequest.start_date <= end_d,
            LeaveRequest.end_date >= start_d,
        )
        .all()
    )
    leave_map: dict[tuple[str, date], dict] = {}
    unpaid_leave: dict[str, bool] = {}
    for lv in leaves:
        t = types.get(lv.type_id)
        is_unpaid = bool(t.deduct_pay) if t else True
        if is_unpaid:
            unpaid_leave[lv.employee_id] = True
        day_list = (
            [lv.start_date]
            if lv.start_date == lv.end_date
            else list(att_calc.iter_days(lv.start_date, lv.end_date))
        )
        for d in day_list:
            if start_d <= d <= end_d:
                leave_map[(lv.employee_id, d)] = {
                    "type_name": t.name if t else "",
                    "days": 1.0,
                    "half": lv.half if lv.start_date == lv.end_date else "",
                }

    out: dict[str, tuple[bool, str]] = {}
    days_all = list(att_calc.iter_days(start_d, end_d))
    for emp in employees:
        if unpaid_leave.get(emp.id):
            out[emp.id] = (False, "有扣薪假")
            continue
        emp_recs = recs_by_emp.get(emp.id) or {}
        if not emp_recs:
            # 考勤未启用/整月没有打卡记录：按全勤处理
            out[emp.id] = (True, "")
            continue
        if enabled_from and end_d < enabled_from:
            out[emp.id] = (True, "")
            continue
        rows = [
            att_calc.day_status(
                day,
                emp,
                emp_recs.get(day),
                leave_map.get((emp.id, day)),
                settings,
                workdays,
            )
            for day in days_all
        ]
        summary = att_calc.summarize(rows, workdays, enabled_from)
        parts = []
        if summary["absent_days"]:
            parts.append(f"缺勤{summary['absent_days']}天")
        if summary["missing_days"]:
            parts.append(f"缺卡{summary['missing_days']}天")
        if summary["late_count"]:
            parts.append(f"迟到{summary['late_count']}次")
        if summary["early_count"]:
            parts.append(f"早退{summary['early_count']}次")
        if parts:
            out[emp.id] = (False, "、".join(parts))
        else:
            out[emp.id] = (True, "")
    return out


# ------------------------------------------------------------------ 工资项


def compute_actual(
    pay_mode: str,
    standard_hours: float,
    work_hours: float,
    base_salary: float,
    full_attendance: float,
    performance: float,
    night_allowance: float,
    subsidy: float,
    social_security: float,
    income_tax: float,
    leave_deduct: float,
    rent: float,
    fixed_amount: float,
) -> float:
    if pay_mode == PAY_MODE_FIXED:
        return round2(fixed_amount)
    if pay_mode == PAY_MODE_HOURLY:
        total = (
            base_salary + full_attendance + performance
            + night_allowance + subsidy
            - social_security - income_tax - leave_deduct - rent
        )
        return round2(total)
    # 月薪制：(上班时间 / 月标准工时) × (基本工资 + 全勤奖 + 绩效奖) + 加项 - 减项
    ratio = (work_hours / standard_hours) if standard_hours > 0 else 0.0
    total = (
        ratio * (base_salary + full_attendance + performance)
        + night_allowance + subsidy
        - social_security - income_tax - leave_deduct - rent
    )
    return round2(total)


def load_manual(item: PayrollItem) -> set[str]:
    try:
        data = json.loads(item.manual_fields or "[]")
        return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def dump_manual(fields: set[str]) -> str:
    return json.dumps(sorted(fields), ensure_ascii=False)


def apply_auto_to_item(
    item: PayrollItem,
    emp: Employee,
    profile: EmployeeSalaryProfile | None,
    template: SalaryTemplate | None,
    standard_hours: float,
    work_hours: float,
    attendance_ok: bool,
    attendance_note: str,
    *,
    is_new: bool,
) -> None:
    """把自动字段写进 item，手改字段（manual_fields）原样保留。"""
    manual = set() if is_new else load_manual(item)
    eff = effective_profile(profile, template)
    emp_type, social_status = employee_meta(profile)

    item.name = emp.name or ""
    item.id_card = emp.id_card or ""
    item.phone = emp.phone or ""
    item.position = emp.position or ""
    item.employment_type = emp_type
    item.social_status = social_status
    item.profile_configured = profile is not None
    item.pay_mode = eff["pay_mode"]
    item.hourly_rate = round2(eff["hourly_rate"])
    item.fixed_amount = round2(eff["fixed_amount"])
    item.attendance_ok = attendance_ok
    item.attendance_note = attendance_note

    if is_new or "work_hours" not in manual:
        item.work_hours = round2(work_hours)
    final_hours = float(item.work_hours or 0)

    if is_new or "base_salary" not in manual:
        if eff["pay_mode"] == PAY_MODE_HOURLY:
            item.base_salary = round2(eff["hourly_rate"] * final_hours)
        else:
            item.base_salary = round2(eff["base_salary"])

    if is_new or "full_attendance" not in manual:
        # 全勤奖列留存应得金额；不全勤通过请假扣全勤抵扣（公式里正好抵消）
        item.full_attendance = round2(eff["full_attendance"])
    if is_new or "performance" not in manual:
        item.performance = round2(eff["performance"])
    if is_new or "social_security" not in manual:
        item.social_security = (
            0.0 if social_status == "停" else round2(eff["social_security"])
        )
    if is_new or "leave_deduct" not in manual:
        item.leave_deduct = (
            0.0 if attendance_ok else round2(float(item.full_attendance or 0))
        )
    if is_new or "rent" not in manual:
        item.rent = round2(eff["rent"])
    if is_new or "night_allowance" not in manual:
        item.night_allowance = 0.0
    if is_new or "income_tax" not in manual:
        item.income_tax = 0.0
    if is_new or "subsidy" not in manual:
        item.subsidy = 0.0
    if is_new or "remark" not in manual:
        item.remark = emp_type

    if is_new:
        item.manual_fields = "[]"
    else:
        item.manual_fields = dump_manual(manual)

    if is_new or "actual_salary" not in manual:
        item.actual_salary = compute_actual(
            item.pay_mode,
            standard_hours,
            float(item.work_hours or 0),
            float(item.base_salary or 0),
            float(item.full_attendance or 0),
            float(item.performance or 0),
            float(item.night_allowance or 0),
            float(item.subsidy or 0),
            float(item.social_security or 0),
            float(item.income_tax or 0),
            float(item.leave_deduct or 0),
            float(item.rent or 0),
            float(item.fixed_amount or 0),
        )


def recompute_actual(item: PayrollItem) -> None:
    if "actual_salary" in load_manual(item):
        return
    item.actual_salary = compute_actual(
        item.pay_mode,
        getattr(item, "_standard_hours", 260.0),
        float(item.work_hours or 0),
        float(item.base_salary or 0),
        float(item.full_attendance or 0),
        float(item.performance or 0),
        float(item.night_allowance or 0),
        float(item.subsidy or 0),
        float(item.social_security or 0),
        float(item.income_tax or 0),
        float(item.leave_deduct or 0),
        float(item.rent or 0),
        float(item.fixed_amount or 0),
    )


def compute_item_actual(item: PayrollItem, standard_hours: float) -> float:
    return compute_actual(
        item.pay_mode,
        standard_hours,
        float(item.work_hours or 0),
        float(item.base_salary or 0),
        float(item.full_attendance or 0),
        float(item.performance or 0),
        float(item.night_allowance or 0),
        float(item.subsidy or 0),
        float(item.social_security or 0),
        float(item.income_tax or 0),
        float(item.leave_deduct or 0),
        float(item.rent or 0),
        float(item.fixed_amount or 0),
    )
