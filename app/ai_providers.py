"""AI 服务商解析：DeepSeek / GPT（OpenAI 兼容接口）。

文本模型由系统配置里的 active_ai_provider 决定；各家的 Key / Base URL / 模型名
在 .env 里分别配置，切换不需要改环境变量或重启容器。

视觉模型（图纸尺寸识别、拍照记账等）固定走 DeepSeek 的 vision_model，
不随文本模型切换 —— 换 GPT 不该把识图功能一起弄挂（见 chat_image_json）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.config import settings

PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_GPT = "gpt"
DEFAULT_AI_PROVIDER = PROVIDER_DEEPSEEK

# 顺序即前端下拉框顺序
PROVIDER_ORDER = (PROVIDER_DEEPSEEK, PROVIDER_GPT)

PROVIDER_LABELS = {
    PROVIDER_DEEPSEEK: "DeepSeek",
    PROVIDER_GPT: "GPT 6.3",
}

PROVIDER_ENV_KEYS = {
    PROVIDER_DEEPSEEK: "LLM_API_KEY",
    PROVIDER_GPT: "GPT_API_KEY",
}

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
DEFAULT_GPT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_GPT_MODEL = "gpt-6.3"


def normalize_provider(provider: str | None) -> str:
    name = (provider or "").strip().lower()
    if name in PROVIDER_LABELS:
        return name
    return DEFAULT_AI_PROVIDER


def get_active_provider(db: Session | None = None) -> str:
    """读取当前生效的文本服务商；读不到库/没有配置行时回退默认 DeepSeek。"""
    from app.models.system_config import SystemConfig

    try:
        if db is not None:
            row = db.query(SystemConfig).order_by(SystemConfig.id).first()
        else:
            import app.database as database

            s = database.SessionLocal()
            try:
                row = s.query(SystemConfig).order_by(SystemConfig.id).first()
            finally:
                s.close()
        return normalize_provider(row.active_ai_provider if row else None)
    except Exception:  # noqa: BLE001 - 配置读不到不能把 AI 调用本身弄崩
        return DEFAULT_AI_PROVIDER


def provider_config(provider: str | None = None, db: Session | None = None) -> dict:
    """解析某个服务商的完整配置。provider 为空时用当前生效的。"""
    name = normalize_provider(provider) if provider else get_active_provider(db)
    if name == PROVIDER_GPT:
        base_url = (getattr(settings, "gpt_base_url", "") or DEFAULT_GPT_BASE_URL).strip()
        api_key = (getattr(settings, "gpt_api_key", "") or "").strip()
        model = (getattr(settings, "gpt_model", "") or DEFAULT_GPT_MODEL).strip()
    else:
        base_url = (settings.llm_base_url or DEFAULT_DEEPSEEK_BASE_URL).strip()
        api_key = (settings.llm_api_key or "").strip()
        model = (settings.llm_model or DEFAULT_DEEPSEEK_MODEL).strip()
    return {
        "provider": name,
        "label": PROVIDER_LABELS[name],
        "env_key": PROVIDER_ENV_KEYS[name],
        "base_url": base_url.rstrip("/"),
        "api_key": api_key,
        "model": model or (DEFAULT_GPT_MODEL if name == PROVIDER_GPT else DEFAULT_DEEPSEEK_MODEL),
        "configured": bool(api_key),
    }


def missing_key_message(provider: str | None = None) -> str:
    cfg = provider_config(provider)
    return f"未配置 {cfg['label']} API Key（服务器 .env 的 {cfg['env_key']}）"


def all_providers() -> list[dict]:
    """给系统配置页用的服务商列表（不返回 Key）。"""
    out = []
    for name in PROVIDER_ORDER:
        cfg = provider_config(name)
        out.append(
            {
                "value": name,
                "label": cfg["label"],
                "model": cfg["model"],
                "configured": cfg["configured"],
                "env_key": cfg["env_key"],
                "is_default": name == DEFAULT_AI_PROVIDER,
            }
        )
    return out
