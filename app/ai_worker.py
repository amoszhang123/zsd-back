"""AI 任务 worker（独立进程）。

    python -m app.ai_worker          # 常驻循环，轮询 ai_jobs
    python -m app.ai_worker --once   # 只处理一条（本地自测/排障用）

为什么要独立进程/服务：gunicorn 有 4 个 worker，长任务不能挂在某个 HTTP 进程的
内存里；任务状态全在 ai_jobs 表，容器重启也不丢。docker-compose 的 worker
服务复用同一镜像，由 deploy.sh 的 `docker compose up -d` 一起拉起。
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime

from sqlalchemy.orm import Session

from app import ai_client, ai_program, ai_quote, audit
from app import ai_providers
from app.ai_jobs import daily_tokens_used
from app.ai_schedule import is_peak
from app.config import settings
from app.database import SessionLocal
from app.models.ai import AiJob

log = logging.getLogger("ai_worker")


def _now() -> datetime:
    return datetime.now()


def claim_job(db: Session) -> AiJob | None:
    """领取一条 queued 任务（CAS 更新防并发重复领取）。"""
    row = db.query(AiJob).filter(AiJob.status == "queued").order_by(AiJob.id).first()
    if not row:
        return None
    updated = (
        db.query(AiJob)
        .filter(AiJob.id == row.id, AiJob.status == "queued")
        .update(
            {
                "status": "running",
                "step": "已领取，准备执行…",
                "started_at": _now(),
                "attempts": AiJob.attempts + 1,
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if not updated:
        return None
    return db.query(AiJob).filter(AiJob.id == row.id).first()


def _apply_usage(job: AiJob, usage: dict | None) -> None:
    usage = usage or {}
    job.prompt_tokens = int(usage.get("prompt_tokens") or 0)
    job.completion_tokens = int(usage.get("completion_tokens") or 0)
    job.cache_hit_tokens = int(usage.get("cache_hit_tokens") or 0)


def _fail(db: Session, job_id: int, message: str, usage: dict | None = None) -> None:
    db.rollback()
    job = db.query(AiJob).filter(AiJob.id == job_id).first()
    if not job:
        return
    if usage:
        _apply_usage(job, usage)
    job.status = "failed"
    job.step = "失败"
    job.error = (message or "未知错误")[:480]
    job.finished_at = _now()
    db.commit()


def _process(db: Session, job: AiJob) -> None:
    job_id = job.id
    db.info["is_test"] = bool(job.is_test)
    try:
        if job.kind not in ("quote", "quote_item", "program"):
            raise ai_quote.AiJobError(f"未知的任务类型: {job.kind}")
        if not settings.ai_enabled:
            raise ai_quote.AiJobError("AI 功能未启用（服务器 .env 的 AI_ENABLED=false）")
        if job.kind in ("quote", "quote_item") and not settings.ai_quote_enabled:
            raise ai_quote.AiJobError("AI 报价未启用（AI_QUOTE_ENABLED=false）")
        if job.kind == "program" and not settings.ai_program_enabled:
            raise ai_quote.AiJobError("AI 出程序未启用（AI_PROGRAM_ENABLED=true 后生效）")
        cfg = ai_providers.provider_config(db=db)
        if not cfg["api_key"]:
            raise ai_quote.AiJobError(f"{ai_providers.missing_key_message(cfg['provider'])}，无法调用模型")
        limit = int(settings.ai_daily_token_limit or 0)
        used = daily_tokens_used(db)
        if limit > 0 and used >= limit:
            raise ai_quote.AiJobError(
                f"今日 AI token 额度已用完（{used}/{limit}），任务未执行"
            )

        job.model = cfg["model"]
        job.is_peak = is_peak()
        job.step = (
            "正在按图纸原料尺寸计算建议单价…"
            if job.kind == "quote"
            else "正在按图纸原料尺寸计算该条明细的建议单价…"
            if job.kind == "quote_item"
            else "正在读取图纸与 STEP，准备 AI 编程…"
        )
        db.commit()

        audit_changes = None
        if job.kind == "quote":
            out = ai_quote.estimate_quote(db, job)
            result = out["result"]
            usage = out["usage"]
            audit_changes = out.get("audit_changes") or []
        elif job.kind == "quote_item":
            out = ai_quote.estimate_quote_item(db, job)
            result = out["result"]
            usage = out["usage"]
            audit_changes = out.get("audit_changes") or []
        else:
            result, usage = ai_program.run_program_job(db, job)

        job = db.query(AiJob).filter(AiJob.id == job_id).first()
        if not job:
            db.rollback()
            return
        _apply_usage(job, usage)
        job.result_json = json.dumps(result, ensure_ascii=False)
        job.status = "done"
        job.step = "已完成"
        job.error = ""
        job.finished_at = _now()

        if job.kind in ("quote", "quote_item"):
            applied = result.get("applied_count", 0)
            total = result.get("total_count", 0)
            actor = {
                "user_id": job.created_by_id or "",
                "user_name": job.created_by or "AI",
                "user_kind": job.created_by_kind or "web",
                "ip": "",
            }
            if job.kind == "quote_item":
                quote_id = result.get("quote_id") or (job.target_id or "").split("#", 1)[0]
                seq = result.get("seq")
                target_id = quote_id
                target_label = (
                    f"报价记录单 {quote_id} 明细 #{seq}"
                    if seq is not None
                    else f"报价记录单 {quote_id}"
                )
                summary = (
                    f"AI 单条估价完成：写入 {applied}/{total} 条明细单价"
                    f"（模型 {job.model}，token {job.prompt_tokens + job.completion_tokens}）"
                )
            else:
                target_id = job.target_id or ""
                target_label = f"报价记录单 {job.target_id or ''}"
                summary = (
                    f"AI 估价完成：写入 {applied}/{total} 条明细单价"
                    f"（模型 {job.model}，token {job.prompt_tokens + job.completion_tokens}）"
                )
            audit.record(
                db,
                action="ai_estimate",
                module="quotes",
                target_id=target_id,
                target_label=target_label,
                summary=summary,
                changes=audit_changes or [],
                actor=actor,
            )
        db.commit()
        log.info(
            "job %s done: kind=%s target=%s tokens=%s+%s",
            job_id, job.kind, job.target_id,
            job.prompt_tokens, job.completion_tokens,
        )
    except Exception as exc:  # noqa: BLE001 - 单个任务失败不能打死 worker
        msg = str(exc) or exc.__class__.__name__
        log.warning("job %s failed: %s", job_id, msg)
        _fail(db, job_id, msg, usage=getattr(exc, "usage", None))


def run_once(db: Session) -> bool:
    """处理一条排队任务；没有可做的返回 False。"""
    job = claim_job(db)
    if not job:
        return False
    _process(db, job)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 任务 worker")
    parser.add_argument("--once", action="store_true", help="只处理一条后退出")
    parser.add_argument("--poll", type=float, default=None, help="轮询间隔（秒）")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    poll = args.poll if args.poll is not None else float(settings.ai_worker_poll_seconds or 3)

    if args.once:
        db = SessionLocal()
        try:
            log.info("ai_worker --once: processed=%s", run_once(db))
        finally:
            db.close()
        return

    log.info(
        "ai_worker 启动: poll=%.1fs ai_enabled=%s quote_enabled=%s program_enabled=%s program_auto=%s model=%s",
        poll, settings.ai_enabled, settings.ai_quote_enabled,
        settings.ai_program_enabled, settings.ai_program_auto_enabled,
        ai_providers.provider_config()["model"],
    )
    last_auto_check = 0.0
    while True:
        db = SessionLocal()
        try:
            now_ts = time.time()
            if now_ts - last_auto_check >= 60:
                last_auto_check = now_ts
                try:
                    scheduled = ai_program.enqueue_scheduled_program_jobs(db)
                    if scheduled:
                        log.info("谷时自动入队 program 任务 %d 条", scheduled)
                except Exception as exc:  # noqa: BLE001 - 自动入队失败不影响手动任务
                    log.exception("自动入队检查失败: %s", exc)
                # 百度网盘定时拉取（间隔在 .env 的 BAIDU_PAN_SYNC_INTERVAL_MINUTES，默认 60 分钟）
                try:
                    db.info["is_test"] = False
                    from app import baidu_pan_sync

                    if baidu_pan_sync.run_if_due(db):
                        log.info("百度网盘定时拉取已执行")
                except Exception as exc:  # noqa: BLE001 - 网盘异常不能影响 AI 任务
                    log.exception("百度网盘定时拉取检查失败: %s", exc)
            did = run_once(db)
        except Exception as exc:  # noqa: BLE001 - 不让数据库抖动打挂常驻进程
            log.exception("worker 循环出错: %s", exc)
            did = False
        finally:
            db.close()
        time.sleep(0.2 if did else poll)


if __name__ == "__main__":
    main()
