"""峰谷时段判断。

口径（用户 2026-12-15 定）：
  高峰 = 北京时间 周一至周五（不含中国法定节假日）09:00-12:00、14:00-18:00
  其余时段（工作日午休、18:00 后到次日 9:00、周末、法定节假日全天）均为空闲
  空闲时段价格为高峰时段价格的一半。

只用于：手动触发时提示「当前高峰，费用为空闲两倍」；二期定时任务只在空闲
时段领取。调休与节假日公告每年变，列表放 .env 的 AI_CN_HOLIDAYS 维护。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import settings

CN_TZ = timezone(timedelta(hours=8))

# 高峰时段（分钟数区间，[start, end)）
_PEAK_WINDOWS = ((9 * 60, 12 * 60), (14 * 60, 18 * 60))


def cn_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(CN_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=CN_TZ)
    return now.astimezone(CN_TZ)


def holidays() -> set[str]:
    raw = (settings.ai_cn_holidays or "").replace("，", ",")
    return {s.strip() for s in raw.split(",") if s.strip()}


def is_peak(now: datetime | None = None) -> bool:
    t = cn_now(now)
    if t.weekday() >= 5:  # 周六、周日
        return False
    if t.strftime("%Y-%m-%d") in holidays():
        return False
    minute = t.hour * 60 + t.minute
    return any(start <= minute < end for start, end in _PEAK_WINDOWS)
