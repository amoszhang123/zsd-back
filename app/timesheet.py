"""月度工时报表：把考勤记录和开工单汇总成"一人一组数字"。

口径（与产品确认过）：
  * 正常工时 = 上下班区间里、落在班次内的部分，扣掉午休
  * 加班工时 = 下班时间超出 work_end 的部分
  * **缺卡当天不计入工时**，只计一次异常 —— 车间忘打下班卡很常见，
    按 0 算会让人白干一天，按 8 小时补满又等于鼓励不打卡，
    所以既不补也不扣，单独列出来让人看
  * 加工工时来自开工单 created_at → completed_at，与出勤工时**并列**展示：
    出勤 8 小时但加工 3 小时，中间那 5 小时才是人效问题的所在
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

# 加工工时超过这个小时数就标黄：开工单忘了点完成，时长会离谱地大
SUSPICIOUS_HOURS = 12


def _minutes(t: str) -> int | None:
    """"HH:MM" → 从 0 点起的分钟数。"""
    try:
        hh, mm = t.strip().split(":")[:2]
        return int(hh) * 60 + int(mm)
    except (ValueError, AttributeError):
        return None


def day_work(
    clock_in: datetime | None,
    clock_out: datetime | None,
    work_start: str,
    work_end: str,
    rest_minutes: int,
) -> dict:
    """算一天的正常工时与加班（分钟）。

    返回 {"normal": 分钟, "overtime": 分钟, "missing": 缺哪种卡 or ""}。

    午休按"落在班次正中间"处理：机加工厂基本都这样，且设置里只存了时长、
    没存午休起止，硬编码 12:00 换个厂就不对了。
    """
    if not clock_in and not clock_out:
        return {"normal": 0, "overtime": 0, "missing": "both" if False else "none"}
    if not clock_in or not clock_out:
        # 只打了一次卡：不猜时长，交给上层记成异常
        return {"normal": 0, "overtime": 0, "missing": "in" if clock_in else "out"}

    start = _minutes(work_start) or 8 * 60
    end = _minutes(work_end) or 17 * 60
    if end <= start:
        # 夜班 20:00 → 次日 08:00：结束时刻落到次日
        end += 24 * 60

    in_min = clock_in.hour * 60 + clock_in.minute
    out_min = clock_out.hour * 60 + clock_out.minute
    # 夜班跨零点：凌晨的上班/下班时刻按次日算
    if end > 24 * 60:
        if in_min < 12 * 60:
            in_min += 24 * 60
        if out_min < 12 * 60:
            out_min += 24 * 60
    # 跨零点（夜班加班到第二天）：把下班时间补一天
    if out_min < in_min:
        out_min += 24 * 60

    # 正常工时：取打卡区间与班次区间的交集
    normal = max(0, min(out_min, end) - max(in_min, start))
    # 加班：下班超出 work_end 的部分
    overtime = max(0, out_min - end)

    # 午休：班次正中间那段，只扣与打卡区间重叠的部分
    if rest_minutes > 0:
        rest_start = start + (end - start - rest_minutes) // 2
        rest_end = rest_start + rest_minutes
        overlap = max(0, min(normal + max(in_min, start), rest_end) - max(max(in_min, start), rest_start))
        # 简化：只在打卡区间完全覆盖午休时才全额扣
        if in_min <= rest_start and out_min >= rest_end:
            overlap = rest_minutes
        normal = max(0, normal - overlap)

    return {"normal": normal, "overtime": overtime, "missing": ""}


def summarize_attendance(
    records,
    settings: dict,
    work_start: str | None = None,
    work_end: str | None = None,
    rest_minutes: int | None = None,
    shift_by_date: dict | None = None,
) -> dict:
    """一批考勤记录（同一员工、同一月）→ 汇总数字。

    work_start / work_end / rest_minutes 传这个人当天的班次（员工表可以覆盖全厂设置）。
    不传就退回全厂设置 —— 保洁、门卫、夜班这些人必须用他自己的班次，
    否则夜班打卡会被算成"正常 0 小时 + 加班 9 小时"。
    """
    work_start = work_start or settings.get("work_start") or "08:00"
    work_end = work_end or settings.get("work_end") or "17:00"
    rest = int(rest_minutes if rest_minutes is not None else settings.get("rest_minutes") or 0)
    late_grace = int(settings.get("late_grace_minutes") or 0)

    night_start = settings.get("night_start") or "20:00"
    night_end = settings.get("night_end") or "08:00"
    normal = 0
    overtime = 0
    worked_days = 0
    missing_in = 0
    missing_out = 0
    late = 0
    early = 0
    makeup_days = 0

    for r in records:
        if not r.clock_in and not r.clock_out:
            continue
        ws, we, rest_r = work_start, work_end, rest
        if shift_by_date is not None and shift_by_date.get(r.work_date) == "night":
            ws, we, rest_r = night_start, night_end, rest
        d = day_work(r.clock_in, r.clock_out, ws, we, rest_r)
        if d["missing"] == "in":
            missing_in += 1
            continue
        if d["missing"] == "out":
            missing_out += 1
            continue

        normal += d["normal"]
        overtime += d["overtime"]
        worked_days += 1

        rec_start_min = _minutes(ws) or 0
        rec_end_min = _minutes(we) or 0
        overnight = rec_end_min <= rec_start_min
        if overnight:
            rec_end_min += 24 * 60
        grace = late_grace
        if r.clock_in:
            in_min = r.clock_in.hour * 60 + r.clock_in.minute
            if overnight and in_min < 12 * 60:
                in_min += 24 * 60
            if in_min > rec_start_min + grace:
                late += 1
        if r.clock_out:
            out_min = r.clock_out.hour * 60 + r.clock_out.minute
            if overnight and out_min < 12 * 60:
                out_min += 24 * 60
            if out_min < rec_end_min:
                early += 1
        # 补卡过的天单列计数：能看出谁经常补
        if (r.source or "") == "makeup":
            makeup_days += 1

    return {
        "worked_days": worked_days,
        "normal_minutes": normal,
        "overtime_minutes": overtime,
        "missing_in": missing_in,
        "missing_out": missing_out,
        "late": late,
        "early": early,
        "makeup_days": makeup_days,
    }


def month_range(month: str) -> tuple[date, date]:
    """'2026-12' → (2026-12-01, 2027-01-01)。"""
    y, m = month.split("-")[:2]
    first = date(int(y), int(m), 1)
    nxt = date(int(y) + (1 if int(m) == 12 else 0), 1 if int(m) == 12 else int(m) + 1, 1)
    return first, nxt


def month_workdays(month: str, workdays: list[int], holidays: set[date] | None = None) -> int:
    """当月应出勤天数（工作日 − 法定节假日）。

    节假日先留空 —— 考勤里还没有节假日表；等有了把 holidays 传进来即可。
    """
    first, nxt = month_range(month)
    days = 0
    d = first
    while d < nxt:
        # isoweekday: 1=周一 ... 7=周日，与 settings.workdays 的 1-7 一致
        if d.isoweekday() in workdays and not (holidays and d in holidays):
            days += 1
        d += timedelta(days=1)
    return days


def summarize_production(work_orders, items_by_order: dict, employees_by_wo: dict) -> dict:
    """开工单 → 加工件数与加工工时。

    工时 = completed_at − created_at；未完成的单不计时长（不能拿"到现在为止"
    当工时，那会把还没干完的活算成已经干完的时间）。
    超过 SUSPICIOUS_HOURS 的单标黄：多数是忘了点完成，不是真的干了那么久。
    """
    total_minutes = 0
    qty = 0
    suspicious = 0
    for wo in work_orders:
        for it in items_by_order.get(wo.id, []):
            qty += it.completed_qty or 0
        if wo.completed_at and wo.created_at:
            mins = (wo.completed_at - wo.created_at).total_seconds() / 60
            if mins > SUSPICIOUS_HOURS * 60:
                suspicious += 1
            else:
                total_minutes += mins
    return {
        "done_qty": qty,
        "process_minutes": round(total_minutes),
        "suspicious_orders": suspicious,
    }
