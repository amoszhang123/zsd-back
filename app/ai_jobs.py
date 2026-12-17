"""AI 任务队列的公共操作：入队、查询、序列化、当日 token 用量。"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.ai import AiJob
from app.schemas.ai import AiJobOut

ACTIVE_STATUSES = ("queued", "running")


def active_job_for(db: Session, kind: str, target_id: str) -> AiJob | None:
    return (
        db.query(AiJob)
        .filter(
            AiJob.kind == kind,
            AiJob.target_id == target_id,
            AiJob.status.in_(ACTIVE_STATUSES),
        )
        .order_by(AiJob.id.desc())
        .first()
    )


def latest_job_for(db: Session, kind: str, target_id: str) -> AiJob | None:
    return (
        db.query(AiJob)
        .filter(AiJob.kind == kind, AiJob.target_id == target_id)
        .order_by(AiJob.id.desc())
        .first()
    )


def enqueue_quote_job(
    db: Session,
    quote_id: str,
    *,
    user_id: str,
    user_name: str,
    user_kind: str = "web",
    schedule_date: str = "",
) -> tuple[AiJob, bool]:
    """入队一条报价估单任务。同一报价单已有排队/执行中的任务时直接返回它（幂等）。"""
    existing = active_job_for(db, "quote", quote_id)
    if existing:
        return existing, False
    job = AiJob(
        kind="quote",
        target_id=quote_id,
        status="queued",
        step="排队中，等待 AI worker 领取…",
        created_by=user_name,
        created_by_id=user_id,
        created_by_kind=user_kind,
        schedule_date=schedule_date,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job, True


def enqueue_quote_item_job(
    db: Session,
    quote_id: str,
    item_id: int,
    *,
    user_id: str,
    user_name: str,
    user_kind: str = "web",
) -> tuple[AiJob, bool]:
    """单条明细估价入队。整单估价正在跑时直接返回整单任务（它本来就会算这条）。"""
    existing = active_job_for(db, "quote", quote_id)
    if existing:
        return existing, False
    target = f"{quote_id}#{item_id}"
    existing = active_job_for(db, "quote_item", target)
    if existing:
        return existing, False
    job = AiJob(
        kind="quote_item",
        target_id=target,
        status="queued",
        step="排队中，等待 AI worker 领取…",
        created_by=user_name,
        created_by_id=user_id,
        created_by_kind=user_kind,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job, True


def active_item_jobs_for_quote(db: Session, quote_id: str) -> list[AiJob]:
    """该报价单下还在排队/执行中的单条估价任务（页面重新打开时恢复轮询用）。"""
    prefix = f"{quote_id}#"
    return (
        db.query(AiJob)
        .filter(
            AiJob.kind == "quote_item",
            AiJob.target_id.like(prefix + "%"),
            AiJob.status.in_(ACTIVE_STATUSES),
        )
        .order_by(AiJob.id)
        .all()
    )


def enqueue_program_job(
    db: Session,
    order_id: str,
    *,
    user_id: str,
    user_name: str,
    user_kind: str = "web",
    schedule_date: str = "",
) -> tuple[AiJob, bool]:
    """入队一条「图纸出程序」任务；同一工单已有排队/执行中任务时直接返回它。"""
    existing = active_job_for(db, "program", order_id)
    if existing:
        return existing, False
    job = AiJob(
        kind="program",
        target_id=order_id,
        status="queued",
        step="排队中，等待 AI worker 领取…",
        created_by=user_name,
        created_by_id=user_id,
        created_by_kind=user_kind,
        schedule_date=schedule_date,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job, True


def job_out(job: AiJob) -> AiJobOut:
    result = None
    if job.result_json:
        try:
            parsed = json.loads(job.result_json)
            result = parsed if isinstance(parsed, dict) else None
        except ValueError:
            result = None
    return AiJobOut(
        id=job.id,
        kind=job.kind or "",
        target_id=job.target_id or "",
        status=job.status or "queued",
        step=job.step or "",
        error=job.error or "",
        attempts=job.attempts or 0,
        model=job.model or "",
        prompt_tokens=job.prompt_tokens or 0,
        completion_tokens=job.completion_tokens or 0,
        cache_hit_tokens=job.cache_hit_tokens or 0,
        is_peak=bool(job.is_peak),
        created_by=job.created_by or "",
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        result=result,
    )


def daily_tokens_used(db: Session) -> int:
    """服务器本地时区「今天」的 token 总用量（含失败但已消耗的）。"""
    now = datetime.now()
    day_start = datetime(now.year, now.month, now.day)
    total = (
        db.query(func.sum(AiJob.prompt_tokens + AiJob.completion_tokens))
        .filter(AiJob.created_at >= day_start)
        .scalar()
    )
    return int(total or 0)
