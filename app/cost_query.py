"""成本支出的服务端筛选 / 分组游标分页 / 统计 / 导出共用查询层（P0 性能改造）。

以前是「全表拉到前端，前端筛、分组、统计、导出」，数据量一大就卡在
小程序的 setData 和全量 WXML 渲染上。这里把筛选与分组下推到 SQL：

  * 显示单位是「组」：一张采购单（含所有物品明细）或一条散单；
    组键 gkey = COALESCE(batch_id, -id)，批次为正、散单为负，天然不冲突。
  * 行级筛选命中任意一行 → 整组出现，组内**全部**明细都返回，
    与前端 allGroups / displayGroups 的口径完全一致。
  * 统计、导出、报销预览复用同一个 CostFilter.conds()，避免口径漂移。

数据域：所有只查列/聚合的语句必须显式 scoped(db, Model) ——
with_loader_criteria 只覆盖实体加载，不覆盖 func.count/sum 与表达式列。
"""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date

from fastapi import HTTPException, Query
from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.orm import Session, aliased

from app.database import scoped
from app.models.cost import CostBatch, CostInvoice, CostRecord
from app.models.inventory import Material
from app.schemas.cost import (
    CostBatchOut,
    CostCategoryStat,
    CostCursor,
    CostGroupOut,
    CostGroupsOut,
    CostReimbursePreviewOut,
    CostStatsOut,
)

# 组键与「每行金额」的 SQL 表达式。金额按 单价×数量 现算并保留两位，
# 与 costs._to_out 里的 round(unit_price * quantity, 2) 一致。
GROUP_KEY = func.coalesce(CostRecord.batch_id, -CostRecord.id)
AMOUNT_EXPR = func.round(CostRecord.unit_price * CostRecord.quantity, 2)
GROUP_DATE = func.max(CostRecord.purchase_date)

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
# 小程序 wx.request 会把 GET data 里的 undefined 序列化成字符串 "undefined"，
# 后端若照单全收就成了 category="undefined" 这类永远命不中的条件，表现为
# 「统计有数、列表全空」。这里统一归一成空值，前端没更新也能自愈。
_JUNK_STRINGS = frozenset({"undefined", "null", "none", "nan"})
_REIMBURSE_VALUES = frozenset({"corporate", "done", "pending"})
_INVOICE_VALUES = frozenset({"formal", "missing"})


def _clean_str(value) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    return "" if s.lower() in _JUNK_STRINGS else s


def _clean_choice(value, allowed) -> str:
    s = _clean_str(value)
    return s if s in allowed else ""


def _unwrap(value, default):
    """回归脚本/单测会直接 new CostFilter()：这时 FastAPI 的 Query(...)
    默认值是 Query 对象而不是真实默认值，归一成真实值再往下走。
    走 HTTP 时 FastAPI 已经把参数解析成实际值，本函数不改变它。
    """
    from fastapi.params import Query as QueryParam

    return default if isinstance(value, QueryParam) else value


class CostFilter:
    """FastAPI 类依赖：web 与 mp 共用同一组 query 参数，不重复声明。"""

    def __init__(
        self,
        start_date: date | None = Query(None),
        end_date: date | None = Query(None),
        month: str = Query(""),
        category: str = Query(""),
        operator: str = Query(""),
        reimburse: str = Query(""),
        invoice: str = Query(""),
        keyword: str = Query(""),
        page_size: int = Query(20, ge=1, le=50),
        before_date: date | None = Query(None),
        before_key: int | None = Query(None),
    ):
        start_date = _unwrap(start_date, None)
        end_date = _unwrap(end_date, None)
        month = _unwrap(month, "")
        category = _unwrap(category, "")
        operator = _unwrap(operator, "")
        reimburse = _unwrap(reimburse, "")
        invoice = _unwrap(invoice, "")
        keyword = _unwrap(keyword, "")
        page_size = _unwrap(page_size, 20)
        before_date = _unwrap(before_date, None)
        before_key = _unwrap(before_key, None)

        month = _clean_str(month)
        if month and not _MONTH_RE.match(month):
            raise HTTPException(400, "月份格式应为 YYYY-MM")
        self.start_date = start_date
        self.end_date = end_date
        self.month = month
        self.category = _clean_str(category)
        self.operator = _clean_str(operator)
        # 枚举类筛选只认约定值；未知值当作没筛，避免脏参数把结果清空
        self.reimburse = _clean_choice(reimburse, _REIMBURSE_VALUES)
        self.invoice = _clean_choice(invoice, _INVOICE_VALUES)
        self.keyword = _clean_str(keyword)
        self.page_size = page_size
        self.before_date = before_date
        self.before_key = before_key

    def month_bounds(self) -> tuple[date, date] | None:
        if not self.month:
            return None
        y, m = (int(x) for x in self.month.split("-"))
        if not 1 <= m <= 12:
            raise HTTPException(400, "月份格式应为 YYYY-MM")
        return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _false(col):
    """布尔列「为假」：老数据可能是 NULL，不能只写 col == False。"""
    return or_(col == False, col.is_(None))  # noqa: E712


def _formal_exists(db: Session):
    """这一行背后有没有正式发票。票可能挂在单条记录或采购单头上，
    与前端 invoicesOf(r) 完全一致：有 batch_id 就看单头的票，否则看自己的票。
    """
    inv = aliased(CostInvoice)
    return (
        select(literal(1))
        .where(
            or_(
                and_(CostRecord.batch_id.is_(None), inv.cost_id == CostRecord.id),
                and_(CostRecord.batch_id.isnot(None), inv.batch_id == CostRecord.batch_id),
            ),
            inv.is_formal == True,  # noqa: E712
            scoped(db, inv),
        )
        .exists()
    )


def _conds(db: Session, f: CostFilter) -> list:
    """行级筛选条件。分组查询、统计、导出、报销预览都从这里取。"""
    conds = [scoped(db, CostRecord)]
    if f.start_date:
        conds.append(CostRecord.purchase_date >= f.start_date)
    if f.end_date:
        conds.append(CostRecord.purchase_date <= f.end_date)
    bounds = f.month_bounds()
    if bounds:
        conds.append(CostRecord.purchase_date >= bounds[0])
        conds.append(CostRecord.purchase_date <= bounds[1])
    if f.category:
        conds.append(CostRecord.category == f.category)
    if f.operator:
        conds.append(CostRecord.created_by_name == f.operator)
    if f.reimburse == "corporate":
        conds.append(CostRecord.corporate == True)  # noqa: E712
    elif f.reimburse == "done":
        conds.append(_false(CostRecord.corporate))
        conds.append(CostRecord.reimbursed == True)  # noqa: E712
    elif f.reimburse == "pending":
        conds.append(_false(CostRecord.corporate))
        conds.append(_false(CostRecord.reimbursed))
    if f.invoice == "formal":
        conds.append(_formal_exists(db))
    elif f.invoice == "missing":
        conds.append(~_formal_exists(db))
    if f.keyword:
        kw = f"%{f.keyword.lower()}%"
        conds.append(
            or_(*[
                func.lower(col).like(kw)
                for col in (
                    CostRecord.spec, CostRecord.supplier,
                    CostRecord.remark, CostRecord.category,
                )
            ])
        )
    return conds


def _group_subquery(db: Session, f: CostFilter):
    """命中筛选的组（任一行命中即入组），返回带 gkey/gdate 的派生表。"""
    return (
        db.query(GROUP_KEY.label("gkey"), GROUP_DATE.label("gdate"))
        .filter(*_conds(db, f))
        .group_by(GROUP_KEY)
        .subquery()
    )


def _hit_group_keys(db: Session, f: CostFilter):
    return select(_group_subquery(db, f).c.gkey)


def _rows_cond(db: Session, f: CostFilter) -> list:
    """当前筛选「显示出来的行」= 命中组的全部明细行（不是行级命中的那几行）。"""
    return [scoped(db, CostRecord), GROUP_KEY.in_(_hit_group_keys(db, f))]


# ---------------------------------------------------------------- 组内明细批量装配

def _invoice_out(db: Session, inv: CostInvoice):
    # 延迟导入：costs.py 的路由函数会反过来调用本模块，顶层互相 import 会成环。
    from app.routers.costs import _invoice_out as out

    return out(inv)


def _to_out(record: CostRecord, material, invoices):
    from app.routers.costs import _to_out as out

    return out(record, material, invoices)


def _load_group_rows(db: Session, keys: list[int]):
    """按本页组键一次取出组内全部明细、发票、批次、物料（固定 4~5 次 SQL）。"""
    batch_ids = [k for k in keys if k > 0]
    record_ids = [-k for k in keys if k < 0]
    parts = []
    if batch_ids:
        parts.append(CostRecord.batch_id.in_(batch_ids))
    if record_ids:
        parts.append(CostRecord.id.in_(record_ids))
    if not parts:
        return {}, {}, {}, {}

    rows = (
        db.query(CostRecord, Material)
        .outerjoin(Material, Material.id == CostRecord.material_id)
        .filter(scoped(db, CostRecord), or_(*parts))
        .order_by(CostRecord.purchase_date.desc(), CostRecord.id.desc())
        .all()
    )
    ids = [r.id for r, _ in rows]
    invoices = (
        db.query(CostInvoice)
        .filter(
            scoped(db, CostInvoice),
            or_(CostInvoice.cost_id.in_(ids), CostInvoice.batch_id.in_(batch_ids)),
        )
        .order_by(CostInvoice.id.asc())
        .all()
    )
    inv_by_cost: dict[int, list] = defaultdict(list)
    inv_by_batch: dict[int, list] = defaultdict(list)
    for inv in invoices:
        item = _invoice_out(db, inv)
        if inv.batch_id:
            inv_by_batch[inv.batch_id].append(item)
        elif inv.cost_id:
            inv_by_cost[inv.cost_id].append(item)

    batches = (
        {b.id: b for b in db.query(CostBatch).filter(CostBatch.id.in_(batch_ids)).all()}
        if batch_ids else {}
    )
    totals = {}
    if batch_ids:
        for bid, amt, cnt in (
            db.query(
                CostRecord.batch_id,
                func.coalesce(func.sum(AMOUNT_EXPR), 0),
                func.count(CostRecord.id),
            )
            .filter(scoped(db, CostRecord), CostRecord.batch_id.in_(batch_ids))
            .group_by(CostRecord.batch_id)
            .all()
        ):
            totals[bid] = (round(float(amt), 2), cnt)

    batch_out = {
        bid: CostBatchOut(
            id=b.id,
            batch_no=b.batch_no,
            supplier=b.supplier or "",
            purchase_date=b.purchase_date,
            remark=b.remark or "",
            invoice_amount=b.invoice_amount or 0,
            total_amount=totals.get(bid, (0.0, 0))[0],
            item_count=totals.get(bid, (0.0, 0))[1],
            created_by_id=b.created_by_id or "",
            created_by_name=b.created_by_name or "",
            invoices=inv_by_batch.get(bid, []),
        )
        for bid, b in batches.items()
    }

    by_batch: dict[int, list] = defaultdict(list)
    by_record: dict[int, list] = defaultdict(list)
    for r, m in rows:
        # 与旧 list_cost_records 一致：CostRecordOut.invoices 只装挂在自己名下的票；
        # 采购单的票在 CostBatchOut.invoices 里，由卡片展开区使用。
        item = _to_out(r, m, inv_by_cost.get(r.id))
        if r.batch_id:
            by_batch[r.batch_id].append(item)
        else:
            by_record[r.id].append(item)
    return by_batch, by_record, batch_out, inv_by_batch


# ---------------------------------------------------------------- 分组分页

def list_groups(db: Session, f: CostFilter) -> CostGroupsOut:
    sub = _group_subquery(db, f)
    q = db.query(sub.c.gkey, sub.c.gdate)
    # keyset 续页：不能用 before_id（成本可补录历史日期，id 与排序键不同序）
    if f.before_date is not None and f.before_key is not None:
        q = q.filter(
            or_(
                sub.c.gdate < f.before_date,
                and_(sub.c.gdate == f.before_date, sub.c.gkey < f.before_key),
            )
        )
    page = q.order_by(sub.c.gdate.desc(), sub.c.gkey.desc()).limit(f.page_size + 1).all()
    has_more = len(page) > f.page_size
    page = page[: f.page_size]
    keys = [int(k) for k, _ in page]

    by_batch, by_record, batch_out, _ = _load_group_rows(db, keys)
    groups = []
    for gkey, _gdate in page:
        gkey = int(gkey)
        if gkey > 0:
            key, batch, rows = f"b{gkey}", batch_out.get(gkey), by_batch.get(gkey, [])
        else:
            key, batch, rows = f"r{-gkey}", None, by_record.get(-gkey, [])
        total = round(sum(r.amount for r in rows), 2)
        inv = float(batch.invoice_amount) if batch else 0
        groups.append(CostGroupOut(
            key=key, batch=batch, rows=rows, total=total,
            mismatch=bool(batch and inv > 0 and abs(inv - total) > 0.01),
        ))

    total_groups = db.query(func.count()).select_from(sub).scalar() or 0
    total_rows = (
        db.query(func.count(CostRecord.id))
        .filter(scoped(db, CostRecord), GROUP_KEY.in_(select(sub.c.gkey)))
        .scalar() or 0
    )
    cursor = None
    if has_more and page:
        cursor = CostCursor(before_date=page[-1][1], before_key=int(page[-1][0]))
    return CostGroupsOut(
        groups=groups, next_cursor=cursor, has_more=has_more,
        total_groups=total_groups, total_rows=total_rows,
    )


# ---------------------------------------------------------------- 统计

def stats(db: Session, f: CostFilter) -> CostStatsOut:
    conds = _rows_cond(db, f)
    filtered_count, filtered_amount = (
        db.query(func.count(CostRecord.id), func.coalesce(func.sum(AMOUNT_EXPR), 0))
        .filter(*conds).one()
    )
    cat_rows = (
        db.query(CostRecord.category, func.coalesce(func.sum(AMOUNT_EXPR), 0))
        .filter(*conds).group_by(CostRecord.category).all()
    )
    cat_total = sum(float(a) for _, a in cat_rows)
    category_stats = [
        CostCategoryStat(
            category=c, amount=round(float(a), 2),
            percent=round(float(a) / cat_total * 1000) / 10 if cat_total > 0 else 0,
        )
        for c, a in cat_rows
    ]
    category_stats.sort(key=lambda x: -x.amount)

    base = [scoped(db, CostRecord)]
    all_count, all_amount = (
        db.query(func.count(CostRecord.id), func.coalesce(func.sum(AMOUNT_EXPR), 0))
        .filter(*base).one()
    )
    bounds = f.month_bounds()
    if bounds:
        month_conds = base + [
            CostRecord.purchase_date >= bounds[0],
            CostRecord.purchase_date <= bounds[1],
        ]
    else:
        today = date.today()
        month_conds = base + [
            CostRecord.purchase_date >= date(today.year, today.month, 1),
            CostRecord.purchase_date <= date(
                today.year, today.month, calendar.monthrange(today.year, today.month)[1]
            ),
        ]
    month_count, month_amount = (
        db.query(func.count(CostRecord.id), func.coalesce(func.sum(AMOUNT_EXPR), 0))
        .filter(*month_conds).one()
    )
    # 缺正式票是「还有多少要补」的全局提示，不随筛选变化（与前端 missingCount 一致）
    missing_count = (
        db.query(func.count(CostRecord.id))
        .filter(scoped(db, CostRecord), ~_formal_exists(db)).scalar() or 0
    )
    categories = sorted({
        c for (c,) in db.query(CostRecord.category)
        .filter(scoped(db, CostRecord)).distinct().all() if c
    })
    names = {
        n for (n,) in db.query(CostRecord.created_by_name)
        .filter(scoped(db, CostRecord)).distinct().all() if n
    }
    names |= {
        n for (n,) in db.query(CostBatch.created_by_name)
        .filter(scoped(db, CostBatch)).distinct().all() if n
    }
    total_groups = db.query(func.count()).select_from(_group_subquery(db, f)).scalar() or 0

    return CostStatsOut(
        month_amount=round(float(month_amount), 2), month_count=month_count,
        all_amount=round(float(all_amount), 2), all_count=all_count,
        filtered_amount=round(float(filtered_amount), 2), filtered_count=filtered_count,
        total_groups=total_groups, category_stats=category_stats,
        missing_count=missing_count, category_options=categories,
        operator_options=sorted(names),
    )


# ---------------------------------------------------------------- 报销预览 / 导出

def reimburse_preview(db: Session, by: str = "") -> CostReimbursePreviewOut:
    """「待报销（非对公）+ 至少一张正式发票」，与 batch_reimburse 的资格口径一致。"""
    conds = [
        scoped(db, CostRecord), _false(CostRecord.corporate),
        _false(CostRecord.reimbursed), _formal_exists(db),
    ]
    if by.strip():
        conds.append(CostRecord.created_by_name == by.strip())
    rows = (
        db.query(CostRecord, Material)
        .outerjoin(Material, Material.id == CostRecord.material_id)
        .filter(*conds)
        .order_by(CostRecord.purchase_date.desc(), CostRecord.id.desc())
        .all()
    )
    ids = [r.id for r, _ in rows]
    batch_ids = {r.batch_id for r, _ in rows if r.batch_id}
    inv_by_cost: dict[int, list] = defaultdict(list)
    inv_by_batch: dict[int, list] = defaultdict(list)
    if ids or batch_ids:
        invoices = (
            db.query(CostInvoice)
            .filter(
                scoped(db, CostInvoice),
                or_(CostInvoice.cost_id.in_(ids), CostInvoice.batch_id.in_(batch_ids)),
            ).order_by(CostInvoice.id.asc()).all()
        )
        for inv in invoices:
            item = _invoice_out(db, inv)
            if inv.batch_id:
                inv_by_batch[inv.batch_id].append(item)
            elif inv.cost_id:
                inv_by_cost[inv.cost_id].append(item)
    out = [
        _to_out(r, m, inv_by_cost.get(r.id) or inv_by_batch.get(r.batch_id))
        for r, m in rows
    ]
    names = {
        n for (n,) in db.query(CostRecord.created_by_name)
        .filter(scoped(db, CostRecord)).distinct().all() if n
    }
    names |= {
        n for (n,) in db.query(CostBatch.created_by_name)
        .filter(scoped(db, CostBatch)).distinct().all() if n
    }
    return CostReimbursePreviewOut(
        by=by.strip(), rows=out, total=round(sum(r.amount for r in out), 2),
        count=len(out), operator_options=sorted(names),
    )


def filtered_records(db: Session, f: CostFilter):
    """按筛选条件逐批给 ORM 对象，供导出用（不一次读进内存）。"""
    q = (
        db.query(CostRecord)
        .filter(*_rows_cond(db, f))
        .order_by(CostRecord.purchase_date.desc(), CostRecord.id.desc())
    )
    yield from q.yield_per(500)


def list_batches_fast(db: Session) -> list[CostBatchOut]:
    """修掉老 list_batches 的 N+1：每张单都要 1 次发票 + 1 次合计。"""
    batches = db.query(CostBatch).order_by(
        CostBatch.purchase_date.desc(), CostBatch.id.desc()
    ).all()
    if not batches:
        return []
    ids = [b.id for b in batches]
    inv_by_batch: dict[int, list] = defaultdict(list)
    for inv in (
        db.query(CostInvoice)
        .filter(scoped(db, CostInvoice), CostInvoice.batch_id.in_(ids))
        .order_by(CostInvoice.id.asc()).all()
    ):
        if inv.batch_id:
            inv_by_batch[inv.batch_id].append(_invoice_out(db, inv))
    totals = {
        bid: (round(float(amt), 2), cnt)
        for bid, amt, cnt in (
            db.query(
                CostRecord.batch_id,
                func.coalesce(func.sum(AMOUNT_EXPR), 0),
                func.count(CostRecord.id),
            )
            .filter(scoped(db, CostRecord), CostRecord.batch_id.in_(ids))
            .group_by(CostRecord.batch_id).all()
        )
    }
    return [
        CostBatchOut(
            id=b.id, batch_no=b.batch_no, supplier=b.supplier or "",
            purchase_date=b.purchase_date, remark=b.remark or "",
            invoice_amount=b.invoice_amount or 0,
            total_amount=totals.get(b.id, (0.0, 0))[0],
            item_count=totals.get(b.id, (0.0, 0))[1],
            created_by_id=b.created_by_id or "",
            created_by_name=b.created_by_name or "",
            invoices=inv_by_batch.get(b.id, []),
        )
        for b in batches
    ]
