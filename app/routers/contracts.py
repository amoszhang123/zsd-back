import json
import logging
import re
import time
from datetime import date, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app import audit, contract_parse
from app.database import get_db, scoped
from app.models.contract_template import ContractTemplate
from app.models.contract import (
    ALLOWED_STATUS_TRANSITIONS,
    CONTRACT_STATUS_CANCELLED,
    CONTRACT_STATUS_CLOSED,
    CONTRACT_STATUSES,
    Contract,
    ContractItem,
    contract_in_production,
    in_production_map,
    unfinished_accepted_map,
)
from app.models.order import Order
from app.models.production import WorkOrderItem
from app.routers.orders import _build_steps
from app.schemas.contract import (
    ContractAmountUpdate,
    ContractDetail,
    ContractImport,
    ContractPageOut,
    ContractParseOut,
    ContractItemOut,
    ContractDeliveryUpdate,
    ContractItemDeliveryUpdate,
    ContractItemQuantityUpdate,
    ContractStatusUpdate,
    ContractSummary,
)

router = APIRouter(prefix="/api/contracts", tags=["contracts"])
log = logging.getLogger(__name__)


def _new_order_id(base: int, idx: int, taken: set[str]) -> str:
    """沿用现有 WO{n:05d}{字母}{字母} 格式；base 是毫秒时间戳，%100000 每 100 秒循环一次，
    因此必须查重重试，否则批量导入会撞主键。"""
    for attempt in range(2000):
        num = (base + idx + attempt) % 100000
        candidate = f"WO{num:05d}{chr(65 + idx % 26)}{chr(65 + (idx // 26) % 26)}"
        if candidate not in taken:
            taken.add(candidate)
            return candidate
    raise HTTPException(500, "工单号已用尽，请稍后重试")


def _to_summary(
    contract: Contract, in_production: bool = False, unfinished_accepted: int = 0
) -> ContractSummary:
    return ContractSummary(
        id=contract.id,
        purchase_no=contract.purchase_no,
        status=contract.status,
        in_production=in_production,
        unfinished_accepted=unfinished_accepted,
        party_a=contract.party_a,
        address=contract.address,
        bank_name=contract.bank_name,
        bank_account=contract.bank_account,
        tax_no=contract.tax_no,
        phone=contract.phone,
        signed_at=contract.signed_at,
        total_amount=contract.total_amount,
        amount_manual=contract.amount_manual,
        source_file=contract.source_file,
        item_count=len(contract.items),
        total_quantity=sum(item.quantity for item in contract.items),
        created_at=contract.created_at,
    )


def _parse_delivery_date(value: str) -> date | None:
    """把合同明细的交期解析成日期；解析不出来就返回 None，绝不猜。

    「1」「2」这类裸数字必须返回 None：它们既不是日期，也不能当 Excel 序列号
    （序列号 1 会变成 1900-01-01）。宁可让工单没有交期，也不要把脏数据
    伪造成一个看起来合理的日期 —— 那会直接污染生产管理的超期预警。
    """
    s = str(value or "").strip()
    if not s:
        return None

    m = re.match(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s)
    if m:
        year = int(m.group(3))
        year = year + 2000 if year < 100 else year
        try:
            return date(year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None

    # 纯数字只在明显是 Excel 日期序列号时才接受（20000 ≈ 1954 年，80000 ≈ 2118 年）
    if s.isdigit() and 20000 <= int(s) <= 80000:
        return date(1899, 12, 30) + timedelta(days=int(s))

    return None


def _locked_item_ids(db: Session, contract: Contract) -> set[int]:
    """已进过开工单的明细 id。这些明细的数量不允许再改，否则会与实际生产记录对不上。"""
    order_ids = [i.order_id for i in contract.items if i.order_id]
    if not order_ids:
        return set()
    worked = {
        row[0]
        for row in db.query(WorkOrderItem.order_id)
        .filter(WorkOrderItem.order_id.in_(order_ids))
        .distinct()
        .all()
    }
    return {i.id for i in contract.items if i.order_id in worked}


def _order_deadline_map(db: Session, contract: Contract) -> dict[str, date | None]:
    """order_id → 工单交期，一次查完，避免逐条明细懒加载。"""
    order_ids = [i.order_id for i in contract.items if i.order_id]
    if not order_ids:
        return {}
    rows = db.query(Order.id, Order.deadline).filter(Order.id.in_(order_ids)).all()
    return {oid: deadline for oid, deadline in rows}


def _to_detail(
    db: Session, contract: Contract, locked_ids: set[int] | None = None
) -> ContractDetail:
    locked_ids = locked_ids or set()
    deadlines = _order_deadline_map(db, contract)

    items = []
    synced = 0
    unparsed = 0
    for i in contract.items:
        deadline = deadlines.get(i.order_id) if i.order_id else None
        if deadline is not None:
            synced += 1
        if i.delivery.strip() and _parse_delivery_date(i.delivery) is None:
            unparsed += 1
        items.append(
            ContractItemOut.model_validate(i).model_copy(
                update={"locked": i.id in locked_ids, "order_deadline": deadline}
            )
        )

    return ContractDetail(
        **_to_summary(
            contract,
            contract_in_production(db, contract),
            len(unfinished_accepted_map(db, [contract.id]).get(contract.id, [])),
        ).model_dump(),
        deadline_synced=synced,
        delivery_unparsed=unparsed,
        items=items,
    )


@router.post("/parse", response_model=ContractParseOut)
async def parse_contract(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """解析上传的合同文件（xlsx / pdf），**不入库**。

    解析放在后端有三个必须的理由：AI 的 Key 不能进前端代码；
    PDF 的表格要靠 pdfplumber 按坐标还原；模板沉淀要落库。
    返回的是候选数据，前端让人确认（可编辑）之后才调 /import 提交。
    """
    content = await file.read()
    if not content:
        raise HTTPException(400, "文件是空的")
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(400, "文件超过 15MB，请确认是不是导错了文件")

    def lookup(fp: str):
        row = (
            db.query(ContractTemplate)
            .filter(scoped(db, ContractTemplate), ContractTemplate.fingerprint == fp)
            .first()
        )
        if not row:
            return None
        try:
            return json.loads(row.mapping or "{}")
        except ValueError:
            return None

    try:
        result = contract_parse.parse_contract_file(file.filename or "", content, lookup)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc

    # 沉淀映射：下次同一模板直接命中，不用再过一遍 AI（省钱也省时间）
    fp = result.get("fingerprint") or ""
    if fp:
        row = (
            db.query(ContractTemplate)
            .filter(scoped(db, ContractTemplate), ContractTemplate.fingerprint == fp)
            .first()
        )
        if row:
            row.hit_count = (row.hit_count or 0) + 1
            row.last_used_at = datetime.now()
        else:
            db.add(
                ContractTemplate(
                    fingerprint=fp,
                    header_text=str(result.get("sheet_name") or "")[:500],
                    mapping=json.dumps(
                        {"header_row": result.get("header_row"), "columns": result.get("columns")},
                        ensure_ascii=False,
                    ),
                )
            )
        db.commit()

    return ContractParseOut(**{k: v for k, v in result.items() if k in ContractParseOut.model_fields})


@router.post("/import", response_model=ContractDetail)
def import_contract(
    payload: ContractImport,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    purchase_no = payload.purchase_no.strip()
    if not purchase_no:
        raise HTTPException(400, "采购单号不能为空，无法生成合同id")

    contract_id = f"HT{purchase_no}"
    if db.query(Contract).filter(Contract.id == contract_id).first():
        raise HTTPException(409, f"合同 {contract_id}（采购单号 {purchase_no}）已存在，不能重复导入")

    contract = Contract(
        id=contract_id,
        purchase_no=purchase_no,
        party_a=payload.party_a.strip(),
        address=payload.address.strip(),
        bank_name=payload.bank_name.strip(),
        bank_account=payload.bank_account.strip(),
        tax_no=payload.tax_no.strip(),
        phone=payload.phone.strip(),
        signed_at=payload.signed_at,
        total_amount=payload.total_amount,
        source_file=payload.source_file.strip(),
    )
    db.add(contract)
    db.flush()

    taken = {row[0] for row in db.query(Order.id).all()}
    base = int(time.time() * 1000)
    order_ids: list[str] = []

    for idx, item in enumerate(payload.items):
        order_id = _new_order_id(base, idx, taken)
        order_ids.append(order_id)
        db.add(
            Order(
                id=order_id,
                order_no=purchase_no,
                project_no=item.project_no,
                material_no=item.material_no,
                customer=contract.party_a,
                product=item.product,
                model=item.model,
                quantity=item.quantity,
                current_step=0,
                create_date=date.today(),
                # 交期能解析成日期才写入工单；解析不出就留空，不猜
                deadline=_parse_delivery_date(item.delivery),
            )
        )
        db.add(
            ContractItem(
                contract_id=contract_id,
                seq=item.seq or idx + 1,
                project_no=item.project_no,
                brand=item.brand,
                product=item.product,
                material_no=item.material_no,
                model=item.model,
                unit=item.unit,
                quantity=item.quantity,
                unit_price=item.unit_price,
                amount=item.amount,
                delivery=item.delivery,
                order_id=order_id,
            )
        )

    for order_id in order_ids:
        db.add_all(_build_steps(order_id))

    audit.record(
        db, action="import", module="contracts",
        target_id=contract.id, target_label=f"合同 {contract.purchase_no}",
        summary=f"导入合同：{contract.party_a}，{len(order_ids)} 张工单"
                + (f"（{contract.source_file}）" if contract.source_file else ""),
        snapshot=[
            {"label": "合同号", "value": contract.id},
            {"label": "采购单号", "value": contract.purchase_no},
            {"label": "甲方", "value": contract.party_a or ""},
            {"label": "合同总额", "value": f"{contract.total_amount or 0:g}"},
            {"label": "签订日期", "value": str(contract.signed_at or "")},
            {"label": "工单数", "value": str(len(order_ids))},
            {"label": "工单号", "value": "、".join(order_ids[:20]) + ("…" if len(order_ids) > 20 else "")},
            {"label": "来源文件", "value": contract.source_file or ""},
        ],
    )
    db.commit()
    db.refresh(contract)
    # 导入成功后自动在百度网盘授权根目录建 <合同号> 文件夹（后台做，未配置/未授权时静默跳过）
    try:
        from app import baidu_pan_sync

        background_tasks.add_task(baidu_pan_sync.ensure_contract_folder_bg, contract_id)
    except Exception:  # noqa: BLE001 - 建目录只是顺手同步，绝不能影响合同导入
        log.exception("登记百度网盘建目录任务失败 contract=%s", contract_id)
    return _to_detail(db, contract)


@router.get("", response_model=list[ContractSummary])
def list_contracts(db: Session = Depends(get_db)):
    contracts = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .order_by(Contract.created_at.desc(), Contract.id.desc())
        .all()
    )
    ids = [c.id for c in contracts]
    producing = in_production_map(db, ids)
    unfinished = unfinished_accepted_map(db, ids)
    return [
        _to_summary(c, c.id in producing, len(unfinished.get(c.id, []))) for c in contracts
    ]


@router.get("/page", response_model=ContractPageOut)
def list_contracts_page(
    status: str = Query("正常", description="状态分类：正常/暂停/取消/结案；all=全部"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """合同列表服务端分页 + 按状态分类查询；默认只展示「正常」状态的合同。

    同时返回各状态的总数（status_counts，含 all），前端状态页签直接显示数量，
    切换状态/改每页条数后由前端重新请求。
    """
    raw = (status or "").strip()
    show_all = raw in ("", "all", "全部")
    if not show_all and raw not in CONTRACT_STATUSES:
        raise HTTPException(400, f"未知合同状态：{raw}")

    conds = [scoped(db, Contract)]
    if not show_all:
        conds.append(Contract.status == raw)
    total = int(
        db.query(func.count(Contract.id)).filter(*conds).scalar() or 0
    )
    rows = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(*conds)
        .order_by(Contract.created_at.desc(), Contract.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    ids = [c.id for c in rows]
    producing = in_production_map(db, ids)
    unfinished = unfinished_accepted_map(db, ids)
    status_counts = {s: 0 for s in CONTRACT_STATUSES}
    all_count = 0
    for st, n in (
        db.query(Contract.status, func.count(Contract.id))
        .filter(scoped(db, Contract))
        .group_by(Contract.status)
        .all()
    ):
        cnt = int(n or 0)
        all_count += cnt
        if st in status_counts:
            status_counts[st] = cnt
    status_counts["all"] = all_count
    return ContractPageOut(
        items=[
            _to_summary(c, c.id in producing, len(unfinished.get(c.id, [])))
            for c in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        status="all" if show_all else raw,
        status_counts=status_counts,
    )


@router.get("/{contract_id}", response_model=ContractDetail)
def get_contract(contract_id: str, db: Session = Depends(get_db)):
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")
    return _to_detail(db, contract, _locked_item_ids(db, contract))


@router.patch("/{contract_id}/items/{item_id}", response_model=ContractDetail)
def update_contract_item_quantity(
    contract_id: str,
    item_id: int,
    req: ContractItemQuantityUpdate,
    db: Session = Depends(get_db),
):
    """修改单条合同明细的数量，并同步到对应工单。

    已进过开工单的明细拒绝修改（409）：数量一旦进入生产记录，再改会让完工数量、
    质检批次和进度对不上。
    """
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")

    item = next((i for i in contract.items if i.id == item_id), None)
    if not item:
        raise HTTPException(404, f"合同 {contract_id} 下没有明细 #{item_id}")

    if item.order_id and (
        db.query(WorkOrderItem.id).filter(WorkOrderItem.order_id == item.order_id).first()
    ):
        raise HTTPException(409, f"工单 {item.order_id} 已进入开工单，数量不可修改")

    old_qty = item.quantity
    item.quantity = req.quantity
    item.amount = round(req.quantity * item.unit_price, 2)
    item.updated_at = datetime.now()

    if item.order_id:
        order = db.get(Order, item.order_id)
        if order:
            order.quantity = req.quantity

    # 人工填过总金额的合同不按明细重算，否则改一次数量就把手填的合同总额冲掉
    if not contract.amount_manual:
        contract.total_amount = round(sum(i.amount for i in contract.items), 2)

    audit.record(
        db, action="update", module="contracts",
        target_id=f"{contract_id}#{item_id}",
        target_label=f"合同 {contract.contract_no or contract_id} 明细 #{item_id}",
        summary="修改合同明细数量",
        changes=audit.changes_of(
            {"quantity": old_qty}, {"quantity": item.quantity}, {"quantity": "数量"}
        ),
    )
    db.commit()
    db.refresh(contract)
    return _to_detail(db, contract, _locked_item_ids(db, contract))


@router.patch("/{contract_id}/delivery", response_model=ContractDetail)
def update_contract_delivery(
    contract_id: str,
    req: ContractDeliveryUpdate,
    db: Session = Depends(get_db),
):
    """统一修改整份合同的交期，同步所有明细与它们对应的工单。

    客户发来的合同基本都是一个交期，逐条改既多余又容易漏。
    与单条改交期的规则一致：已开工的也允许改（交期是计划，不影响完工数）。

    返回里带 items_updated / orders_updated 的统计放在审计摘要里，
    前端另有一次二次确认，提示"即将改动 N 张工单"。
    """
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")

    raw = (req.delivery or "").strip()
    parsed = _parse_delivery_date(raw) if raw else None
    if raw and parsed is None:
        raise HTTPException(400, f"「{raw}」不是有效日期，请按 2026-12-10 这样填写")

    before = sorted({(i.delivery or "").strip() for i in contract.items if (i.delivery or "").strip()})
    before_text = "、".join(before) if before else "空"
    if len(before) == 1 and before[0] == raw:
        return _to_detail(db, contract, _locked_item_ids(db, contract))

    now = datetime.now()
    items_touched = 0
    for item in contract.items:
        if (item.delivery or "") != raw:
            items_touched += 1
        item.delivery = raw
        item.updated_at = now

    order_ids = [i.order_id for i in contract.items if i.order_id]
    orders_touched = 0
    if order_ids:
        orders = db.query(Order).filter(Order.id.in_(order_ids)).all()
        for order in orders:
            if order.deadline != parsed:
                orders_touched += 1
            order.deadline = parsed

    audit.record(
        db, action="update", module="contracts",
        target_id=contract_id,
        target_label=f"合同 {contract.purchase_no or contract_id}",
        summary=f"统一修改交期：{before_text} → {raw or '空'}"
                f"（{items_touched} 条明细 / {orders_touched} 张工单）",
        changes=[{
            "field": "delivery", "label": "合同交期",
            "before": before_text, "after": raw or "空",
        }],
    )
    db.commit()
    return _to_detail(db, contract, _locked_item_ids(db, contract))


@router.patch("/{contract_id}/items/{item_id}/delivery", response_model=ContractDetail)
def update_contract_item_delivery(
    contract_id: str,
    item_id: int,
    req: ContractItemDeliveryUpdate,
    db: Session = Depends(get_db),
):
    """修改单条合同明细的交期，并同步到对应工单。

    与改数量不同：**已开工的明细也允许改交期**。数量进生产记录后改了会让完工数、
    质检批次对不上，而交期只是计划时间 —— 客户改期是常事，拦着反而要人工绕。
    """
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")

    item = next((i for i in contract.items if i.id == item_id), None)
    if not item:
        raise HTTPException(404, f"合同 {contract_id} 下没有明细 #{item_id}")

    raw = (req.delivery or "").strip()
    parsed = _parse_delivery_date(raw) if raw else None
    if raw and parsed is None:
        # 宁可拒绝也不要把工单交期清空：清空后这张单在生产管理里就不再参与超期预警
        raise HTTPException(
            400, f"「{raw}」不是有效日期，请按 2026-12-10 这样填写"
        )

    old = item.delivery or ""
    old_deadline = None
    order = db.get(Order, item.order_id) if item.order_id else None
    if order:
        old_deadline = order.deadline

    if old == raw and (not order or old_deadline == parsed):
        return _to_detail(db, contract, _locked_item_ids(db, contract))

    item.delivery = raw
    item.updated_at = datetime.now()
    if order:
        order.deadline = parsed

    changes = [{
        "field": "delivery", "label": "交期",
        "before": str(old_deadline or old or "空"),
        "after": str(parsed or raw or "空"),
    }]
    audit.record(
        db, action="update", module="contracts",
        target_id=f"{contract_id}#{item_id}",
        target_label=f"合同 {contract.purchase_no or contract_id} 明细 #{item_id}",
        summary=f"修改交期：{changes[0]['before']} → {changes[0]['after']}"
                + (f"（已同步工单 {item.order_id}）" if order else "（该明细无工单）"),
        changes=changes,
    )
    db.commit()
    return _to_detail(db, contract, _locked_item_ids(db, contract))


@router.patch("/{contract_id}/amount", response_model=ContractDetail)
def update_contract_amount(
    contract_id: str, req: ContractAmountUpdate, db: Session = Depends(get_db)
):
    """改合同总金额。

    导入的 Excel 未必带单价，算出来的总金额常常是 0，实际合同额只能人工补。
    人工填过之后 amount_manual=True，之后改明细数量不再按明细覆盖它；
    传 reset=True 则按明细的含税金额重新汇总，并把标记清回自动。
    """
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")

    old_amount = contract.total_amount
    if req.reset:
        contract.total_amount = round(sum(i.amount for i in contract.items), 2)
        contract.amount_manual = False
    elif req.total_amount is None:
        raise HTTPException(400, "请提供 total_amount，或用 reset=true 按明细重算")
    else:
        contract.total_amount = round(req.total_amount, 2)
        contract.amount_manual = True

    if float(old_amount or 0) != float(contract.total_amount or 0):
        audit.record(
            db, action="update", module="contracts",
            target_id=contract.id, target_label=f"合同 {contract.purchase_no}",
            summary="修改合同总金额" + ("（按明细重算）" if req.reset else ""),
            changes=[{
                "field": "total_amount", "label": "合同总额",
                "before": f"{old_amount or 0:g}", "after": f"{contract.total_amount or 0:g}",
            }],
        )
    db.commit()
    db.refresh(contract)
    return _to_detail(db, contract, _locked_item_ids(db, contract))


@router.patch("/{contract_id}/status", response_model=ContractDetail)
def update_contract_status(
    contract_id: str, req: ContractStatusUpdate, db: Session = Depends(get_db)
):
    """变更合同状态。

    流转规则：正常 ⇄ 暂停 可来回；取消、结案是终态不可逆。
    已投产（任一工单已到投产/加工或之后环节）的合同不能取消，只能暂停后等结款再结案 ——
    东西已经在做了，取消对不上实物。
    结案还要求所有已接单的工单都走到终态（出货），否则结案后那些工单再也推不动。
    """
    contract = (
        db.query(Contract)
        .options(joinedload(Contract.items))
        .filter(Contract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")

    current, target = contract.status, req.status
    if target == current:
        return _to_detail(db, contract, _locked_item_ids(db, contract))

    allowed = ALLOWED_STATUS_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        if not allowed:
            raise HTTPException(409, f"合同已是「{current}」终态，不能再变更状态")
        raise HTTPException(409, f"合同状态不能从「{current}」变更为「{target}」")

    if target == CONTRACT_STATUS_CANCELLED and contract_in_production(db, contract):
        raise HTTPException(
            409,
            f"合同 {contract_id} 已投产（有工单进入投产/加工或之后环节），不能取消，只能暂停后结案",
        )

    if target == CONTRACT_STATUS_CLOSED:
        unfinished = unfinished_accepted_map(db, [contract.id]).get(contract.id, [])
        if unfinished:
            preview = "、".join(f"{o['id']}（{o['status']}）" for o in unfinished[:5])
            if len(unfinished) > 5:
                preview += f" 等共 {len(unfinished)} 张"
            raise HTTPException(
                409,
                f"合同 {contract_id} 还有已接单但未完结的工单，不能结案：{preview}。"
                f"等它们全部走到出货后再结案",
            )

    contract.status = target
    # 结案后清本地图纸热缓存：OSS 档案与数据库记录都保留，需要时按 oss_key 拉回。
    # 图纸包动辄上百 MB，留在热目录里几个月就足以把磁盘吃满。
    if target == CONTRACT_STATUS_CLOSED:
        from app.drawing_storage import purge_local

        try:
            removed = purge_local(contract.id)
            if removed:
                log.info("合同 %s 结案，清理本地图纸文件 %s 个（云端档案保留）", contract.id, removed)
        except Exception:
            log.exception("合同 %s 结案清本地图纸失败，不影响状态变更", contract.id)
    audit.record(
        db, action="update", module="contracts",
        target_id=contract.id, target_label=f"合同 {contract.purchase_no}",
        summary=f"合同状态：{current} → {target}",
        changes=[{"field": "status", "label": "合同状态", "before": current, "after": target}],
    )
    db.commit()
    db.refresh(contract)
    return _to_detail(db, contract, _locked_item_ids(db, contract))
