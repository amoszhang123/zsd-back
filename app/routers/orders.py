import base64
import io
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app import audit
from app.database import get_db, scoped
from app.models.cash import DIRECTION_OUT, CashEntry, CashVoucher
from app.models.contract import Contract, ContractItem, blocked_orders
from app.models.drawing import DrawingFile
from app.models.order import (
    MATERIAL_PREP_ENABLED,
    ORDER_STATUS_FULFILLED,
    ORDER_STATUS_LABELS,
    ORDER_TYPE_FULL_OUTSOURCE,
    ORDER_TYPE_HALF_OUTSOURCE,
    ORDER_TYPE_SELF,
    PROGRAM_STEP,
    PRODUCTION_STEP,
    SHIPPING_STEP,
    STEP_KEYS,
    STEP_LABELS,
    Order,
    OrderStep,
    QualityResult,
    batch_confirm_target_step,
    confirm_target_step,
    hours_from_machining_minutes,
    resolve_order_status,
)
from app.models.production import (
    Employee,
    OrderContribution,
    WorkOrder,
    WorkOrderEmployee,
    WorkOrderItem,
    in_production_order_ids,
)
from app.models.quality import (
    QcInspection,
    RepairOrder,
    ReworkOrder,
    ScrapOrder,
)
from app.models.shipment import ShipmentItem, overridden_order_ids, shipped_qty_map
from app.order_label import LabelData, order_qr_image, render_label
from app.schemas.order import (
    BatchConfirmRequest,
    BatchConfirmResponse,
    BatchConfirmSkipped,
    MachiningUpdate,
    OrderCreate,
    OrderImportRow,
    OrderLabelPagesOut,
    OrderLabelRequest,
    OrderResponse,
    OrderUpdate,
    OrderWorkOrderOut,
    QuickProductionRequest,
    QuickProductionResponse,
    UndoConfirmResponse,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.get("/flow-config")
def get_flow_config():
    """流程开关的只读配置，给前端决定界面用。

    这里必须声明在 /{order_id} 之前，否则 "flow-config" 会被当成工单号吃掉。

    目前只暴露备料环节：material_prep_enabled=False 时，接单管理要隐藏
    「跳过备料阶段」勾选框、备料管理页只渲染空状态提示；
    后端把这个常量改回 True，前端会自动恢复出勾选框与任务列表。
    """
    return {"material_prep_enabled": MATERIAL_PREP_ENABLED}


def _build_steps(order_id: str) -> list[OrderStep]:
    return [
        OrderStep(
            order_id=order_id,
            step_key=STEP_KEYS[i],
            step_label=STEP_LABELS[i],
            status="processing" if i == 0 else "waiting",
            operator="管理员" if i == 0 else None,
            time=None,
            sort_order=i,
        )
        for i in range(8)
    ]


def _contract_map(db: Session, order_ids: list[str]) -> dict[str, tuple[str, str]]:
    """订单 → (所属合同 id, 合同状态)。工单是通过合同导入产生的才有值。

    带上状态是给前端置灰用的：合同处于暂停/取消/结案时，它的待确认工单不能再接单。
    """
    if not order_ids:
        return {}
    rows = (
        db.query(ContractItem.order_id, ContractItem.contract_id, Contract.status)
        .join(Contract, Contract.id == ContractItem.contract_id)
        .filter(ContractItem.order_id.in_(order_ids))
        .all()
    )
    return {order_id: (contract_id, status) for order_id, contract_id, status in rows}


def _drawing_count_map(db: Session, order_ids: list[str]) -> dict[str, int]:
    """工单 → 已挂图纸数。只查列，显式 scoped，别漏掉测试数据域过滤。"""
    if not order_ids:
        return {}
    rows = (
        db.query(DrawingFile.order_id, func.count(DrawingFile.id))
        .filter(scoped(db, DrawingFile))
        .filter(DrawingFile.order_id.in_(order_ids))
        .group_by(DrawingFile.order_id)
        .all()
    )
    return {oid: n for oid, n in rows if oid}


def _drawing_pdf_count_map(db: Session, order_ids: list[str]) -> dict[str, int]:
    """工单 → 其中 kind='pdf' 的图纸数。批量打印只认这个，3D 文件打不出来。"""
    if not order_ids:
        return {}
    rows = (
        db.query(DrawingFile.order_id, func.count(DrawingFile.id))
        .filter(scoped(db, DrawingFile))
        .filter(DrawingFile.order_id.in_(order_ids), DrawingFile.kind == "pdf")
        .group_by(DrawingFile.order_id)
        .all()
    )
    return {oid: n for oid, n in rows if oid}


def _to_response(
    order: Order,
    contract_id: str = "",
    contract_status: str = "",
    quality_results: list | None = None,
    in_production_ids: set[str] | None = None,
    shipped_qty: dict[str, int] | None = None,
    qc_override_shipped: bool = False,
    contract_seq: str = "",
    drawing_count: int = 0,
    drawing_pdf_count: int = 0,
) -> dict:
    steps = sorted(order.steps, key=lambda s: s.sort_order) if order.steps else []
    # 出货阶段有三种说法：待出货（一件没发）/ 待出货（已出 8/12）/ 已完结（够数）。
    # 完结只能看 fulfilled_at —— step 7 是流水线最后一步，出没出完它都停在 7。
    status = resolve_order_status(order, in_production_ids)
    if order.fulfilled_at:
        status = ORDER_STATUS_FULFILLED
    elif order.current_step == SHIPPING_STEP:
        done = (shipped_qty or {}).get(order.id, 0)
        if done > 0:
            status = f"待出货（已出 {done}/{order.quantity}）"
    return {
        "id": order.id,
        "order_no": order.order_no,
        "project_no": order.project_no,
        "material_no": order.material_no,
        "customer": order.customer,
        "product": order.product,
        "model": order.model,
        "quantity": order.quantity,
        "estimated_hours": order.estimated_hours,
        "machining_minutes": order.machining_minutes,
        "machining_source": order.machining_source or "",
        "priority": order.priority,
        "order_type": order.order_type,
        "outsource_vendor": order.outsource_vendor or "",
        "outsource_unit_price": order.outsource_unit_price,
        "current_step": order.current_step,
        "status": status,
        "contract_id": contract_id,
        "contract_status": contract_status,
        # 合同明细序号，与订单码标签右上角是同一个数（都走 _label_seq_map）
        "contract_seq": contract_seq,
        "drawing_count": drawing_count,
        "drawing_pdf_count": drawing_pdf_count,
        # 这张单是在「历史补偿模式」下绕过终检出的货：详情页据此标「历史补录」
        "qc_override_shipped": qc_override_shipped,
        "create_date": order.create_date,
        "deadline": order.deadline,
        "steps": [
            {"key": s.step_key, "label": s.step_label, "status": s.status, "operator": s.operator, "time": s.time}
            for s in steps
        ],
        "materials": [
            {"name": m.name, "stock": m.stock, "required": m.required, "status": m.status}
            for m in order.materials
        ],
        "quality_results": quality_results or [],
    }


def _quality_results_map(db: Session, order_ids: list[str]) -> dict[str, list[dict]]:
    """订单 → 各阶段质检汇总，由 qc_inspections 批次累计而来（旧 quality_results 表已退役）。"""
    if not order_ids:
        return {}
    batches = (
        db.query(QcInspection)
        .filter(QcInspection.order_id.in_(order_ids))
        .order_by(QcInspection.created_at, QcInspection.id)
        .all()
    )

    grouped: dict[str, dict[str, dict]] = {}
    for b in batches:
        stage = grouped.setdefault(b.order_id, {}).setdefault(
            b.stage, {"pass": 0, "fail": 0, "verdict": "", "remark": ""}
        )
        stage["pass"] += b.pass_count
        stage["fail"] += b.fail_count
        stage["verdict"] = b.verdict
        stage["remark"] = b.remark

    result: dict[str, list[dict]] = {}
    for order_id, stages in grouped.items():
        rows = []
        for stage, s in stages.items():
            total = s["pass"] + s["fail"]
            rows.append(
                {
                    "stage": stage,
                    "pass_count": s["pass"],
                    "fail_count": s["fail"],
                    "rate": round(s["pass"] / total * 100, 1) if total else 0.0,
                    "qc_status": s["verdict"],
                    "remark": s["remark"],
                }
            )
        result[order_id] = rows
    return result


def _respond(db: Session, order: Order) -> dict:
    contract_id, contract_status = _contract_map(db, [order.id]).get(order.id, ("", ""))
    return _to_response(
        order,
        contract_id,
        contract_status,
        _quality_results_map(db, [order.id]).get(order.id, []),
        in_production_order_ids(db, [order.id]),
        shipped_qty_map(db, [order.id]),
        order.id in overridden_order_ids(db, [order.id]),
        contract_seq=_label_seq_map(db, [order.id]).get(order.id, ""),
        drawing_count=_drawing_count_map(db, [order.id]).get(order.id, 0),
        drawing_pdf_count=_drawing_pdf_count_map(db, [order.id]).get(order.id, 0),
    )


@router.get("", response_model=list[OrderResponse])
def list_orders(
    search: str = Query("", description="搜索工单号/订单号/项目号/合同号/客户/产品"),
    priority: str = Query("", description="优先级筛选"),
    db: Session = Depends(get_db),
):
    q = db.query(Order).options(joinedload(Order.steps), joinedload(Order.materials), joinedload(Order.quality_results))
    if search:
        pattern = f"%{search}%"
        contract_order_ids = db.query(ContractItem.order_id).filter(
            ContractItem.contract_id.ilike(pattern)
        )
        q = q.filter(
            (Order.id.ilike(pattern))
            | (Order.order_no.ilike(pattern))
            | (Order.project_no.ilike(pattern))
            | (Order.customer.ilike(pattern))
            | (Order.product.ilike(pattern))
            | (Order.id.in_(contract_order_ids))
        )
    if priority:
        q = q.filter(Order.priority == priority)
    orders = q.order_by(Order.create_date.desc()).all()
    ids = [o.id for o in orders]
    contracts = _contract_map(db, ids)
    qualities = _quality_results_map(db, ids)
    producing = in_production_order_ids(db, ids)
    shipped_qty = shipped_qty_map(db, ids)
    overridden = overridden_order_ids(db, ids)
    # 序号 = 合同明细 seq，和订单码标签右上角同源；一次查完，别在循环里查
    seqs = _label_seq_map(db, ids)
    drawing_counts = _drawing_count_map(db, ids)
    drawing_pdf_counts = _drawing_pdf_count_map(db, ids)

    result = []
    for o in orders:
        contract_id, contract_status = contracts.get(o.id, ("", ""))
        result.append(
            _to_response(
                o, contract_id, contract_status, qualities.get(o.id, []),
                producing, shipped_qty, o.id in overridden,
                contract_seq=seqs.get(o.id, ""),
                drawing_count=drawing_counts.get(o.id, 0),
                drawing_pdf_count=drawing_pdf_counts.get(o.id, 0),
            )
        )
    return result


@router.get("/{order_id}/work-orders", response_model=list[OrderWorkOrderOut])
def order_work_orders(order_id: str, db: Session = Depends(get_db)):
    """该订单归属的开工单（工单详情页「当前流程=投产」时展示）。

    下单人 = 开工单负责人（WorkOrderEmployee 关联的员工姓名）；完成度 = 本开工单
    明细的完工数 / 订单数量。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    items = (
        db.query(WorkOrderItem)
        .filter(WorkOrderItem.order_id == order_id)
        .all()
    )
    if not items:
        return []
    wo_ids = [it.work_order_id for it in items]
    wos = {w.id: w for w in db.query(WorkOrder).filter(WorkOrder.id.in_(wo_ids)).all()}
    names: dict[int, list[str]] = {}
    for wo_id, emp_name in (
        db.query(WorkOrderEmployee.work_order_id, Employee.name)
        .join(Employee, Employee.id == WorkOrderEmployee.employee_id)
        .filter(WorkOrderEmployee.work_order_id.in_(wo_ids))
        .order_by(WorkOrderEmployee.id)
        .all()
    ):
        names.setdefault(wo_id, []).append(emp_name or "")
    qty = int(order.quantity or 0)
    rows: list[OrderWorkOrderOut] = []
    for it in items:
        wo = wos.get(it.work_order_id)
        if not wo:
            continue
        done = int(it.completed_qty or 0)
        pct = round(min(100.0, (done / qty * 100.0) if qty > 0 else 0.0), 1)
        rows.append(
            OrderWorkOrderOut(
                id=wo.id,
                code=wo.code or "",
                status=wo.status or "",
                work_date=wo.work_date,
                employees=names.get(wo.id, []),
                created_at=wo.created_at,
                completed_at=wo.completed_at,
                completed_qty=done,
                quantity=qty,
                progress_percent=pct,
            )
        )
    rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
    return rows


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(order_id: str, db: Session = Depends(get_db)):
    order = (
        db.query(Order)
        .options(joinedload(Order.steps), joinedload(Order.materials))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(404, "工单不存在")
    return _respond(db, order)


# —— 审计 ——
# 字段英文名 → 中文，日志是给人看的，别让人对着 due_date 猜
_ORDER_LABELS = {
    "order_no": "订单号",
    "project_no": "项目号",
    "material_no": "物料号",
    "product": "产品",
    "model": "型号",
    "quantity": "数量",
    "priority": "优先级",
    "deadline": "交期",
    "machining_minutes": "加工时长",
    "machining_source": "加工时长来源",
    "estimated_hours": "预估工时",
    "order_type": "接单类型",
    "outsource_vendor": "外协方",
    "outsource_unit_price": "外协单价（元/件）",
}


def _step_label(idx) -> str:
    """STEP_LABELS 是列表不是字典，越界或类型不对时退回数字。"""
    try:
        return STEP_LABELS[int(idx)]
    except (IndexError, TypeError, ValueError):
        return str(idx)


def _audit_order(db, action: str, order, changes=None, summary: str = "") -> None:
    audit.record(
        db,
        action=action,
        module="orders",
        target_id=order.id,
        target_label=f"订单 {order.order_no or order.id}",
        summary=summary or audit.describe(changes),
        changes=changes,
    )


def _outsource_fee_prefix(order_id: str) -> str:
    """自动生成的外协支出备注前缀；撤销/修改接单时靠它精确匹配，不误删手工录入的支出。"""
    return f"工单 {order_id} 外协费"


def _delete_auto_outsource_fee(
    db: Session, order_id: str, reason: str
) -> tuple[int, float]:
    entries = (
        db.query(CashEntry)
        .filter(
            CashEntry.category == "外协",
            CashEntry.direction == DIRECTION_OUT,
            CashEntry.remark.like(f"{_outsource_fee_prefix(order_id)}%"),
        )
        .all()
    )
    ids = [e.id for e in entries]
    total = round(sum(float(e.amount or 0) for e in entries), 2)
    if not ids:
        return 0, 0.0
    db.query(CashVoucher).filter(CashVoucher.entry_id.in_(ids)).delete(
        synchronize_session=False
    )
    for e in entries:
        audit.record(
            db, action="delete", module="cash",
            target_id=str(e.id),
            target_label=f"支出 外协 ¥{float(e.amount or 0):g}",
            summary=f"{reason}，删除自动生成的外协支出 ¥{float(e.amount or 0):g}",
            snapshot=[
                {"label": "收/付", "value": "支出"},
                {"label": "类别", "value": e.category or ""},
                {"label": "金额", "value": f"{float(e.amount or 0):g}"},
                {"label": "往来单位", "value": e.counterparty or ""},
                {"label": "备注", "value": e.remark or ""},
            ],
        )
        db.delete(e)
    return len(ids), total


def _create_auto_outsource_fee(
    db: Session, order: Order, vendor: str, unit_price: float,
    entry_date: date, reason: str,
) -> CashEntry | None:
    """按「外协单价 × 工单数量」生成一笔「外协」支出（与批量接单口径一致）。"""
    amount = round(float(unit_price) * int(order.quantity or 0), 2)
    if amount <= 0:
        return None
    entry = CashEntry(
        direction=DIRECTION_OUT,
        category="外协",
        amount=amount,
        counterparty=vendor,
        remark=(
            f"{_outsource_fee_prefix(order.id)}：{order.product or ''} {order.model or ''} "
            f"¥{float(unit_price):g}/件 × {order.quantity}"
        )[:500],
        entry_date=entry_date,
    )
    db.add(entry)
    db.flush()
    audit.record(
        db, action="create", module="cash",
        target_id=str(entry.id),
        target_label=f"支出 外协 ¥{amount:g}",
        summary=f"{reason}自动生成外协支出：{vendor} ¥{amount:g}（{order.id}）",
        snapshot=[
            {"label": "收/付", "value": "支出"},
            {"label": "类别", "value": "外协"},
            {"label": "金额", "value": f"{amount:g}"},
            {"label": "往来单位", "value": vendor},
            {"label": "日期", "value": str(entry_date)},
            {"label": "备注", "value": entry.remark},
        ],
    )
    return entry


@router.post("", response_model=OrderResponse)
def create_order(data: OrderCreate, db: Session = Depends(get_db)):
    ts = int(time.time() * 1000)
    order_id = f"WO{ts % 100000:05d}{chr(65 + ts % 26)}{chr(65 + (ts // 26) % 26)}"
    order = Order(
        id=order_id,
        order_no=data.order_no,
        project_no=data.project_no,
        material_no=data.material_no,
        product=data.product,
        model=data.model,
        quantity=data.quantity,
        priority=data.priority,
        current_step=0,
        create_date=date.today(),
    )
    db.add(order)
    db.flush()
    for step in _build_steps(order_id):
        db.add(step)
    _audit_order(db, "create", order, summary=f"新建订单（{data.quantity} 件）")
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.post("/import", response_model=list[OrderResponse])
def import_orders(rows: list[OrderImportRow], db: Session = Depends(get_db)):
    created = []
    base = int(time.time() * 1000)
    for idx, row in enumerate(rows):
        order_id = f"WO{(base + idx) % 100000:05d}{chr(65 + idx % 26)}{chr(65 + (idx // 26) % 26)}"
        order = Order(
            id=order_id,
            order_no=f"OD{base + idx}",
            project_no=f"PJ-{chr(65 + idx % 26)}{100 + idx}",
            material_no=row.material_no,
            product=row.product,
            model=row.model,
            quantity=row.quantity,
            current_step=0,
            create_date=date.today(),
        )
        db.add(order)
        db.flush()
        for step in _build_steps(order_id):
            db.add(step)
        created.append(order)
    if created:
        audit.record(
            db, action="import", module="orders",
            target_id="",
            target_label=f"{len(created)} 张订单",
            summary=f"批量导入 {len(created)} 张订单",
        )
    db.commit()
    for o in created:
        db.refresh(o)
    return [_to_response(o) for o in created]


@router.post("/batch-confirm", response_model=BatchConfirmResponse)
def batch_confirm(req: BatchConfirmRequest, db: Session = Depends(get_db)):
    """批量接单。整批一个订单类型，外加一个「跳过备料阶段」开关，
    目标阶段由 batch_confirm_target_step 统一裁定：

    备料总开关关闭（现阶段）→ 自主/半外协恒为齐备/程序(step 2)，skip_material 不入判定。
    备料总开关打开：勾选跳过备料（默认）→ 齐备/程序(step 2)；不勾选 → 备料中(step 1)。
    全外协：恒为质检中(step 4)，开关对其无效。
    目标阶段之前的一切阶段一律标记为已完成。
    """
    order_ids = list(dict.fromkeys(req.order_ids))
    outsource = req.order_type in (ORDER_TYPE_HALF_OUTSOURCE, ORDER_TYPE_FULL_OUTSOURCE)
    outsource_vendor = (req.outsource_vendor or "").strip()
    outsource_price = req.outsource_unit_price
    if outsource:
        if not outsource_vendor:
            raise HTTPException(400, f"{req.order_type}接单必须填写外协方")
        if outsource_price is None or float(outsource_price) <= 0:
            raise HTTPException(400, f"{req.order_type}接单必须填写大于 0 的外协单价")
    orders = db.query(Order).options(joinedload(Order.steps)).filter(Order.id.in_(order_ids)).all()
    by_id = {o.id: o for o in orders}

    target = batch_confirm_target_step(req.order_type, req.skip_material)
    today = date.today()
    confirmed: list[str] = []
    skipped: list[BatchConfirmSkipped] = []
    # 合同状态非「正常」（暂停/取消/结案）的工单不能接单
    blocked = blocked_orders(db, order_ids)
    # 跳过原因里要报出准确状态（待生产 / 生产中），所以这里也算一次
    producing = in_production_order_ids(db, order_ids)

    for order_id in order_ids:
        order = by_id.get(order_id)
        if not order:
            continue
        if order_id in blocked:
            skipped.append(
                BatchConfirmSkipped(
                    order_id=order_id,
                    reason=f"所属合同状态为「{blocked[order_id]}」，不能接单",
                )
            )
            continue
        if order.current_step != 0:
            current = resolve_order_status(order, producing)
            skipped.append(
                BatchConfirmSkipped(
                    order_id=order_id, reason=f"当前状态为「{current}」，只有待确认的工单可以接单"
                )
            )
            continue

        steps = sorted(order.steps, key=lambda s: s.sort_order)
        for idx in range(target):
            steps[idx].status = "completed"
            steps[idx].time = today
        order.current_step = target
        order.order_type = req.order_type
        if outsource:
            order.outsource_vendor = outsource_vendor
            order.outsource_unit_price = round(float(outsource_price), 4)
        else:
            # 待确认时可能在编辑工单里预填过外协信息，接单为自主时一并清掉，避免残留
            order.outsource_vendor = ""
            order.outsource_unit_price = None
        steps[target].status = "processing"
        confirmed.append(order_id)

    # 外协单：每张接单成功的外协工单在费用收支记一笔「外协」支出 = 外协单价 × 数量
    cash_ids: list[int] = []
    cash_total = 0.0
    if outsource and confirmed:
        unit_price = float(outsource_price)
        for order_id in confirmed:
            o = by_id[order_id]
            amount = round(unit_price * int(o.quantity or 0), 2)
            if amount <= 0:
                continue
            entry = CashEntry(
                direction=DIRECTION_OUT,
                category="外协",
                amount=amount,
                counterparty=outsource_vendor,
                remark=(
                    f"工单 {o.id} 外协费：{o.product or ''} {o.model or ''} "
                    f"¥{unit_price:g}/件 × {o.quantity}"
                )[:500],
                entry_date=today,
            )
            db.add(entry)
            db.flush()
            cash_total += amount
            cash_ids.append(entry.id)
            audit.record(
                db, action="create", module="cash",
                target_id=str(entry.id),
                target_label=f"支出 外协 ¥{amount:g}",
                summary=f"外协接单自动生成支出：{outsource_vendor} ¥{amount:g}（{o.id}）",
                snapshot=[
                    {"label": "收/付", "value": "支出"},
                    {"label": "类别", "value": "外协"},
                    {"label": "金额", "value": f"{amount:g}"},
                    {"label": "往来单位", "value": outsource_vendor},
                    {"label": "日期", "value": str(today)},
                    {"label": "备注", "value": entry.remark},
                ],
            )

    if confirmed:
        snapshot = [
            {"label": "工单号", "value": "、".join(confirmed[:50]) + ("…" if len(confirmed) > 50 else "")},
            {"label": "接单类型", "value": req.order_type or "默认"},
            {"label": "跳过备料", "value": "是" if req.skip_material else "否"},
        ]
        if outsource:
            snapshot.extend([
                {"label": "外协方", "value": outsource_vendor},
                {"label": "外协单价", "value": f"¥{float(outsource_price):g}/件"},
                {"label": "外协支出", "value": f"{len(cash_ids)} 笔，合计 ¥{round(cash_total, 2):g}"},
            ])
        audit.record(
            db, action="approve", module="orders",
            target_id="", target_label=f"{len(confirmed)} 张工单",
            summary=f"批量接单 {len(confirmed)} 张（类型：{req.order_type or '默认'}）"
                    + (f"，外协支出 ¥{round(cash_total, 2):g}" if outsource else ""),
            snapshot=snapshot,
        )
    db.commit()

    missing = [oid for oid in order_ids if oid not in by_id]
    parts = [f"成功接单 {len(confirmed)} 张"]
    if outsource:
        parts.append(f"已生成外协支出 {len(cash_ids)} 笔（合计 ¥{round(cash_total, 2):g}）")
    if skipped:
        parts.append(f"跳过 {len(skipped)} 张")
    if missing:
        parts.append(f"未找到 {len(missing)} 张")
    return BatchConfirmResponse(
        success=True,
        message="，".join(parts) + f"，状态变更为「{ORDER_STATUS_LABELS[target]}」",
        target_status=ORDER_STATUS_LABELS[target],
        confirmed=confirmed,
        skipped=skipped,
        missing=missing,
    )


@router.post("/quick-production", response_model=QuickProductionResponse)
def quick_production(req: QuickProductionRequest, db: Session = Depends(get_db)):
    """快速投产：把指定合同下所有「齐备」（程序阶段 step 2）的工单批量推进到「待生产」(step 3)。

    只按合同整份处理（前端也要求先按合同号/合同下拉限定后才能点），
    避免把其它合同的齐备工单一起推进；逐张写操作记录。
    """
    contract_id = (req.contract_id or "").strip()
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")
    order_ids = [
        r[0]
        for r in db.query(ContractItem.order_id)
        .filter(
            scoped(db, ContractItem),
            ContractItem.contract_id == contract_id,
            ContractItem.order_id.isnot(None),
        )
        .all()
    ]
    if not order_ids:
        return QuickProductionResponse(
            contract_id=contract_id, message="该合同下没有工单"
        )
    orders = (
        db.query(Order)
        .options(joinedload(Order.steps))
        .filter(
            Order.id.in_(order_ids),
            Order.current_step == PROGRAM_STEP,
        )
        .order_by(Order.id)
        .all()
    )
    if not orders:
        return QuickProductionResponse(
            contract_id=contract_id, message="该合同下没有「齐备」状态的工单"
        )
    today = date.today()
    advanced: list[str] = []
    for order in orders:
        steps = sorted(order.steps, key=lambda s: s.sort_order)
        if len(steps) <= PRODUCTION_STEP:
            continue
        steps[PROGRAM_STEP].status = "completed"
        steps[PROGRAM_STEP].time = today
        order.current_step = PRODUCTION_STEP
        steps[PRODUCTION_STEP].status = "processing"
        _audit_order(
            db, "update", order,
            summary=f"快速投产：{_step_label(PROGRAM_STEP)} → {_step_label(PRODUCTION_STEP)}",
        )
        advanced.append(order.id)
    db.commit()
    if not advanced:
        return QuickProductionResponse(
            contract_id=contract_id, message="该合同下没有可投产的「齐备」工单"
        )
    return QuickProductionResponse(
        contract_id=contract_id,
        advanced=advanced,
        message=f"已将 {len(advanced)} 张「齐备」工单快速投产到「待生产」",
    )


@router.put("/{order_id}", response_model=OrderResponse)
def update_order(order_id: str, data: OrderUpdate, db: Session = Depends(get_db)):
    """编辑工单：基础信息 + 接单类型（接单后也可再改）。

    接单类型与批量接单同一套口径：
      * 自主：清空外协方/外协单价；
      * 半外协/全外协：必须填外协方与大于 0 的外协单价（元/件）；
      * 已接单（current_step > 0）的工单改成非自主、或改外协方/单价/数量时，
        先删除旧的自动外协支出，再按「外协单价 × 数量」在费用收支重新生成一笔
        「外协」支出；改回自主则只删除旧的自动外协支出。
    尚未接单（待确认）的工单只保存接单类型与外协信息，不生成支出，
    等真正接单时再由批量接单生成，避免重复记账。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    updates = data.model_dump(exclude_unset=True)
    # 显式传 null 等同不修改接单类型（避免把类型清成空）
    if updates.get("order_type") is None:
        updates.pop("order_type", None)

    old_type = order.order_type or ORDER_TYPE_SELF
    old_vendor = order.outsource_vendor or ""
    old_price = order.outsource_unit_price
    old_qty = int(order.quantity or 0)

    target_type = updates.get("order_type", old_type)
    is_outsource = target_type in (ORDER_TYPE_HALF_OUTSOURCE, ORDER_TYPE_FULL_OUTSOURCE)
    if is_outsource:
        vendor = (updates.get("outsource_vendor", old_vendor) or "").strip()
        price = updates.get("outsource_unit_price", old_price)
        if not vendor:
            raise HTTPException(400, f"{target_type}必须填写外协方")
        if price is None or float(price) <= 0:
            raise HTTPException(400, f"{target_type}必须填写大于 0 的外协单价")
        updates["order_type"] = target_type
        updates["outsource_vendor"] = vendor
        updates["outsource_unit_price"] = round(float(price), 4)
    else:
        updates["order_type"] = ORDER_TYPE_SELF
        updates["outsource_vendor"] = ""
        updates["outsource_unit_price"] = None

    # 先拍快照再改：审计要的是「改成了什么」，不是「现在是什么」
    before = {k: getattr(order, k, None) for k in updates}
    for k, v in updates.items():
        setattr(order, k, v)
    changes = audit.changes_of(
        before, {k: getattr(order, k, None) for k in updates}, _ORDER_LABELS
    )

    # 已接单的工单：外协信息/数量变了就把费用收支里的自动外协支出同步到最新
    fee_notes: list[str] = []
    new_qty = int(order.quantity or 0)
    fee_dirty = (
        (order.order_type or ORDER_TYPE_SELF) != old_type
        or (order.outsource_vendor or "") != old_vendor
        or order.outsource_unit_price != old_price
        or new_qty != old_qty
    )
    if order.current_step > 0 and fee_dirty:
        deleted_count, deleted_total = _delete_auto_outsource_fee(
            db, order.id, f"修改工单 {order.id} 接单信息"
        )
        if deleted_count:
            fee_notes.append(f"删除原外协支出 {deleted_count} 笔（合计 ¥{deleted_total:g}）")
        if is_outsource:
            entry = _create_auto_outsource_fee(
                db, order, updates["outsource_vendor"],
                float(updates["outsource_unit_price"]), date.today(),
                reason="修改接单类型",
            )
            if entry is not None:
                fee_notes.append(f"生成外协支出 ¥{entry.amount:g}")

    if changes or fee_notes:
        summary = audit.describe(changes)
        if fee_notes:
            note = "；".join(fee_notes)
            summary = f"{summary}；{note}" if summary else note
        _audit_order(db, "update", order, changes=changes, summary=summary)
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.patch("/{order_id}/machining", response_model=OrderResponse)
def update_machining_minutes(
    order_id: str, req: MachiningUpdate, db: Session = Depends(get_db)
):
    """填写加工时长（分钟），并据此重算预估工时（小时）。

    只有处于「程序」阶段(step=2)的工单可以填：一旦推进到投产，预估工时就不该再变，
    否则已经在跑的进度和工时会互相矛盾。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, f"工单不存在: {order_id}")

    if order.current_step != PROGRAM_STEP:
        current = resolve_order_status(order, in_production_order_ids(db, [order.id]))
        raise HTTPException(
            409,
            f"只有处于「{STEP_LABELS[PROGRAM_STEP]}」阶段的工单可以填写加工时长，"
            f"{order_id} 当前为「{current}」",
        )

    before = {
        "machining_minutes": order.machining_minutes,
        "machining_source": order.machining_source or "",
        "estimated_hours": order.estimated_hours,
    }
    order.machining_minutes = req.machining_minutes
    order.estimated_hours = hours_from_machining_minutes(req.machining_minutes)
    # 人工填写/修改后不再算 AI 产出（前端 AI 徽标消失）
    order.machining_source = "human"
    after = {
        "machining_minutes": order.machining_minutes,
        "machining_source": order.machining_source,
        "estimated_hours": order.estimated_hours,
    }
    _audit_order(db, "update", order, changes=audit.changes_of(before, after, _ORDER_LABELS))
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.post("/{order_id}/advance", response_model=OrderResponse)
def advance_step(order_id: str, db: Session = Depends(get_db)):
    order = (
        db.query(Order)
        .options(joinedload(Order.steps), joinedload(Order.materials))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(404, "工单不存在")
    if order.current_step >= 7:
        raise HTTPException(400, "工单已全部完成")
    steps = sorted(order.steps, key=lambda s: s.sort_order)
    from_step = order.current_step
    steps[from_step].status = "completed"
    steps[from_step].time = date.today()
    order.current_step += 1
    steps[order.current_step].status = "processing"
    _audit_order(
        db, "update", order,
        summary=f"推进工序：{_step_label(from_step)} → {_step_label(order.current_step)}",
    )
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.post("/{order_id}/confirm", response_model=OrderResponse)
def confirm_order(order_id: str, db: Session = Depends(get_db)):
    """单张接单。

    落点由 confirm_target_step() 裁定：备料总开关关闭时直接进「程序」，
    备料节点标记为已完成；打开则仍停在「备料」。

    所属合同处于暂停/取消/结案时一律拦下（409）—— 与批量接单同口径，
    否则界面上置灰了按钮，直接调接口还是能接单。
    """
    order = (
        db.query(Order)
        .options(joinedload(Order.steps), joinedload(Order.materials))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(404, "工单不存在")

    blocked = blocked_orders(db, [order_id])
    if order_id in blocked:
        raise HTTPException(409, f"所属合同状态为「{blocked[order_id]}」，不能接单")

    if order.current_step != 0:
        status = resolve_order_status(order, in_production_order_ids(db, [order.id]))
        raise HTTPException(400, f"该工单已确认接单，当前状态：{status}")

    steps = sorted(order.steps, key=lambda s: s.sort_order)
    target = confirm_target_step()
    today = date.today()
    for idx in range(target):
        steps[idx].status = "completed"
        steps[idx].time = today
    order.current_step = target
    steps[target].status = "processing"
    _audit_order(db, "approve", order, summary=f"接单，进入「{_step_label(target)}」")
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.post("/{order_id}/unconfirm", response_model=UndoConfirmResponse)
def undo_confirm_order(order_id: str, db: Session = Depends(get_db)):
    """撤销接单：工单退回「待确认」，并删除接单时自动生成的外协支出。

    仅允许撤销「刚接单、还没进入任何生产/质检/出货环节」的工单：
      * 未接单(step 0)不能撤销；
      * 已有质检记录、开工单、报工/参与度、出货、返工/报废/维修单；
      * 程序阶段已填加工时长（已有人干了活）；
      * 已完结（fulfilled_at 非空）。
    满足才退化：current_step=0、order_type=自主、清空外协方/单价、工序恢复初始，
    再按「外协」且备注以「工单 {id} 外协费」开头的支出逐笔删除（含凭证图），
    工单与费用的改动都写操作记录。
    """
    order = (
        db.query(Order)
        .options(joinedload(Order.steps), joinedload(Order.materials))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(404, "工单不存在")
    if order.current_step == 0:
        raise HTTPException(400, "该工单还未接单，无需撤销")
    if order.fulfilled_at is not None:
        raise HTTPException(409, "该工单已完结出货，不能撤销接单")

    blockers: list[str] = []
    if order.machining_minutes is not None:
        blockers.append("程序阶段已填加工时长")
    checks = (
        (QcInspection, "已有质检记录"),
        (QualityResult, "已有质检结果"),
        (WorkOrderItem, "已有开工单"),
        (OrderContribution, "已有参与度/报工记录"),
        (ShipmentItem, "已有出货记录"),
        (ReworkOrder, "已有返工单"),
        (ScrapOrder, "已有报废单"),
        (RepairOrder, "已有维修单"),
    )
    for model, label in checks:
        if db.query(model.id).filter(model.order_id == order_id).first() is not None:
            blockers.append(label)
    if blockers:
        raise HTTPException(
            409,
            "该工单已进入后续流程，不能撤销接单：" + "、".join(blockers),
        )

    old_type = order.order_type or ORDER_TYPE_SELF
    old_vendor = order.outsource_vendor or ""
    old_price = order.outsource_unit_price

    # 1) 工单退回待确认，清空外协信息
    order.current_step = 0
    order.order_type = ORDER_TYPE_SELF
    order.outsource_vendor = ""
    order.outsource_unit_price = None
    order.machining_minutes = None
    order.machining_source = ""
    order.estimated_hours = 0.0
    for step in order.steps:
        if step.sort_order == 0:
            step.status = "processing"
            step.time = None
            step.operator = step.operator or "管理员"
        else:
            step.status = "waiting"
            step.time = None
            step.operator = None

    # 2) 删除接单时自动生成的外协支出（按备注前缀精确匹配，不误删手工录入的「外协」支出）
    prefix = f"工单 {order_id} 外协费"
    entries = (
        db.query(CashEntry)
        .filter(
            CashEntry.category == "外协",
            CashEntry.direction == DIRECTION_OUT,
            CashEntry.remark.like(f"{prefix}%"),
        )
        .all()
    )
    entry_ids = [e.id for e in entries]
    deleted_total = round(sum(float(e.amount or 0) for e in entries), 2)
    if entry_ids:
        db.query(CashVoucher).filter(CashVoucher.entry_id.in_(entry_ids)).delete(
            synchronize_session=False
        )
        for e in entries:
            audit.record(
                db, action="delete", module="cash",
                target_id=str(e.id),
                target_label=f"支出 外协 ¥{float(e.amount or 0):g}",
                summary=f"撤销接单 {order_id}，删除自动生成的外协支出 ¥{float(e.amount or 0):g}",
                snapshot=[
                    {"label": "收/付", "value": "支出"},
                    {"label": "类别", "value": e.category or ""},
                    {"label": "金额", "value": f"{float(e.amount or 0):g}"},
                    {"label": "往来单位", "value": e.counterparty or ""},
                    {"label": "备注", "value": e.remark or ""},
                ],
            )
            db.delete(e)

    _audit_order(
        db, "update", order,
        summary=(
            f"撤销接单，退回待确认（类型：{old_type}→自主"
            + (f"，清空外协方「{old_vendor}」/单价 ¥{old_price:g}" if old_vendor or old_price else "")
            + (f"，删除外协支出 {len(entry_ids)} 笔合计 ¥{deleted_total:g}" if entry_ids else "")
            + "）"
        ),
    )
    db.commit()
    db.refresh(order)

    msg = f"已撤销接单，工单 {order_id} 退回「待确认」"
    if entry_ids:
        msg += f"；已删除外协支出 {len(entry_ids)} 笔（合计 ¥{deleted_total:g}）"
    return UndoConfirmResponse(
        message=msg,
        order=_respond(db, order),
        deleted_cash_count=len(entry_ids),
        deleted_cash_total=deleted_total,
    )


@router.post("/{order_id}/allocate-material", response_model=OrderResponse)
def allocate_material(order_id: str, db: Session = Depends(get_db)):
    order = (
        db.query(Order)
        .options(joinedload(Order.steps), joinedload(Order.materials))
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(404, "工单不存在")
    if order.current_step != 1:
        status = resolve_order_status(order, in_production_order_ids(db, [order.id]))
        raise HTTPException(400, f"只有备料中的工单可以领料，当前状态：{status}")

    for material in order.materials:
        material.status = "ready"
        material.stock = max(material.stock, material.required)

    steps = sorted(order.steps, key=lambda s: s.sort_order)
    steps[1].status = "completed"
    steps[1].time = date.today()
    order.current_step = 2
    steps[2].status = "processing"
    db.commit()
    db.refresh(order)
    return _respond(db, order)


@router.get("/{order_id}/qrcode")
def get_qrcode(order_id: str, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")

    buf = io.BytesIO()
    order_qr_image(order).save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


# 标签渲染线程数。生产容器 CPU 弱（单张 ~0.17s），88 张串行会撞前端超时；
# 渲染是纯 CPU 且 PIL 绘制/zlib 压缩都释放 GIL，4 路并发能吃掉大部分墙钟时间。
# 不设成 CPU 核数：批量出图不该把整个容器的核占满，其它接口还要响应。
_LABEL_RENDER_WORKERS = max(1, min(4, os.cpu_count() or 1))


def _label_seq_map(db: Session, order_ids: list[str]) -> dict[str, str]:
    """order_id → 合同明细序号（同一单命中多条明细时取 seq 最小的一条）。

    批量出图时一次查完，避免 N 张标签查 N 次合同明细。
    """
    if not order_ids:
        return {}
    rows = (
        db.query(ContractItem.order_id, ContractItem.seq)
        # 只查列不查实体，全局租户过滤不会自动生效，必须显式 scoped
        .filter(scoped(db, ContractItem))
        .filter(ContractItem.order_id.in_(order_ids))
        .order_by(ContractItem.order_id, ContractItem.seq)
        .all()
    )
    out: dict[str, str] = {}
    for order_id, seq in rows:
        # 单张接口的旧口径是「seq 为 0/None 就当没有」，这里保持一致
        if order_id not in out and seq:
            out[order_id] = str(seq)
    return out


def _label_data(order: Order, seq: str) -> LabelData:
    """标签上的两种「会缺」的字段都在这里收口：

    序号取合同明细 seq，交期取工单 deadline；交期为空时右下角留空，
    前端会提示「未填交期」，不要在这里编个假日期上去。
    """
    return LabelData(
        order_no=order.order_no,
        project_no=order.project_no,
        model=order.model,
        material_no=order.material_no,
        product=order.product,
        quantity=order.quantity,
        seq=seq,
        deadline=f"{order.deadline.month}月{order.deadline.day}日" if order.deadline else "",
    )


@router.get("/{order_id}/label")
def get_label(order_id: str, db: Session = Depends(get_db)):
    """订单码标签 PNG（80×60mm @300DPI），供 web 端接单管理预览与打印。

    右上角序号取合同明细 seq，右下角交期取工单 deadline；
    二维码与 /qrcode 同一份内容，跨「物料编码/物料名称」两行贴在右侧。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")

    seq = _label_seq_map(db, [order.id]).get(order.id, "")
    try:
        png = render_label(_label_data(order, seq), order_qr_image(order, box_size=1))
    except Exception as e:
        # 未捕获异常会被 Starlette 兜成纯文本 500，前端只能显示
        # 「Request failed with status code 500」，看不出是字体缺失这种可修问题。
        # 这里转成带原因的 500，管理端预览弹窗就能直接显示出来。
        raise HTTPException(500, f"标签渲染失败：{e}") from e
    return StreamingResponse(io.BytesIO(png), media_type="image/png")


@router.post("/labels", response_model=OrderLabelPagesOut)
def batch_labels(req: OrderLabelRequest, db: Session = Depends(get_db)):
    """批量出图：勾 N 张就回 N 页，前端按页插分页符连着打。

    顺序严格按传入的 order_ids 走 —— 调用方按表格里看到的顺序传，打出来就和
    屏幕一致，不会出现「第一张是第五行」这种对不上的情况。

    **全有全无**：只要有一张渲染不出来就整批 500，并把第几张、哪个单号带出来。
    渲染错误多是缺字体 / 模板越界这类环境问题，同一批其余单也不可信；打一半出来
    现场更难查，热敏纸还白烧。
    """
    orders = db.query(Order).filter(Order.id.in_(req.order_ids)).all()
    by_id = {o.id: o for o in orders}
    missing = [oid for oid in req.order_ids if oid not in by_id]
    if missing:
        head = "、".join(missing[:5])
        more = f" 等 {len(missing)} 张" if len(missing) > 5 else ""
        raise HTTPException(404, f"工单不存在：{head}{more}")

    seqs = _label_seq_map(db, req.order_ids)
    # 取数与排版在主线程做完，工作线程只碰纯内存对象（Session 不能跨线程）。
    jobs = [
        (
            idx,
            oid,
            _label_data(by_id[oid], seqs.get(oid, "")),
            order_qr_image(by_id[oid], box_size=1),
        )
        for idx, oid in enumerate(req.order_ids, start=1)
    ]
    workers = min(len(jobs), _LABEL_RENDER_WORKERS)
    if workers > 1:
        # 单张渲染在生产机上要 ~0.17s（本机 12ms，容器 CPU 弱且不是一个人用），
        # 88 张串行 15s 正好撞上前端 15s 超时 —— 现场反馈的「打印超时」就是这条。
        # 渲染是纯 CPU，PIL 的绘制与 zlib 压缩都会释放 GIL，多线程能吃下这部分。
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pages = list(pool.map(_render_label_page, jobs))
    else:
        pages = [_render_label_page(job) for job in jobs]

    return OrderLabelPagesOut(pages=pages)


def _render_label_page(job) -> str:
    """渲染一张标签并转成 data URI。异常带上「第几张 + 单号」，整批全有全无。"""
    idx, oid, data, qr = job
    try:
        png = render_label(data, qr)
    except Exception as e:
        raise HTTPException(500, f"第 {idx} 张（{oid}）标签渲染失败：{e}") from e
    return "data:image/png;base64," + base64.b64encode(png).decode()



@router.get("/{order_id}/nc-files")
def get_order_nc_files(order_id: str, db: Session = Depends(get_db)):
    """该工单最近一次已完成的 AI 程序任务里的 NC 程序文本（供 3D 视图做程序仿真）。

    只取 outputs/*.nc，按文件名排序返回内容；没有程序/文件已清理时返回空列表，
    由前端提示「该工单还没有 NC 程序」。文件正文最多 500KB/个，防止异常大文件拖垮页面。
    """
    from pathlib import Path

    from app.invoice_storage import ensure_root
    from app.models.ai import AiJob

    order = db.query(Order.id).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    job = (
        db.query(AiJob)
        .filter(
            AiJob.kind == "program",
            AiJob.target_id == order_id,
            AiJob.status == "done",
        )
        .order_by(AiJob.id.desc())
        .first()
    )
    if not job:
        return {"job_id": None, "files": []}
    out_dir: Path = ensure_root() / "ai" / "jobs" / str(job.id) / "outputs"
    files: list[dict] = []
    if out_dir.is_dir():
        for p in sorted(out_dir.glob("*.nc")):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            files.append({
                "name": p.name,
                "size": p.stat().st_size,
                "content": text[:500_000],
            })
    return {"job_id": job.id, "files": files}
