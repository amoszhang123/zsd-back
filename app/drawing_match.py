"""压缩包内图纸文件 → 合同工单 的匹配规则。

口径（2026-12-23 用户明确）：**只按订单型号匹配文件名**。
产品名称不一定对，不参与匹配；显式序号也不再优先。流程：

  1. 从文件名（basename）截取型号片段，例如
     「TMC2400-A05-018-A 齿轮固定座4.pdf」→ TMC2400-A05-018-A；
  2. 与当前合同各工单的「订单型号」（orders.model）比对：
       level 1 完整型号：归一化（大写、去分隔符）后型号与文件名片段一致；
       level 2 去版本号：去掉 V2.0 / RevA 等版本后缀后再比对；
       level 3 型号前后缀兼容：文件名片段以订单型号开头（或反过来，如缺末尾修订字母）。
  3. 命中多条时型号越完整（归一化后越长）越优先；同一型号对应多张工单仍按
     「当前挂得最少、序号靠前」分配；不同型号并列命中则标 conflict 人工确认。
  4. 文件名里截不到型号时，才回落到目录路径（老包常把型号写在目录名上）。

自动匹配只是建议，冲突必须人工点头：挂错图纸比不挂更麻烦。
"""

from __future__ import annotations

import re

from app.models.drawing import (
    MATCH_DEVERSION,
    MATCH_EXACT,
    MATCH_MANUAL,
    MATCH_NONE,
    MATCH_PREFIX,
)

# 显式序号仍用于预览/旧数据展示（不再作为匹配依据）
_SEQ_LABEL_RE = re.compile(r"(?:序号|序|NO\.?|SEQ\.?|第|#)\s*[:：]?\s*0*(\d{1,3})(?!\d)", re.I)
_SEQ_LEAD_RE = re.compile(r"^\s*0*(\d{1,3})[-_\s.]+")
_VERSION_RE = re.compile(
    r"(?:[-_\s.]?(?:version|ver|revision|rev|v|r)\s*\.?\s*\d+(?:\.\d+)*)", re.I
)
_PLAIN_VERSION_RE = re.compile(r"\d+\.\d+(?:\.\d+)*")
# 文件名里的型号片段：字母数字开头，允许 - . 连接（不跨空格/下划线/中文）
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*")


def norm(value: str) -> str:
    """归一化：大写、去掉分隔符。中文保留，用于「序号」这类标签与型号比对。"""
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
    base = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    m = _SEQ_LEAD_RE.match(base)
    if m:
        n = int(m.group(1))
        if n > 0:
            return n
    return None


def _basename(name: str) -> str:
    return (name or "").replace("\\", "/").rsplit("/", 1)[-1]


def _match_text(text: str) -> str:
    """匹配用文本：去掉最后一段的扩展名，保留目录用于回落匹配。"""
    raw = (text or "").replace("\\", "/")
    folder, _, last = raw.rpartition("/")
    if "." in last:
        last = last.rsplit(".", 1)[0]
    return f"{folder}/{last}" if folder else last


def _raw_tokens(text: str) -> list[str]:
    """切出候选型号片段（长度≥4）；文本可含目录。"""
    return [t for t in _TOKEN_RE.findall(_match_text(text)) if len(norm(t)) >= 4]


def _match_level(haystack: str, raw_model: str) -> tuple[int, int]:
    """文件名/路径与订单型号的匹配级别，返回 (level, 命中键长度)；0 = 未命中。"""
    key = norm(raw_model)
    if len(key) < 4:
        return 0, 0
    tokens = _raw_tokens(haystack)
    tok_norms = [norm(t) for t in tokens]
    stem_norm = norm(_match_text(haystack))

    # 1) 完整型号：截出的片段相等，或整串归一化后包含（兼容型号带中文/空格）
    if key in tok_norms or key == stem_norm or key in stem_norm:
        return 1, len(key)

    # 2) 去版本号后再比（订单型号或文件名任一带 V2.0 / RevA）
    plain_key = norm(strip_version(raw_model))
    if len(plain_key) >= 4:
        tok_plain = [norm(strip_version(t)) for t in tokens]
        stem_plain = norm(strip_version(_match_text(haystack)))
        if plain_key in tok_plain or plain_key == stem_plain or plain_key in stem_plain:
            return 2, len(plain_key)

    # 3) 前后缀兼容：只在片段边界上比，不再拿前 6 位硬截（避免同系列型号误挂）
    for tok in tok_norms:
        if tok.startswith(key):
            return 3, len(key)
        if len(tok) >= 8 and key.startswith(tok):
            return 3, len(key)
    return 0, 0


def match_files(items: list[dict], files: list[dict], existing: dict[str, int] | None = None) -> list[dict]:
    """给每个文件算一个绑定建议（只按订单型号匹配文件名）。

    items: 合同明细，至少含 seq / order_id / model（订单型号）
    files: unpack_archive 的返回项，优先用 original_name 文件名，匹配不到再看 rel_name 目录
    existing: order_id → 已经挂了几个文件，用于「先给第一条没文件的」
    """
    used = dict(existing or {})
    out: list[dict] = []

    for f in files:
        name = f.get("rel_name") or f.get("original_name") or ""
        base = f.get("original_name") or _basename(name)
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

        def collect(zone: str) -> list[tuple[int, int, dict]]:
            hits: list[tuple[int, int, dict]] = []
            for item in items:
                level, klen = _match_level(zone, item.get("model") or "")
                if level:
                    hits.append((level, klen, item))
            return hits

        hits = collect(base)
        # 文件名主体没型号时才看包内目录路径（老包目录名可能带型号）
        if not hits and name and name != base:
            hits = collect(name)

        if not hits:
            row["reason"] = "文件名未匹配到本合同的订单型号，请手动选择工单"
            out.append(row)
            continue

        best_level = min(h[0] for h in hits)
        hits = [h for h in hits if h[0] == best_level]
        best_len = max(h[1] for h in hits)
        hits = [h for h in hits if h[1] == best_len]
        distinct_models = {norm(h[2].get("model") or "") for h in hits}

        hits.sort(
            key=lambda h: (
                used.get(h[2].get("order_id") or "", 0),
                h[2].get("seq") or 0,
                h[2].get("order_id") or "",
            )
        )
        pick = hits[0][2]
        order_id = pick.get("order_id") or ""
        row["suggested_order_id"] = order_id
        row["suggested_seq"] = pick.get("seq") or 0
        row["match_by"] = {1: MATCH_EXACT, 2: MATCH_DEVERSION, 3: MATCH_PREFIX}[best_level]
        if len(distinct_models) > 1:
            names = sorted({(h[2].get("model") or "").strip() for h in hits if h[2].get("model")})
            row["conflict"] = True
            row["reason"] = "同时命中多个订单型号（" + "、".join(names[:4]) + "），请确认挂哪张工单"
        used[order_id] = used.get(order_id, 0) + 1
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
