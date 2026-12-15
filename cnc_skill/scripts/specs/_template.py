# -*- coding: utf-8 -*-
"""新件模板：复制本文件为 specs/<图号>.py，改数字即可。

    cp specs/_template.py specs/新图号.py
    python3 run_all.py specs/新图号.py ~/Downloads/程序/<输出目录>/

改动顺序建议：先填 L/W/T/corner 跑一遍看外形对不对，再加沉窝/槽，最后加端面孔。
每加一层跑一次 chk_step，体积一变就知道是哪一层错。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spec import Board, Pocket, Slot, SideHole

SPEC = Board(
    name="图号",
    title="PART NAME",
    L=100.0, W=60.0, T=12.0,
    corner=1.0,                 # 四角 C 倒角；图纸写 R 的话先问清楚，R 与 C 几何不同

    # 顶面沉窝（stadium 形）：cx, cy, 直边半长, 半径(=宽/2), 深度
    # 长度 = 2*(half+r)，宽度 = 2*r
    pockets=[
        # Pocket(30.0, 30.0, 10.0, 5.0, 6.0),
    ],

    # 贯通槽（stadium 形）：z1 留空 = 自动接到同心沉窝底；无沉窝时填板厚
    slots=[
        # Slot(30.0, 30.0, 7.5, 2.75),
    ],

    # 端面孔：face='L'(x=0) / 'R'(x=L)，(y, z) 孔心，r 半径，depth 圆柱段深度
    # tip_deg 默认 59（118° 钻头）；平底填 0 目前不支持
    side_holes=[
        # SideHole('L', 10.0, 6.0, 2.1, 14.0),
        # SideHole('R', 10.0, 6.0, 2.1, 14.0),
    ],

    blank=(105.0, 65.0, 14.0),  # 毛坯；单边余量决定落料风险，2.5 以内最薄
    material="6061",
    deburr=0.0,                 # 额外去毛刺倒角；严格按 3D 就填 0
    same_tool=True,             # 粗精外形同一把刀、只换补正
    # 人工工步：写代号（见 spec.MANUAL_LABEL），程序里会整段去掉、加工单加粗标黄、终检复核
    # 常用：("tap_m5",) 手工攻丝  ("edge_cham",) 手工去毛刺  ("ream",) 手工铰  ("side_tap",) 
    manual=(),
)
