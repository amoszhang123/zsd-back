"""AI 任务队列表。

独立 worker 进程从这张表领任务，多 worker / 重启都不会丢进度：
gunicorn 有 4 个 worker，不能让长任务停在某个 HTTP 进程的内存里。
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped


class AiJob(TenantScoped, Base):
    __tablename__ = "ai_jobs"
    __table_args__ = (
        Index("idx_ai_jobs_kind_target", "kind", "target_id", "status"),
        Index("idx_ai_jobs_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # quote = 报价记录单估单价；program = 图纸出 NC/加工单（二期）
    kind: Mapped[str] = mapped_column(String(20), default="quote")
    target_id: Mapped[str] = mapped_column(String(60), default="")
    # queued / running / done / failed
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    # 当前步骤文案，前端轮询时显示
    step: Mapped[str] = mapped_column(String(200), default="")
    # JSON 文本：逐条建议（item_id/suggested_price/confidence/basis/applied）与汇总
    result_json: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(String(500), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(60), default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_hit_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # 调用发生时段：高峰价为空闲价两倍，先记账观察
    is_peak: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_by_id: Mapped[str] = mapped_column(String(60), default="")
    created_by_kind: Mapped[str] = mapped_column(String(8), default="")
    # 定时任务用：纳入哪一天的配额（YYYY-MM-DD）；手动触发留空
    schedule_date: Mapped[str] = mapped_column(String(10), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
