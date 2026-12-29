from datetime import date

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
    # 百度网盘拉取批次专用：合同里已有同名资料时，人工确认后覆盖旧资料
    replace_duplicate: bool = False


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


class DrawingBatchPdfIn(BaseModel):
    """批量打印图纸：一次把多张工单的图纸合成一个 PDF。

    现场一次勾选上百张（131 张）很常见，原 100 上限会直接 422 挡住；
    提到 500 足够覆盖整页全选，再大请分批选择。
    """

    order_ids: list[str] = Field(min_length=1, max_length=500)
    label_scale: float = Field(default=0.7, ge=0.35, le=1.4)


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


class ProgramTaskOut(BaseModel):
    """编程页的一条「程序任务」。

    口径：合同上传过资料（drawing_files 有记录），且这张工单**同时**匹配到了
    PDF 图纸和 STEP/3D 源文件。没有编程资料的单不进这个列表 —— 编程人员
    打开就要能直接拿到图纸和 3D 模型，不用自己再去接单管理里翻。
    """

    id: str
    order_no: str = ""
    project_no: str = ""
    material_no: str = ""
    contract_id: str = ""
    contract_seq: str = ""
    contract_status: str = ""
    product: str = ""
    model: str = ""
    customer: str = ""
    quantity: int = 0
    priority: str = ""
    current_step: int = 0
    status: str = ""
    machining_minutes: float | None = None
    machining_source: str = ""
    estimated_hours: float = 0
    create_date: date | None = None
    deadline: date | None = None
    # 资料情况：数量用于列表上的角标，文件名用于 hover 时看清具体是哪几份
    drawing_count: int = 0
    pdf_count: int = 0
    step_count: int = 0
    pdf_files: list[str] = []
    step_files: list[str] = []
    # 与 pdf_files / step_files 下标一一对应的资料记录 id（编程页点击标签下载原文件用）
    pdf_drawing_ids: list[int] = []
    step_drawing_ids: list[int] = []
    # 最近一次 AI 出程序任务：状态 / 失败原因 / 产物（done 时才有）
    ai_status: str = ""
    ai_job_id: int | None = None
    ai_error: str = ""
    ai_outputs: list[dict] = []
