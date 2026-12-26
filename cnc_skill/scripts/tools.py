# -*- coding: utf-8 -*-
"""车间 24 工位刀库（默认常备表，可调整）。

默认表只是「工厂常备刀库」——实际加工时按本单需要的刀具装刀，没用到的工位
就是空位。因此：
  * 常备表里有的规格按表取刀位（面铣 T24 / 倒角 T18 / 中心钻 T1 固定）；
  * 常备表里没有的规格**不直接报错**：mk_nc 生成前调用 configure(board)，先预占
    本单会用到的常备刀，再把表外规格自动分配到本单未使用的工位上（临时装刀，
    输出打印 [刀库] 分配结果，下机清回）；
  * 也可在 spec 里用 `custom_tools` 显式指定刀位（优先于自动分配）：
        custom_tools={"drill": {4.5: 19}, "flat": {11: (8, 9)}, "tap": {6: 20}}
  * 只有 24 个工位不够 / 显式指定冲突时才报错。
"""

# ---------------------------------------------------------------- 默认常备刀库
_BASE_FLAT = {3: (2, 3), 4: (4, 5), 6: (6, 7), 8: (8, 9), 10: (10, 11)}
_BASE_DRILL = {2.5: 12, 3.3: 13, 3.4: 17, 4.2: 14, 5.0: 15, 5.5: 16, 6.8: 17,
               6.6: 13, 14.0: 19, 14.5: 19, 34.5: 19}
_BASE_TAP = {4.0: 21, 5.0: 20, 8.0: 23, 16.0: 22}
_BASE_REAMER = {15.0: 22, 35.0: 22}

FLAT = dict(_BASE_FLAT)
DRILL = dict(_BASE_DRILL)
TAP = dict(_BASE_TAP)
REAMER = dict(_BASE_REAMER)

FACE = 24
CHAMFER = 18
SPOT = 1

# 空位（优先临时装刀位）；实际可用刀位按本单占用动态计算
FREE = [17, 19, 21, 22, 23]

# 历史保留：本单临时装刀（自动分配同时记入 EXTRA）
TEMP = {3.4: 17, 6.8: 17, 14.5: 19, 34.5: 19, 35.0: 22, 4.0: 21, 15.0: 22, 8.0: 23,
        6.6: 13, 14.0: 19, 16.0: 22}

EXTRA = []          # [(kind, size, "slot"/"a/b"), ...] 本单临时装刀/挪位
_USED = {}          # slot(int) -> (kind, size)
_CUSTOM = {}        # {kind: {size}} 显式 custom_tools 指定（冲突时不自动挪位）

_KIND_CN = {"drill": "钻头", "flat": "平底刀", "tap": "丝锥", "reamer": "铰刀",
            "spot": "中心钻", "chamfer": "倒角刀", "face": "面铣刀"}


def _r(x):
    return round(float(x), 2)


def _table(kind):
    return {"drill": DRILL, "flat": FLAT, "tap": TAP, "reamer": REAMER}[kind]


def _fmt(kind, size):
    if kind in ("drill", "flat", "reamer"):
        return "%s Φ%g" % (_KIND_CN[kind], size)
    if kind == "tap":
        return "丝锥 M%g" % size
    return _KIND_CN.get(kind, kind)


def _claim(slot, kind, size):
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        raise KeyError("刀位非法：%r（应为 1..24 的整数）" % (slot,))
    if slot < 1 or slot > 24:
        raise KeyError("刀位 T%d 超出 24 工位范围" % slot)
    ident = (kind, _r(size) if size not in (None, 0, 0.0) else 0.0)
    old = _USED.get(slot)
    if old is not None and old != ident:
        raise KeyError(
            "刀位冲突 T%d：%s 与 %s 都需要该刀位；请在 spec 里用 "
            "Board(custom_tools={\"%s\": {%g: 空位号}}) 给其中一个指定其它空位"
            % (slot, _fmt(*old), _fmt(*ident), kind, ident[1]))
    _USED[slot] = ident


def _reset():
    FLAT.clear(); FLAT.update(_BASE_FLAT)
    DRILL.clear(); DRILL.update(_BASE_DRILL)
    TAP.clear(); TAP.update(_BASE_TAP)
    REAMER.clear(); REAMER.update(_BASE_REAMER)
    EXTRA.clear()
    _USED.clear()
    _CUSTOM.clear()


def _apply_custom(custom):
    """应用 spec 里显式指定的 custom_tools（优先于自动分配）。"""
    if not custom:
        return
    for k, mp in custom.items():
        kk = str(k).strip().lower()
        if kk in ("drill", "drills"):
            kind = "drill"
        elif kk in ("flat", "flats"):
            kind = "flat"
        elif kk in ("tap", "taps"):
            kind = "tap"
        elif kk in ("reamer", "reamers"):
            kind = "reamer"
        else:
            raise KeyError("custom_tools 不支持类型 %r（可用 drill/flat/tap/reamer）" % k)
        if not isinstance(mp, dict):
            raise KeyError("custom_tools[%r] 必须是 {规格: 刀位} 字典" % k)
        table = _table(kind)
        for d, v in mp.items():
            size = _r(d)
            if kind == "flat":
                if isinstance(v, (list, tuple)):
                    if len(v) != 2:
                        raise KeyError("custom_tools.flat[%g] 应为 刀位 或 (开粗位, 精光位)" % size)
                    table[size] = (int(v[0]), int(v[1]))
                else:
                    table[size] = (int(v), int(v))
            else:
                table[size] = int(v)
            _CUSTOM.setdefault(kind, set()).add(size)


def _needed(board):
    """按 spec 预判本单会请求哪些刀（先占常备刀位，避免临时刀抢位）。"""
    need = []

    def add(kind, size):
        try:
            s = _r(size)
        except (TypeError, ValueError):
            return
        if s <= 0:
            return
        item = (kind, s)
        if item not in need:
            need.append(item)

    # 外形/面铣固定 D10 平底刀（所有板类件都会用）
    add("flat", 10)

    holes = list(getattr(board, "holes", None) or [])
    for h in holes:
        add("drill", getattr(h, "drill_dia", 2.0 * h.r))
        if getattr(h, "ream", 0.0) > 0:
            add("reamer", _r(h.dia))
        if getattr(h, "thread", 0.0) > 0:
            add("tap", h.thread)

    stepped = bool(getattr(board, "stepped", False))
    slots = list(getattr(board, "slots", None) or [])
    for s in slots:
        if stepped:
            add("drill", round(s.width - 0.3, 1))
            add("flat", round(s.width - 0.5, 2))
        else:
            add("drill", _r(s.width))
            if getattr(s, "half", 0.0) > 1e-9:
                add("flat", round(s.width - 1.5, 2))

    pockets = list(getattr(board, "pockets", None) or [])
    for p in pockets:
        w = _r(p.width)
        if getattr(p, "half", 0.0) > 1e-9:
            # 非圆沉窝：必须等径/指定平底刀
            add("flat", w)
        elif w in FLAT:
            # 圆沉窝：常备表有等径刀就用；没有则 mk_nc 用最大可用小刀圈铣
            add("flat", w)
        else:
            cands = sorted(d for d in FLAT if d < w - 1e-6)
            if cands:
                add("flat", cands[-1])

    for sh in list(getattr(board, "side_holes", None) or []):
        add("drill", _r(2.0 * sh.r))
        if getattr(sh, "thread", 0.0) > 0:
            add("tap", sh.thread)
        if getattr(sh, "ream", 0.0) > 0:
            add("reamer", _r(sh.dia))
    return need


def _available_slots():
    out = []
    for s in list(FREE) + list(range(1, 25)):
        if s not in out and s not in _USED:
            out.append(s)
    return out


def _take_slots(count):
    avail = _available_slots()
    if len(avail) < count:
        raise KeyError(
            "刀位不足：本单还需要 %d 个临时刀位，但 24 工位已占满（已用 %s）。"
            "请把部分攻丝写进 manual（不装刀），或在 spec.custom_tools 里指定共用刀位"
            % (count, "、".join("T%d" % s for s in sorted(_USED))))
    return avail[:count]


def configure(board):
    """生成 NC 前按本单 spec 配置刀库：预占常备刀位 → 表外规格自动分配临时刀位。

    幂等：每次调用都从默认常备表重来，批量生成/ selftest 多个 spec 互不污染。
    """
    _reset()
    custom = getattr(board, "custom_tools", None)
    _apply_custom(custom)

    # 固定刀位：面铣 24、中心钻 1（有孔时）、倒角 18（有倒角时）
    _claim(FACE, "face", 0)
    holes = list(getattr(board, "holes", None) or [])
    side_holes = list(getattr(board, "side_holes", None) or [])
    if holes or side_holes:
        _claim(SPOT, "spot", 0)
    cham_needed = bool(getattr(board, "deburr", 0.0)) or any(
        getattr(h, "cham", 0.0) for h in holes)
    if cham_needed:
        _claim(CHAMFER, "chamfer", 0)

    need = _needed(board)
    pending = []
    # 第一遍：先占常备表里有的规格（常备刀优先用原刀位）
    for kind, size in need:
        table = _table(kind)
        if size not in table:
            pending.append((kind, size))
            continue
        entry = table[size]
        try:
            if kind == "flat":
                a, b = entry if isinstance(entry, (list, tuple)) else (entry, entry)
                _claim(a, "flat", size)
                _claim(b, "flat", size)
            else:
                _claim(entry, kind, size)
        except KeyError:
            if size in _CUSTOM.get(kind, set()):
                raise
            # 常备表自身共用刀位（如 Φ3.4 / Φ6.8 默认都写 T17）：后用的挪到临时刀位
            pending.append((kind, size))

    # 第二遍：表外规格 / 被挪位的规格 → 自动分配本件未用刀位
    for kind, size in pending:
        if kind == "flat":
            slots = _take_slots(2)
            FLAT[size] = (slots[0], slots[1])
            _claim(slots[0], "flat", size)
            _claim(slots[1], "flat", size)
            EXTRA.append(("flat", size, "%d/%d" % (slots[0], slots[1])))
        else:
            slot = _take_slots(1)[0]
            _table(kind)[size] = slot
            _claim(slot, kind, size)
            EXTRA.append((kind, size, str(slot)))

    if EXTRA:
        desc = "；".join("%s → T%s" % (_fmt(k, s), sl) for k, s, sl in EXTRA)
        print("  [刀库] 本单刀库调整（表外/挪位规格临时装到本件未用刀位，下机清回）：" + desc)


def _lazy_assign(kind, size):
    """configure 未预判到的表外规格：运行时再分配（仍避开已占刀位）。"""
    if kind == "flat":
        if len(_available_slots()) >= 2:
            s1, s2 = _take_slots(2)
        else:
            s1 = s2 = _take_slots(1)[0]
        FLAT[size] = (s1, s2)
        _claim(s1, "flat", size)
        _claim(s2, "flat", size)
        EXTRA.append(("flat", size, "%d/%d" % (s1, s2) if s1 != s2 else str(s1)))
    else:
        slot = _take_slots(1)[0]
        _table(kind)[size] = slot
        _claim(slot, kind, size)
        EXTRA.append((kind, size, str(slot)))


def flat(d, fine=False):
    key = _r(d)
    if key not in FLAT:
        _lazy_assign("flat", key)
        print("  [刀库] 临时补装 %s → T%s（本件未用刀位）"
              % (_fmt("flat", key), EXTRA[-1][2]))
    entry = FLAT[key]
    a, b = entry if isinstance(entry, (list, tuple)) else (entry, entry)
    slot = b if fine else a
    _claim(slot, "flat", key)
    return slot


def drill(d):
    key = _r(d)
    if key not in DRILL:
        _lazy_assign("drill", key)
        print("  [刀库] 临时补装 %s → T%s（本件未用刀位）" % (_fmt("drill", key), DRILL[key]))
    slot = DRILL[key]
    _claim(slot, "drill", key)
    return slot


def tap(m):
    key = _r(m)
    if key not in TAP:
        _lazy_assign("tap", key)
        print("  [刀库] 临时补装 %s → T%s（本件未用刀位）" % (_fmt("tap", key), TAP[key]))
    slot = TAP[key]
    _claim(slot, "tap", key)
    return slot


def reamer(d):
    key = _r(d)
    if key not in REAMER:
        _lazy_assign("reamer", key)
        print("  [刀库] 临时补装 %s → T%s（本件未用刀位）" % (_fmt("reamer", key), REAMER[key]))
    slot = REAMER[key]
    _claim(slot, "reamer", key)
    return slot
