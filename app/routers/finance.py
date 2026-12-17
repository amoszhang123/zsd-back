"""小程序「财务管理」：面向财务专员的独立处理台。

与「经营管理」（老板看的经营总览）分开：
  * 总览：当月订单收入 / 成本 / 费用 / 结余 + 待办（缺票、待报销、待确认收入、未收）
  * 票据：发票台账（按月份 / 票种 / 关键词）与票据信息修正
  * 报销：待报销清单（有正式票且未报销、非对公），批量报销仍只超管可操作
  * 对账：当月按经办人 / 供应商归集成本

所有口径复用 costs / cash / revenue 的同一套数据：
  * 收入按「收入所属月份」period
  * 成本按 purchase_date（交易/购买日期，非开票日期）
  * 费用按 entry_date（实际发生日期）
数据域由 get_db() 的 scoped(db, Model) 自动隔离。
"""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import audit
from app.cost_query import (
    AMOUNT_EXPR,
    _false,
    _formal_exists,
    reimburse_preview,
)
from app.database import get_db, scoped
from app.invoice_storage import url_of
from app.models.cash import CashEntry
from app.models.cost import CostBatch, CostInvoice, CostRecord
from app.models.revenue import RevenueRecord
from app.routers.costs import (
    _clean_invoice_date,
    _clean_invoice_meta,
    batch_reimburse,
)
from app.routers.mp import _get_mp_user, _require_admin, _require_super_admin
from app.routers.revenue import board as revenue_board
from app.schemas.cost import (
    CostReimburseIn,
    CostReimburseOut,
    CostReimbursePreviewOut,
)
from app.schemas.finance import (
    FinanceCategoryStat,
    FinanceInvoiceListOut,
    FinanceInvoiceOut,
    FinanceInvoiceUpdate,
    FinanceOverviewOut,
    FinancePartyStat,
)

router = APIRouter(prefix="/api/mp/finance", tags=["finance"])

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def _month_bounds(month: str) -> tuple[str, date, date]:
    m = (month or "").strip()
    if not m:
        today = date.today()
        m = f"{today.year:04d}-{today.month:02d}"
    if not _MONTH_RE.match(m):
        raise HTTPException(400, "月份格式应为 YYYY-MM")
    y, mo = int(m[:4]), int(m[5:7])
    if not 1 <= mo <= 12:
        raise HTTPException(400, "月份格式应为 YYYY-MM")
    return m, date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])


def _r2(value) -> float:
    return round(float(value or 0), 2)


def _cat_stats(rows: list[tuple[str, float]]) -> list[FinanceCategoryStat]:
    total = sum(float(a or 0) for _, a in rows)
    out = [
        FinanceCategoryStat(
            category=str(c or "未分类"),
            amount=_r2(a),
            percent=round(float(a or 0) / total * 1000) / 10 if total > 0 else 0,
        )
        for c, a in rows
    ]
    out.sort(key=lambda x: -x.amount)
    return out


def _party_stats(rows: list[tuple[str, int, float]], empty_label: str) -> list[FinancePartyStat]:
    out = [
        FinancePartyStat(
            name=(str(n or "").strip() or empty_label),
            count=int(cnt or 0),
            amount=_r2(amt),
        )
        for n, cnt, amt in rows
    ]
    out.sort(key=lambda x: -x.amount)
    return out


@router.get("/overview", response_model=FinanceOverviewOut)
def finance_overview(
    month: str = Query(""),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """财务总览：月度收支 KPI + 待办 + 分类/经办人/供应商分布。"""
    _require_admin(user, db, "财务管理")
    m, start, end = _month_bounds(month)

    rev_amount, rev_count = (
        db.query(
            func.coalesce(func.sum(RevenueRecord.amount), 0),
            func.count(RevenueRecord.id),
        )
        .filter(scoped(db, RevenueRecord), RevenueRecord.period == m)
        .one()
    )

    cost_amount, cost_count = (
        db.query(
            func.coalesce(func.sum(AMOUNT_EXPR), 0),
            func.count(CostRecord.id),
        )
        .filter(
            scoped(db, CostRecord),
            CostRecord.purchase_date >= start,
            CostRecord.purchase_date <= end,
        )
        .one()
    )

    cash_base = [
        scoped(db, CashEntry),
        CashEntry.entry_date >= start,
        CashEntry.entry_date <= end,
    ]
    exp_amount, exp_count = (
        db.query(
            func.coalesce(func.sum(CashEntry.amount), 0),
            func.count(CashEntry.id),
        )
        .filter(*cash_base, CashEntry.direction == "out")
        .one()
    )
    oth_amount, oth_count = (
        db.query(
            func.coalesce(func.sum(CashEntry.amount), 0),
            func.count(CashEntry.id),
        )
        .filter(*cash_base, CashEntry.direction == "in")
        .one()
    )

    # 收入待办：待确认（按收入所属月），未收（累计所有已确认收入）
    board = revenue_board(db)
    pending_rev = [p for p in board.pending if p.period == m]
    pending_rev_amount = sum(float(p.remaining or 0) for p in pending_rev)
    outstanding_rows = [r for r in board.confirmed if float(r.outstanding or 0) > 0.005]
    outstanding_amount = sum(float(r.outstanding or 0) for r in outstanding_rows)

    # 成本待办（跨月份累计，财务处理不受当前月份筛选影响）
    missing_count = (
        db.query(func.count(CostRecord.id))
        .filter(scoped(db, CostRecord), ~_formal_exists(db))
        .scalar()
        or 0
    )
    pending_reimb_amount, pending_reimb_count = (
        db.query(
            func.coalesce(func.sum(AMOUNT_EXPR), 0),
            func.count(CostRecord.id),
        )
        .filter(
            scoped(db, CostRecord),
            _false(CostRecord.corporate),
            _false(CostRecord.reimbursed),
            _formal_exists(db),
        )
        .one()
    )

    cost_cat_rows = (
        db.query(CostRecord.category, func.coalesce(func.sum(AMOUNT_EXPR), 0))
        .filter(
            scoped(db, CostRecord),
            CostRecord.purchase_date >= start,
            CostRecord.purchase_date <= end,
        )
        .group_by(CostRecord.category)
        .all()
    )
    expense_cat_rows = (
        db.query(CashEntry.category, func.coalesce(func.sum(CashEntry.amount), 0))
        .filter(*cash_base, CashEntry.direction == "out")
        .group_by(CashEntry.category)
        .all()
    )
    by_operator_rows = (
        db.query(
            func.coalesce(CostRecord.created_by_name, ""),
            func.count(CostRecord.id),
            func.coalesce(func.sum(AMOUNT_EXPR), 0),
        )
        .filter(
            scoped(db, CostRecord),
            CostRecord.purchase_date >= start,
            CostRecord.purchase_date <= end,
        )
        .group_by(func.coalesce(CostRecord.created_by_name, ""))
        .all()
    )
    by_supplier_rows = (
        db.query(
            func.coalesce(CostRecord.supplier, ""),
            func.count(CostRecord.id),
            func.coalesce(func.sum(AMOUNT_EXPR), 0),
        )
        .filter(
            scoped(db, CostRecord),
            CostRecord.purchase_date >= start,
            CostRecord.purchase_date <= end,
        )
        .group_by(func.coalesce(CostRecord.supplier, ""))
        .all()
    )

    revenue_amount = _r2(rev_amount)
    cost_val = _r2(cost_amount)
    expense_val = _r2(exp_amount)
    other_income_val = _r2(oth_amount)
    return FinanceOverviewOut(
        month=m,
        revenue_amount=revenue_amount,
        revenue_count=int(rev_count or 0),
        cost_amount=cost_val,
        cost_count=int(cost_count or 0),
        expense_amount=expense_val,
        expense_count=int(exp_count or 0),
        other_income_amount=other_income_val,
        other_income_count=int(oth_count or 0),
        balance_amount=_r2(revenue_amount + other_income_val - cost_val - expense_val),
        pending_revenue_amount=_r2(pending_rev_amount),
        pending_revenue_count=len(pending_rev),
        outstanding_amount=_r2(outstanding_amount),
        outstanding_count=len(outstanding_rows),
        missing_invoice_count=int(missing_count),
        pending_reimburse_amount=_r2(pending_reimb_amount),
        pending_reimburse_count=int(pending_reimb_count or 0),
        cost_categories=_cat_stats(list(cost_cat_rows)),
        expense_categories=_cat_stats(list(expense_cat_rows)),
        by_operator=_party_stats(list(by_operator_rows), "未填经办人"),
        by_supplier=_party_stats(list(by_supplier_rows), "未填供应商"),
    )


def _build_invoice_rows(db: Session, invoices: list[CostInvoice]) -> list[FinanceInvoiceOut]:
    """给一页发票补齐归属采购单 / 单条成本的上下文，固定批量查询。"""
    if not invoices:
        return []
    batch_ids = {inv.batch_id for inv in invoices if inv.batch_id}
    record_ids = {inv.cost_id for inv in invoices if not inv.batch_id and inv.cost_id}

    batches: dict[int, CostBatch] = {}
    batch_totals: dict[int, tuple[float, int]] = {}
    if batch_ids:
        batches = {
            b.id: b
            for b in db.query(CostBatch)
            .filter(scoped(db, CostBatch), CostBatch.id.in_(batch_ids))
            .all()
        }
        batch_totals = {
            bid: (_r2(amt), int(cnt or 0))
            for bid, amt, cnt in (
                db.query(
                    CostRecord.batch_id,
                    func.coalesce(func.sum(AMOUNT_EXPR), 0),
                    func.count(CostRecord.id),
                )
                .filter(scoped(db, CostRecord), CostRecord.batch_id.in_(batch_ids))
                .group_by(CostRecord.batch_id)
                .all()
            )
        }
    records: dict[int, CostRecord] = {}
    if record_ids:
        records = {
            r.id: r
            for r in db.query(CostRecord)
            .filter(scoped(db, CostRecord), CostRecord.id.in_(record_ids))
            .all()
        }

    out: list[FinanceInvoiceOut] = []
    for inv in invoices:
        batch = batches.get(inv.batch_id) if inv.batch_id else None
        rec = records.get(inv.cost_id) if not inv.batch_id else None
        if batch:
            total, cnt = batch_totals.get(batch.id, (0.0, 0))
            amount = total
            supplier = batch.supplier or ""
            pdate = batch.purchase_date
            operator = batch.created_by_name or ""
            batch_no = batch.batch_no or ""
            category = ""
            spec = ""
            item_count = cnt
        elif rec:
            amount = _r2((rec.unit_price or 0) * (rec.quantity or 0))
            supplier = rec.supplier or ""
            pdate = rec.purchase_date
            operator = rec.created_by_name or ""
            batch_no = ""
            category = rec.category or ""
            spec = rec.spec or ""
            item_count = 1
        else:
            amount = 0.0
            supplier = ""
            pdate = None
            operator = ""
            batch_no = ""
            category = ""
            spec = ""
            item_count = 0
        out.append(FinanceInvoiceOut(
            id=inv.id,
            cost_id=int(inv.cost_id or 0),
            batch_id=inv.batch_id,
            batch_no=batch_no,
            filename=inv.filename or "",
            url=url_of(inv.file_path),
            content_type=inv.content_type or "",
            is_formal=bool(inv.is_formal),
            invoice_kind=inv.invoice_kind or "",
            invoice_no=inv.invoice_no or "",
            invoice_date=inv.invoice_date,
            source=inv.source or "",
            uploaded_by=inv.uploaded_by or "",
            created_at=inv.created_at,
            amount=amount,
            supplier=supplier,
            purchase_date=pdate,
            operator=operator,
            category=category,
            spec=spec,
            item_count=item_count,
        ))
    return out


@router.get("/invoices", response_model=FinanceInvoiceListOut)
def finance_invoices(
    month: str = Query(""),
    kind: str = Query("all"),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """发票台账：按所属业务月份 / 票种 / 发票号或供应商关键词筛选，分页。"""
    _require_admin(user, db, "财务管理")
    m, start, end = _month_bounds(month)

    q = db.query(CostInvoice).filter(scoped(db, CostInvoice))

    kind_val = (kind or "all").strip().lower()
    if kind_val == "special":
        q = q.filter(CostInvoice.invoice_kind == "special")
    elif kind_val == "general":
        q = q.filter(CostInvoice.invoice_kind == "general")
    elif kind_val == "other":
        q = q.filter(or_(
            CostInvoice.invoice_kind.is_(None),
            ~CostInvoice.invoice_kind.in_(("special", "general")),
        ))

    batch_month = select(CostBatch.id).where(
        scoped(db, CostBatch),
        CostBatch.purchase_date >= start,
        CostBatch.purchase_date <= end,
    )
    rec_month = select(CostRecord.id).where(
        scoped(db, CostRecord),
        CostRecord.purchase_date >= start,
        CostRecord.purchase_date <= end,
    )
    q = q.filter(or_(
        CostInvoice.batch_id.in_(batch_month),
        and_(CostInvoice.batch_id.is_(None), CostInvoice.cost_id.in_(rec_month)),
    ))

    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        batch_kw = select(CostBatch.id).where(
            scoped(db, CostBatch),
            or_(
                CostBatch.supplier.like(like),
                CostBatch.batch_no.like(like),
                CostBatch.created_by_name.like(like),
            ),
        )
        rec_kw = select(CostRecord.id).where(
            scoped(db, CostRecord),
            or_(
                CostRecord.supplier.like(like),
                CostRecord.spec.like(like),
                CostRecord.created_by_name.like(like),
            ),
        )
        q = q.filter(or_(
            CostInvoice.invoice_no.like(like),
            CostInvoice.uploaded_by.like(like),
            CostInvoice.filename.like(like),
            CostInvoice.batch_id.in_(batch_kw),
            and_(CostInvoice.batch_id.is_(None), CostInvoice.cost_id.in_(rec_kw)),
        ))

    total = q.count()
    rows = (
        q.order_by(CostInvoice.created_at.desc(), CostInvoice.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return FinanceInvoiceListOut(
        rows=_build_invoice_rows(db, rows),
        total=int(total or 0),
        page=page,
        page_size=page_size,
        has_more=(page * page_size) < int(total or 0),
    )


@router.patch("/invoices/{invoice_id}", response_model=FinanceInvoiceOut)
def finance_update_invoice(
    invoice_id: int,
    req: FinanceInvoiceUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """修正票据信息：票种 / 是否正式 / 发票号 / 开票日期（财务核对用）。"""
    _require_admin(user, db, "财务管理")
    inv = db.query(CostInvoice).filter(CostInvoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(404, f"发票不存在: #{invoice_id}")

    before = {
        "is_formal": bool(inv.is_formal),
        "invoice_kind": inv.invoice_kind or "",
        "invoice_no": inv.invoice_no or "",
        "invoice_date": inv.invoice_date,
    }

    if req.invoice_kind is not None:
        k = req.invoice_kind.strip().lower()
        if k not in ("", "special", "general"):
            raise HTTPException(400, "票种只能是专票（special）或普票（general）")
        inv.invoice_kind = k
        if k in ("special", "general") and req.is_formal is None:
            inv.is_formal = True
        elif k == "" and req.is_formal is None:
            inv.is_formal = False

    if req.is_formal is not None:
        inv.is_formal = bool(req.is_formal)

    if req.invoice_no is not None:
        _kind, no = _clean_invoice_meta(inv.invoice_kind or "", req.invoice_no)
        inv.invoice_no = no

    if req.invoice_date is not None:
        inv.invoice_date = _clean_invoice_date(req.invoice_date)

    after = {
        "is_formal": bool(inv.is_formal),
        "invoice_kind": inv.invoice_kind or "",
        "invoice_no": inv.invoice_no or "",
        "invoice_date": inv.invoice_date,
    }
    labels = {
        "is_formal": "是否正式",
        "invoice_kind": "票种",
        "invoice_no": "发票号",
        "invoice_date": "开票日期",
    }
    diff = audit.changes_of(before, after, labels)
    if diff:
        audit.record(
            db,
            action="update",
            module="costs",
            target_id=f"invoice:{inv.id}",
            target_label=f"发票 #{inv.id}",
            summary=audit.describe(diff),
            changes=diff,
        )
        db.commit()
        db.refresh(inv)
    return _build_invoice_rows(db, [inv])[0]


@router.get("/reimburse/preview", response_model=CostReimbursePreviewOut)
def finance_reimburse_preview(
    by: str = Query(""),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """待报销清单：管理身份可查看（执行批量报销仍只超管）。"""
    _require_admin(user, db, "财务管理")
    return reimburse_preview(db, by)


@router.post("/reimburse", response_model=CostReimburseOut)
def finance_reimburse(
    req: CostReimburseIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """批量报销：仅超级管理员，复用 web 同一条 batch_reimburse 口径。"""
    emp = _require_super_admin(user, db, "批量报销")
    actor = {
        "position": emp.position,
        "is_super": bool(emp.is_super_admin) or emp.position == "超级管理员",
        "user_name": emp.name,
        "user_id": emp.id,
    }
    return batch_reimburse(req, actor, db)
