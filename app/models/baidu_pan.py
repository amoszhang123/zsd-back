"""百度网盘同步相关的表：授权凭据、拉取批次、网盘文件同步状态。

不继承 TenantScoped：百度网盘是公司唯一的账号，同步只服务生产数据域；
而且授权/会话判断发生在任何业务查询之前，不希望被全局 is_test 过滤器挡住。
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class BaiduPanAuth(Base):
    """百度网盘 OAuth 授权（单行，id=1）。"""

    __tablename__ = "baidu_pan_auth"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    access_token: Mapped[str] = mapped_column(String(512), default="")
    # refresh_token 每次刷新都会换新的，旧值立刻失效 —— 刷新后必须马上写回这里
    refresh_token: Mapped[str] = mapped_column(String(512), default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scope: Mapped[str] = mapped_column(String(200), default="")
    # 目录授权返回的 authorized_paths（JSON 数组字符串），每个文件 API 前都要校验路径
    paths_json: Mapped[str] = mapped_column(Text, default="[]")
    baidu_name: Mapped[str] = mapped_column(String(100), default="")
    authorized_by: Mapped[str] = mapped_column(String(100), default="")
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 刷新失败（授权被收回/密码改动等）时记原因并清空 token，让页面提示重新授权
    last_error: Mapped[str] = mapped_column(String(300), default="")
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_summary: Mapped[str] = mapped_column(String(500), default="")
    # 同步互斥锁（web 手动拉取与 worker 定时拉取共用）：拿不到锁说明正在同步
    sync_lock_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class BaiduPanPullBatch(Base):
    """一次「从网盘拉取 → 生成资料预览」的批次，一个批次对应一个 inbox upload_id。"""

    __tablename__ = "baidu_pan_pull_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    folder_path: Mapped[str] = mapped_column(String(512), default="")
    upload_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # preview（待人工确认）/ confirmed（已确认入库）/ ignored（人工取消预览）/ error
    status: Mapped[str] = mapped_column(String(16), default="preview", index=True)
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class BaiduPanSyncFile(Base):
    """网盘文件同步台账：一个远端路径一行，按 md5 判断新增/变更，避免重复下载与反复提示。"""

    __tablename__ = "baidu_pan_sync_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    folder_path: Mapped[str] = mapped_column(String(512), default="")
    remote_path: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    file_name: Mapped[str] = mapped_column(String(300), default="")
    md5: Mapped[str] = mapped_column(String(64), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    # pending（待下载）/ preview（待确认）/ confirmed（已确认）/ ignored（已忽略）/
    # skipped（跳过：不支持格式/超限/文件夹名未匹配合同）/ failed（下载或解包失败，下轮重试）
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
