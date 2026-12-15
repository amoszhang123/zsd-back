"""成本支出分页改造的口径回归脚本（P0）。

不连生产库：内存 SQLite 造一批含散单 / 采购单 / 正式票 / 非正式票 / 多经办人 /
跨月日期的数据，然后逐项对比「旧前端全量算法」与「新服务端 groups/stats/export」。

跑法：
    cd /path/to/factory && .venv/bin/python scripts/verify_cost_pagination.py

对比项：
  1. 一页装下时，服务端 groups 的顺序、组键、组内明细、合计、票额差 == 前端；
  2. page_size=2 游标翻页逐页拼回，与第 1 项完全一致（不重不漏）；
  3. stats 的筛选合计/笔数/组数/分类分布/缺票数/筛选项 == 前端；
  4. export 的行集合与合计 == 前端当前筛选结果（7 列口径）；
  5. reimburse_preview == 前端「待报销 + 有正式票」的可报销行；
  6. is_test 数据域：测试域看不到生产域的任何一行。
"""

from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: F401,E402  注册全部模型
from app.cost_query import (  # noqa: E402
    CostFilter, filtered_records, list_batches_fast, list_groups,
    reimburse_preview, stats,
)
from app.database import Base  # noqa: E402
from app.models.cost import CostBatch, CostInvoice, CostRecord  # noqa: E402
from app.routers.costs import list_cost_records  # noqa: E402

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)


def build_fixture(db):
    """5 张采购单 + 6 条散单，故意混日期、经办人、报销状态、票的归属与正式标记。"""
    people = ["张三", "李四", "王五"]
    cats = ["刀具", "油品", "材料"]
    batches = []
    for i in range(5):
        b = CostBatch(
            batch_no=f"CB2026120{i+1:02d}001",
            supplier=f"供应商{i}",
            purchase_date=date(2026, 12, 1 + i),
            remark=f"第{i}张单",
            invoice_amount=100 + i * 10,
            created_by_name=people[i % 3],
            is_test=False,
        )
        db.add(b)
        db.flush()
        batches.append(b)
        for j in range(1 + i % 3):  # 每单 1~3 个物品
            db.add(CostRecord(
                category=cats[(i + j) % 3], spec=f"规格{i}-{j}",
                quantity=j + 1, unit_price=10.5 + i, supplier=f"供应商{i}",
                purchase_date=date(2026, 12, 1 + i),
                batch_id=b.id, created_by_name=people[i % 3],
                reimbursed=bool(i % 2), corporate=bool(i == 3),
                remark=f"明细{i}-{j}", is_test=False,
            ))
        db.flush()
        inv = CostInvoice(
            batch_id=b.id, file_path=f"invoices/b{i}.jpg", filename=f"b{i}.jpg",
            size=1024, content_type="image/jpeg", is_formal=bool(i % 2 == 0),
            is_test=False,
        )
        db.add(inv)

    for k in range(6):
        r = CostRecord(
            category=cats[k % 3], spec=f"散单规格{k}",
            quantity=k + 1, unit_price=3.25, supplier=f"散供{k}",
            purchase_date=date(2026, 11, 1 + k),
            created_by_name=people[k % 3],
            reimbursed=bool(k % 3 == 0), corporate=bool(k == 5),
            invoiced=bool(k % 2), remark=f"散单备注{k}", is_test=False,
        )
        db.add(r)
        db.flush()
        if k % 2 == 0:
            db.add(CostInvoice(
                cost_id=r.id, file_path=f"invoices/r{k}.jpg", filename=f"r{k}.jpg",
                size=2048, content_type="image/jpeg", is_formal=bool(k % 4 == 0),
                is_test=False,
            ))
    db.commit()


# ---------------- 旧前端算法（小程序 CostPanel.vue 的 snake_case 版） ----------------

def round2(v):
    return round(v + 1e-9, 2)


def frontend_view(records, batch_map, f):
    """复刻 matchesRecord / allGroups / displayGroups / 各项统计。"""
    def has_formal(invs):
        return any(i["is_formal"] for i in invs)

    def invoices_of(r):
        return (batch_map.get(r["batch_id"], {}).get("invoices", [])
                if r["batch_id"] else r["invoices"])

    def matches(r):
        if f.start_date and str(r["purchase_date"]) < str(f.start_date):
            return False
        if f.end_date and str(r["purchase_date"]) > str(f.end_date):
            return False
        if f.month and not str(r["purchase_date"]).startswith(f.month):
            return False
        if f.category and r["category"] != f.category:
            return False
        if f.operator and (r["created_by_name"] or "") != f.operator:
            return False
        if f.reimburse == "corporate" and not r["corporate"]:
            return False
        if f.reimburse == "done" and (r["corporate"] or not r["reimbursed"]):
            return False
        if f.reimburse == "pending" and (r["corporate"] or r["reimbursed"]):
            return False
        if f.invoice:
            formal = has_formal(invoices_of(r))
            if f.invoice == "formal" and not formal:
                return False
            if f.invoice == "missing" and formal:
                return False
        if f.keyword:
            k = f.keyword.lower()
            if not any(k in (r[x] or "").lower()
                       for x in ("spec", "supplier", "remark", "category")):
                return False
        return True

    groups, by_batch = [], {}
    for r in records:
        if not r["batch_id"]:
            groups.append({"key": f"r{r['id']}", "batch": None, "rows": [r]})
            continue
        g = by_batch.get(r["batch_id"])
        if not g:
            g = {"key": f"b{r['batch_id']}",
                 "batch": batch_map.get(r["batch_id"]), "rows": []}
            by_batch[r["batch_id"]] = g
            groups.append(g)
        g["rows"].append(r)
    out = []
    for g in groups:
        total = round2(sum(round2(x["amount"]) for x in g["rows"]))
        inv = (g["batch"] or {}).get("invoice_amount", 0)
        out.append({**g, "total": total,
                    "mismatch": bool(g["batch"] and inv > 0 and abs(inv - total) > 0.01)})
    shown = [g for g in out if any(matches(r) for r in g["rows"])]
    rows = [r for g in shown for r in g["rows"]]
    cat = {}
    for r in rows:
        cat[r["category"]] = cat.get(r["category"], 0) + round2(r["amount"])
    csum = sum(cat.values())
    return {
        "groups": shown, "rows": rows,
        "filtered_amount": round2(sum(round2(r["amount"]) for r in rows)),
        "filtered_count": len(rows), "total_groups": len(shown),
        "category_stats": sorted(
            [(c, round2(a), round(a / csum * 1000) / 10 if csum else 0)
             for c, a in cat.items()], key=lambda x: -x[1]),
        "missing_count": sum(1 for r in records if not has_formal(invoices_of(r))),
        "category_options": sorted({r["category"] for r in records if r["category"]}),
        "operator_options": sorted(
            {r["created_by_name"] for r in records if r["created_by_name"]}
            | {b["created_by_name"] for b in batch_map.values() if b["created_by_name"]}
        ),
    }


def group_signature(groups):
    return [(g["key"], [r["id"] for r in g["rows"]], round2(g["total"]), g["mismatch"])
            for g in groups]


def to_dict(obj):
    return obj.model_dump(mode="json")


def check(label, a, b):
    assert a == b, f"{label} 不一致:\n  服务端={a}\n  前端  ={b}"
    print(f"  ✓ {label}")


def run_case(db, f, records, batch_map, label):
    view = frontend_view(records, batch_map, f)
    big = CostFilter(page_size=50, start_date=f.start_date, end_date=f.end_date,
                     month=f.month, category=f.category, operator=f.operator,
                     reimburse=f.reimburse, invoice=f.invoice, keyword=f.keyword)
    one = list_groups(db, big)
    check(f"{label} 组顺序/组内明细/合计/票额差",
          group_signature([to_dict(g) for g in one.groups]),
          group_signature(view["groups"]))
    check(f"{label} total_groups", one.total_groups, view["total_groups"])
    check(f"{label} total_rows", one.total_rows, view["filtered_count"])

    # 游标翻页：每页 2 组，拼回来必须与一页一致
    acc, cursor, guard = [], None, 0
    while True:
        page = list_groups(db, CostFilter(
            page_size=2, start_date=f.start_date, end_date=f.end_date,
            month=f.month, category=f.category, operator=f.operator,
            reimburse=f.reimburse, invoice=f.invoice, keyword=f.keyword,
            before_date=cursor.before_date if cursor else None,
            before_key=cursor.before_key if cursor else None,
        ))
        acc.extend(to_dict(g) for g in page.groups)
        cursor = page.next_cursor
        if not page.has_more:
            break
        guard += 1
        assert guard < 50, "游标翻页没有收敛"
    check(f"{label} 游标翻页不重不漏", group_signature(acc),
          group_signature(view["groups"]))

    s = stats(db, big)
    check(f"{label} 筛选合计", s.filtered_amount, view["filtered_amount"])
    check(f"{label} 筛选笔数", s.filtered_count, view["filtered_count"])
    check(f"{label} 统计组数", s.total_groups, view["total_groups"])
    check(f"{label} 分类分布",
          [(c.category, c.amount, c.percent) for c in s.category_stats],
          view["category_stats"])
    check(f"{label} 缺票数", s.missing_count, view["missing_count"])
    check(f"{label} 类别选项", s.category_options, view["category_options"])
    check(f"{label} 经办人选项", s.operator_options, view["operator_options"])

    # 导出行集合与合计（7 列口径：日期/经办人/类别/规格/数量/单价/金额）
    exp = [(r.purchase_date.isoformat(), r.created_by_name or "", r.category,
            r.spec, r.quantity, r.unit_price,
            round2((r.unit_price or 0) * (r.quantity or 0)))
           for r in filtered_records(db, big)]
    front = [(r["purchase_date"], r["created_by_name"] or "", r["category"],
              r["spec"], r["quantity"], r["unit_price"], round2(r["amount"]))
             for r in view["rows"]]
    check(f"{label} 导出行", sorted(exp), sorted(front))
    check(f"{label} 导出合计", round2(sum(x[6] for x in exp)), view["filtered_amount"])
    return view


def main():
    db = Session()
    db.info["is_test"] = False
    build_fixture(db)
    records = [to_dict(r) for r in list_cost_records(db)]
    batch_map = {b["id"]: b for b in [to_dict(b) for b in list_batches_fast(db)]}
    print(f"fixture: {len(records)} 条明细 / {len(batch_map)} 张采购单（生产域）")

    cases = [
        CostFilter(),
        CostFilter(month="2026-12"),
        CostFilter(start_date=date(2026, 12, 2), end_date=date(2026, 12, 4)),
        CostFilter(category="刀具"),
        CostFilter(operator="李四"),
        CostFilter(reimburse="pending"),
        CostFilter(invoice="formal"),
        CostFilter(invoice="missing"),
        CostFilter(keyword="规格1"),
        CostFilter(category="油品", reimburse="pending", invoice="formal"),
    ]
    for i, f in enumerate(cases):
        run_case(db, f, records, batch_map, f"case{i} " + ",".join(
            f"{k}={v}" for k, v in f.__dict__.items() if v not in (None, "", 50)
        ) or "无筛选")

    # 报销预览 == 前端「待报销（非对公）+ 有正式票」
    def invoices_of(r):
        return (batch_map.get(r["batch_id"], {}).get("invoices", [])
                if r["batch_id"] else r["invoices"])
    expected = [r for r in records
                if not r["corporate"] and not r["reimbursed"]
                and any(i["is_formal"] for i in invoices_of(r))]
    p = reimburse_preview(db)
    check("报销预览行", sorted(r.id for r in p.rows), sorted(r["id"] for r in expected))
    check("报销预览合计", p.total, round2(sum(round2(r["amount"]) for r in expected)))

    # 数据域隔离：用测试域会话插入（before_flush 会按 session.info 打 is_test 标记）
    test_db = Session()
    test_db.info["is_test"] = True
    test_db.add(CostRecord(
        category="刀具", spec="测试域数据", quantity=99, unit_price=999,
        purchase_date=date.today(), created_by_name="测试员",
    ))
    test_db.commit()
    t = list_groups(test_db, CostFilter(page_size=50))
    check("测试域组数", len(t.groups), 1)
    check("测试域明细", [r.spec for g in t.groups for r in g.rows], ["测试域数据"])
    check("测试域统计笔数", stats(test_db, CostFilter()).all_count, 1)
    test_db.close()
    db.close()
    print("\n全部口径对比通过 ✅")


if __name__ == "__main__":
    main()
