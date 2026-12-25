"""报价材料成本：材质价格表 + 报价关联的图纸 PDF。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Double, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, TenantScoped


class MaterialPrice(Base):
    """材质价格表：牌号 → 密度(g/cm³) + 材料单价(元/公斤)。

    2026-12-25 起单价单位由 元/吨 改为 元/公斤：
      材料成本 = 原料重量(kg) × 材料单价(元/公斤)；
      * 数据库列名沿用历史 price_per_ton（不改列名，模型属性映射为 price_per_kg），
        实际存储值是 元/公斤；
      * price_unit：旧数据（元/吨）为空，启动时 ÷1000 换算后写入 'kg'（幂等标记）。
    密度保留用于核对/展示。
    """

    __tablename__ = "material_prices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, default="", index=True)
    # 别名：逗号/分号分隔，图纸里可能写 6061T6 / AL6061 / SUS304 等
    aliases: Mapped[str] = mapped_column(String(500), default="")
    # g/cm³
    density: Mapped[float] = mapped_column(Double, default=0.0)
    # 元/公斤（库列名沿用历史 price_per_ton；启动迁移把旧元/吨值 ÷1000）
    price_per_kg: Mapped[float] = mapped_column("price_per_ton", Double, default=0.0)
    # 单位迁移标记：'' = 旧数据（元/吨，待换算）；'kg' = 已按元/公斤存
    price_unit: Mapped[str] = mapped_column(String(8), default="kg")
    remark: Mapped[str] = mapped_column(String(300), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class QuoteAttachment(TenantScoped, Base):
    """报价单维度资料附件（非 PDF 文件：3D/图片等）。

    压缩包内 PDF 走 quote_drawings 进图纸材料估价；其余文件落这张表，
    只挂在报价记录单下，不参与算价，可在资料上传弹窗中查看/下载/删除。
    """

    __tablename__ = "quote_attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    original_name: Mapped[str] = mapped_column(String(512), default="")
    # uploads 根目录下的相对路径 quotes/<quote_id>/<uuid>.<ext>
    local_path: Mapped[str] = mapped_column(String(512), default="")
    # pdf / 3d / other（与 drawing_storage.kind_of 同口径；PDF 不落本表）
    kind: Mapped[str] = mapped_column(String(16), default="other")
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class QuoteDrawing(TenantScoped, Base):
    """报价记录单关联的图纸 PDF 及解析结果。

    一个文件一条；item_id 可空（未自动匹配上时人工选）；删除记录同时删本地文件。
    """

    __tablename__ = "quote_drawings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_id: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    item_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    original_name: Mapped[str] = mapped_column(String(512), default="")
    # uploads 根目录下的相对路径 quotes/<quote_id>/<uuid>.pdf
    local_path: Mapped[str] = mapped_column(String(512), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    drawing_no: Mapped[str] = mapped_column(String(128), default="")
    part_name: Mapped[str] = mapped_column(String(200), default="")
    material: Mapped[str] = mapped_column(String(100), default="")
    # 标题栏重量；unit 为 "g" 或 "kg"，未标单位默认 g（保留旧字段，不再参与算价）
    weight_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    weight_unit: Mapped[str] = mapped_column(String(8), default="g")
    # 零件成品外包络尺寸（mm）：长/宽/厚。算原料尺寸用（原料长宽 = 零件 +5，
    # 厚度按标准板厚规格向上取最接近规格），AI 读图识别后可在界面手工改。
    part_length: Mapped[float | None] = mapped_column(Double, nullable=True)
    part_width: Mapped[float | None] = mapped_column(Double, nullable=True)
    part_thickness: Mapped[float | None] = mapped_column(Double, nullable=True)
    match_by: Mapped[str] = mapped_column(String(16), default="")
    # 上传后解析状态：pending=后台解析中（PDF 文字 + AI 读图），done=完成
    parse_state: Mapped[str] = mapped_column(String(16), nullable=False, default="done")
    note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
