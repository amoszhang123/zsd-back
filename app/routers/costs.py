from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from fastapi.responses import StreamingResponse

from app import ai_client, ai_providers, ai_jobs, ai_ocr, audit
from app.config import settings
from app.cost_query import CostFilter
from app.database import get_db, scoped
from app.invoice_storage import (
    MAX_INVOICE_BYTES,
    MAX_INVOICES_PER_COST,
    delete_invoice_file,
    save_invoice_image,
    url_of,
)
from app.models.cost import CostBatch, CostInvoice, CostRecord
from app.models.inventory import Material
from app.routers.auth import get_current_user
from app.schemas.cost import (
    CostBatchIn,
    CostBatchOut,
    CostBillDraftOut,
    CostBillOcrStatusOut,
    CostGroupsOut,
    CostInvoiceOut,
    CostInvoiceUpdate,
    CostReimburseIn,
    CostReimburseOut,
    CostReimbursePreviewOut,
    CostRecordIn,
    CostRecordOut,
    CostRecordUpdate,
    CostStatsOut,
)

router = APIRouter(prefix="/api/costs", tags=["costs"])

# 已纳入库存后锁死的字段：它们决定「入了什么、入多少」。
# 单价/供应商/发票/备注/日期仍可改 —— 那些只影响金额统计，不影响账实，
# 事后补录发票不该变成麻烦。
LOCKED_WHEN_STOCKED = ("quantity", "category", "spec")
LOCKED_LABELS = {"quantity": "数量", "category": "类别", "spec": "规格"}


def _clean_invoice_meta(invoice_kind: str = "", invoice_no: str = "") -> tuple[str, str]:
    """票据元数据归一：票种只认 special/general，其余归空；发票号只留字母数字和连字符。"""
    import re

    kind = (invoice_kind or "").strip().lower()
    if kind not in ("special", "general"):
        kind = ""
    no = re.sub(r"\s+", "", str(invoice_no or ""))
    no = re.sub(r"[^0-9A-Za-z-]", "", no)[:40]
    return kind, no


def _clean_invoice_date(value) -> date | None:
    """发票开票日期：只认合法的 YYYY-MM-DD（或 date 对象），其余当没填。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _invoice_out(inv: CostInvoice) -> CostInvoiceOut:
    return CostInvoiceOut(
        id=inv.id,
        filename=inv.filename,
        size=inv.size,
        content_type=inv.content_type,
        url=url_of(inv.file_path),
        source=inv.source,
        uploaded_by=inv.uploaded_by,
        is_formal=bool(inv.is_formal),
        invoice_kind=inv.invoice_kind or "",
        invoice_no=inv.invoice_no or "",
        invoice_date=inv.invoice_date,
        created_at=inv.created_at,
    )


def invoices_of(db: Session, cost_ids: list[int]) -> dict[int, list[CostInvoiceOut]]:
    """一次把所有成本记录的发票查出来，避免列表页 N+1。

    按 cost_id 分组后返回；调用方拿 .get(id, []) 即可，不用判空。
    """
    if not cost_ids:
        return {}
    rows = (
        db.query(CostInvoice)
        .filter(CostInvoice.cost_id.in_(cost_ids))
        .order_by(CostInvoice.id.asc())
        .all()
    )
    grouped: dict[int, list[CostInvoiceOut]] = {}
    for inv in rows:
        grouped.setdefault(inv.cost_id, []).append(_invoice_out(inv))
    return grouped


def _to_out(
    record: CostRecord,
    material: Material | None = None,
    invoices: list[CostInvoiceOut] | None = None,
    batch: CostBatch | None = None,
) -> CostRecordOut:
    items = invoices or []
    return CostRecordOut(
        id=record.id,
        batch_id=record.batch_id,
        batch_no=batch.batch_no if batch else "",
        batch_invoice_amount=batch.invoice_amount if batch else 0,
        created_by_id=record.created_by_id or "",
        created_by_name=record.created_by_name or "",
        category=record.category,
        spec=record.spec,
        quantity=record.quantity,
        unit_price=record.unit_price,
        amount=round(record.unit_price * record.quantity, 2),
        supplier=record.supplier,
        invoiced=record.invoiced,
        # 对公票不可能「已报销」：老数据若两个都为真，按对公展示（无需报销）
        reimbursed=bool(record.reimbursed) and not bool(record.corporate),
        corporate=bool(record.corporate),
        remark=record.remark,
        purchase_date=record.purchase_date,
        material_id=record.material_id,
        material_code=material.code if material else "",
        material_name=material.name if material else "",
        stocked_qty=float(record.stocked_qty) if record.stocked_qty is not None else None,
        stocked_at=record.stocked_at,
        invoices=items,
        # 已开票却没图 = 纸质票还没拍，正是「只看缺票」要捞的那批
        invoice_missing=bool(record.invoiced and not items),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _material_of(db: Session, record: CostRecord) -> Material | None:
    if not record.material_id:
        return None
    # 用 query 而不是 db.get：get 走的是身份映射/直接加载，不经过
    # do_orm_execute，with_loader_criteria 的 is_test 条件不会生效。
    return db.query(Material).filter(Material.id == record.material_id).first()


def get_cost_or_404(db: Session, record_id: int) -> CostRecord:
    record = db.query(CostRecord).filter(CostRecord.id == record_id).first()
    if not record:
        raise HTTPException(404, f"成本记录不存在: #{record_id}")
    return record


def record_out(db: Session, record: CostRecord) -> CostRecordOut:
    """单条记录 → 出参（带物料名与发票）。web 与小程序共用，免得两边字段长得不一样。"""
    grouped = invoices_of(db, [record.id])
    batch = db.get(CostBatch, record.batch_id) if record.batch_id else None
    return _to_out(record, _material_of(db, record), grouped.get(record.id), batch)


def list_cost_records(db: Session) -> list[CostRecordOut]:
    """全部记录，筛选与统计都在前端做（小程序端也复用这个函数）。

    刻意不在这里加日期/类别查询参数：本项目其它列表页都是前端筛选，
    多一层服务端筛选会出现「服务端先过滤掉、前端再筛一遍」的双层过滤问题。
    """
    rows = (
        db.query(CostRecord, Material)
        .outerjoin(Material, Material.id == CostRecord.material_id)
        .order_by(CostRecord.purchase_date.desc(), CostRecord.id.desc())
        .all()
    )
    grouped = invoices_of(db, [record.id for record, _ in rows])
    # 批次一次查完：列表可能有几百行，逐行 get 会把接口拖慢
    batch_ids = {r.batch_id for r, _ in rows if r.batch_id}
    batches = (
        {b.id: b for b in db.query(CostBatch).filter(CostBatch.id.in_(batch_ids)).all()}
        if batch_ids
        else {}
    )
    return [
        _to_out(record, material, grouped.get(record.id), batches.get(record.batch_id))
        for record, material in rows
    ]


def attach_invoice(
    db: Session,
    record: CostRecord,
    data: bytes,
    original_name: str,
    source: str,
    uploaded_by: str,
    is_formal: bool = False,
    invoice_kind: str = "",
    invoice_no: str = "",
    invoice_date: str = "",
) -> CostInvoice:
    """校验、落盘、建行。两个端（web / 小程序）共用这一条路径。

    上传即把「已开票」置真：票都到手了还标着未开票，会让「只看缺票」永远捞不到它。
    反过来删掉图不会自动改回未开票 —— 纸质票可能还在财务那里，交给人判断。

    is_formal：这张图是不是正式发票。收据 / 送货单 / 小票传成非正式，
    它们仍算「有图」，但不满足「有正式发票」，报销台账上会继续缺。
    """
    # 数量校验必须用 scoped：只查列/聚合的语句不走 with_loader_criteria，
    # 测试域会把生产域的票也数进来。
    existing = (
        db.query(func.count(CostInvoice.id))
        .filter(scoped(db, CostInvoice), CostInvoice.cost_id == record.id)
        .scalar()
        or 0
    )
    if existing >= MAX_INVOICES_PER_COST:
        raise HTTPException(
            400, f"一笔成本最多挂 {MAX_INVOICES_PER_COST} 张发票，请先删掉不需要的再传"
        )

    meta = save_invoice_image(data, original_name)
    invoice = CostInvoice(
        cost_id=record.id,
        file_path=meta["file_path"],
        filename=meta["filename"],
        size=meta["size"],
        content_type=meta["content_type"],
        source=source,
        uploaded_by=uploaded_by,
        is_formal=is_formal,
        invoice_kind=_clean_invoice_meta(invoice_kind, invoice_no)[0],
        invoice_no=_clean_invoice_meta(invoice_kind, invoice_no)[1],
        invoice_date=_clean_invoice_date(invoice_date),
    )
    db.add(invoice)
    record.invoiced = True
    db.commit()
    db.refresh(invoice)
    return invoice


def remove_invoice(db: Session, invoice: CostInvoice) -> int:
    """删一张发票：先删库行并提交，再删文件。

    顺序不能反：文件删早了而事务回滚，库里就留下一条指向空气的记录，
    前端会显示成裂图，还得手工清。反过来的代价只是一个孤儿文件。
    """
    cost_id = invoice.cost_id
    file_path = invoice.file_path
    db.delete(invoice)
    db.commit()
    delete_invoice_file(file_path)
    return cost_id


def create_cost_record(
    req: CostRecordIn, db: Session, allow_reimburse: bool = False
) -> CostRecordOut:
    """新建一条成本记录。web 与小程序共用，小程序那边只多一道管理员校验。

    刻意不接收 material_id / stocked_qty：入库的唯一入口是物料管理的 stock-in，
    新建时必然是「未入库」，两个端都不可能绕过那道流程。
    is_test 不用管 —— Session 的 before_flush 会按当前 token 自动打标。
    """
    # 经办人 = 当前登录人（谁录的这笔账）。web 端是后台账号，小程序是员工，
    # 都从同一个 actor 取，不在入参里让前端传 —— 传了就能被伪造成别人。
    who = audit.current_actor(db)
    record = CostRecord(
        **_normalize_reimburse(req.model_dump(), allow_reimburse),
        created_by_id=str(who.get("user_id") or ""),
        created_by_name=audit.display_name(db, str(who.get("user_name") or ""))[:50],
    )
    db.add(record)
    db.flush()
    audit.record(
        db, action="create", module="costs",
        target_id=str(record.id),
        target_label=f"成本 {record.category} ¥{(record.quantity or 0) * (record.unit_price or 0):g}",
        summary=f"新增成本：{record.category} {record.quantity:g}×{record.unit_price:g}"
                + (f"（{record.supplier}）" if record.supplier else ""),
        snapshot=audit.snapshot_of(record, _COST_LABELS),
    )
    db.commit()
    db.refresh(record)
    # 走 record_out 而不是 _to_out：让出参与 web 端逐字段一致（含空的 invoices 列表），
    # 多一次查询换两个端不会在字段上分叉，值得。
    return record_out(db, record)


def _is_super(user: dict | None) -> bool:
    """当前会话是不是超级管理员（报销状态只有超管能改）。

    与 require_super_admin / permissions 三处口径一致：岗位是「超级管理员」，
    或员工表上的 is_super 被授权。web 配置账号两者之一即可，小程序靠岗位。
    """
    from app.models.production import POSITION_SUPER_ADMIN

    if not user:
        return False
    return user.get("position") == POSITION_SUPER_ADMIN or bool(user.get("is_super"))


def _normalize_reimburse(values: dict, allow: bool = True) -> dict:
    """对公与已报销互斥：对公付款无需个人报销，统一在这里把 reimbursed 抹掉。

    放在写库的唯一入口（新建 / 编辑）而不是前端，是因为小程序也会写这两列，
    只在前端约束的话两个端迟早分叉。

    allow=False（非超管）时两个标记一律归零：报销状态只给超管操作，
    前端虽然隐藏了开关，但接口不能靠前端自觉。
    """
    if not allow:
        values["reimbursed"] = False
        values["corporate"] = False
        return values
    if values.get("corporate"):
        values["reimbursed"] = False
    return values


_COST_LABELS = {
    "category": "类别", "spec": "规格", "quantity": "数量", "unit_price": "单价",
    "supplier": "供应商", "invoiced": "是否开票", "remark": "备注",
    "purchase_date": "采购日期", "reimbursed": "是否已报销", "corporate": "是否对公",
}


# ============================ 采购单（批次） ============================

def _batch_total(db: Session, batch_id: int) -> tuple[float, int]:
    """一张单的明细合计与条数。金额按 单价×数量 现算，和明细口径一致。"""
    rows = (
        db.query(CostRecord.quantity, CostRecord.unit_price)
        .filter(scoped(db, CostRecord), CostRecord.batch_id == batch_id)
        .all()
    )
    return round(sum((q or 0) * (p or 0) for q, p in rows), 2), len(rows)


def _batch_out(db: Session, batch: CostBatch) -> CostBatchOut:
    invoices = (
        db.query(CostInvoice)
        .filter(scoped(db, CostInvoice), CostInvoice.batch_id == batch.id)
        .order_by(CostInvoice.id.asc())
        .all()
    )
    total, count = _batch_total(db, batch.id)
    return CostBatchOut(
        id=batch.id,
        batch_no=batch.batch_no,
        supplier=batch.supplier or "",
        purchase_date=batch.purchase_date,
        remark=batch.remark or "",
        invoice_amount=batch.invoice_amount or 0,
        total_amount=total,
        item_count=count,
        created_by_id=batch.created_by_id or "",
        created_by_name=batch.created_by_name or "",
        invoices=[_invoice_out(inv) for inv in invoices],
    )


@router.get("/batches", response_model=list[CostBatchOut])
def list_batches(db: Session = Depends(get_db)):
    """所有采购单（带发票与合计）。旧全量接口，P0 起只作为兼容/回滚入口保留。

    P0 起改走 cost_query.list_batches_fast：原来是每张单 1 次发票 + 1 次明细合计
    （N+1），几百张单就是几百次 SQL；现在固定 3 次查询。
    """
    from app.cost_query import list_batches_fast

    return list_batches_fast(db)


def create_batch_core(
    req: CostBatchIn,
    db: Session,
    allow_reimburse: bool = False,
) -> CostBatchOut:
    """建一张采购单：一次买多个物品，发票挂在单上。

    明细仍然各存一条 cost_records，所以入库（stock-in）逻辑一行都不用改 ——
    每个物品还是单独选物料编码、单独入库。

    明细冗余写单头的 supplier / purchase_date：列表筛选、分类统计、导出
    都是按明细行算的，只读批次的话这些全要改，而多存两个字段没有行为代价。
    """
    if not req.items:
        raise HTTPException(400, "至少要有 1 个物品")

    now = datetime.now()
    who = audit.current_actor(db)
    by_id = str(who.get("user_id") or "")
    by_name = audit.display_name(db, str(who.get("user_name") or ""))[:50]

    batch = CostBatch(
        batch_no=f"CB{now:%Y%m%d%H%M%S}",
        supplier=req.supplier.strip(),
        purchase_date=req.purchase_date,
        remark=req.remark.strip(),
        invoice_amount=req.invoice_amount or 0,
        created_by_id=by_id,
        created_by_name=by_name,
    )
    db.add(batch)
    db.flush()

    total = 0.0
    for item in req.items:
        item_values = _normalize_reimburse(
            item.model_dump(exclude={"supplier", "purchase_date"}), allow_reimburse
        )
        record = CostRecord(
            **item_values,
            supplier=req.supplier.strip(),
            purchase_date=req.purchase_date,
            batch_id=batch.id,
            created_by_id=by_id,
            created_by_name=by_name,
        )
        db.add(record)
        total += (item.quantity or 0) * (item.unit_price or 0)

    audit.record(
        db, action="create", module="costs",
        target_id=f"batch:{batch.id}",
        target_label=f"采购单 {batch.batch_no}",
        summary=f"新建采购单 {batch.batch_no}：{len(req.items)} 个物品，合计 ¥{total:g}"
                + (f"（{batch.supplier}）" if batch.supplier else ""),
    )
    db.commit()
    db.refresh(batch)
    return _batch_out(db, batch)


@router.post("/batches", response_model=CostBatchOut)
def create_batch(
    req: CostBatchIn,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """建采购单（路由壳）：报销标记是否可写由超管身份决定。"""
    return create_batch_core(req, db, allow_reimburse=_is_super(user))


@router.post("/batches/{batch_id}/invoices", response_model=CostInvoiceOut)
async def upload_batch_invoice(
    batch_id: int,
    file: UploadFile = File(...),
    is_formal: bool = Form(False),
    invoice_kind: str = Form(""),
    invoice_no: str = Form(""),
    invoice_date: str = Form(""),
    source: str = "web",
    db: Session = Depends(get_db),
):
    """给采购单传发票。一张单可挂多张（专票 + 销货清单）。"""
    batch = db.get(CostBatch, batch_id)
    if not batch:
        raise HTTPException(404, f"采购单不存在: #{batch_id}")

    existing = (
        db.query(func.count(CostInvoice.id))
        .filter(scoped(db, CostInvoice), CostInvoice.batch_id == batch_id)
        .scalar()
        or 0
    )
    if existing >= MAX_INVOICES_PER_COST:
        raise HTTPException(
            400, f"一张采购单最多挂 {MAX_INVOICES_PER_COST} 张发票，请先删掉不需要的再传"
        )

    data = await file.read()
    meta = save_invoice_image(data, file.filename or "")
    invoice = CostInvoice(
        cost_id=0,
        batch_id=batch_id,
        file_path=meta["file_path"],
        filename=meta["filename"],
        size=meta["size"],
        content_type=meta["content_type"],
        source=source,
        uploaded_by=audit.current_actor(db).get("user_name", "")[:50],
        is_formal=is_formal,
        invoice_kind=_clean_invoice_meta(invoice_kind, invoice_no)[0],
        invoice_no=_clean_invoice_meta(invoice_kind, invoice_no)[1],
        invoice_date=_clean_invoice_date(invoice_date),
    )
    db.add(invoice)
    # 票到手就标记已开票，否则「只看缺票」永远捞不到它
    batch.invoiced = True
    db.commit()
    db.refresh(invoice)
    return _invoice_out(invoice)


# ==================== 服务端筛选 / 分组分页 / 统计 / 导出（P0 性能改造） ====================
# ⚠ 这些静态路径必须声明在 /{record_id} 之前：FastAPI 按声明顺序匹配。
# 旧的全量接口 GET "" 与 GET /batches 保留作回滚兜底，前端已切到下面这组。

@router.get("/groups", response_model=CostGroupsOut)
def list_cost_groups(f: CostFilter = Depends(), db: Session = Depends(get_db)):
    """按组游标分页：一张采购单（含全部物品）或一条散单为一组，组内不拆页。"""
    from app.cost_query import list_groups

    return list_groups(db, f)


@router.get("/stats", response_model=CostStatsOut)
def cost_stats(f: CostFilter = Depends(), db: Session = Depends(get_db)):
    """统计与筛选项全部用 SQL 算，前端不再需要全量数据做聚合。"""
    from app.cost_query import stats

    return stats(db, f)


@router.get("/reimburse/preview", response_model=CostReimbursePreviewOut)
def reimburse_preview(
    by: str = Query(""),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """批量报销弹窗的行与合计。资格在后端重算，与 batch_reimburse 同一口径。"""
    if not _is_super(user):
        raise HTTPException(403, "只有超级管理员可以进行批量报销")
    from app.cost_query import reimburse_preview as preview

    return preview(db, by)


@router.get("/export")
def export_costs(f: CostFilter = Depends(), db: Session = Depends(get_db)):
    """按当前筛选条件导出 xlsx，不受分页限制。

    列顺序与前端导出一致：日期/经办人/类别/规格/数量/单价/金额，末行汇总金额。
    逐批 yield_per 写行，几万行也不会把内存吃满。
    """
    import io
    from urllib.parse import quote

    from openpyxl import Workbook
    from openpyxl.styles import Font

    from app.cost_query import filtered_records

    wb = Workbook()
    ws = wb.active
    ws.title = "支出明细"
    ws.append(["日期", "经办人", "类别", "规格", "数量", "单价", "金额"])
    for c in ws[1]:
        c.font = Font(bold=True)

    total = 0.0
    for r in filtered_records(db, f):
        amount = round((r.unit_price or 0) * (r.quantity or 0), 2)
        total = round(total + amount, 2)
        ws.append([
            r.purchase_date.isoformat() if r.purchase_date else "",
            r.created_by_name or "", r.category or "", r.spec or "",
            r.quantity or 0, r.unit_price or 0, amount,
        ])

    last = ws.max_row + 1
    ws.cell(row=last, column=1, value="合计")
    ws.merge_cells(start_row=last, start_column=1, end_row=last, end_column=6)
    total_cell = ws.cell(row=last, column=7, value=total)
    total_cell.font = Font(bold=True)
    for i, w in enumerate([14, 14, 14, 34, 10, 12, 14], start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    label = f.start_date or (f"{f.month}-01" if f.month else "") or "全部"
    if f.end_date:
        label = f"{label}_{f.end_date}"
    filename = f"成本支出明细-{label}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/reimburse", response_model=CostReimburseOut)
def batch_reimburse(
    req: CostReimburseIn,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """批量报销：把选中的「待报销 + 有正式发票」支出一次标记为已报销。

    资格在后端重算，不信前端列表：对公无需报销、已报销重复点、没有正式发票
    的都跳过并回报原因（前端按同一口径选出来的，正常不会出现）。
    只有超管能调 —— 与单条改报销状态是同一道门。
    """
    if not _is_super(user):
        raise HTTPException(403, "只有超级管理员可以进行批量报销")

    rows = (
        db.query(CostRecord)
        .filter(CostRecord.id.in_(req.ids))
        .all()
    )
    by_id = {r.id: r for r in rows}

    # 一次查出这批记录/采购单下的全部正式票，避免逐条 count
    cost_ids = [r.id for r in rows if not r.batch_id]
    batch_ids = {r.batch_id for r in rows if r.batch_id}
    formal_costs: set[int] = set()
    formal_batches: set[int] = set()
    if cost_ids:
        formal_costs = {
            cid for (cid,) in db.query(CostInvoice.cost_id)
            .filter(scoped(db, CostInvoice), CostInvoice.cost_id.in_(cost_ids),
                    CostInvoice.is_formal.is_(True))
            .distinct()
        }
    if batch_ids:
        formal_batches = {
            bid for (bid,) in db.query(CostInvoice.batch_id)
            .filter(scoped(db, CostInvoice), CostInvoice.batch_id.in_(batch_ids),
                    CostInvoice.is_formal.is_(True))
            .distinct()
        }

    updated = 0
    skipped = 0
    total = 0.0
    warnings: list[str] = []
    changed: list[CostRecord] = []
    for rid in req.ids:
        r = by_id.get(rid)
        if not r:
            skipped += 1
            warnings.append(f"#{rid} 不存在或不属于当前数据域")
            continue
        if r.corporate:
            skipped += 1
            warnings.append(f"#{r.id} {r.category} 是对公付款，无需报销")
            continue
        if r.reimbursed:
            skipped += 1
            continue
        has_formal = (
            r.batch_id in formal_batches if r.batch_id else r.id in formal_costs
        )
        if not has_formal:
            skipped += 1
            warnings.append(f"#{r.id} {r.category} 没有正式发票，不能报销")
            continue
        r.reimbursed = True
        changed.append(r)
        updated += 1
        total += (r.quantity or 0) * (r.unit_price or 0)

    if changed:
        audit.record(
            db, action="update", module="costs",
            target_id="reimburse:" + ",".join(str(r.id) for r in changed[:20]),
            target_label=f"批量报销 {updated} 笔",
            summary=f"批量报销 {updated} 笔，合计 ¥{total:g}",
        )
        db.commit()

    return CostReimburseOut(
        updated=updated, skipped=skipped, total=round(total, 2), warnings=warnings[:20]
    )


@router.post("", response_model=CostRecordOut)
def create_cost(
    req: CostRecordIn,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return create_cost_record(req, db, allow_reimburse=_is_super(user))


@router.get("", response_model=list[CostRecordOut])
def list_costs(db: Session = Depends(get_db)):
    return list_cost_records(db)


# ⚠ /invoices/{id} 必须声明在 /{record_id} 之前：FastAPI 按声明顺序匹配，
# 反过来的话 DELETE /api/costs/invoices/5 会先命中 /{record_id}，
# 把 "invoices" 当整数解析，直接 422。
@router.delete("/invoices/{invoice_id}")
def delete_invoice(invoice_id: int, db: Session = Depends(get_db)):
    invoice = db.query(CostInvoice).filter(CostInvoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(404, f"发票不存在: #{invoice_id}")
    remove_invoice(db, invoice)
    return {"deleted": invoice_id}


# 同样必须排在 /{record_id} 之前，否则 "invoices" 会被当整数解析成 422。
@router.patch("/invoices/{invoice_id}", response_model=CostInvoiceOut)
def update_invoice(
    invoice_id: int,
    req: CostInvoiceUpdate,
    db: Session = Depends(get_db),
):
    """改一张票的「正式 / 非正式」。

    传错标记不用删了重传 —— 删掉再传会换 uuid 文件名，之前的聊天记录里
    贴过的链接就失效了。
    """
    invoice = db.query(CostInvoice).filter(CostInvoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(404, f"发票不存在: #{invoice_id}")
    if bool(invoice.is_formal) != req.is_formal:
        invoice.is_formal = req.is_formal
        audit.record(
            db, action="update", module="costs",
            target_id=f"invoice:{invoice.id}",
            target_label=f"发票 #{invoice.id}",
            summary=("标记为正式发票" if req.is_formal else "标记为非正式发票（收据/送货单）"),
        )
        db.commit()
        db.refresh(invoice)
    return _invoice_out(invoice)


@router.post("/{record_id}/invoices", response_model=CostRecordOut)
async def upload_invoice(
    record_id: int,
    file: UploadFile = File(...),
    is_formal: bool = Form(False),
    invoice_kind: str = Form(""),
    invoice_no: str = Form(""),
    invoice_date: str = Form(""),
    db: Session = Depends(get_db),
):
    """上传一张发票图（web 端）。小程序走 /api/mp/costs/{id}/invoices，逻辑同一条。"""
    record = get_cost_or_404(db, record_id)
    attach_invoice(
        db,
        record,
        await file.read(),
        file.filename or "",
        source="web",
        uploaded_by="web",
        is_formal=is_formal,
        invoice_kind=invoice_kind,
        invoice_no=invoice_no,
        invoice_date=invoice_date,
    )
    return record_out(db, record)


@router.patch("/{record_id}", response_model=CostRecordOut)
def update_cost(
    record_id: int,
    req: CostRecordUpdate,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = get_cost_or_404(db, record_id)
    changes = req.model_dump(exclude_unset=True)

    # 报销状态只有超管能改：财务口径不能由录账的人自己勾
    if ("reimbursed" in changes or "corporate" in changes) and not _is_super(user):
        raise HTTPException(403, "只有超级管理员可以修改报销 / 对公状态")

    if record.material_id:
        touched = [f for f in LOCKED_WHEN_STOCKED if f in changes]
        if touched:
            raise HTTPException(
                400,
                "这笔成本已纳入库存，"
                + "、".join(LOCKED_LABELS[f] for f in touched)
                + "不能再改（会与仓库台账对不上），请先到物料管理撤销入库",
            )

    # 只改了一个标记时也要按「改完之后」的状态判对公，否则把对公取消那一刻
    # 会连带把用户刚勾的已报销抹掉。
    if "corporate" in changes or "reimbursed" in changes:
        merged = {
            "corporate": bool(record.corporate),
            "reimbursed": bool(record.reimbursed),
        }
        merged.update(
            {k: bool(v) for k, v in changes.items() if k in ("corporate", "reimbursed")}
        )
        changes["corporate"] = merged["corporate"]
        changes["reimbursed"] = merged["reimbursed"] if not merged["corporate"] else False

    before = {k: getattr(record, k, None) for k in changes}
    for field, value in changes.items():
        setattr(record, field, value)
    diff = audit.changes_of(
        before, {k: getattr(record, k, None) for k in changes}, _COST_LABELS
    )
    if diff:
        audit.record(
            db, action="update", module="costs",
            target_id=str(record.id),
            target_label=f"成本 {record.category} ¥{(record.quantity or 0) * (record.unit_price or 0):g}",
            summary=audit.describe(diff), changes=diff,
        )
    db.commit()
    db.refresh(record)
    return record_out(db, record)


@router.delete("/{record_id}")
def delete_cost(record_id: int, db: Session = Depends(get_db)):
    record = get_cost_or_404(db, record_id)
    if record.material_id:
        raise HTTPException(
            400, "这笔成本已纳入库存，不能删除；请先到物料管理撤销入库"
        )

    audit.record(
        db, action="delete", module="costs",
        target_id=str(record.id),
        target_label=f"成本 {record.category} ¥{(record.quantity or 0) * (record.unit_price or 0):g}",
        summary=f"删除成本：{record.category} {record.quantity:g}×{record.unit_price:g}（{record.purchase_date}）",
        snapshot=audit.snapshot_of(record, _COST_LABELS),
    )

    # 连图一起真删：软删留着文件的话，「删了又传」会不停堆孤儿文件，
    # 而且隐私上等于没删。先记路径，提交成功后再动磁盘。
    paths = [
        inv.file_path
        for inv in db.query(CostInvoice).filter(CostInvoice.cost_id == record.id).all()
    ]
    db.query(CostInvoice).filter(CostInvoice.cost_id == record.id).delete(
        synchronize_session=False
    )
    db.delete(record)
    db.commit()
    for path in paths:
        delete_invoice_file(path)
    return {"deleted": record_id}


# ------------------------------------------------- 手写账单识别（新增采购单用）
def _bill_ocr_disabled_reason() -> str:
    if not settings.ai_enabled:
        return "AI 功能未启用（服务器 .env 需设置 AI_ENABLED=true）"
    if not settings.ai_ocr_enabled:
        return "拍照识别未启用（服务器 .env 需设置 AI_OCR_ENABLED=true）"
    if not ai_client.configured(ai_providers.PROVIDER_DEEPSEEK):
        return f"{ai_providers.missing_key_message(ai_providers.PROVIDER_DEEPSEEK)}，无法使用手写账单识别"
    return ""


@router.get("/ocr-bill/status", response_model=CostBillOcrStatusOut)
def cost_bill_ocr_status(user: dict = Depends(get_current_user)):
    """手写账单识别是否可用（不暴露 key）；前端据此置灰按钮并显示原因。"""
    reason = _bill_ocr_disabled_reason()
    return CostBillOcrStatusOut(
        enabled=not reason,
        model=(settings.vision_model or "deepseek-flash").strip(),
        reason=reason,
    )


@router.post("/ocr-bill", response_model=CostBillDraftOut)
def cost_bill_ocr(
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """上传手写送货单/收据/账单照片 → 返回新增采购单草稿（不落盘不记账）。

    同步调用视觉模型（和拍照记账一致，不走 ai_jobs 队列，避免排在出程序等长任务后面）；
    用户核对/修改后由前端走现有 POST /api/costs/batches 建采购单，
    识别照片可一并作为非正式单据图挂到采购单上。
    """
    reason = _bill_ocr_disabled_reason()
    if reason:
        raise HTTPException(400, reason)
    limit = int(settings.ai_daily_token_limit or 0)
    used = ai_jobs.daily_tokens_used(db)
    if limit > 0 and used >= limit:
        raise HTTPException(429, f"今日 AI token 额度已用完（{used}/{limit}）")

    try:
        data = file.file.read(MAX_INVOICE_BYTES + 1)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"读取上传图片失败：{exc}") from exc

    actor_id = str(
        user.get("employee_id") or user.get("username") or user.get("phone") or ""
    )
    actor_name = str(user.get("name") or user.get("phone") or "")
    try:
        return ai_ocr.recognize_cost_bill(
            db,
            data,
            filename=file.filename or "",
            actor_id=actor_id,
            actor_name=actor_name,
        )
    except ai_ocr.OcrError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
