"""合同导入的模板沉淀：同一家客户的表头第二次来直接命中。

为什么需要这张表：
  客户模板是无穷的，规则认不完。AI 兜底能认，但每次都要花钱、要等几秒。
  同一家客户第二次发文件时表头文字是一样的 —— 把上次的方案存下来，
  下次直接命中，0 成本 0 延迟。这也是"规则优先"能持续进化的前提。
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped


class ContractTemplate(TenantScoped, Base):
    __tablename__ = "contract_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 表头归一化后的 sha1：同一模板的每次导入指纹相同
    fingerprint: Mapped[str] = mapped_column(String(40), index=True)

    # 抓一份原始表头存着，便于人工排查"这个指纹到底是哪种表"
    header_text: Mapped[str] = mapped_column(String(500), default="")

    # {"header_row": 5, "columns": {"product": 2, "quantity": 4, ...}}
    mapping: Mapped[str] = mapped_column(Text, default="")

    # 命中次数：用得多的模板排在前面，也便于判断哪些客户在用
    hit_count: Mapped[int] = mapped_column(Integer, default=1)
    last_used_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
