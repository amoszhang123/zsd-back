from pydantic import BaseModel, Field


class DrawingBinding(BaseModel):
    """预览里一行文件的最终归属。rel_name 是压缩包内相对路径，作为行的唯一键。"""

    rel_name: str
    # 空 = 这份文件这次不上传（未匹配的可留空）
    order_id: str | None = None
    seq: int = 0
    enabled: bool = True
    # 序号/型号冲突时人工确认后仍按指定工单挂
    override_conflict: bool = False


class DrawingConfirmIn(BaseModel):
    upload_id: str
    bindings: list[DrawingBinding] = Field(default_factory=list)
    # 传错压缩包时整包替换：先移除本合同已有图纸记录，再挂本次的文件
    replace_existing: bool = False


class DrawingConfirmOut(BaseModel):
    created: int = 0
    skipped: int = 0
    replaced: int = 0
    warnings: list[str] = []


class DrawingOut(BaseModel):
    id: int
    contract_id: str = ""
    order_id: str | None = None
    seq: int = 0
    original_name: str = ""
    kind: str = "other"
    size: int = 0
    match_by: str = ""
    note: str = ""
    synced: bool = False
    local_url: str = ""
    oss_key: str = ""

    model_config = {"from_attributes": True}
