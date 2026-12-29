"""系统级配置（全局单行，不区分数据域）。

目前只有一项：当前使用的 AI 文本模型服务商（DeepSeek / GPT 6.3）。
做成数据库表而不是 .env，是为了后台「系统管理 → 系统配置」能随时切换、立即生效，
不用改环境变量重启容器；各家的 API Key / Base URL 仍放 .env（密钥不入库）。
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class SystemConfig(Base):
    __tablename__ = "system_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # deepseek / gpt
    active_ai_provider: Mapped[str] = mapped_column(String(20), default="deepseek")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
