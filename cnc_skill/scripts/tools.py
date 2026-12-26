# -*- coding: utf-8 -*-
"""车间 24 工位刀库（可直接按现场实际情况改这张表）。

本单的取刀规则：
  * 面铣      固定 24（D50 大飞刀）
  * 平底铣刀  按直径查 FLAT，返回（开粗位, 精光位）
  * 钻头      按直径查 DRILL
  * 倒角刀    固定 18（D8 90°）
  * 中心钻    固定 1
  * 丝锥      按螺纹查 TAP
查不到就报错并提示哪些是空位，不静默拿别的刀顶替。
"""

FLAT = {3: (2, 3), 4: (4, 5), 6: (6, 7), 8: (8, 9), 10: (10, 11)}
DRILL = {2.5: 12, 3.3: 13, 3.4: 17, 4.2: 14, 5.0: 15, 5.5: 16, 6.8: 17,
         # 2026-12-26 脚杯座2(TMC2400-09M-A01-002-003-B)：Φ6.6 贯穿孔、
         # Φ14(M16 底孔) 贯穿孔。Φ6.6 借用 T13（本单无 Φ3.3 孔时临时装），
         # Φ14 用 T19（与 14.5/34.5 同位，临时装）。
         6.6: 13, 14.0: 19,
         14.5: 19, 34.5: 19}
TAP = {4.0: 21, 5.0: 20, 8.0: 23, 16.0: 22}
REAMER = {15.0: 22, 35.0: 22}
FACE = 24
CHAMFER = 18
SPOT = 1

# 空位（临时装刀用），临时装完下机要清空
FREE = [17, 19, 21, 22, 23]

# 本单临时装入的（常备刀库里没有，下机要清回空位）
TEMP = {3.4: 17, 6.8: 17, 14.5: 19, 34.5: 19, 35.0: 22, 4.0: 21, 15.0: 22, 8.0: 23,
        6.6: 13, 14.0: 19, 16.0: 22}


def flat(d, fine=False):
    key = round(d, 2)
    if key not in FLAT:
        raise KeyError("刀库无 Φ%g 平底刀；可用 %s，或在 tools.py 的 FLAT 里加"
                       % (d, sorted(FLAT)))
    return FLAT[key][1 if fine else 0]


def drill(d):
    key = round(d, 2)
    if key not in DRILL:
        raise KeyError("刀库无 Φ%g 钻头；可用 %s，空位 %s 可临时装"
                       % (d, sorted(DRILL), FREE))
    return DRILL[key]


def tap(m):
    key = round(m, 2)
    if key not in TAP:
        raise KeyError("刀库无 M%g 丝锥；空位 %s 可临时装" % (m, FREE))
    return TAP[key]


def reamer(d):
    key = round(d, 2)
    if key not in REAMER:
        raise KeyError("刀库无 Φ%g 铰刀；可用 %s，空位 %s 可临时装"
                       % (d, sorted(REAMER), FREE))
    return REAMER[key]
