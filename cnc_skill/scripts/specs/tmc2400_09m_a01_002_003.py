# -*- coding: utf-8 -*-
"""TMC2400-09M-A01-002-003-B 脚杯座2  SUS303  215 x 65 x 12

数据来源：图纸 TMC2400-09M-A01-002-003-B 脚杯座2.pdf + 客户 STEP
（/Users/amos.zhang/Downloads/TMC2400-09M-A01-002-003-B 脚杯座2.step，仅当次指定文件）。

几何（STEP 实测，坐标按 drawing 主视图方向：X 从右向左为 0->215 的镜像，
即 x_spec = 215 - d_right；y = Y_step + 32.5）：
  * 外形 215 x 65 x 12，四角 C2。
  * 3 x (Φ6.6 贯穿 + ⌴Φ11 深 6.8，沉孔在图纸主视图侧=spec 顶面)：
        (200,55) (135,15) (10,15)
  * 4 x M8-6H 贯穿（底孔 Φ6.8，攻丝人工）：(102,8.5) (102,53.5) (29,8.5) (29,53.5)
  * 1 x M16-6H 贯穿（底孔 Φ14，两端 C1，攻丝人工）：(185,15)

尺寸链（图纸下方）：从右端起 15 / 30 / 80 / 113 / 186 / 205；右侧：从下端 8.5 / 15 / 53.5 / 55。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spec import Board, Hole, Pocket, Slot

SPEC = Board(
    name="TMC2400-09M-A01-002-003-B",
    title="脚杯座2",
    L=215.0, W=65.0, T=12.0,
    corner=2.0,
    material="SUS303",
    coord="G55",

    # 4 x M8-6H 贯穿（底孔 Φ6.8）+ 1 x M16-6H 贯穿（底孔 Φ14）
    holes=[
        Hole(102.0, 8.5, 3.4, thread=8),
        Hole(102.0, 53.5, 3.4, thread=8),
        Hole(29.0, 8.5, 3.4, thread=8),
        Hole(29.0, 53.5, 3.4, thread=8),
        Hole(185.0, 15.0, 7.0, thread=16, cham=1.0),   # 图纸 C1（顶面；底面 C1 需翻面/手工）
    ],

    # 3 x Φ6.6 贯穿（沉孔 Φ11 深 6.8 底下的同心孔）
    slots=[
        Slot(200.0, 55.0, 0.0, 3.3),
        Slot(135.0, 15.0, 0.0, 3.3),
        Slot(10.0, 15.0, 0.0, 3.3),
    ],
    pockets=[
        Pocket(200.0, 55.0, 0.0, 5.5, 6.8),
        Pocket(135.0, 15.0, 0.0, 5.5, 6.8),
        Pocket(10.0, 15.0, 0.0, 5.5, 6.8),
    ],

    blank=(220.0, 70.0, 14.0),
    deburr=0.5,
    manual=("tap_m8", "tap_m16"),
    # 通孔 G83 的 Z 是钻尖位置：钻穿 12 厚板后刀尖入可牺牲底板（最深 T19 Φ14 到 Z-16.71），
    # 必须垫可牺牲底板/垫板，允许 4.8mm 切入量（默认 0.5 会误报「切底板」）
    sim=dict(floor_allow=4.8),
)
