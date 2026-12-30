"""月度排班表读取与保存。

排班行只存「覆盖项」：某员工某天被指定为日班/夜班/休息；
没排的日期沿用全厂工作日设置（默认周一至周五日班、其余休息）。
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.database import scoped
from app.models.attendance import (
    SHIFT_DAY,
    SHIFT_LABELS,
    SHIFT_NIGHT,
    SHIFT_REST,
    AttendanceSchedule,
)

VALID_SHIFTS = (SHIFT_DAY, SHIFT_NIGHT, SHIFT_REST)


def load_range(
    db: Session,
    start: date,
    end: date,
    employee_id: str | None = None,
) -> dict[tuple[str, date], str]:
    """返回 {(employee_id, work_date): shift}，日期闭区间。"""
    q = db.query(
        AttendanceSchedule.employee_id,
        AttendanceSchedule.work_date,
        AttendanceSchedule.shift,
    ).filter(
        AttendanceSchedule.work_date >= start,
        AttendanceSchedule.work_date <= end,
    )
    if employee_id:
        q = q.filter(AttendanceSchedule.employee_id == employee_id)
    return {(eid, d): (shift or SHIFT_DAY) for eid, d, shift in q.all()}


def shift_for(
    schedules: dict[tuple[str, date], str], employee_id: str, day: date
) -> str | None:
    return schedules.get((employee_id, day))


def replace_month(
    db: Session,
    start: date,
    end: date,
    entries: list[tuple[str, date, str]],
    allowed_employee_ids: set[str] | None = None,
) -> dict[str, int]:
    """整月替换排班：先删该月全部排班，再写入传入的非空项。

    entries 为 (employee_id, work_date, shift)；只允许合法班次与本月日期。
    返回各班组条数，供审计摘要使用。
    """
    # 先全量校验再删旧数据，避免一条非法记录把整月排班删到一半
    counts = {"day": 0, "night": 0, "rest": 0}
    seen: set[tuple[str, date]] = set()
    clean: list[tuple[str, date, str]] = []
    for employee_id, work_date, shift in entries:
        if shift not in VALID_SHIFTS:
            raise ValueError(f"无效班次: {shift}")
        if not (start <= work_date <= end):
            raise ValueError(f"排班日期 {work_date} 不在本月范围内")
        if allowed_employee_ids is not None and employee_id not in allowed_employee_ids:
            raise ValueError(f"员工不存在或不在排班范围: {employee_id}")
        key = (employee_id, work_date)
        if key in seen:
            continue
        seen.add(key)
        clean.append((employee_id, work_date, shift))
        counts[shift] += 1

    db.query(AttendanceSchedule).filter(
        scoped(db, AttendanceSchedule),
        AttendanceSchedule.work_date >= start,
        AttendanceSchedule.work_date <= end,
    ).delete(synchronize_session=False)
    for employee_id, work_date, shift in clean:
        db.add(
            AttendanceSchedule(
                employee_id=employee_id, work_date=work_date, shift=shift
            )
        )
    return counts


def labels_summary(counts: dict[str, int]) -> str:
    return "，".join(
        f"{SHIFT_LABELS[k]} {counts.get(k, 0)} 条"
        for k in (SHIFT_DAY, SHIFT_NIGHT, SHIFT_REST)
        if counts.get(k, 0)
    )
