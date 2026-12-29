"""系统配置接口（仅管理员/超管）：目前提供 AI 文本模型服务商切换。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import ai_providers, audit
from app.config import settings
from app.database import get_db
from app.models.system_config import SystemConfig
from app.routers.auth import require_admin

router = APIRouter(prefix="/api/system-config", tags=["system-config"])


class AiProviderUpdate(BaseModel):
    provider: str


def _get_row(db: Session) -> SystemConfig | None:
    return db.query(SystemConfig).order_by(SystemConfig.id).first()


def _status(db: Session) -> dict:
    row = _get_row(db)
    active = ai_providers.normalize_provider(
        row.active_ai_provider if row else None
    )
    cfg = ai_providers.provider_config(active)
    return {
        "active_provider": active,
        "active_label": cfg["label"],
        "active_model": cfg["model"],
        "configured": cfg["configured"],
        "ai_enabled": bool(settings.ai_enabled),
        "providers": ai_providers.all_providers(),
    }


@router.get("")
def get_system_config(user: dict = Depends(require_admin), db: Session = Depends(get_db)):
    return _status(db)


@router.put("/ai-provider")
def update_ai_provider(
    req: AiProviderUpdate,
    user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    provider = (req.provider or "").strip().lower()
    if provider not in ai_providers.PROVIDER_LABELS:
        raise HTTPException(400, f"不支持的 AI 模型服务商: {req.provider}")

    cfg = ai_providers.provider_config(provider)
    if not cfg["api_key"]:
        raise HTTPException(
            400,
            f"{cfg['label']} 未配置 API Key（服务器 .env 的 {cfg['env_key']}），"
            "请先配置并重建容器后再切换",
        )

    row = _get_row(db)
    old = ai_providers.normalize_provider(row.active_ai_provider if row else None)
    if row is None:
        row = SystemConfig(active_ai_provider=provider)
        db.add(row)
    else:
        row.active_ai_provider = provider

    if old != provider:
        audit.record(
            db,
            action="update",
            module="system_config",
            target_id="ai_provider",
            target_label="AI 模型",
            summary=(
                f"切换 AI 模型：{ai_providers.PROVIDER_LABELS[old]} → "
                f"{cfg['label']}（模型 {cfg['model']}）"
            ),
            changes=[
                {
                    "field": "active_ai_provider",
                    "label": "AI 模型",
                    "before": ai_providers.PROVIDER_LABELS[old],
                    "after": cfg["label"],
                }
            ],
        )
    db.commit()
    return _status(db)
