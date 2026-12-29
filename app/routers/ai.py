"""AI 功能接口：状态、报价估单入队、任务查询。

权限跟现有模块走：能进「报价管理」的人（contracts 模块的工种 / 管理员 / 超管）
才能触发和查看 AI 任务；不新增角色，小程序端不开放。
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import ai_client, ai_jobs, ai_providers
from app.ai_schedule import is_peak
from app.config import settings
from app.database import get_db
from app.models.ai import AiJob
from app.models.drawing import MATCH_NONE, DrawingFile
from app.models.order import Order
from app.models.quote import Quote, QuoteItem
from app.routers.auth import get_current_user
from app.schemas.ai import AiJobOut, AiStatusOut

router = APIRouter(prefix="/api/ai", tags=["ai"])


def _module_set(db: Session, user: dict) -> tuple[bool, set[str]]:
    from app.routers.permissions import _load

    all_modules, modules = _load(db, user.get("position", ""), bool(user.get("is_super")))
    return all_modules, set(modules)


def _require_quote_module(
    user: dict = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    all_modules, modules = _module_set(db, user)
    if all_modules or {"contracts", "quotes"} & modules:
        return user
    raise HTTPException(403, "没有报价管理权限")


def _require_program_module(
    user: dict = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    all_modules, modules = _module_set(db, user)
    if all_modules or "program" in modules:
        return user
    raise HTTPException(403, "没有程序管理权限")


@router.get("/status", response_model=AiStatusOut)
def ai_status(db: Session = Depends(get_db)) -> AiStatusOut:
    """前端渲染按钮/提示用；不返回 key 与完整配置。"""
    cfg = ai_providers.provider_config(db=db)
    return AiStatusOut(
        enabled=bool(settings.ai_enabled),
        quote_enabled=bool(settings.ai_enabled and settings.ai_quote_enabled),
        program_enabled=bool(settings.ai_enabled and settings.ai_program_enabled),
        configured=bool(cfg["api_key"]),
        provider=cfg["provider"],
        provider_label=cfg["label"],
        model=cfg["model"],
        is_peak=is_peak(),
        daily_token_limit=int(settings.ai_daily_token_limit or 0),
        daily_tokens_used=ai_jobs.daily_tokens_used(db),
    )


def _ensure_quote_ai_ready(db: Session) -> None:
    """报价 AI 的统一前置校验（开关、key、当日额度）。"""
    if not settings.ai_enabled:
        raise HTTPException(400, "AI 功能未启用（服务器 .env 设置 AI_ENABLED=true 并重建容器）")
    if not settings.ai_quote_enabled:
        raise HTTPException(400, "AI 报价未启用（AI_QUOTE_ENABLED=false）")
    if not ai_client.configured():
        raise HTTPException(503, f"{ai_providers.missing_key_message()}，无法使用 AI 报价")
    limit = int(settings.ai_daily_token_limit or 0)
    used = ai_jobs.daily_tokens_used(db)
    if limit > 0 and used >= limit:
        raise HTTPException(429, f"今日 AI token 额度已用完（{used}/{limit}）")


def _actor(user: dict) -> tuple[str, str]:
    actor_id = str(user.get("employee_id") or user.get("username") or user.get("name") or "")
    actor_name = str(user.get("name") or user.get("username") or "")
    return actor_id, actor_name


@router.post("/quotes/{quote_id}/estimate", response_model=AiJobOut)
def estimate_quote_ai(
    quote_id: str,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
) -> AiJobOut:
    """把一张报价记录单加入 AI 估价队列（幂等：已有进行中任务则返回它）。"""
    _ensure_quote_ai_ready(db)
    quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not quote:
        raise HTTPException(404, f"报价记录单不存在: {quote_id}")

    actor_id, actor_name = _actor(user)
    job, _created = ai_jobs.enqueue_quote_job(
        db, quote_id, user_id=actor_id, user_name=actor_name, user_kind="web"
    )
    return ai_jobs.job_out(job)


@router.post("/quotes/{quote_id}/items/{item_id}/estimate", response_model=AiJobOut)
def estimate_quote_item_ai(
    quote_id: str,
    item_id: int,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
) -> AiJobOut:
    """只给一条报价明细入队 AI 估价（与整单同一套历史参考/写回口径）。"""
    _ensure_quote_ai_ready(db)
    quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not quote:
        raise HTTPException(404, f"报价记录单不存在: {quote_id}")
    item = (
        db.query(QuoteItem)
        .filter(QuoteItem.id == item_id, QuoteItem.quote_id == quote_id)
        .first()
    )
    if not item:
        raise HTTPException(404, f"报价明细不存在: {item_id}")

    actor_id, actor_name = _actor(user)
    job, _created = ai_jobs.enqueue_quote_item_job(
        db, quote_id, item_id, user_id=actor_id, user_name=actor_name, user_kind="web"
    )
    return ai_jobs.job_out(job)


@router.get("/quotes/{quote_id}/item-jobs/active", response_model=list[AiJobOut])
def active_quote_item_jobs(
    quote_id: str,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
) -> list[AiJobOut]:
    """该报价单还在排队/执行中的单条明细估价任务（刷新或重开抽屉时恢复轮询）。"""
    return [
        ai_jobs.job_out(j) for j in ai_jobs.active_item_jobs_for_quote(db, quote_id)
    ]


@router.get("/quotes/{quote_id}/latest-job", response_model=AiJobOut | None)
def latest_quote_job(
    quote_id: str,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
) -> AiJobOut | None:
    job = ai_jobs.latest_job_for(db, "quote", quote_id)
    return ai_jobs.job_out(job) if job else None


def _job_allowed(job: AiJob, user: dict, db: Session) -> bool:
    all_modules, modules = _module_set(db, user)
    if job.kind == "program":
        return all_modules or "program" in modules
    return all_modules or bool({"contracts", "quotes"} & modules)


@router.get("/jobs/{job_id}", response_model=AiJobOut)
def get_ai_job(
    job_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AiJobOut:
    job = db.query(AiJob).filter(AiJob.id == job_id).first()
    if not job:
        raise HTTPException(404, f"AI 任务不存在: {job_id}")
    if not _job_allowed(job, user, db):
        raise HTTPException(403, "没有该 AI 功能的权限")
    return ai_jobs.job_out(job)


@router.get("/jobs/{job_id}/debug-log")
def get_ai_job_debug_log(
    job_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """排障用：返回 Agent 最近几轮事件与对话（内容截断）。需要对应模块权限。"""
    job = db.query(AiJob).filter(AiJob.id == job_id).first()
    if not job:
        raise HTTPException(404, f"AI 任务不存在: {job_id}")
    if not _job_allowed(job, user, db):
        raise HTTPException(403, "没有该 AI 功能的权限")

    from app.invoice_storage import ensure_root

    path = ensure_root() / "ai" / "jobs" / str(job_id) / "agent_log.json"
    if not path.is_file():
        return {"job_id": job_id, "events": [], "messages": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {"job_id": job_id, "events": [], "messages": []}

    events = data.get("events") or []
    trimmed = []
    for m in (data.get("messages") or [])[-30:]:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False) if content else ""
        role = m.get("role") or ""
        cap = 12000 if role == "tool" else 4000
        item: dict = {"role": role, "content": content[:cap]}
        tcs = m.get("tool_calls") or []
        if tcs:
            item["tool_calls"] = [
                {
                    "name": str((tc.get("function") or {}).get("name") or ""),
                    "arguments": str((tc.get("function") or {}).get("arguments") or "")[:800],
                }
                for tc in tcs[:10]
            ]
        trimmed.append(item)
    return {"job_id": job_id, "events": events[-40:], "messages": trimmed}


@router.post("/orders/{order_id}/program", response_model=AiJobOut)
def enqueue_program_ai(
    order_id: str,
    user: dict = Depends(_require_program_module),
    db: Session = Depends(get_db),
) -> AiJobOut:
    """把一张工单加入「AI 图纸出程序」队列（幂等：已有进行中任务则返回它）。"""
    if not settings.ai_enabled:
        raise HTTPException(400, "AI 功能未启用（服务器 .env 设置 AI_ENABLED=true 并重建容器）")
    if not settings.ai_program_enabled:
        raise HTTPException(400, "AI 出程序未启用（AI_PROGRAM_ENABLED=true 后生效）")
    if not ai_client.configured():
        raise HTTPException(503, f"{ai_providers.missing_key_message()}，无法使用 AI 出程序")
    limit = int(settings.ai_daily_token_limit or 0)
    used = ai_jobs.daily_tokens_used(db)
    if limit > 0 and used >= limit:
        raise HTTPException(429, f"今日 AI token 额度已用完（{used}/{limit}）")

    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, f"工单不存在: {order_id}")
    kinds = {
        k
        for (k,) in db.query(DrawingFile.kind)
        .filter(
            DrawingFile.order_id == order_id,
            DrawingFile.match_by.notin_([MATCH_NONE, ""]),
        )
        .all()
    }
    if not {"pdf", "3d"} <= kinds:
        raise HTTPException(400, "该工单缺少 PDF 图纸或 STEP/3D 文件，不能 AI 出程序")

    actor_id = str(user.get("employee_id") or user.get("username") or user.get("name") or "")
    actor_name = str(user.get("name") or user.get("username") or "")
    job, _created = ai_jobs.enqueue_program_job(
        db, order_id, user_id=actor_id, user_name=actor_name, user_kind="web"
    )
    return ai_jobs.job_out(job)


@router.get("/orders/{order_id}/program/latest-job", response_model=AiJobOut | None)
def latest_program_job(
    order_id: str,
    user: dict = Depends(_require_program_module),
    db: Session = Depends(get_db),
) -> AiJobOut | None:
    job = ai_jobs.latest_job_for(db, "program", order_id)
    return ai_jobs.job_out(job) if job else None
