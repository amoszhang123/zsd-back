"""压缩包内图纸文件 → 合同明细/工单 的匹配规则。

现场文件名没有统一规范：有的写物料号，有的写型号带版本号，有的只在前面写序号；
目录名里也常带着型号。这里按用户确认的口径做四档：

  1. 文件名里**显式写了序号**（序号5 / 05_xxx / NO.3 / xxx-003）→ 优先按明细 seq 挂；
  2. 命中完整物料号 / 型号 / 项目号；
  3. 去掉 V1.2 / RevA 这类版本号后再命中；
  4. 物料号 / 型号的前缀命中（至少 4 位，短前缀一律不认）。

序号指向的明细和文件名里的型号对不上时**不直接挂**，标 conflict 让人确认 ——
自动挂错图纸比不挂更麻烦：工人拿着错图纸加工，废品已经出来了。

同一个标识命中多条明细（常见：一批图纸文件名都一样）时优先给「当前挂得最少、
序号最靠前」的那条，也就是用户说的「先给第一条无对应文件」。
"""

from __future__ import annotations

import re

from app.models.drawing import (
    MATCH_DEVERSION,
    MATCH_EXACT,
    MATCH_MANUAL,
    MATCH_NONE,
    MATCH_PREFIX,
    MATCH_SEQ,
)

# 显式序号：中文标签 / NO / SEQ / #，或者文件名开头独立的数字段
_SEQ_LABEL_RE = re.compile(r"(?:序号|序|NO\.?|SEQ\.?|第|#)\s*[:：]?\s*0*(\d{1,3})(?!\d)", re.I)
# 只认「文件名最开头」的独立数字段（如 5_图纸.step / 01.胶辊轴.pdf）。
# 绝不能用 search 在任意位置找：型号 TMC6000SDT-76M-C03-001-B 里的 -001-、
# -014- 会被当成"序号1"，导致整包图纸全飘到第一张工单再全部判冲突。
_SEQ_LEAD_RE = re.compile(r"^\s*0*(\d{1,3})[-_\s.]+")
_VERSION_RE = re.compile(
    r"(?:[-_\s.]?(?:version|ver|revision|rev|v|r)\s*\.?\s*\d+(?:\.\d+)*)", re.I
)
_PLAIN_VERSION_RE = re.compile(r"\d+\.\d+(?:\.\d+)*")


def norm(value: str) -> str:
    """归一化：大写、去掉分隔符。中文保留，用于「序号」这类标签。"""
    s = str(value or "").upper()
    return re.sub(r"[\s\-_()（）\[\]【】.,，。·/\\+]", "", s)


def strip_version(value: str) -> str:
    s = _VERSION_RE.sub("", str(value or ""))
    return _PLAIN_VERSION_RE.sub("", s)


def hint_seq(filename: str) -> int | None:
    """取文件名（含包内目录）里显式写的序号。找不到返回 None。"""
    m = _SEQ_LABEL_RE.search(filename or "")
    if m:
        n = int(m.group(1))
        if n > 0:
            return n
    # basename 开头才算序号前缀；目录名（如「加工件-非铝件B」）不参与，
    # 否则路径里任何 "123_" 都会把整包文件误判成序号。
    base = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    m = _SEQ_LEAD_RE.match(base)
    if m:
        n = int(m.group(1))
        if n > 0:
            return n
    return None


def _keys(item: dict) -> list[str]:
    """一条明细能用来认文件的标识，按区分度（长度）降序。"""
    raw = [item.get("material_no"), item.get("model"), item.get("project_no")]
    out = []
    for value in raw:
        k = norm(value)
        if len(k) >= 4 and k not in out:
            out.append(k)
    return sorted(out, key=len, reverse=True)


def _level(filename: str, item: dict) -> int:
    """0=没命中，1=完整命中，2=去版本后命中，3=前缀命中。"""
    keys = _keys(item)
    if not keys:
        return 0
    n = norm(filename)
    if any(k in n for k in keys):
        return 1
    d = norm(strip_version(filename))
    if any(k in d for k in keys):
        return 2
    for k in keys:
        prefix = k[:6] if len(k) > 6 else k
        if len(prefix) >= 4 and prefix in n:
            return 3
    return 0


def _other_model_hit(filename: str, target: dict, items: list[dict]) -> str:
    """目标明细之外的、精确命中的型号描述。用于判断序号与型号是否打架。"""
    for item in items:
        if item.get("order_id") and item["order_id"] == target.get("order_id"):
            continue
        if _level(filename, item) <= 2:
            hit = next((k for k in _keys(item) if k in norm(filename)), "")
            if hit:
                return item.get("model") or item.get("material_no") or hit
    return ""


def match_files(items: list[dict], files: list[dict], existing: dict[str, int] | None = None) -> list[dict]:
    """给每个文件算一个绑定建议。

    items: 合同明细，至少含 seq / order_id / material_no / model / project_no
    files: unpack_archive 的返回项，用 rel_name（包内相对路径）参与匹配
    existing: order_id → 已经挂了几个文件，用于「先给第一条没文件的」
    """
    used = dict(existing or {})
    out: list[dict] = []

    for f in files:
        name = f.get("rel_name") or f.get("original_name") or ""
        seq = hint_seq(name)
        row = {
            **f,
            "hint_seq": seq,
            "suggested_order_id": "",
            "suggested_seq": 0,
            "match_by": MATCH_NONE,
            "conflict": False,
            "reason": "",
        }

        # 1) 显式序号优先
        seq_item = next((i for i in items if i.get("seq") == seq), None) if seq else None
        if seq_item:
            row["suggested_order_id"] = seq_item.get("order_id") or ""
            row["suggested_seq"] = seq_item.get("seq") or 0
            row["match_by"] = MATCH_SEQ
            mine = _level(name, seq_item)
            other = _other_model_hit(name, seq_item, items)
            if other and mine == 0:
                row["conflict"] = True
                row["reason"] = f"序号 {seq} 对应的是另一型号（{other}），与文件名不符"
            elif other and mine > 1:
                row["conflict"] = True
                row["reason"] = f"序号 {seq} 与文件名型号（{other}）不一致，请确认"
            used[row["suggested_order_id"]] = used.get(row["suggested_order_id"], 0) + 1
            out.append(row)
            continue

        # 2~4) 完整 → 去版本 → 前缀
        scored: list[tuple[int, dict]] = []
        for item in items:
            level = _level(name, item)
            if level:
                scored.append((level, item))
        if scored:
            best = min(level for level, _ in scored)
            candidates = [i for level, i in scored if level == best]
            candidates.sort(
                key=lambda i: (used.get(i.get("order_id") or "", 0), i.get("seq") or 0)
            )
            pick = candidates[0]
            row["suggested_order_id"] = pick.get("order_id") or ""
            row["suggested_seq"] = pick.get("seq") or 0
            row["match_by"] = {1: MATCH_EXACT, 2: MATCH_DEVERSION, 3: MATCH_PREFIX}[best]
            if best <= 2 and len(candidates) > 1:
                row["conflict"] = True
                row["reason"] = "同时命中多条明细，请确认挂哪张工单"
            used[row["suggested_order_id"]] = used.get(row["suggested_order_id"], 0) + 1
        elif seq:
            row["reason"] = f"序号 {seq} 不在本合同明细中"
        else:
            row["reason"] = "未识别到物料号 / 型号 / 序号"
        out.append(row)

    return out


def manual_binding(item: dict, order_id: str) -> dict:
    """人工改绑后重算标记，让预览与落库的 match_by 口径一致。"""
    seq = item.get("seq") or 0
    return {
        "suggested_order_id": order_id,
        "suggested_seq": seq,
        "match_by": MATCH_MANUAL,
        "conflict": False,
        "reason": "人工指定",
    }
