# -*- coding: utf-8 -*-
"""TMC6000SDT-76M-C06-001-A 气缸固定板
73 x 50 x 10，四角 C1；4 x（10x19.5 沉窝 深 5.70 + 5.5x15 同心贯通槽）；
两端面各 2 x M5 底孔 Φ4.2 深 14（118° 钻尖）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spec import Board, Pocket, Slot, SideHole

SPEC = Board(
    name="TMC6000SDT-76M-C06-001-A",
    title="AIR CYL FIX PLATE",
    L=73.0, W=50.0, T=10.0,
    corner=1.0,
    pockets=[
        Pocket(39.5, 36.0, 4.75, 5.00, 5.70),
        Pocket(61.5, 36.0, 4.75, 5.00, 5.70),
        Pocket(39.5, 14.0, 4.75, 5.00, 5.70),
        Pocket(61.5, 14.0, 4.75, 5.00, 5.70),
    ],
    slots=[
        Slot(39.5, 36.0, 4.75, 2.75),
        Slot(61.5, 36.0, 4.75, 2.75),
        Slot(39.5, 14.0, 4.75, 2.75),
        Slot(61.5, 14.0, 4.75, 2.75),
    ],
    side_holes=[
        SideHole('L', 5.0, 5.0, 2.1, 14.0),
        SideHole('L', 45.0, 5.0, 2.1, 14.0),
        SideHole('R', 5.0, 5.0, 2.1, 14.0),
        SideHole('R', 45.0, 5.0, 2.1, 14.0),
    ],
    blank=(78.0, 55.0, 12.0),
    deburr=0.3,          # 额外去毛刺；标准件无此倒角，客户按 3D 检测时改 0
    material="6061",
    # 回归基线件保持老写法（coord 默认 G54 → macro 会变 #5221=#5221+2.5 自加，
    # spec.check 会拦）。C06 用来覆盖 g52 分支，006 覆盖 macro 分支。
    offset_via="g52",
    # 历史件：T14 Φ4.2 贯通孔总深 15.3 钻至 Z-15.262（穿 10 厚板后入可牺牲底板 ~5.3）
    sim=dict(floor_allow=5.5),
)
