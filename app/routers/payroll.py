"""工资管理接口：工资构成（岗位模板 + 员工档案）、月度工资表、打印导出。

权限：整页仅管理员/超管可用（router 级 require_admin），其它岗位看不到也调不了。
"""

from __future__ import annotations

import io
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import audit, payroll_calc
from app.database import get_db, scoped
from app.models.payroll import (
    EMPLOYMENT_TYPE_FORMAL,
    PAY_MODE_MONTHLY,
    PAY_MODES,
    SHEET_STATUS_DRAFT,
    SHEET_STATUS_LOCKED,
    SOCIAL_PAY,
    EmployeeSalaryProfile,
    PayrollItem,
    PayrollSheet,
    SalaryTemplate,
)
from app.models.production import Employee
from app.routers.auth import require_admin
from app.schemas.payroll import (
    PayrollItemOut,
    PayrollItemUpdate,
    PayrollSheetCreate,
    PayrollSheetOut,
    PayrollSheetSummary,
    PayrollTotalsOut,
    SalaryOverrideOut,
    SalaryProfileIn,
    SalaryProfileOut,
    SalarySettingsIn,
    SalarySettingsOut,
    SalaryTemplateIn,
    SalaryTemplateOut,
    SalaryValuesOut,
)

router = APIRouter(
    prefix="/api/payroll",
    tags=["payroll"],
    dependencies=[Depends(require_admin)],
)

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

_KNOWN_POSITIONS = ["操作工", "编程", "质检", "管理员", "超级管理员"]

_ITEM_MANUAL_FIELDS = (
    "work_hours", "base_salary", "full_attendance", "performance",
    "social_security", "night_allowance", "income_tax", "subsidy",
    "leave_deduct", "rent", "actual_salary", "remark",
)
_ITEM_LABELS = {
    "work_hours": "上班时间", "base_salary": "基本工资", "full_attendance": "全勤奖",
    "performance": "绩效奖", "social_security": "代扣社保",
    "night_allowance": "夜班津贴", "income_tax": "代扣个税", "subsidy": "补助",
    "leave_deduct": "请假扣全勤", "rent": "房租", "actual_salary": "实际工资",
    "remark": "备注",
}


def _check_month(month: str) -> str:
    if not _MONTH_RE.match(month or ""):
        raise HTTPException(400, "月份格式应为 YYYY-MM")
    return month


def _template_out(position: str, t: SalaryTemplate | None) -> SalaryTemplateOut:
    return SalaryTemplateOut(
        position=position,
        configured=t is not None,
        pay_mode=(t.pay_mode if t else PAY_MODE_MONTHLY),
        hourly_rate=float(t.hourly_rate) if t else 0.0,
        fixed_amount=float(t.fixed_amount) if t else 0.0,
        base_salary=float(t.base_salary) if t else 0.0,
        full_attendance=float(t.full_attendance) if t else 0.0,
        performance=float(t.performance) if t else 0.0,
        social_security=float(t.social_security) if t else 0.0,
        rent=float(t.rent) if t else 0.0,
        updated_at=t.updated_at if t else None,
    )


def _profile_out(
    emp: Employee,
    profile: EmployeeSalaryProfile | None,
    template: SalaryTemplate | None,
) -> SalaryProfileOut:
    eff = payroll_calc.effective_profile(profile, template)
    emp_type, social = payroll_calc.employee_meta(profile)
    template_pay_mode = template.pay_mode if template else PAY_MODE_MONTHLY
    overrides = SalaryOverrideOut(
        pay_mode=profile.pay_mode if profile else None,
        hourly_rate=profile.hourly_rate if profile else None,
        fixed_amount=profile.fixed_amount if profile else None,
        base_salary=profile.base_salary if profile else None,
        full_attendance=profile.full_attendance if profile else None,
        performance=profile.performance if profile else None,
        social_security=profile.social_security if profile else None,
        rent=profile.rent if profile else None,
    )
    return SalaryProfileOut(
        employee_id=emp.id,
        name=emp.name or "",
        position=emp.position or "",
        status=emp.status or "",
        profile_configured=profile is not None,
        template_configured=template is not None,
        employment_type=emp_type,
        social_status=social,
        pay_mode=eff["pay_mode"],
        template_pay_mode=template_pay_mode,
        effective=SalaryValuesOut(
            hourly_rate=eff["hourly_rate"],
            fixed_amount=eff["fixed_amount"],
            base_salary=eff["base_salary"],
            full_attendance=eff["full_attendance"],
            performance=eff["performance"],
            social_security=eff["social_security"],
            rent=eff["rent"],
        ),
        overrides=overrides,
    )


def _item_out(item: PayrollItem) -> PayrollItemOut:
    return PayrollItemOut(
        id=item.id,
        employee_id=item.employee_id,
        name=item.name or "",
        id_card=item.id_card or "",
        phone=item.phone or "",
        position=item.position or "",
        employment_type=item.employment_type or "",
        social_status=item.social_status or "",
        profile_configured=bool(item.profile_configured),
        pay_mode=item.pay_mode or PAY_MODE_MONTHLY,
        hourly_rate=float(item.hourly_rate or 0),
        fixed_amount=float(item.fixed_amount or 0),
        work_hours=float(item.work_hours or 0),
        base_salary=float(item.base_salary or 0),
        full_attendance=float(item.full_attendance or 0),
        performance=float(item.performance or 0),
        social_security=float(item.social_security or 0),
        night_allowance=float(item.night_allowance or 0),
        income_tax=float(item.income_tax or 0),
        subsidy=float(item.subsidy or 0),
        leave_deduct=float(item.leave_deduct or 0),
        rent=float(item.rent or 0),
        actual_salary=float(item.actual_salary or 0),
        remark=item.remark or "",
        attendance_ok=bool(item.attendance_ok),
        attendance_note=item.attendance_note or "",
        excluded=bool(item.excluded),
        manual_fields=sorted(payroll_calc.load_manual(item)),
    )


_SUM_FIELDS = (
    "work_hours", "base_salary", "full_attendance", "performance",
    "social_security", "night_allowance", "income_tax", "subsidy",
    "leave_deduct", "rent", "actual_salary",
)


def _sheet_out(db: Session, sheet: PayrollSheet) -> PayrollSheetOut:
    items = (
        db.query(PayrollItem)
        .filter(PayrollItem.sheet_id == sheet.id)
        .order_by(PayrollItem.employee_id)
        .all()
    )
    active = [i for i in items if not i.excluded]
    totals = PayrollTotalsOut(
        headcount=len(active),
        excluded_count=len(items) - len(active),
        unconfigured_count=sum(1 for i in active if not i.profile_configured),
        **{
            f: payroll_calc.round2(sum(getattr(i, f) or 0 for i in active))
            for f in _SUM_FIELDS
        },
    )
    return PayrollSheetOut(
        id=sheet.id,
        month=sheet.month,
        status=sheet.status or SHEET_STATUS_DRAFT,
        standard_hours=float(sheet.standard_hours or 0),
        created_at=sheet.created_at,
        updated_at=sheet.updated_at,
        locked_at=sheet.locked_at,
        locked_by=sheet.locked_by or "",
        items=[_item_out(i) for i in items],
        totals=totals,
    )


def _get_sheet(db: Session, sheet_id: int) -> PayrollSheet:
    sheet = db.query(PayrollSheet).filter(PayrollSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(404, f"工资表不存在: #{sheet_id}")
    return sheet


def _generate_items(
    db: Session,
    sheet: PayrollSheet,
    employees: list[Employee],
    *,
    existing: dict[str, PayrollItem] | None = None,
) -> None:
    """按当前员工/档案/模板/工时/考勤生成或重算明细。existing=None 表示新建表。"""
    standard_hours = float(sheet.standard_hours or 260.0)
    profiles = payroll_calc.profiles_map(db)
    templates = payroll_calc.templates_map(db)
    hours = payroll_calc.work_hours_by_employee(db, sheet.month)
    att = payroll_calc.attendance_for_month(db, sheet.month, employees)

    if existing is None:
        existing = {}
    active_ids = {e.id for e in employees}
    for emp in employees:
        ok, note = att.get(emp.id, (True, ""))
        profile = profiles.get(emp.id)
        template = templates.get(emp.position or "")
        item = existing.get(emp.id)
        if item is None:
            item = PayrollItem(sheet_id=sheet.id, employee_id=emp.id)
            db.add(item)
            payroll_calc.apply_auto_to_item(
                item, emp, profile, template, standard_hours,
                hours.get(emp.id, 0.0), ok, note, is_new=True,
            )
        else:
            payroll_calc.apply_auto_to_item(
                item, emp, profile, template, standard_hours,
                hours.get(emp.id, 0.0), ok, note, is_new=False,
            )


# ---------------------------------------------------------------- 设置 / 模板 / 档案


@router.get("/settings", response_model=SalarySettingsOut)
def get_settings(db: Session = Depends(get_db)):
    return SalarySettingsOut(standard_hours=payroll_calc.standard_hours_of(db))


@router.put("/settings", response_model=SalarySettingsOut)
def save_settings(req: SalarySettingsIn, db: Session = Depends(get_db)):
    row = payroll_calc.get_or_create_settings(db)
    before = float(row.standard_hours or 0)
    row.standard_hours = float(req.standard_hours)
    if before != row.standard_hours:
        audit.record(
            db, action="update", module="payroll",
            target_id="settings", target_label="工资设置",
            summary=f"月标准工时 {before} → {row.standard_hours}",
        )
    db.commit()
    db.refresh(row)
    return SalarySettingsOut(standard_hours=float(row.standard_hours))


@router.get("/templates", response_model=list[SalaryTemplateOut])
def list_templates(db: Session = Depends(get_db)):
    positions = {
        p
        for (p,) in db.query(Employee.position)
        .filter(scoped(db, Employee))
        .distinct()
        .all()
        if p
    }
    saved = payroll_calc.templates_map(db)
    positions |= set(saved.keys())
    ordered = [p for p in _KNOWN_POSITIONS if p in positions]
    ordered += sorted(positions - set(ordered))
    return [_template_out(p, saved.get(p)) for p in ordered]


@router.put("/templates", response_model=SalaryTemplateOut)
def save_template(req: SalaryTemplateIn, db: Session = Depends(get_db)):
    position = req.position.strip()
    row = db.query(SalaryTemplate).filter(SalaryTemplate.position == position).first()
    created = row is None
    if row is None:
        row = SalaryTemplate(position=position)
        db.add(row)
    payload = req.model_dump()
    payload.pop("position", None)
    for k, v in payload.items():
        if isinstance(v, float):
            v = payroll_calc.round2(v)
        setattr(row, k, v)
    audit.record(
        db, action="create" if created else "update", module="payroll",
        target_id=position, target_label=f"岗位工资模板 {position}",
        summary=(
            f"{'新增' if created else '更新'}岗位工资模板：{position}"
            f"（{row.pay_mode}）"
        ),
    )
    db.commit()
    db.refresh(row)
    return _template_out(row.position, row)


@router.get("/profiles", response_model=list[SalaryProfileOut])
def list_profiles(db: Session = Depends(get_db)):
    employees = payroll_calc.active_employees(db)
    profiles = payroll_calc.profiles_map(db)
    templates = payroll_calc.templates_map(db)
    return [
        _profile_out(e, profiles.get(e.id), templates.get(e.position or ""))
        for e in employees
    ]


@router.put("/profiles/{employee_id}", response_model=SalaryProfileOut)
def save_profile(
    employee_id: str, req: SalaryProfileIn, db: Session = Depends(get_db)
):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(404, f"员工不存在: {employee_id}")
    row = (
        db.query(EmployeeSalaryProfile)
        .filter(EmployeeSalaryProfile.employee_id == employee_id)
        .first()
    )
    created = row is None
    if row is None:
        row = EmployeeSalaryProfile(employee_id=employee_id)
        db.add(row)
    payload = req.model_dump()
    for k, v in payload.items():
        if isinstance(v, float):
            v = payroll_calc.round2(v)
        setattr(row, k, v)
    audit.record(
        db, action="create" if created else "update", module="payroll",
        target_id=employee_id, target_label=f"工资档案 {emp.name}（{employee_id}）",
        summary=f"{'新建' if created else '更新'}工资档案：{emp.name}（{employee_id}）",
    )
    db.commit()
    db.refresh(row)
    template = (
        db.query(SalaryTemplate).filter(SalaryTemplate.position == emp.position).first()
    )
    return _profile_out(emp, row, template)


# ---------------------------------------------------------------- 月度工资表


@router.get("/sheets", response_model=list[PayrollSheetSummary])
def list_sheets(db: Session = Depends(get_db)):
    sheets = db.query(PayrollSheet).order_by(PayrollSheet.month.desc()).all()
    out = []
    for s in sheets:
        count = (
            db.query(func.count(PayrollItem.id))
            .filter(
                PayrollItem.sheet_id == s.id,
                PayrollItem.excluded.is_(False),
                scoped(db, PayrollItem),
            )
            .scalar()
            or 0
        )
        out.append(
            PayrollSheetSummary(
                id=s.id, month=s.month, status=s.status or SHEET_STATUS_DRAFT,
                headcount=int(count), updated_at=s.updated_at,
            )
        )
    return out


@router.get("/sheets/{month}", response_model=PayrollSheetOut)
def get_sheet(month: str, db: Session = Depends(get_db)):
    _check_month(month)
    sheet = db.query(PayrollSheet).filter(PayrollSheet.month == month).first()
    if not sheet:
        raise HTTPException(404, f"{month} 的工资表尚未生成")
    return _sheet_out(db, sheet)


@router.post("/sheets", response_model=PayrollSheetOut)
def create_sheet(req: PayrollSheetCreate, db: Session = Depends(get_db)):
    month = _check_month(req.month)
    exists = db.query(PayrollSheet).filter(PayrollSheet.month == month).first()
    if exists:
        return _sheet_out(db, exists)
    standard_hours = payroll_calc.standard_hours_of(db)
    sheet = PayrollSheet(
        month=month,
        standard_hours=standard_hours,
        status=SHEET_STATUS_DRAFT,
    )
    db.add(sheet)
    db.flush()
    employees = payroll_calc.active_employees(db)
    _generate_items(db, sheet, employees)
    audit.record(
        db, action="create", module="payroll",
        target_id=month, target_label=f"{month} 月度工资表",
        summary=f"生成 {month} 月度工资表：{len(employees)} 名在职员工，"
                f"月标准工时 {standard_hours}",
    )
    db.commit()
    db.refresh(sheet)
    return _sheet_out(db, sheet)


@router.post("/sheets/{sheet_id}/recalc", response_model=PayrollSheetOut)
def recalc_sheet(sheet_id: int, db: Session = Depends(get_db)):
    sheet = _get_sheet(db, sheet_id)
    if sheet.status == SHEET_STATUS_LOCKED:
        raise HTTPException(400, "工资表已锁定，请先解锁再重新计算")
    sheet.standard_hours = payroll_calc.standard_hours_of(db)
    employees = payroll_calc.active_employees(db)
    existing_rows = (
        db.query(PayrollItem).filter(PayrollItem.sheet_id == sheet.id).all()
    )
    existing = {i.employee_id: i for i in existing_rows}
    _generate_items(db, sheet, employees, existing=existing)
    audit.record(
        db, action="update", module="payroll",
        target_id=sheet.month, target_label=f"{sheet.month} 月度工资表",
        summary=f"重新计算 {sheet.month} 工资表（保留手改项，标准工时 {sheet.standard_hours}）",
    )
    db.commit()
    db.refresh(sheet)
    return _sheet_out(db, sheet)


@router.patch("/sheets/{sheet_id}/items/{item_id}", response_model=PayrollItemOut)
def update_item(
    sheet_id: int,
    item_id: int,
    req: PayrollItemUpdate,
    db: Session = Depends(get_db),
):
    sheet = _get_sheet(db, sheet_id)
    if sheet.status == SHEET_STATUS_LOCKED:
        raise HTTPException(400, "工资表已锁定，请先解锁再修改")
    item = (
        db.query(PayrollItem)
        .filter(PayrollItem.id == item_id, PayrollItem.sheet_id == sheet.id)
        .first()
    )
    if not item:
        raise HTTPException(404, f"工资表行不存在: #{item_id}")
    payload = req.model_dump(exclude_unset=True)
    manual = payroll_calc.load_manual(item)
    changes = []
    actual_touched = False

    if "excluded" in payload and payload["excluded"] is not None:
        item.excluded = bool(payload["excluded"])

    for field in _ITEM_MANUAL_FIELDS:
        if field not in payload or payload[field] is None:
            continue
        raw = payload[field]
        if field == "remark":
            new_val = str(raw).strip()[:200]
        else:
            new_val = payroll_calc.round2(raw)
        old_val = getattr(item, field)
        if old_val is not None and isinstance(new_val, float):
            same = abs(float(old_val) - new_val) < 1e-9
        else:
            same = (old_val or "") == new_val
        if same:
            continue
        changes.append({
            "field": field, "label": _ITEM_LABELS[field],
            "before": old_val, "after": new_val,
        })
        setattr(item, field, new_val)
        manual.add(field)
        if field == "actual_salary":
            actual_touched = True

    # 时薪制改了上班时间：基本工资若没手改过，按「时薪 × 工时」跟着变
    if (
        "work_hours" in payload
        and item.pay_mode == "hourly"
        and "base_salary" not in manual
    ):
        item.base_salary = payroll_calc.round2(
            float(item.hourly_rate or 0) * float(item.work_hours or 0)
        )

    item.manual_fields = payroll_calc.dump_manual(manual)
    if not actual_touched and "actual_salary" not in manual:
        item.actual_salary = payroll_calc.compute_item_actual(
            item, float(sheet.standard_hours or 260)
        )

    if changes:
        diff = [
            {
                "field": _ITEM_LABELS[c["field"]], "label": _ITEM_LABELS[c["field"]],
                "before": c["before"], "after": c["after"],
            }
            for c in changes
        ]
        audit.record(
            db, action="update", module="payroll",
            target_id=item.employee_id,
            target_label=f"{sheet.month} 工资表 {item.name}（{item.employee_id}）",
            summary=f"修改 {sheet.month} 工资表 {item.name}："
                    + "；".join(
                        f"{d['label']} {d['before']}→{d['after']}" for d in diff[:4]
                    ),
            changes=diff,
        )
    elif "excluded" in payload:
        audit.record(
            db, action="update", module="payroll",
            target_id=item.employee_id,
            target_label=f"{sheet.month} 工资表 {item.name}（{item.employee_id}）",
            summary=(
                f"{'剔除' if item.excluded else '恢复'} {sheet.month} 工资表 "
                f"{item.name}（{item.employee_id}）"
            ),
        )
    db.commit()
    db.refresh(item)
    return _item_out(item)


@router.post("/sheets/{sheet_id}/lock", response_model=PayrollSheetOut)
def lock_sheet(
    sheet_id: int,
    user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sheet = _get_sheet(db, sheet_id)
    if sheet.status == SHEET_STATUS_LOCKED:
        return _sheet_out(db, sheet)
    sheet.status = SHEET_STATUS_LOCKED
    sheet.locked_at = datetime.now()
    sheet.locked_by = str(user.get("name") or user.get("username") or "")
    audit.record(
        db, action="approve", module="payroll",
        target_id=sheet.month, target_label=f"{sheet.month} 月度工资表",
        summary=f"月结锁定 {sheet.month} 工资表（{sheet.locked_by}）",
    )
    db.commit()
    db.refresh(sheet)
    return _sheet_out(db, sheet)


@router.post("/sheets/{sheet_id}/unlock", response_model=PayrollSheetOut)
def unlock_sheet(sheet_id: int, db: Session = Depends(get_db)):
    sheet = _get_sheet(db, sheet_id)
    if sheet.status != SHEET_STATUS_LOCKED:
        return _sheet_out(db, sheet)
    sheet.status = SHEET_STATUS_DRAFT
    sheet.locked_at = None
    sheet.locked_by = ""
    audit.record(
        db, action="update", module="payroll",
        target_id=sheet.month, target_label=f"{sheet.month} 月度工资表",
        summary=f"解锁 {sheet.month} 工资表",
    )
    db.commit()
    db.refresh(sheet)
    return _sheet_out(db, sheet)


# ---------------------------------------------------------------- 导出 Excel


@router.get("/sheets/{sheet_id}/export")
def export_sheet(sheet_id: int, db: Session = Depends(get_db)):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.worksheet.page import PageMargins

    sheet = _get_sheet(db, sheet_id)
    items = (
        db.query(PayrollItem)
        .filter(
            PayrollItem.sheet_id == sheet.id,
            PayrollItem.excluded.is_(False),
        )
        .order_by(PayrollItem.employee_id)
        .all()
    )

    headers = [
        "月份", "姓名", "身份证", "电话", "上班时间（H)",
        "基本工资", "全勤", "绩效奖", "代扣社保", "夜班津贴",
        "代扣个税", "补助", "请假扣全勤", "房租", "实际工资", "备注",
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = f"{sheet.month} 工资表"
    ws.append(headers)
    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    font = Font(name="宋体", size=11)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for cell in ws[1]:
        cell.font = font
        cell.alignment = center
        cell.border = border

    for it in items:
        ws.append([
            sheet.month, it.name, it.id_card, it.phone,
            float(it.work_hours or 0), float(it.base_salary or 0),
            float(it.full_attendance or 0), float(it.performance or 0),
            float(it.social_security or 0), float(it.night_allowance or 0),
            float(it.income_tax or 0), float(it.subsidy or 0),
            float(it.leave_deduct or 0), float(it.rent or 0),
            float(it.actual_salary or 0), it.remark or "",
        ])
        row_idx = ws.max_row
        for c in ws[row_idx]:
            c.font = font
            c.alignment = center
            c.border = border
            if 5 <= c.column <= 15:
                c.number_format = "0.00"
            elif c.column in (3, 4):
                c.number_format = "@"

    # 合计行（实际工资）
    total_row = ws.max_row + 1
    ws.cell(row=total_row, column=2, value="合计")
    ws.cell(
        row=total_row, column=15,
        value=f"=SUM(O2:O{total_row - 1})" if items else 0,
    )
    for c in ws[total_row]:
        c.font = Font(name="宋体", size=11, bold=True)
        c.alignment = center
        c.border = border
        if c.column == 15:
            c.number_format = "0.00"
    if not items:
        ws.cell(row=total_row, column=15, value=0)

    widths = [10, 10, 22, 15, 13, 11, 9, 10, 11, 11, 11, 9, 12, 9, 12, 12]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins = PageMargins(left=0.3, right=0.3, top=0.5, bottom=0.5)
    ws.print_title_rows = "1:1"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"payroll-{sheet.month}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
