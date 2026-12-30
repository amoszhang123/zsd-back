"""考勤接口：设置、假期类型、余额、日历、补录、请假与审批。

一期不含工资。所有「迟到几分钟、缺勤几天」都是实时算的，
数据库里只存原始事实（打卡时间、请假单），见 app/attendance_calc.py 的说明。
"""

import re
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import attendance_calc as calc
from app import attendance_schedule as sched_mod
from app import audit
from app import attendance_calc as att_calc
from app.routers.auth import require_admin
from app.config import settings
from app.database import get_db, scoped
from app.models.attendance import (
    AttendanceMakeup,
    MAKEUP_PENDING,
    MAKEUP_APPROVED,
    MAKEUP_REJECTED,
    SOURCE_MAKEUP,
    LEAVE_APPROVED,
    LEAVE_CANCELLED,
    LEAVE_PENDING,
    LEAVE_REJECTED,
    SOURCE_MANUAL,
    SHIFT_DAY,
    SHIFT_LABELS,
    SHIFT_NIGHT,
    SHIFT_REST,
    AttendanceRecord,
    AttendanceSchedule,
    AttendanceSettings,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
)
from app.models.production import Employee
from app.schemas.attendance import (
    GeocodeIn,
    GeocodeOut,
    AttendanceCalendarOut,
    AttendancePersonOut,
    AttendanceRecordIn,
    AttendanceSettingsIn,
    AttendanceSettingsOut,
    ScheduleDayOut,
    ScheduleEmployeeOut,
    ScheduleEntryIn,
    ScheduleOut,
    ScheduleSaveIn,
    LeaveBalanceOut,
    LeaveBalanceUpdate,
    MakeupIn,
    MakeupOut,
    TimesheetOut,
    TimesheetRow,
    MakeupRejectIn,
    LeaveRejectIn,
    LeaveRequestIn,
    LeaveRequestOut,
    LeaveTypeIn,
    LeaveTypeOut,
    LeaveTypeUpdate,
)

router = APIRouter(prefix="/api/attendance", tags=["attendance"])

WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 不参与考勤的工种：老板/管理员不打卡，把他算进来会让每天的「缺勤」都多一个人，
# 统计看着像全厂没人上班。真出现「行政岗也要免打卡」的需求时，再给员工表加
# 一个 attendance_required 字段，别在这里堆工种名单。
EXCLUDED_POSITIONS = {"管理员"}


# ---------------- 设置 ----------------

def get_settings_row(db: Session) -> AttendanceSettings | None:
    return db.query(AttendanceSettings).order_by(AttendanceSettings.id).first()


def settings_or_default(db: Session) -> dict:
    return calc.settings_dict(get_settings_row(db))


@router.get("/settings", response_model=AttendanceSettingsOut)
def read_settings(db: Session = Depends(get_db)):
    return AttendanceSettingsOut(**settings_or_default(db))


@router.post("/geocode", response_model=GeocodeOut)
def geocode_address(req: GeocodeIn, _admin: dict = Depends(require_admin)):
    """地址 → 经纬度。key 只在服务端，前端拿不到也不用配安全域名。

    放在后端而不是前端调 JS API：JS API 要把 key 暴露在页面里、还要配安全域名；
    WebService 接口没有这些限制，代价只是一次服务端转发。
    """
    from app.attendance_geo import geocode

    try:
        lat, lng, title = geocode(req.address.strip(), settings.tmap_key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return GeocodeOut(lat=lat, lng=lng, address=title)


@router.put("/settings", response_model=AttendanceSettingsOut)
def save_settings(req: AttendanceSettingsIn, db: Session = Depends(get_db)):
    if req.work_start >= req.work_end:
        raise HTTPException(400, "日班下班时间要晚于上班时间")
    if req.night_start == req.night_end:
        raise HTTPException(400, "夜班上班时间与下班时间不能相同")
    row = get_settings_row(db)
    payload = req.model_dump()
    _SETTING_LABELS = {
        "work_start": "日班上班", "work_end": "日班下班",
        "night_start": "夜班上班", "night_end": "夜班下班",
        "rest_minutes": "午休分钟",
        "late_grace": "迟到宽限", "workdays": "工作日", "half_day_hours": "半天折算",
    }
    if row is None:
        row = AttendanceSettings(**payload)
        db.add(row)
        db.flush()
        audit.record(
            db, action="create", module="attendance",
            target_id=str(row.id), target_label="考勤设置",
            summary="首次配置考勤规则",
            snapshot=audit.snapshot_of(row, _SETTING_LABELS),
        )
    else:
        before = {k: getattr(row, k, None) for k in payload}
        for field, value in payload.items():
            setattr(row, field, value)
        diff = audit.changes_of(
            before, {k: getattr(row, k, None) for k in payload}, _SETTING_LABELS
        )
        if diff:
            audit.record(
                db, action="update", module="attendance",
                target_id=str(row.id), target_label="考勤设置",
                summary="修改考勤规则：" + audit.describe(diff), changes=diff,
            )
    db.commit()
    db.refresh(row)
    return AttendanceSettingsOut(**calc.settings_dict(row))


# ---------------- 月度排班表 ----------------

def _schedule_employees(db: Session) -> list[Employee]:
    return (
        db.query(Employee)
        .filter(Employee.status == "在职", ~Employee.position.in_(EXCLUDED_POSITIONS))
        .order_by(Employee.id)
        .all()
    )


def _read_schedule_payload(db: Session, month: str) -> ScheduleOut:
    start, end = calc.month_days(month)
    emps = _schedule_employees(db)
    rows = (
        db.query(AttendanceSchedule)
        .filter(
            AttendanceSchedule.work_date >= start,
            AttendanceSchedule.work_date <= end,
        )
        .all()
    )
    entries: dict[str, dict[str, str]] = {}
    for r in rows:
        entries.setdefault(r.employee_id, {})[r.work_date.isoformat()] = r.shift
    days = []
    for d in calc.iter_days(start, end):
        wd = d.isoweekday()
        days.append(
            ScheduleDayOut(
                date=d.isoformat(),
                day=d.day,
                weekday=wd,
                week_label=WEEKDAY_LABELS[wd - 1],
                weekend=wd >= 6,
            )
        )
    return ScheduleOut(
        month=month,
        days=days,
        employees=[
            ScheduleEmployeeOut(employee_id=e.id, name=e.name or "", position=e.position or "")
            for e in emps
        ],
        entries=entries,
    )


@router.get("/schedule", response_model=ScheduleOut)
def read_schedule(month: str = Query(default=""), db: Session = Depends(get_db)):
    month = month or datetime.now().strftime("%Y-%m")
    try:
        return _read_schedule_payload(db, month)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/schedule", response_model=ScheduleOut)
def save_schedule(req: ScheduleSaveIn, db: Session = Depends(get_db)):
    """保存整月排班（整月覆盖）：传入的条目写入，未包含的员工/日期视为未排班。"""
    try:
        start, end = calc.month_days(req.month)
        allowed = {e.id for e in _schedule_employees(db)}
        counts = sched_mod.replace_month(
            db,
            start,
            end,
            [(e.employee_id, e.work_date, e.shift) for e in req.entries],
            allowed_employee_ids=allowed,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    summary = sched_mod.labels_summary(counts)
    audit.record(
        db,
        action="update",
        module="attendance",
        target_id=req.month,
        target_label=f"{req.month} 月度排班",
        summary=f"保存 {req.month} 月度排班：{summary or '全部清空'}",
    )
    db.commit()
    return _read_schedule_payload(db, req.month)


# ---------------- 假期类型 ----------------

def _type_out(t: LeaveType) -> LeaveTypeOut:
    return LeaveTypeOut(
        id=t.id,
        name=t.name,
        deduct_pay=bool(t.deduct_pay),
        need_approval=bool(t.need_approval),
        track_balance=bool(t.track_balance),
        color=t.color or "#1890ff",
        active=bool(t.active),
        sort=t.sort or 0,
    )


_LEAVE_TYPE_LABELS = {
    "name": "名称", "annual_quota": "年度额度", "active": "启用",
    "need_approval": "需要审批", "sort": "排序", "remark": "备注",
}


@router.get("/types", response_model=list[LeaveTypeOut])
def list_types(db: Session = Depends(get_db)):
    rows = db.query(LeaveType).order_by(LeaveType.sort, LeaveType.id).all()
    return [_type_out(t) for t in rows]


@router.post("/types", response_model=LeaveTypeOut)
def create_type(req: LeaveTypeIn, db: Session = Depends(get_db)):
    exists = db.query(LeaveType).filter(LeaveType.name == req.name).first()
    if exists:
        raise HTTPException(400, f"已经有叫「{req.name}」的假期类型了")
    row = LeaveType(**req.model_dump())
    db.add(row)
    db.flush()
    audit.record(
        db, action="create", module="attendance",
        target_id=str(row.id), target_label=f"假期类型 {row.name}",
        summary=f"新增假期类型：{row.name}",
        snapshot=audit.snapshot_of(row, _LEAVE_TYPE_LABELS),
    )
    db.commit()
    db.refresh(row)
    return _type_out(row)


@router.patch("/types/{type_id}", response_model=LeaveTypeOut)
def update_type(type_id: int, req: LeaveTypeUpdate, db: Session = Depends(get_db)):
    row = db.query(LeaveType).filter(LeaveType.id == type_id).first()
    if not row:
        raise HTTPException(404, "假期类型不存在")
    changes = req.model_dump(exclude_unset=True)
    name = changes.get("name")
    if name is not None:
        name = name.strip()
        if not name:
            raise HTTPException(400, "假期名称不能为空")
        dup = (
            db.query(LeaveType)
            .filter(LeaveType.name == name, LeaveType.id != type_id)
            .first()
        )
        if dup:
            raise HTTPException(400, f"已经有叫「{name}」的假期类型了")
        changes["name"] = name
    before = {k: getattr(row, k, None) for k in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    diff = audit.changes_of(
        before, {k: getattr(row, k, None) for k in changes}, _LEAVE_TYPE_LABELS
    )
    if diff:
        audit.record(
            db, action="update", module="attendance",
            target_id=str(row.id), target_label=f"假期类型 {row.name}",
            summary=audit.describe(diff), changes=diff,
        )
    db.commit()
    db.refresh(row)
    return _type_out(row)


@router.delete("/types/{type_id}")
def delete_type(type_id: int, db: Session = Depends(get_db)):
    """有请假单引用过的类型不删，只停用 —— 删了会让历史单据变成孤儿。"""
    row = db.query(LeaveType).filter(LeaveType.id == type_id).first()
    if not row:
        raise HTTPException(404, "假期类型不存在")
    used = (
        db.query(func.count(LeaveRequest.id))
        .filter(scoped(db, LeaveRequest), LeaveRequest.type_id == type_id)
        .scalar()
        or 0
    )
    if used:
        row.active = False
        audit.record(
            db, action="update", module="attendance",
            target_id=str(row.id), target_label=f"假期类型 {row.name}",
            summary=f"停用假期类型：{row.name}（有 {used} 张请假单引用，不能删只能停）",
            changes=[{"field": "active", "label": "启用", "before": "是", "after": "否"}],
        )
        db.commit()
        return {"deleted": False, "deactivated": True, "used": used}
    audit.record(
        db, action="delete", module="attendance",
        target_id=str(row.id), target_label=f"假期类型 {row.name}",
        summary=f"删除假期类型：{row.name}",
        snapshot=audit.snapshot_of(row, _LEAVE_TYPE_LABELS),
    )
    db.delete(row)
    db.commit()
    return {"deleted": True, "deactivated": False, "used": 0}


# ---------------- 请假余额 ----------------

def _balance_rows(db: Session, year: int) -> list[LeaveBalanceOut]:
    types = {t.id: t for t in db.query(LeaveType).all()}
    emps = {e.id: e for e in db.query(Employee).all()}
    rows = (
        db.query(LeaveBalance)
        .filter(scoped(db, LeaveBalance), LeaveBalance.year == year)
        .all()
    )
    out = []
    for b in rows:
        t = types.get(b.type_id)
        if t is None or not t.track_balance:
            continue
        emp = emps.get(b.employee_id)
        granted = float(b.granted or 0)
        used = float(b.used or 0)
        out.append(
            LeaveBalanceOut(
                employee_id=b.employee_id,
                employee_name=emp.name if emp else "",
                type_id=b.type_id,
                type_name=t.name,
                year=year,
                granted=granted,
                used=used,
                remaining=round(granted - used, 1),
            )
        )
    out.sort(key=lambda x: (x.type_name, x.employee_id))
    return out


@router.get("/balances", response_model=list[LeaveBalanceOut])
def list_balances(
    year: int = Query(default=0), db: Session = Depends(get_db)
):
    return _balance_rows(db, year or datetime.now().year)


@router.put("/balances/{employee_id}/{type_id}", response_model=LeaveBalanceOut)
def set_balance(
    employee_id: str,
    type_id: int,
    req: LeaveBalanceUpdate,
    year: int = Query(default=0),
    db: Session = Depends(get_db),
):
    """调整某人某年的额度。已用天数不动 —— 改额度不该动已经请掉的假。"""
    year = year or datetime.now().year
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(404, f"员工不存在: {employee_id}")
    ltype = db.query(LeaveType).filter(LeaveType.id == type_id).first()
    if not ltype:
        raise HTTPException(404, "假期类型不存在")
    if not ltype.track_balance:
        raise HTTPException(400, f"「{ltype.name}」不按余额管理，不需要设额度")

    row = (
        db.query(LeaveBalance)
        .filter(
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.year == year,
            LeaveBalance.type_id == type_id,
        )
        .first()
    )
    old_granted = row.granted if row is not None else None
    if row is None:
        row = LeaveBalance(
            employee_id=employee_id, year=year, type_id=type_id, granted=req.granted, used=0
        )
        db.add(row)
    else:
        row.granted = req.granted
    audit.record(
        db, action="update", module="attendance",
        target_id=f"{employee_id}:{type_id}:{year}",
        target_label=f"{emp.name} {year}年{ltype.name}额度",
        summary=f"调整 {emp.name} {year}年「{ltype.name}」额度"
                + (f"：{old_granted:g} → {req.granted:g}" if old_granted is not None else f"：设为 {req.granted:g}"),
        changes=([{"field": "granted", "label": "额度", "before": f"{old_granted:g}",
                   "after": f"{req.granted:g}"}] if old_granted is not None else []),
        snapshot=([{"label": "员工", "value": f"{emp.name}（{emp.id}）"},
                   {"label": "假期类型", "value": ltype.name},
                   {"label": "年度", "value": str(year)},
                   {"label": "额度", "value": f"{req.granted:g}"}]
                  if old_granted is None else None),
    )
    db.commit()
    db.refresh(row)
    return LeaveBalanceOut(
        employee_id=employee_id,
        employee_name=emp.name,
        type_id=type_id,
        type_name=ltype.name,
        year=year,
        granted=float(row.granted or 0),
        used=float(row.used or 0),
        remaining=round(float(row.granted or 0) - float(row.used or 0), 1),
    )


# ---------------- 请假单 ----------------

def _leave_type_map(db: Session) -> dict[int, LeaveType]:
    return {t.id: t for t in db.query(LeaveType).all()}


def _employee_map(db: Session) -> dict[str, Employee]:
    return {e.id: e for e in db.query(Employee).all()}


def _leave_out(
    lv: LeaveRequest,
    types: dict[int, LeaveType],
    emps: dict[str, Employee],
) -> LeaveRequestOut:
    t = types.get(lv.type_id)
    emp = emps.get(lv.employee_id)
    approver = emps.get(lv.approver_id) if lv.approver_id else None
    return LeaveRequestOut(
        id=lv.id,
        employee_id=lv.employee_id,
        employee_name=emp.name if emp else "",
        type_id=lv.type_id,
        type_name=t.name if t else "",
        type_color=(t.color if t else "") or "#1890ff",
        start_date=lv.start_date,
        end_date=lv.end_date,
        days=float(lv.days or 0),
        half=lv.half or "",
        reason=lv.reason or "",
        status=lv.status,
        approver_id=lv.approver_id or "",
        approver_name=approver.name if approver else "",
        approved_at=lv.approved_at,
        reject_reason=lv.reject_reason or "",
        backfilled=bool(lv.backfilled),
        created_at=lv.created_at,
    )


def approved_leaves_between(
    db: Session, start: date, end: date, employee_id: str | None = None
) -> list[LeaveRequest]:
    """与 [start, end] 有交集的已批准请假。"""
    q = db.query(LeaveRequest).filter(
        scoped(db, LeaveRequest),
        LeaveRequest.status == LEAVE_APPROVED,
        LeaveRequest.start_date <= end,
        LeaveRequest.end_date >= start,
    )
    if employee_id:
        q = q.filter(LeaveRequest.employee_id == employee_id)
    return q.all()


def expand_leaves(db: Session, start: date, end: date) -> dict[tuple[str, date], dict]:
    """把请假单摊成「某人某天」的字典。

    跨天假每一天都按整天记（提交时已校验跨天不能是半天）：
    这样统计时逐日累加就得到总天数，不会因为一张 3 天的单子被算成 3×3 天。
    """
    types = _leave_type_map(db)
    out: dict[tuple[str, date], dict] = {}
    for lv in approved_leaves_between(db, start, end):
        t = types.get(lv.type_id)
        name = t.name if t else ""
        if lv.start_date == lv.end_date:
            out[(lv.employee_id, lv.start_date)] = {
                "type_name": name,
                "days": float(lv.days or 0),
                "half": lv.half or "",
                "request_id": lv.id,
            }
            continue
        for day in calc.iter_days(lv.start_date, lv.end_date):
            if start <= day <= end:
                out[(lv.employee_id, day)] = {
                    "type_name": name,
                    "days": 1.0,
                    "half": "",
                    "request_id": lv.id,
                }
    return out


@router.get("/leaves", response_model=list[LeaveRequestOut])
def list_leaves(
    status: str = Query(default=""),
    month: str = Query(default=""),
    employee_id: str = Query(default=""),
    db: Session = Depends(get_db),
):
    q = db.query(LeaveRequest).filter(scoped(db, LeaveRequest))
    if status:
        q = q.filter(LeaveRequest.status == status)
    if employee_id:
        q = q.filter(LeaveRequest.employee_id == employee_id)
    if month:
        try:
            start, end = calc.month_days(month)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        q = q.filter(LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)
    rows = q.order_by(LeaveRequest.created_at.desc()).all()
    types, emps = _leave_type_map(db), _employee_map(db)
    return [_leave_out(lv, types, emps) for lv in rows]


def _validate_leave_days(req: LeaveRequestIn) -> None:
    """天数与起止日期必须自洽，否则统计和余额都会算错。"""
    if req.end_date < req.start_date:
        raise HTTPException(400, "结束日期不能早于开始日期")
    span = (req.end_date - req.start_date).days + 1
    if span == 1:
        if req.half:
            if req.days != 0.5:
                raise HTTPException(400, "半天假的天数应当是 0.5 天")
        elif req.days != 1:
            raise HTTPException(400, "单日请假的天数应当是 1 天（或选半天）")
    else:
        if req.half:
            raise HTTPException(400, "跨天请假不能只请半天，请把起止日期改成同一天")
        if req.days != span:
            raise HTTPException(400, f"从 {req.start_date} 到 {req.end_date} 共 {span} 天，天数应为 {span}")


def _balance_of(db: Session, employee_id: str, type_id: int, year: int) -> LeaveBalance | None:
    return (
        db.query(LeaveBalance)
        .filter(
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.year == year,
            LeaveBalance.type_id == type_id,
        )
        .first()
    )


@router.post("/leaves", response_model=LeaveRequestOut)
def create_leave(
    req: LeaveRequestIn,
    backfilled: bool = Query(default=False),
    created_by: str = Query(default="web"),
    db: Session = Depends(get_db),
):
    """管理员在 web 端代提请假（小程序端走 /api/mp/attendance/leaves）。"""
    _validate_leave_days(req)
    emp = db.query(Employee).filter(Employee.id == req.employee_id).first()
    if not emp:
        raise HTTPException(404, f"员工不存在: {req.employee_id}")
    ltype = db.query(LeaveType).filter(LeaveType.id == req.type_id).first()
    if not ltype or not ltype.active:
        raise HTTPException(400, "假期类型不存在或已停用")

    if ltype.track_balance:
        year = req.start_date.year
        bal = _balance_of(db, req.employee_id, req.type_id, year)
        remaining = (float(bal.granted) - float(bal.used)) if bal else 0.0
        if req.days > remaining + 1e-6:
            raise HTTPException(
                400,
                f"「{ltype.name}」剩余 {remaining:g} 天，不够请 {req.days:g} 天",
            )

    # 不要求审批的类型提交即生效（比如厂里自己记的调休）
    auto = not ltype.need_approval
    row = LeaveRequest(
        employee_id=req.employee_id,
        type_id=req.type_id,
        start_date=req.start_date,
        end_date=req.end_date,
        days=req.days,
        half=req.half,
        reason=req.reason,
        status=LEAVE_APPROVED if auto else LEAVE_PENDING,
        approver_id="自动" if auto else "",
        approved_at=datetime.now() if auto else None,
        created_by=created_by,
        backfilled=backfilled,
    )
    db.add(row)
    if auto and ltype.track_balance:
        _apply_balance(db, req.employee_id, req.type_id, req.start_date.year, req.days)
    db.commit()
    db.refresh(row)
    types, emps = _leave_type_map(db), _employee_map(db)
    return _leave_out(row, types, emps)


def _apply_balance(db: Session, employee_id: str, type_id: int, year: int, delta: float) -> None:
    """余额增减。正数=用掉，负数=退回。没有余额行时补一条空的。"""
    bal = _balance_of(db, employee_id, type_id, year)
    if bal is None:
        bal = LeaveBalance(employee_id=employee_id, year=year, type_id=type_id, granted=0, used=0)
        db.add(bal)
        db.flush()
    bal.used = max(0.0, float(bal.used or 0) + delta)


def _get_leave_or_404(db: Session, leave_id: int) -> LeaveRequest:
    row = db.query(LeaveRequest).filter(LeaveRequest.id == leave_id).first()
    if not row:
        raise HTTPException(404, "请假单不存在")
    return row


@router.post("/leaves/{leave_id}/approve", response_model=LeaveRequestOut)
def approve_leave(
    leave_id: int,
    approver: str = Query(default="web"),
    db: Session = Depends(get_db),
):
    row = _get_leave_or_404(db, leave_id)
    if row.status != LEAVE_PENDING:
        raise HTTPException(400, "这张请假单已经处理过了")
    ltype = db.query(LeaveType).filter(LeaveType.id == row.type_id).first()
    if ltype and ltype.track_balance:
        # 提交时不校验余额（可能同时有多张待批），批准这一刻才是真正占用
        year = row.start_date.year
        bal = _balance_of(db, row.employee_id, row.type_id, year)
        remaining = (float(bal.granted or 0) - float(bal.used or 0)) if bal else 0.0
        if float(row.days) > remaining + 1e-6:
            raise HTTPException(
                400,
                f"「{ltype.name}」只剩 {remaining:g} 天，批不了这 {float(row.days):g} 天。"
                "请先调整额度或驳回重提",
            )
        _apply_balance(db, row.employee_id, row.type_id, year, float(row.days))
    row.status = LEAVE_APPROVED
    row.approver_id = approver
    row.approved_at = datetime.now()
    emp = db.query(Employee).filter(Employee.id == row.employee_id).first()
    audit.record(
        db, action="approve", module="attendance",
        target_id=str(row.id),
        target_label=f"请假 {emp.name if emp else row.employee_id} {row.start_date}",
        summary=f"批准请假：{emp.name if emp else row.employee_id} "
                f"{row.start_date}{'~' + str(row.end_date) if row.end_date != row.start_date else ''} "
                f"{row.days:g} 天（{ltype.name if ltype else ''}）",
    )
    db.commit()
    db.refresh(row)
    types, emps = _leave_type_map(db), _employee_map(db)
    return _leave_out(row, types, emps)


@router.post("/leaves/{leave_id}/reject", response_model=LeaveRequestOut)
def reject_leave(
    leave_id: int,
    req: LeaveRejectIn,
    approver: str = Query(default="web"),
    db: Session = Depends(get_db),
):
    row = _get_leave_or_404(db, leave_id)
    if row.status != LEAVE_PENDING:
        raise HTTPException(400, "这张请假单已经处理过了")
    row.status = LEAVE_REJECTED
    row.reject_reason = req.reason
    row.approver_id = approver
    row.approved_at = datetime.now()
    emp = db.query(Employee).filter(Employee.id == row.employee_id).first()
    audit.record(
        db, action="reject", module="attendance",
        target_id=str(row.id),
        target_label=f"请假 {emp.name if emp else row.employee_id} {row.start_date}",
        summary=f"驳回请假：{emp.name if emp else row.employee_id} {row.start_date}，理由：{req.reason}",
    )
    db.commit()
    db.refresh(row)
    types, emps = _leave_type_map(db), _employee_map(db)
    return _leave_out(row, types, emps)


@router.post("/leaves/{leave_id}/cancel", response_model=LeaveRequestOut)
def cancel_leave(
    leave_id: int,
    operator: str = Query(default="web"),
    db: Session = Depends(get_db),
):
    """撤销已批准的假。

    只允许撤销「今天及以后」的：撤掉上个月的假会改掉那个月的出勤和扣款，
    而那个月可能已经结算过了。
    """
    row = _get_leave_or_404(db, leave_id)
    if row.status != LEAVE_APPROVED:
        raise HTTPException(400, "只有已批准的请假可以撤销")
    if row.start_date < date.today():
        raise HTTPException(
            400, "这张请假已经开始（或已过去），不能撤销。如确需修改，请联系管理员处理历史数据"
        )
    ltype = db.query(LeaveType).filter(LeaveType.id == row.type_id).first()
    if ltype and ltype.track_balance:
        _apply_balance(db, row.employee_id, row.type_id, row.start_date.year, -float(row.days))
    row.status = LEAVE_CANCELLED
    row.approver_id = operator
    row.approved_at = datetime.now()
    emp = db.query(Employee).filter(Employee.id == row.employee_id).first()
    audit.record(
        db, action="cancel", module="attendance",
        target_id=str(row.id),
        target_label=f"请假 {emp.name if emp else row.employee_id} {row.start_date}",
        summary=f"撤销请假：{emp.name if emp else row.employee_id} {row.start_date} {row.days:g} 天",
    )
    db.commit()
    db.refresh(row)
    types, emps = _leave_type_map(db), _employee_map(db)
    return _leave_out(row, types, emps)


# ---------------- 打卡记录（补录） ----------------

def _parse_day_time(day: date, hhmm: str) -> datetime:
    t = calc.parse_hhmm(hhmm, "00:00")
    return datetime.combine(day, t)


@router.post("/records", response_model=AttendancePersonOut)
def upsert_record(req: AttendanceRecordIn, db: Session = Depends(get_db)):
    """补录或修正某天某人的打卡（管理员用）。

    只写原始时间，状态由查询时实时算 —— 所以补录完不用"重算"任何东西。
    """
    emp = db.query(Employee).filter(Employee.id == req.employee_id).first()
    if not emp:
        raise HTTPException(404, f"员工不存在: {req.employee_id}")

    settings_row = settings_or_default(db)
    explicit = sched_mod.shift_for(
        sched_mod.load_range(db, req.work_date, req.work_date, emp.id),
        emp.id,
        req.work_date,
    )
    shift = calc.effective_shift(
        req.work_date, explicit, calc.parse_workdays(settings_row["workdays"])
    )
    start_dt, end_dt, *_ = calc.shift_bounds(req.work_date, emp, settings_row, shift)

    in_dt = _parse_day_time(req.work_date, req.clock_in) if req.clock_in else None
    out_dt = _parse_day_time(req.work_date, req.clock_out) if req.clock_out else None
    if in_dt and out_dt:
        if out_dt <= in_dt:
            if shift == SHIFT_NIGHT:
                # 夜班下班卡在次日早上：只填 HH:MM 时自动落到次日
                out_dt = out_dt + timedelta(days=1)
            else:
                raise HTTPException(400, "日班下班时间要晚于上班时间（夜班需在月度排班表指定为夜班）")
    elif out_dt and shift == SHIFT_NIGHT and out_dt <= start_dt:
        out_dt = out_dt + timedelta(days=1)

    row = (
        db.query(AttendanceRecord)
        .filter(
            AttendanceRecord.employee_id == req.employee_id,
            AttendanceRecord.work_date == req.work_date,
        )
        .first()
    )
    if row is None:
        row = AttendanceRecord(
            employee_id=req.employee_id,
            work_date=req.work_date,
            source=SOURCE_MANUAL,
            operator_id="web",
        )
        db.add(row)
    row.clock_in = in_dt
    row.clock_out = out_dt
    row.source = SOURCE_MANUAL
    row.remark = req.remark
    # 补录会直接改考勤结论（迟到变正常、缺勤变出勤），必须留痕
    audit.record(
        db, action="update", module="attendance",
        target_id=str(row.id),
        target_label=f"考勤 {emp.name} {req.work_date}",
        summary=f"补录打卡：{emp.name} {req.work_date} "
                f"{req.clock_in or '—'} ~ {req.clock_out or '—'}"
                + (f"（{req.remark}）" if req.remark else ""),
    )
    db.commit()

    # 返回这个人这个月的日历，前端直接替换掉该行，不用整页刷新
    return _person_month(db, emp, req.work_date.strftime("%Y-%m"))


@router.delete("/records/{record_id}")
def delete_record(record_id: int, db: Session = Depends(get_db)):
    row = db.query(AttendanceRecord).filter(AttendanceRecord.id == record_id).first()
    if not row:
        raise HTTPException(404, "打卡记录不存在")
    emp = db.query(Employee).filter(Employee.id == row.employee_id).first()
    audit.record(
        db, action="delete", module="attendance",
        target_id=str(record_id),
        target_label=f"打卡记录 {emp.name if emp else row.employee_id} {row.work_date}",
        summary=f"删除打卡记录：{emp.name if emp else row.employee_id} {row.work_date}",
        snapshot=[
            {"label": "员工", "value": f"{emp.name}（{emp.id}）" if emp else row.employee_id},
            {"label": "日期", "value": str(row.work_date)},
            {"label": "上班打卡", "value": str(row.clock_in or "")},
            {"label": "下班打卡", "value": str(row.clock_out or "")},
            {"label": "来源", "value": row.source or ""},
        ],
    )
    db.delete(row)
    db.commit()
    return {"deleted": record_id}


# ---------------- 日历 ----------------

def _person_month(db: Session, emp: Employee, month: str) -> AttendancePersonOut:
    settings = settings_or_default(db)
    workdays = calc.parse_workdays(settings["workdays"])
    start, end = calc.month_days(month)
    recs = {
        r.work_date: r
        for r in db.query(AttendanceRecord)
        .filter(
            scoped(db, AttendanceRecord),
            AttendanceRecord.employee_id == emp.id,
            AttendanceRecord.work_date >= start,
            AttendanceRecord.work_date <= end,
        )
        .all()
    }
    leaves = expand_leaves(db, start, end)
    schedules = sched_mod.load_range(db, start, end, emp.id)
    days = []
    for day in calc.iter_days(start, end):
        days.append(
            calc.day_status(
                day,
                emp,
                recs.get(day),
                leaves.get((emp.id, day)),
                settings,
                workdays,
                schedule_shift=sched_mod.shift_for(schedules, emp.id, day),
            )
        )
    start_t, end_t, _ = calc.shift_of(emp, settings)
    return AttendancePersonOut(
        employee_id=emp.id,
        name=emp.name,
        position=emp.position or "",
        work_start=start_t.strftime("%H:%M"),
        work_end=end_t.strftime("%H:%M"),
        days=days,
        summary=calc.summarize(days, workdays, settings.get("enabled_from")),
    )


@router.get("/calendar", response_model=AttendanceCalendarOut)
def calendar(
    month: str = Query(default=""),
    employee_id: str = Query(default=""),
    db: Session = Depends(get_db),
):
    """一个月内所有人（或指定某人）的考勤日历。

    一次把全月数据都返回：20 人 × 31 天 = 620 格，JSON 约 150KB，
    比前端按人按天发请求简单得多，翻月份也只是一次请求。
    """
    month = month or datetime.now().strftime("%Y-%m")
    try:
        start, end = calc.month_days(month)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    settings = settings_or_default(db)
    workdays = calc.parse_workdays(settings["workdays"])
    dates = [d.isoformat() for d in calc.iter_days(start, end)]

    q = db.query(Employee).filter(Employee.status == "在职")
    if employee_id:
        q = q.filter(Employee.id == employee_id)
    else:
        # 指定了某人时不过滤工种：主动查管理员本人的考勤是合法诉求
        q = q.filter(~Employee.position.in_(EXCLUDED_POSITIONS))
    employees = q.order_by(Employee.id).all()

    leaves = expand_leaves(db, start, end)
    schedules = sched_mod.load_range(db, start, end)

    records: dict[tuple[str, date], AttendanceRecord] = {}
    for r in (
        db.query(AttendanceRecord)
        .filter(
            scoped(db, AttendanceRecord),
            AttendanceRecord.work_date >= start,
            AttendanceRecord.work_date <= end,
        )
        .all()
    ):
        records[(r.employee_id, r.work_date)] = r

    people: list[AttendancePersonOut] = []
    totals = {
        "expected_days": 0,
        "attended_days": 0,
        "absent_days": 0,
        "missing_days": 0,
        "late_count": 0,
        "early_count": 0,
        "leave_days": 0.0,
        "worked_hours": 0.0,
    }
    for emp in employees:
        start_t, end_t, _rest = calc.shift_of(emp, settings)
        days = []
        for day in calc.iter_days(start, end):
            days.append(
                calc.day_status(
                    day,
                    emp,
                    records.get((emp.id, day)),
                    leaves.get((emp.id, day)),
                    settings,
                    workdays,
                    schedule_shift=sched_mod.shift_for(schedules, emp.id, day),
                )
            )
        summary = calc.summarize(days, workdays, settings.get("enabled_from"))
        for key in totals:
            totals[key] = round(totals[key] + summary[key], 1)
        people.append(
            AttendancePersonOut(
                employee_id=emp.id,
                name=emp.name,
                position=emp.position or "",
                work_start=start_t.strftime("%H:%M"),
                work_end=end_t.strftime("%H:%M"),
                days=days,
                summary=summary,
            )
        )

    # 未处理的请假数一并返回，页签上要显示待办角标
    pending = (
        db.query(func.count(LeaveRequest.id))
        .filter(scoped(db, LeaveRequest), LeaveRequest.status == LEAVE_PENDING)
        .scalar()
        or 0
    )
    totals["pending_leaves"] = pending

    return AttendanceCalendarOut(
        month=month,
        month_label=f"{month[:4]} 年 {int(month[5:])} 月",
        workdays=settings["workdays"],
        enabled_from=settings.get("enabled_from"),
        dates=dates,
        people=people,
        totals=totals,
    )

# ==================== 补卡申请 ====================

def apply_makeup(db: Session, makeup) -> None:
    """把已批准的补卡写进考勤记录。

    幂等：重复批准只覆盖同一时间点，不会产生第二条记录。
    冲突处理：那个时段已经有打卡（无论正常还是补的）就不动，由调用方先拒绝 ——
    悄悄覆盖会让原始打卡时间消失，而它可能是争议时的唯一证据。
    """
    from datetime import time as _time

    row = (
        db.query(AttendanceRecord)
        .filter(
            AttendanceRecord.employee_id == makeup.employee_id,
            AttendanceRecord.work_date == makeup.work_date,
        )
        .first()
    )
    if row is None:
        row = AttendanceRecord(
            employee_id=makeup.employee_id,
            work_date=makeup.work_date,
            source=SOURCE_MAKEUP,
            operator_id=makeup.employee_id,
        )
        db.add(row)

    hh, mm = (makeup.clock_time or "00:00").split(":")[:2]
    dt = datetime.combine(makeup.work_date, _time(int(hh), int(mm)))
    # 夜班的下班补卡在次日早上（08:00 属于次日），按夜班开始时间判断是否跨零点
    if makeup.action == "out":
        settings_row = settings_or_default(db)
        explicit = sched_mod.shift_for(
            sched_mod.load_range(db, makeup.work_date, makeup.work_date),
            makeup.employee_id,
            makeup.work_date,
        )
        shift = calc.effective_shift(
            makeup.work_date, explicit, calc.parse_workdays(settings_row["workdays"])
        )
        if shift == SHIFT_NIGHT:
            n_start, _n_end, _nr = calc.night_shift_of(settings_row)
            if _time(int(hh), int(mm)) <= n_start:
                dt = dt + timedelta(days=1)
    if makeup.action == "in":
        if row.clock_in:
            raise HTTPException(400, f"该员工 {makeup.work_date} 已有上班打卡，请先在考勤记录里处理原记录")
        row.clock_in = dt
    else:
        if row.clock_out:
            raise HTTPException(400, f"该员工 {makeup.work_date} 已有下班打卡，请先在考勤记录里处理原记录")
        row.clock_out = dt
    row.source = SOURCE_MAKEUP


def makeup_out(db: Session, rows: list) -> list[MakeupOut]:
    """批量补员工姓名，避免 N+1。"""
    ids = {r.employee_id for r in rows}
    names = {
        e.id: e.name for e in db.query(Employee).filter(Employee.id.in_(ids)).all()
    } if ids else {}
    return [
        MakeupOut(
            id=r.id,
            employee_id=r.employee_id,
            employee_name=names.get(r.employee_id, r.employee_id),
            work_date=r.work_date,
            action=r.action,
            clock_time=r.clock_time,
            reason=r.reason or "",
            status=r.status,
            approver_name=r.approver_name or "",
            decided_at=r.decided_at,
            reject_reason=r.reject_reason or "",
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/makeups", response_model=list[MakeupOut])
def list_makeups(
    status: str = Query(default=""),
    db: Session = Depends(get_db),
):
    """全部补卡申请（管理员审批用）。status 传 pending 只看待办。"""
    q = db.query(AttendanceMakeup).filter(scoped(db, AttendanceMakeup))
    if status:
        q = q.filter(AttendanceMakeup.status == status)
    rows = q.order_by(AttendanceMakeup.created_at.desc()).limit(200).all()
    return makeup_out(db, rows)


@router.post("/makeups/{makeup_id}/approve", response_model=MakeupOut)
def approve_makeup(
    makeup_id: int,
    db: Session = Depends(get_db),
    user: dict = Depends(require_admin),
):
    """批准补卡 → 写入考勤记录。"""
    row = db.query(AttendanceMakeup).filter(AttendanceMakeup.id == makeup_id).first()
    if not row:
        raise HTTPException(404, f"补卡申请不存在: #{makeup_id}")
    if row.status != MAKEUP_PENDING:
        raise HTTPException(400, "这条申请已经处理过了")

    apply_makeup(db, row)
    row.status = MAKEUP_APPROVED
    row.approver_id = str(user.get("employee_id") or user.get("username") or "")
    row.approver_name = str(user.get("name") or "")[:50]
    row.decided_at = datetime.now()

    audit.record(
        db, action="approve", module="attendance",
        target_id=str(row.id),
        target_label=f"补卡 {row.work_date} {row.clock_time}",
        summary=f"批准补卡：{row.employee_id} {row.work_date} {row.action} {row.clock_time}",
    )
    db.commit()
    db.refresh(row)
    return makeup_out(db, [row])[0]


@router.post("/makeups/{makeup_id}/reject", response_model=MakeupOut)
def reject_makeup(
    makeup_id: int,
    req: MakeupRejectIn,
    db: Session = Depends(get_db),
    user: dict = Depends(require_admin),
):
    row = db.query(AttendanceMakeup).filter(AttendanceMakeup.id == makeup_id).first()
    if not row:
        raise HTTPException(404, f"补卡申请不存在: #{makeup_id}")
    if row.status != MAKEUP_PENDING:
        raise HTTPException(400, "这条申请已经处理过了")

    row.status = MAKEUP_REJECTED
    row.reject_reason = (req.reason or "")[:200]
    row.approver_id = str(user.get("employee_id") or user.get("username") or "")
    row.approver_name = str(user.get("name") or "")[:50]
    row.decided_at = datetime.now()

    audit.record(
        db, action="reject", module="attendance",
        target_id=str(row.id),
        target_label=f"补卡 {row.work_date} {row.clock_time}",
        summary=f"驳回补卡：{row.employee_id} {row.work_date}（{row.reject_reason or '未填原因'}）",
    )
    db.commit()
    db.refresh(row)
    return makeup_out(db, [row])[0]

# ==================== 月度工时报表 ====================

def _build_timesheet(db: Session, month: str) -> TimesheetOut:
    from app import timesheet as ts
    from app.models.production import WorkOrder, WorkOrderEmployee, WorkOrderItem

    first, nxt = ts.month_range(month)
    settings = settings_or_default(db)
    workdays = att_calc.parse_workdays(settings["workdays"])

    emps = (
        db.query(Employee)
        .filter(Employee.status == "在职")
        .order_by(Employee.id)
        .all()
    )
    emp_ids = [e.id for e in emps]

    # 考勤记录一次性捞（只查需要的两个月边界内的数据）
    recs = (
        db.query(AttendanceRecord)
        .filter(
            AttendanceRecord.work_date >= first,
            AttendanceRecord.work_date < nxt,
            AttendanceRecord.employee_id.in_(emp_ids),
        )
        .all()
        if emp_ids
        else []
    )
    by_emp: dict[str, list] = {}
    for r in recs:
        by_emp.setdefault(r.employee_id, []).append(r)

    # 开工单：这个人当月参与的单
    wo_rows = (
        db.query(WorkOrderEmployee.employee_id, WorkOrder.id, WorkOrder.created_at, WorkOrder.completed_at)
        .join(WorkOrder, WorkOrder.id == WorkOrderEmployee.work_order_id)
        .filter(
            WorkOrder.work_date >= first,
            WorkOrder.work_date < nxt,
            WorkOrderEmployee.employee_id.in_(emp_ids),
        )
        .all()
        if emp_ids
        else []
    )
    wo_by_emp: dict[str, list] = {}
    for eid, wid, created, completed in wo_rows:
        wo_by_emp.setdefault(eid, []).append((wid, created, completed))

    # 订单行（件数）一次性查
    wo_ids = {wid for rows in wo_by_emp.values() for wid, _, _ in rows}
    items_by_wo: dict[int, list] = {}
    if wo_ids:
        for it in db.query(WorkOrderItem).filter(WorkOrderItem.work_order_id.in_(wo_ids)).all():
            items_by_wo.setdefault(it.work_order_id, []).append(it)

    schedules = sched_mod.load_range(db, first, nxt - timedelta(days=1))
    # 应出勤按排班逐日算：夜班/日班都算，排了休息的不算；未排班按默认工作日
    should_by_emp: dict[str, int] = {}
    for emp in emps:
        cnt = 0
        for d in att_calc.iter_days(first, nxt - timedelta(days=1)):
            if att_calc.effective_shift(d, sched_mod.shift_for(schedules, emp.id, d), workdays) != SHIFT_REST:
                cnt += 1
        should_by_emp[emp.id] = cnt
    rows = []
    for emp in emps:
        start_t, end_t, rest = att_calc.shift_of(emp, settings)
        emp_recs = by_emp.get(emp.id, [])
        shift_by_date = {
            r.work_date: att_calc.effective_shift(
                r.work_date, sched_mod.shift_for(schedules, emp.id, r.work_date), workdays
            )
            for r in emp_recs
        }
        att = ts.summarize_attendance(
            emp_recs, settings,
            start_t.strftime("%H:%M"), end_t.strftime("%H:%M"), rest,
            shift_by_date=shift_by_date,
        )
        # 加工侧：把 (id, created, completed) 拼成有属性的小对象，复用 summarize_production
        class _WO:
            def __init__(self, i, c, d):
                self.id, self.created_at, self.completed_at = i, c, d

        wos = [_WO(i, c, d) for i, c, d in wo_by_emp.get(emp.id, [])]
        prod = ts.summarize_production(wos, items_by_wo, {})

        rows.append(TimesheetRow(
            employee_id=emp.id,
            employee_name=emp.name,
            position=emp.position,
            should_days=should_by_emp.get(emp.id, 0),
            work_days=att["worked_days"],
            normal_hours=round(att["normal_minutes"] / 60, 2),
            overtime_hours=round(att["overtime_minutes"] / 60, 2),
            missing_in=att["missing_in"],
            missing_out=att["missing_out"],
            late=att["late"],
            early=att["early"],
            makeup_days=att["makeup_days"],
            done_qty=prod["done_qty"],
            process_hours=round(prod["process_minutes"] / 60, 2),
            suspicious_orders=prod["suspicious_orders"],
        ))
    return TimesheetOut(month=month, workdays=should_by_emp.get(emps[0].id, 0) if emps else 0, rows=rows)


@router.get("/timesheet", response_model=TimesheetOut)
def timesheet_report(month: str = Query(default=""), db: Session = Depends(get_db)):
    """月度工时报表。不传 month 就取当月。"""
    if not month:
        today = datetime.now().date()
        month = f"{today.year}-{today.month:02d}"
    if not re.match(r"^\d{4}-\d{2}$", month):
        raise HTTPException(400, "月份格式应为 2026-12")
    return _build_timesheet(db, month)


@router.get("/timesheet/export")
def export_timesheet(month: str = Query(default=""), db: Session = Depends(get_db)):
    """导出当月工时报表（xlsx）。交给财务算工资，所以列名用中文、带单位。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment
    import io

    if not month:
        today = datetime.now().date()
        month = f"{today.year}-{today.month:02d}"
    data = _build_timesheet(db, month)

    wb = Workbook()
    ws = wb.active
    ws.title = f"{month} 工时"
    headers = [
        "工号", "姓名", "岗位", "应出勤(天)", "实出勤(天)",
        "正常工时(h)", "加班工时(h)",
        "缺上班卡", "缺下班卡", "迟到", "早退", "补卡(天)",
        "完工件数", "加工工时(h)", "存疑工单",
    ]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.alignment = Alignment(horizontal="center")

    for r in data.rows:
        ws.append([
            r.employee_id, r.employee_name, r.position, r.should_days, r.work_days,
            r.normal_hours, r.overtime_hours,
            r.missing_in, r.missing_out, r.late, r.early, r.makeup_days,
            r.done_qty, r.process_hours, r.suspicious_orders,
        ])

    widths = [10, 10, 10, 12, 12, 12, 12, 10, 10, 8, 8, 10, 10, 12, 10]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"timesheet-{month}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

