"""报价交期字段的历史数据修正：Excel 日期序列号 → YYYY-MM-DD。

采购单（购销合同打印件）里的交期列常常是 Excel 日期单元格，早期导入时按原始
数值落库成了 46380 这类序列号（= 2026-12-24）。前端 parseQuote 已能识别并转换，
这里负责把库里已经导入的旧数据批量转换掉，保证旧报价单重新打开也显示日期。

幂等：只改 5 位（可带小数）且在 20000~80000 区间内的纯数字字符串，其它文本
（「7天」「月结30天」、空值、已经规范化过的 YYYY-MM-DD）保持原样。
"""

from __future__ import annotations

import re
from datetime import date, timedelta

_SERIAL_RE = re.compile(r"^\d{5}(?:\.\d+)?$")
_DATE_TEXT_RE = re.compile(r"^(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$")
_EXCEL_EPOCH = date(1899, 12, 30)


def normalize_delivery(value: str | None) -> str:
    """把交期字符串规范化：Excel 序列号/文本日期转 YYYY-MM-DD，其它保持原样。"""
    raw = (value or "").strip()
    if not raw:
        return raw
    if _SERIAL_RE.match(raw):
        try:
            serial = float(raw)
        except ValueError:
            return raw
        if 20000 <= serial <= 80000:
            day = _EXCEL_EPOCH + timedelta(days=int(serial))
            if 1955 <= day.year <= 2119:
                return day.isoformat()
    m = _DATE_TEXT_RE.match(raw)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return raw
    return raw


def backfill_quote_deliveries(engine=None) -> int:
    """批量把 quote_items.delivery 的历史 Excel 序列号转成 YYYY-MM-DD。

    返回修正的条数；幂等，重复执行不会改任何行。启动时调用，也支持单独跑：
        python -m app.quote_delivery
    """
    from sqlalchemy import text

    if engine is None:
        from app.database import engine as db_engine

        engine = db_engine

    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT id, delivery FROM quote_items "
                "WHERE delivery IS NOT NULL AND delivery <> ''"
            )
        ).fetchall()
        updates = []
        for row in rows:
            fixed = normalize_delivery(row[1])
            if fixed != row[1]:
                updates.append({"id": row[0], "delivery": fixed})
        if updates:
            conn.execute(
                text("UPDATE quote_items SET delivery = :delivery WHERE id = :id"),
                updates,
            )
    return len(updates)


if __name__ == "__main__":
    fixed = backfill_quote_deliveries()
    print(f"报价交期回填完成：修正 {fixed} 条")
