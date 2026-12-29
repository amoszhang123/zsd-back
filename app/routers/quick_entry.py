"""小程序经营管理：拍照识别记账接口（仅管理员/超级管理员）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app import ai_client, ai_providers, ai_jobs, ai_ocr
from app.config import settings
from app.database import get_db, scoped
from app.invoice_storage import MAX_INVOICE_BYTES
from app.models.cost import CostInvoice
from app.routers.mp import _get_mp_user, _require_admin
from app.schemas.quick_entry import (
    InvoiceDuplicateOut,
    QuickEntryDraftOut,
    QuickEntryStatusOut,
)

router = APIRouter(prefix="/api/mp/quick-entry", tags=["quick-entry"])


def _disabled_reason() -> str:
    if not settings.ai_enabled:
        return "AI 功能未启用（服务器 .env 需设置 AI_ENABLED=true）"
    if not settings.ai_ocr_enabled:
        return "拍照识别未启用（服务器 .env 需设置 AI_OCR_ENABLED=true）"
    if not ai_client.configured(ai_providers.PROVIDER_DEEPSEEK):
        return f"{ai_providers.missing_key_message(ai_providers.PROVIDER_DEEPSEEK)}，无法使用拍照识别"
    return ""


@router.get("/status", response_model=QuickEntryStatusOut)
def quick_entry_status(
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
) -> QuickEntryStatusOut:
    """识别功能是否可用（不暴露 key）。前端据此提示按钮是否可用。"""
    _require_admin(user, db, "经营管理")
    reason = _disabled_reason()
    return QuickEntryStatusOut(
        enabled=not reason,
        configured=ai_client.configured(ai_providers.PROVIDER_DEEPSEEK),
        model=(settings.vision_model or "deepseek-flash").strip(),
        reason=reason,
    )


@router.post("/recognize", response_model=QuickEntryDraftOut)
def quick_entry_recognize(
    file: UploadFile = File(...),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
) -> QuickEntryDraftOut:
    """上传一张单据照片 → 识别为预览草稿（不落盘、不直接入账）。

    同步执行（不走 ai_jobs 队列，避免排在图纸出程序等长任务后面）；
    FastAPI 会把同步路由放进线程池，不阻塞事件循环。
    """
    emp = _require_admin(user, db, "经营管理")
    reason = _disabled_reason()
    if reason:
        raise HTTPException(400, reason)
    limit = int(settings.ai_daily_token_limit or 0)
    used = ai_jobs.daily_tokens_used(db)
    if limit > 0 and used >= limit:
        raise HTTPException(429, f"今日 AI token 额度已用完（{used}/{limit}）")

    try:
        data = file.file.read(MAX_INVOICE_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"读取上传图片失败：{exc}") from exc

    try:
        return ai_ocr.recognize_image(
            db,
            data,
            filename=file.filename or "",
            actor_id=str(emp.id),
            actor_name=emp.name or "",
        )
    except ai_ocr.OcrError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


@router.get("/check-invoice", response_model=InvoiceDuplicateOut)
def quick_entry_check_invoice(
    invoice_no: str = Query("", max_length=80),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
) -> InvoiceDuplicateOut:
    """预览里改了发票号后，确认前再查一次是否已录入过（只提示不拦截）。"""
    _require_admin(user, db, "经营管理")
    no = ai_ocr._clean_invoice_no(invoice_no)
    exists = False
    if no:
        exists = (
            db.query(CostInvoice.id)
            .filter(scoped(db, CostInvoice), CostInvoice.invoice_no == no)
            .first()
            is not None
        )
    return InvoiceDuplicateOut(invoice_no=no, exists=bool(exists))
