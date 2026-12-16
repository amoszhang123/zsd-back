"""小程序「生产大盘」：正常合同及合同内订单的阶段进度聚合（只读）。

口径（2026-12-16 确认）：
  * 只统计状态为「正常」的合同；结案/暂停/取消不进大盘，查详情返回 404；
  * 订单按原状态展示，但「齐备（程序阶段）」归并显示为「待生产」（计数与权重
    一并按待生产 45% 算）；「出货阶段」只有实际出满（累计出货量 ≥ 工单数量，
    或 fulfilled_at 且有足额出货）才显示「已完结」，否则展示「待出货」/
    「待出货（已出 x/y）」；
  * 合同完成度 = 合同下所有订单的阶段折算百分比算术平均（按订单数，不按数量），
    四舍五入取整数；状态权重见 STATUS_WEIGHT；
  * 订单自身进度只在「生产中」展示：按已完成件数 / 总数算百分比（取整），
    其它状态不下发进度值（前端只显示状态）；
  * 排序：未完结合同按最早未完结订单交期升序（无交期排后），已完结沉底并按
    最近完结时间倒序；合同详情里订单未完结优先、按交期升序，已完结排最后。
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import scoped
from app.models.contract import CONTRACT_STATUS_NORMAL, Contract, ContractItem
from app.models.order import SHIPPING_STEP, Order, resolve_order_status
from app.models.production import WorkOrderItem, in_production_order_ids
from app.models.shipment import shipped_qty_map
from app.schemas.production_board import (
    BoardContractDetailOut,
    BoardContractOut,
    BoardOrderOut,
    BoardOverviewOut,
    BoardStatusCount,
    BoardSummaryOut,
)

# 原状态展示顺序（按工序推进）
STATUS_ORDER = (
    "待确认", "备料中", "待生产", "生产中",
    "质检中", "表处中", "终检中", "待出货", "已完结",
)
# 阶段折算完成度（%）。「齐备」归并到待生产（45）；已完结只认完成出货。
STATUS_WEIGHT = {
    "待确认": 0,
    "备料中": 15,
    "待生产": 45,
    "生产中": 45,
    "质检中": 60,
    "表处中": 75,
    "终检中": 90,
    "待出货": 95,
    "已完结": 100,
}
# 原状态 → 大盘展示状态（齐备归并到待生产；其它保持原样）
_STATUS_ALIAS = {"齐备": "待生产"}


def _round_pct(total: int, count: int) -> int:
    """平均后四舍五入（ROUND_HALF_UP，不用 Python 的银行家舍入）。"""
    if count <= 0:
        return 0
    avg = Decimal(total) / Decimal(count)
    return int(avg.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _completed_qty_map(db: Session, order_ids: list[str]) -> dict[str, int]:
    """订单累计已完成件数（各开工单 WorkOrderItem.completed_qty 之和）。"""
    if not order_ids:
        return {}
    rows = (
        db.query(WorkOrderItem.order_id, func.sum(WorkOrderItem.completed_qty))
        .filter(
            WorkOrderItem.order_id.in_(order_ids),
            WorkOrderItem.completed_qty.isnot(None),
            scoped(db, WorkOrderItem),
        )
        .group_by(WorkOrderItem.order_id)
        .all()
    )
    return {oid: int(total or 0) for oid, total in rows}


def _resolve_status_detail(
    order: Order,
    producing_ids: set[str],
    shipped: dict[str, int],
    completed_qty: int = 0,
) -> tuple[str, str, int, int | None, int]:
    """返回 (展示原状态, 标准状态键, 合同阶段权重, 订单自身进度%, 已完成件数)。

    * 与 web 订单列表同口径：出货阶段部分出货显示「待出货（已出 done/qty）」；
      完成出货（累计出货量 ≥ 工单数量）才显示「已完结」，否则仍是待出货。
    * 生产阶段由未完工开工单判定「生产中」，仅该状态返回订单进度
      （已完成件数 / 总数，四舍五入）；其它状态进度为 None（只显示状态）。
    """
    done = int(shipped.get(order.id, 0) or 0)
    qty = int(order.quantity or 0)
    # 完成出货才是「已完结」：必须实际出满（累计出货量 ≥ 工单数量）；
    # 只有 fulfilled_at 但出货量不足（脏数据/未出完）不算完结，仍按待出货展示。
    fully_shipped = qty > 0 and done >= qty
    if fully_shipped or (order.fulfilled_at and qty <= 0):
        return "已完结", "已完结", STATUS_WEIGHT["已完结"], None, 0
    if order.current_step == SHIPPING_STEP:
        weight = STATUS_WEIGHT["待出货"]
        if done > 0:
            return f"待出货（已出 {done}/{qty}）", "待出货", weight, None, 0
        return "待出货", "待出货", weight, None, 0
    status = resolve_order_status(order, producing_ids)
    status = _STATUS_ALIAS.get(status, status)
    key = status if status in STATUS_WEIGHT else "待确认"
    weight = STATUS_WEIGHT[key]
    order_progress: int | None = None
    completed = 0
    if key == "生产中":
        completed = int(completed_qty or 0)
        if qty > 0:
            ratio = Decimal(completed) * Decimal(100) / Decimal(qty)
            order_progress = max(0, min(100, int(ratio.quantize(Decimal("1"), rounding=ROUND_HALF_UP))))
        else:
            order_progress = 0
    return status, key, weight, order_progress, completed


def _contract_base(contract: Contract) -> dict[str, Any]:
    return {
        "id": contract.id,
        "purchase_no": contract.purchase_no or "",
        "party_a": contract.party_a or "",
        "signed_at": contract.signed_at,
    }


def _load_contract_bundle(
    db: Session, contract_ids: list[str]
) -> tuple[
    dict[str, list[Order]],
    dict[str, int],
    list[Contract],
]:
    """一次性取合同 → 明细(seq) → 工单，避免逐合同 N+1。"""
    if not contract_ids:
        return {}, {}, []
    contracts = (
        db.query(Contract)
        .filter(Contract.id.in_(contract_ids), Contract.status == CONTRACT_STATUS_NORMAL)
        .all()
    )
    id_set = {c.id for c in contracts}
    if not id_set:
        return {}, {}, []
    # 只查列时全局租户过滤不会自动生效，必须显式 scoped
    item_rows = (
        db.query(ContractItem.contract_id, ContractItem.order_id, ContractItem.seq)
        .filter(scoped(db, ContractItem))
        .filter(ContractItem.contract_id.in_(list(id_set)))
        .filter(ContractItem.order_id.isnot(None))
        .order_by(ContractItem.contract_id, ContractItem.seq)
        .all()
    )
    seq_map: dict[str, int] = {}
    order_ids_by_contract: dict[str, list[str]] = {}
    seen_order_ids: set[str] = set()
    for cid, oid, seq in item_rows:
        if not oid or cid not in id_set:
            continue
        # 同一工单理论上只挂一条明细；重复挂时取 seq 最小的一条
        if oid not in seen_order_ids:
            seen_order_ids.add(oid)
            order_ids_by_contract.setdefault(cid, []).append(oid)
            seq_map[oid] = int(seq or 0)
    all_order_ids = sorted(seen_order_ids)
    orders = (
        db.query(Order)
        .filter(scoped(db, Order))
        .filter(Order.id.in_(all_order_ids))
        .all()
        if all_order_ids
        else []
    )
    order_by_id = {o.id: o for o in orders}
    grouped: dict[str, list[Order]] = {}
    for cid, oids in order_ids_by_contract.items():
        grouped[cid] = [order_by_id[oid] for oid in oids if oid in order_by_id]
    return grouped, seq_map, sorted(contracts, key=lambda c: c.id)


def _compute_contract(
    contract: Contract,
    orders: list[Order],
    seq_map: dict[str, int],
    producing_ids: set[str],
    shipped: dict[str, int],
    completed_map: dict[str, int] | None = None,
) -> tuple[BoardContractOut, list[BoardOrderOut], list[int], datetime | None]:
    counts: dict[str, int] = {}
    weights: list[int] = []
    order_rows: list[BoardOrderOut] = []
    earliest: date | None = None
    latest_fulfilled: datetime | None = None
    completed_map = completed_map or {}
    for o in orders:
        status, key, weight, order_progress, completed = _resolve_status_detail(
            o, producing_ids, shipped, completed_map.get(o.id, 0)
        )
        counts[key] = counts.get(key, 0) + 1
        weights.append(weight)
        if key == "已完结":
            done = int(shipped.get(o.id, 0) or 0)
            qty = int(o.quantity or 0)
            stamp = o.fulfilled_at
            if stamp is None and qty > 0 and done >= qty:
                stamp = o.deadline or datetime.combine(o.create_date or date.today(), datetime.min.time())
            if stamp and (latest_fulfilled is None or stamp > latest_fulfilled):
                latest_fulfilled = stamp
        elif o.deadline and (earliest is None or o.deadline < earliest):
            earliest = o.deadline
        order_rows.append(
            BoardOrderOut(
                id=o.id,
                order_no=o.order_no or "",
                seq=seq_map.get(o.id, 0),
                product=o.product or "",
                model=o.model or "",
                material_no=o.material_no or "",
                quantity=int(o.quantity or 0),
                deadline=o.deadline,
                status=status,
                status_key=key,
                progress=order_progress,
                completed_qty=completed,
                current_step=int(o.current_step or 0),
            )
        )
    # 状态计数按工序顺序，只列非零
    status_counts = [
        BoardStatusCount(status=s, count=counts[s])
        for s in STATUS_ORDER
        if counts.get(s)
    ]
    completed = counts.get("已完结", 0)
    products = sorted({(o.product or "").strip() for o in orders if (o.product or "").strip()})
    card = BoardContractOut(
        **_contract_base(contract),
        order_count=len(orders),
        completed_count=completed,
        progress=_round_pct(sum(weights), len(weights)),
        earliest_deadline=earliest,
        status_counts=status_counts,
        products=products,
    )
    return card, order_rows, weights, latest_fulfilled


def _contract_sort_key(
    contract: Contract,
    card: BoardContractOut,
    latest_fulfilled: datetime | None,
) -> tuple:
    """未完结按最早交期（无交期排后）；已完结沉底、最近完结的靠前。"""
    if card.order_count > 0 and card.completed_count == card.order_count:
        ts = latest_fulfilled or contract.created_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (2, -ts.timestamp(), contract.id)
    if card.earliest_deadline is not None:
        return (0, card.earliest_deadline.toordinal(), contract.id)
    return (1, 0, contract.id)


def _order_sort_key(o: BoardOrderOut) -> tuple:
    """合同详情：未完结优先（有交期按交期升序、无交期排后），已完结沉底。"""
    if o.status_key == "已完结":
        return (2, 0, o.seq, o.id)
    if o.deadline is not None:
        return (0, o.deadline.toordinal(), o.seq, o.id)
    return (1, 0, o.seq, o.id)


def get_board_overview(db: Session) -> BoardOverviewOut:
    """生产大盘首页：正常合同汇总 + 合同卡列表（已按紧急度排序）。"""
    contracts = (
        db.query(Contract)
        .filter(Contract.status == CONTRACT_STATUS_NORMAL)
        .all()
    )
    if not contracts:
        return BoardOverviewOut(summary=BoardSummaryOut(), contracts=[])
    contract_ids = sorted(c.id for c in contracts)
    grouped, seq_map, _ = _load_contract_bundle(db, contract_ids)
    all_order_ids = [o.id for cid in contract_ids for o in grouped.get(cid, [])]
    producing_ids = in_production_order_ids(db, all_order_ids)
    shipped = shipped_qty_map(db, all_order_ids)
    completed_map = _completed_qty_map(db, all_order_ids)

    rows: list[tuple[tuple, BoardContractOut]] = []
    total_orders = 0
    total_completed = 0
    all_weights: list[int] = []
    for c in contracts:
        orders = grouped.get(c.id, [])
        card, _orders, weights, latest_fulfilled = _compute_contract(
            c, orders, seq_map, producing_ids, shipped, completed_map
        )
        rows.append((_contract_sort_key(c, card, latest_fulfilled), card))
        total_orders += card.order_count
        total_completed += card.completed_count
        all_weights.extend(weights)
    rows.sort(key=lambda item: item[0])
    return BoardOverviewOut(
        summary=BoardSummaryOut(
            contract_count=len(contracts),
            order_count=total_orders,
            completed_count=total_completed,
            progress=_round_pct(sum(all_weights), len(all_weights)),
        ),
        contracts=[card for _, card in rows],
    )


def get_contract_detail(db: Session, contract_id: str) -> BoardContractDetailOut | None:
    """合同进度详情：只对「正常」合同开放；其它状态返回 None（路由转 404）。"""
    contract = (
        db.query(Contract)
        .filter(scoped(db, Contract))
        .filter(Contract.id == contract_id, Contract.status == CONTRACT_STATUS_NORMAL)
        .first()
    )
    if not contract:
        return None
    grouped, seq_map, _ = _load_contract_bundle(db, [contract.id])
    orders = grouped.get(contract.id, [])
    order_ids = [o.id for o in orders]
    producing_ids = in_production_order_ids(db, order_ids)
    shipped = shipped_qty_map(db, order_ids)
    completed_map = _completed_qty_map(db, order_ids)
    card, order_rows, _weights, _latest = _compute_contract(
        contract, orders, seq_map, producing_ids, shipped, completed_map
    )
    order_rows.sort(key=_order_sort_key)
    return BoardContractDetailOut(**card.model_dump(), orders=order_rows)
