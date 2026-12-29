"""AI 队列接口的出入参。"""

from datetime import datetime

from pydantic import BaseModel


class AiJobOut(BaseModel):
    id: int
    kind: str = ""
    target_id: str = ""
    status: str = "queued"
    step: str = ""
    error: str = ""
    attempts: int = 0
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_hit_tokens: int = 0
    is_peak: bool = False
    created_by: str = ""
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    result: dict | None = None


class AiStatusOut(BaseModel):
    """给前端渲染按钮/提示用：不返回 key、不返回完整配置。"""

    enabled: bool = False
    quote_enabled: bool = False
    program_enabled: bool = False
    configured: bool = False       # 当前 AI 服务商的 API Key 是否已配置
    provider: str = ""             # deepseek / gpt
    provider_label: str = ""       # DeepSeek / GPT 6.3
    model: str = ""
    is_peak: bool = False          # 当前是否高峰时段（价格为空闲两倍）
    daily_token_limit: int = 0
    daily_tokens_used: int = 0
