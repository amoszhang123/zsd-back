"""合同资料（图纸/3D 文件）落库模型。

一份合同导入后会自动生成工单；现场把供应商发来的压缩包上传进来，
解包后每个文件独立挂到对应工单上，接单机就能「下载/打印带二维码的图纸」。

设计要点：
  * 一个文件一条记录 —— 同一张工单可能同时有 PDF 图纸和 3D 源文件，
    合并成一条会让下载/预览没法按类型分别处理。
  * 本地文件在合同结案时删掉（腾磁盘），但记录与 oss_key 保留 ——
    云端是长期档案，本地只是热缓存；需要时按 oss_key 拉回来重新生成 PDF。
  * synced 区分「打算传 OSS」和「真的传上去了」，没配置 OSS 或临时网络失败
    不影响资料挂单，之后可以重试。
"""

from datetime import datetime

from sqlalchemy import Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped

KIND_PDF = "pdf"
KIND_3D = "3d"
KIND_OTHER = "other"

MATCH_SEQ = "seq"           # 文件名里显式写了序号
MATCH_EXACT = "exact"       # 命中完整物料号/型号/项目号
MATCH_DEVERSION = "deversion"  # 去掉版本号后命中
MATCH_PREFIX = "prefix"     # 物料号/型号前缀命中
MATCH_MANUAL = "manual"     # 人工改绑
MATCH_NONE = "none"         # 没自动匹配上


class DrawingFile(TenantScoped, Base):
    __tablename__ = "drawing_files"
    __table_args__ = (
        Index("ix_drawing_files_contract", "contract_id"),
        Index("ix_drawing_files_order", "order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # 允许为空：预览阶段人工还没绑定时不写死；解绑也用它置空
    order_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 合同明细序号（显式指定时优先，和订单码标签右上角同源）
    seq: Mapped[int] = mapped_column(nullable=False, default=0)
    original_name: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    # uploads 根目录下的相对路径；结案清本地后置空
    local_path: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    # drawings/<contract_id>/<order_id>/<file>，OSS 长期档案的 key
    oss_key: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    synced: Mapped[bool] = mapped_column(nullable=False, default=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default=KIND_OTHER)
    size: Mapped[int] = mapped_column(nullable=False, default=0)
    match_by: Mapped[str] = mapped_column(String(16), nullable=False, default=MATCH_NONE)
    note: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    uploaded_at: Mapped[datetime] = mapped_column(nullable=False, default=datetime.now)
