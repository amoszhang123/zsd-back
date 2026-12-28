"""百度网盘同步接口（管理后台用，管理员/超管可见）。

路由分两个：
  * public_router —— OAuth 回调（浏览器从百度跳回来，带不了 Authorization 头，
    靠 state 的 HMAC + 时效校验防 CSRF）；
  * router —— 状态/授权链接/手动拉取/待确认批次/同步记录，在 main.py 里挂
    AUTH + require_admin。
"""

from __future__ import annotations

import html
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import audit, baidu_pan, baidu_pan_sync
from app.baidu_pan import PanError
from app.config import settings
from app.database import get_db
from app.routers.auth import get_current_user

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/baidu-pan", tags=["baidu-pan"])
public_router = APIRouter(prefix="/api/baidu-pan", tags=["baidu-pan"])


def _callback_page(title: str, message: str, ok: bool) -> HTMLResponse:
    color = "#067647" if ok else "#b42318"
    body = (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{html.escape(title)}</title></head>"
        "<body style=\"margin:0;font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#f5f7fa;display:flex;align-items:center;justify-content:center;min-height:100vh;\">"
        "<div style=\"background:#fff;border-radius:10px;padding:28px 32px;max-width:460px;"
        "box-shadow:0 8px 30px rgba(0,0,0,.08);line-height:1.7;\">"
        f"<div style=\"font-size:18px;font-weight:700;color:{color};margin-bottom:10px;\">"
        f"{html.escape(title)}</div>"
        f"<div style=\"font-size:14px;color:#374151;white-space:pre-wrap;\">{html.escape(message)}</div>"
        "</div></body></html>"
    )
    return HTMLResponse(body, status_code=200 if ok else 400)


@public_router.get("/oauth/callback", response_class=HTMLResponse)
def oauth_callback(
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    db: Session = Depends(get_db),
):
    """百度 OAuth 回调：校验 state → code 换 token → 落库授权表。"""
    if not settings.baidu_pan_enabled:
        return _callback_page(
            "功能暂未开放",
            "百度网盘功能暂未开放（API 权限审批中），审批通过后再授权。",
            False,
        )
    if error:
        return _callback_page(
            "授权未完成",
            f"百度返回：{error_description or error}\n\n请回到合同管理页重新点击「授权百度网盘」。",
            False,
        )
    if not code:
        return _callback_page("授权失败", "未收到百度授权码，请重新发起授权。", False)
    try:
        actor = baidu_pan.verify_state(state)
    except PanError as exc:
        return _callback_page("授权校验失败", str(exc), False)
    try:
        data = baidu_pan.exchange_code(code)
    except PanError as exc:
        log.warning("百度网盘授权换 token 失败: %s", exc)
        return _callback_page("授权失败", f"{exc}\n\n请确认开放平台已登记回调地址并开通 netdisk 权限。", False)
    try:
        baidu_pan_sync.save_auth_from_token(data, actor)
        paths = "、".join(data.get("authorized_paths") or []) or "/（旧接口未返回授权目录）"
        audit.record(
            db, action="authorize", module="baidu_pan",
            target_label="百度网盘授权",
            summary=f"百度网盘授权成功（操作人 {actor}，授权目录 {paths}）",
            actor={"user_id": actor, "user_name": actor, "user_kind": "web", "ip": ""},
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("保存百度网盘授权失败")
        return _callback_page("授权失败", "保存授权信息失败，请查看服务器日志后重试。", False)
    return _callback_page(
        "百度网盘授权成功",
        f"授权目录：{paths}\n\n可以关闭本页面，回到 ERP 合同管理页继续操作。",
        True,
    )


@router.get("/status")
def pan_status(db: Session = Depends(get_db)):
    return baidu_pan_sync.get_status(db)


@router.post("/oauth/url")
def pan_oauth_url(user: dict = Depends(get_current_user)):
    if not settings.baidu_pan_enabled:
        raise HTTPException(403, "百度网盘功能暂未开放（API 权限审批中）")
    try:
        url = baidu_pan.build_authorize_url(
            str(user.get("username") or user.get("name") or "web")
        )
    except PanError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"url": url}


class PanPullIn(BaseModel):
    # 不传 = 拉取根目录下所有合同文件夹；传合同号 = 只拉这个合同的文件夹
    contract_id: str | None = None


@router.post("/pull")
def pan_pull(req: PanPullIn, db: Session = Depends(get_db)):
    try:
        result = baidu_pan_sync.pull(db, contract_id=(req.contract_id or "").strip() or None)
    except PanError as exc:
        raise HTTPException(400, str(exc)) from exc
    first_cid = (
        result["batches"][0]["contract_id"] if result.get("batches") else ""
    )
    audit.record(
        db, action="sync", module="baidu_pan",
        target_id=(req.contract_id or first_cid or "")[:40],
        target_label=f"百度网盘拉取{'合同 ' + req.contract_id if req.contract_id else '全部合同'}",
        summary=result.get("summary") or "百度网盘拉取完成",
    )
    db.commit()
    return result


@router.get("/pending")
def pan_pending(db: Session = Depends(get_db)):
    return baidu_pan_sync.list_pending_batches(db)


@router.get("/contracts/{contract_id}/pending")
def pan_contract_pending(contract_id: str, db: Session = Depends(get_db)):
    return baidu_pan_sync.get_pending_for_contract(db, contract_id) or {}


@router.get("/records")
def pan_records(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    return baidu_pan_sync.list_sync_records(db, limit)
