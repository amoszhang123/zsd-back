# -*- coding: utf-8 -*-
"""0E26604217 滚轮轴承座（PTFE+Cabon）— 表驱动工序 spec

图纸：/Users/amos.zhang/Downloads/0E26604217.pdf
3D  ：/Users/amos.zhang/Downloads/0E26604217.STEP（客户标准件，几何基准，不交付）

【反读结论：2026-12-15】
  包围盒 46 x 84.5 x 24；体积 49067.95 mm3（FreeCAD/OpenCASCADE 复核）
  结构：
    主体块   Yp 0..49，  厚度 19（A 面 Z0 到 Z-19）
    悬臂薄板 Yp 49..84.5，厚 6（A 面 Z-13..-19，即从 A 面切 13 后剩 6）
    顶面凸起（B 面 Z0..-5）：Φ39.5 圆凸台 + U 槽两侧 4.25 宽护壁
      （护壁外壁 x=11/35、外端 R12@(23,72.5)，内壁即 U 槽壁 x=15.25/30.75，
        与圆台以 R3 过渡 center(8/38, 41.6045)）
    U 形开口：宽 15.5、圆弧心 Yp=69.5、R7.75，贯通 6 厚悬臂板
    中央三级轴承孔：Φ28 G7 → Φ20 → Φ14（A 面起深 8 / 到底 10 / 贯通到 Z-24）
    4 沉孔：(5.5/40.5, 5.5/43.5) Φ10 深 5.7（A 面）+ Φ5.5 完全贯穿 19

【2026-12-21 按师傅口径重出（用户确认 6 条，process-rules 4.16）】
  1. 双面坐标：两面都保持图纸方向，只翻 X 不翻 Y。
     OP10（A 面朝上）用图纸主视图坐标 (Xp, Yp)；OP20（B 面朝上）x = -Xp（-46..0）、
     y = Yp 不变（U 槽仍在 +Y、凸台中心 (-23,24.5)）。sim 翻面 xfer=flip_x=0, flip_z=24。
  2. 刀具少而集中（9 把，沿用师傅刀号）：
     T24 Φ63 面铣 / T01 中心钻 / T17 Φ5.5 钻头 / T10 D10 粗 / T11 D10 精 /
     T06 D6 粗 / T07 D6 精（Φ10 沉孔）/ T05 D4 清角 / T18 Φ6 倒角刀。
  3. 开粗：连续刀路 0.6/层、F5000；孔/沉孔螺旋从顶面外 0.4 连续下，留 0.1~0.15；
     平面每层一条环岛线 + 板外矩形框（不抬刀，刀心可出板边）；断差/外形 0.6/层 F5000。
  4. 精修：单层满深 + 圆弧切入/切出 + 整圈 0.15 重叠；外形精修 Z-13 / Z-23.8 两条深度带。
  5. 清角：D4 手术式（R3 两角局部 0.3/层清根 + D4 整面 Z-5 精平 + 岛壁单圈 Z-5 精修），
     不再全线偏置 —— 原 T8 Φ3 沿全岛外偏 1.6/1.5 分层的做法取消。
  6. 顺序服务刚性：面铣 → 中心钻 → 钻深孔 → 全部开粗（孔螺旋/断差/外形上段）→ 精孔/断差
     → 沉孔粗精 → 倒角 → 最后切外形下段（-13.5..-23.7）→ 精外形（留 0.2 底膜）。
  保留我们既有硬规则：V 倒角刀刀尖 Z-0.5、刀心在棱边；G40 只在切深外空处；Φ5.5 钻 Z-22
  （钻尖避位）；整面粘胶装夹；STEP 特征核销 cover。

【坐标换算】
  主视图坐标：Xp = Xs + 23, Yp = Ys + 24.5
  OP10：X10 = Xp, Y10 = Yp, Z10 = -(Zs + 21.5)   （A 面 Z0，向下为负，最深 -24）
  OP20：X20 = -Xp, Y20 = Yp, Z20 = -(2.5 - Zs)  （B 面 Z0，最深 -24）

【深度链】
  A 面（OP10）：Φ28 深 8 → Z-8；Φ20 到底 10 → Z-10；Φ20→Φ14 台阶内角 C0.5（Z-10..-10.5）；
                Φ14 贯通 Z-24（精到 -24.2 轻切底板）；Φ10 沉孔深 5.7；Φ5.5 贯穿钻 Z-22；
                13mm 断差（悬臂区底面）Z-13；外形粗 Z-23.7 / 精 Z-23.8（留 0.2 膜）
  B 面（OP20）：平面 Z-5；凸台/护壁顶 Z0；U 形开口 Z-11.2（粗）/ -11.3（精）；
                Φ14 出口 C0.5；凸台/护壁顶边 C0.5
【人工工步】本件无螺纹孔，manual=()。
"""
import math
import os

from spec import Board, NCJob, Op

# ================================================================ 主视图常量
CB10 = [(5.5, 5.5), (40.5, 5.5), (5.5, 43.5), (40.5, 43.5)]   # Φ10 沉孔/Φ5.5 通孔（主视）
CEN = (23.0, 24.5)                                            # 中央三级孔中心（主视）
PW, PH = 46.0, 84.5

OUT_ROUGH_Z = -23.7
OUT_FINISH_Z = -23.8

# 外形轮廓（主视，顺时针；G41 左偏 = 外侧）：起点 (1,0)，四角 C1
_OUTLINE_MID = [
    "G1 X0. Y1.", "G1 X0. Y83.5", "G1 X1. Y84.5", "G1 X45. Y84.5",
    "G1 X46. Y83.5", "G1 X46. Y1.", "G1 X45. Y0.", "G1 X1. Y0.",
]


def _zseq(z0, z1, step):
    """从 z0 向下每 step 一层直到 z1（末层补到 z1）。"""
    out = []
    z = z0
    while z - step > z1 + 1e-9:
        z -= step
        out.append(round(z, 3))
    if not out or abs(out[-1] - z1) > 1e-9:
        out.append(round(z1, 3))
    return tuple(out)


def _outline_layers(depths, dval, feed=5000, plunge=1500, overlap=0.0):
    """外形分层（G41 沿 46×84.5 含四角 C1；D 值=刀半径+余量）。

    粗 D10=5.1（留 0.1）F5000；精 D11=5.0 F800，overlap=0.15。
    轮廓顺时针（底边向左）；起刀 G0 X52 Y0（板右外）沿底边切向向左入 (1,0)；
    G40 在走完 + 重叠后沿底边继续向左出板 (X-4) 再退 Y-11.5。
    """
    out = []
    for z in depths:
        # 起刀点在板右外空处 (52,0)，沿底边切线向左切入 (1,0)：G41 左偏 = 外侧（南）
        out += ["G0 X52. Y0.", "G0 Z2.", "G1 Z%.1f F%d." % (z, int(plunge))]
        out.append("G41 D%d G1 X1. Y0. F%d." % (dval, int(feed)))
        out += _OUTLINE_MID
        if overlap > 0:
            out.append("G1 X%.2f Y0. F%d." % (1.0 - overlap, int(feed)))
        out += ["G1 X-4. Y0. F%d." % int(feed),
                "G40 G1 X-4. Y-11.5 F%d." % int(feed),
                "G0 Z3."]
    return out


def _helix(cx, cy, r, z_steps, feed=1500, fast=1800, lead=0.4):
    """螺旋下刀：从顶面外 lead 起，逐圈下到 z_steps，末圈沿孔形整圆清底。"""
    out = ["G0 X%.2f Y%.2f" % (cx + r, cy), "G0 Z2.",
           "G1 Z%.1f F600." % lead]
    for z in z_steps:
        out.append("G3 I-%.2f J0. Z%.1f F%d." % (r, z, int(feed)))
    out.append("G3 I-%.2f J0. F%d." % (r, int(fast)))
    out.append("G0 Z3.")
    return out


def _face_lines():
    """T24 Φ63 面铣：宽度 46 < 63，一刀沿 Y 一趟（Y -12..96 全见光）。"""
    return ["G0 X23. Y-12.", "G0 Z3.", "G1 Z0. F500.", "G1 Y96. F500.", "G0 Z3."]


def _spot_lines():
    """T01 中心钻：4×Φ5.5/Φ10 沉孔位置，浅打点 Z-0.8（Φ28 中心孔不打）。"""
    return ["G0 X5.5 Y5.5", "G99 G81 Z-0.8 R2. F120.",
            "X40.5 Y5.5", "X5.5 Y43.5", "X40.5 Y43.5", "G80"]


def _drill55_lines():
    """T17 Φ5.5 钻穿：G83 Z-22（贯穿 19 厚后再深 3 钻尖避位）Q2 F150。"""
    return ["G0 X5.5 Y5.5", "G99 G83 Z-22. R2. Q2. F150.",
            "X40.5 Y5.5", "X5.5 Y43.5", "X40.5 Y43.5", "G80"]


# ================================================================ OP10 刀路
def _mill10_rough_lines():
    """T10 D10 粗：Φ20/Φ28/Φ14 螺旋 + 13mm 断差 + 外形上段。留 0.1，0.6/层 F5000。"""
    out = []
    # ① Φ20 螺旋粗（先清中心）：刀心 R4.9 → 直径 19.8，到 Z-9.9，0.6/圈
    out += _helix(CEN[0], CEN[1], 4.9, _zseq(0.4, -9.9, 0.6))
    # ② Φ28 螺旋粗：刀心 R8.9 → Φ27.8，到 Z-7.9
    out += _helix(CEN[0], CEN[1], 8.9, _zseq(0.4, -7.9, 0.6))
    # ③ Φ14 螺旋粗贯通：刀心 R1.9 → Φ13.8，从 -9.9 到 -24.1
    out += _helix(CEN[0], CEN[1], 1.9, _zseq(-9.9, -24.1, 0.6), lead=-9.9)
    # ④ 13mm 断差（悬臂区 Y 49..84.5 切到 Z-13 留 0.1）：D10 0.6/层 zigzag 连续，
    #    行距 6.1（Y 54.0..84.5，末行刀边贴主体侧壁 Y49），X -1..47 伸出板边
    ys = [54.0, 60.1, 66.2, 72.3, 78.4, 84.5]
    xa, xb = -1.0, 47.0
    zs = _zseq(0.0, -12.9, 0.6)
    cur_x = xa
    out += ["G0 X%.1f Y%.1f" % (cur_x, ys[0]), "G0 Z2."]
    for i, z in enumerate(zs):
        out.append("G1 Z%.1f F800." % z)
        for y in (ys if i % 2 == 0 else ys[::-1]):
            tx = xb if cur_x == xa else xa
            out.append("G1 X%.1f Y%.1f F5000." % (tx, y))
            cur_x = tx
    out.append("G0 Z3.")
    # ⑤ 外形上段粗（0.6/层到 -12.9，留 0.1，F5000）
    out += _outline_layers(_zseq(0.0, -12.9, 0.6), 10, feed=5000, plunge=1500)
    return out


def _mill10_finish_lines():
    """T11 D10 精：Φ28(G41 D11) / Φ20 / Φ14 / 13mm 断差，单层满深 + 弧切入 + 0.15 重叠。"""
    out = []
    cx, cy = CEN
    # ① Φ28 G7：G41 D11(=5.0) 沿 R14 轮廓，半圆切入 → 整圆 Z-8 → 0.15 重叠 → G40 回孔心空处
    out += ["G0 X%.1f Y%.1f" % (cx, cy + 2.0), "G0 Z-8.0",
            "G3 G41 D11 X%.1f Y%.1f I0. J-8. F300." % (cx, cy - 14.0),
            "G3 I0. J14. F600.",
            "G3 X%.2f Y%.1f I0. J14. F600." % (cx + 0.15, cy - 14.0),
            "G1 G40 X%.1f Y%.1f F500." % (cx, cy),
            "G0 Z3."]
    # ② Φ20：刀心 R5.0，Z-10 满深，整圆 + 0.15 重叠
    out += ["G0 X%.1f Y%.1f" % (cx + 5.0, cy), "G0 Z2.", "G1 Z-10. F300.",
            "G3 I-5. J0. F600.",
            "G3 X27.998 Y24.65 I-5. J0. F600.",
            "G0 Z3."]
    # ③ Φ14：刀心 R2.0，Z-24.2 满深（孔已粗到 -24.1 空区），整圆 + 0.15 重叠
    out += ["G0 X%.1f Y%.1f" % (cx + 2.0, cy), "G0 Z2.", "G1 Z-24.2 F300.",
            "G3 I-2. J0. F600.",
            "G3 X24.994 Y24.65 I-2. J0. F600.",
            "G0 Z3."]
    # ④ 13mm 断差：Z-13 单层清光 zigzag（行距 6.2，末行 Y84.5），X -1..47 伸到板外
    ys2 = [54.0, 60.2, 66.4, 72.6, 78.8, 84.5]
    cur_x = -1.0
    out += ["G0 X%.1f Y%.1f" % (cur_x, ys2[0]), "G0 Z2.", "G1 Z-13. F300."]
    for y in ys2:
        tx = 47.0 if cur_x == -1.0 else -1.0
        out.append("G1 X%.1f Y%.1f F800." % (tx, y))
        cur_x = tx
    out.append("G0 Z3.")
    # 断差边界精修：沿主体上边轮廓 (0,48)→(1,49)→(45,49)→(46,48) G41 左偏 5（刀心在悬臂侧
    # y=54 / 斜线外 5），切净两角 C1 三角（STEP 主体上边两角 C1，旧丁点半径 6 的等距点）
    out += ["G0 X-6. Y42.", "G0 Z2.", "G1 Z-13. F300.",
            "G41 D11 G1 X0. Y48. F800.",
            "G1 X1. Y49. F800.",
            "G1 X45. Y49. F800.",
            "G1 X46. Y48. F800.",
            "G1 X52. Y42. F800.",
            "G40 G1 X54. Y40. F800.",
            "G0 Z3."]
    return out


def _cbore10_rough_lines():
    """T06 D6 粗铣 4×Φ10 沉孔：螺旋 0.6/圈到 Z-5.6（留 0.1），刀心 R1.9，F1500。"""
    out = []
    for cx, cy in CB10:
        out += _helix(cx, cy, 1.9, _zseq(0.4, -5.6, 0.6))
    return out


def _cbore10_finish_lines():
    """T07 D6 精铣 4×Φ10 沉孔：刀心 R2.0，单层满深 Z-5.7，整圆 + 0.15 重叠。"""
    out = []
    for cx, cy in CB10:
        out += ["G0 X%.1f Y%.1f" % (cx + 2.0, cy), "G0 Z2.", "G1 Z-5.7 F150.",
                "G3 I-2. J0. F600.",
                "G3 X%.3f Y%.2f I-2. J0. F600." % (cx + 1.9944, cy + 0.1499),
                "G0 Z3."]
    return out


def _cham_a_lines():
    """T18 倒角 C0.5（A 面）：Φ28 孔口 + Φ20→Φ14 台阶内角 + 4×Φ10 沉孔口。

    90° V 刀：刀尖 Z-0.5 时刀心在棱边上；下刀点在孔中心空处。
    """
    out = []
    # Φ28 孔口（Z0 棱边 r14）
    out += ["G0 X23. Y24.5", "G0 Z2.", "G1 Z-0.5 F200.",
            "G1 X23. Y38.5 F200.",
            "G2 I0. J-14. F200.", "G0 Z3."]
    # Φ20→Φ14 台阶内角（Z-10..-10.5，r7）
    out += ["G0 X23. Y24.5", "G0 Z2.", "G1 Z-10.5 F200.",
            "G1 X23. Y31.5 F200.",
            "G2 I0. J-7. F200.", "G0 Z3."]
    # 4×Φ10 沉孔口（Z0 棱边 r5）
    for cx, cy in CB10:
        out += ["G0 X%.1f Y%.1f" % (cx, cy), "G0 Z2.", "G1 Z-0.5 F200.",
                "G1 X%.1f Y%.1f F200." % (cx, cy + 5.0),
                "G2 I0. J-5. F200.", "G0 Z3."]
    return out


# ================================================================ OP20 几何（主视坐标）
# 岛屿（凸台+护壁）外轮廓：Φ39.5 凸台 @(23,24.5)；护壁外壁 x=11/35（y 41.6045..72.5）；
# 外端 R12 @(23,72.5)；槽壁 x=15.25/30.75；槽底 R7.75 @(23,69.5)；R3 过渡 @(8/38, 41.6045)。
_Z5_CB = (23.0, 24.5)
_Z5_RB = 19.75
_Z5_CRL = (8.0, 41.6045)
_Z5_CRR = (38.0, 41.6045)
_Z5_RR = 3.0
_Z5_WL, _Z5_WR = 11.0, 35.0
_Z5_RY = 72.5
_Z5_R12 = 12.0
_Z5_RSLOT = 7.75
_Z5_YTOP = 72.5 + math.sqrt(144.0 - 7.75 ** 2)      # 81.6617 护壁臂端


def _z5_tang(c1, r1, c2, r2):
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    d = math.hypot(dx, dy)
    return (c1[0] + dx * r1 / d, c1[1] + dy * r1 / d)


_Z5_TR = _z5_tang(_Z5_CB, _Z5_RB, _Z5_CRR, _Z5_RR)
_Z5_TL = _z5_tang(_Z5_CB, _Z5_RB, _Z5_CRL, _Z5_RR)
_A_TR = math.atan2(_Z5_TR[1] - _Z5_CB[1], _Z5_TR[0] - _Z5_CB[0])
_A_TL = math.atan2(_Z5_TL[1] - _Z5_CB[1], _Z5_TL[0] - _Z5_CB[0])
_A_R3R0 = math.atan2(_Z5_TR[1] - _Z5_CRR[1], _Z5_TR[0] - _Z5_CRR[0])
_A_R3L1 = math.atan2(_Z5_TL[1] - _Z5_CRL[1], _Z5_TL[0] - _Z5_CRL[0])
_A_R3RS = -((_A_R3R0 - math.pi) % (2 * math.pi))     # 右 R3 顺时针短弧（到 180°）
_A12E = math.atan2(_Z5_YTOP - _Z5_RY, 30.75 - 23.0)

_Z5_PRIMS = [
    ("A", _Z5_CRR, _Z5_RR, _A_R3R0, _A_R3RS),
    ("L", (_Z5_WR, 41.6045), (_Z5_WR, _Z5_RY)),
    ("A", (23.0, _Z5_RY), _Z5_R12, 0.0, _A12E),
    ("L", (30.75, _Z5_YTOP), (30.75, 69.5)),
    ("A", (23.0, 69.5), _Z5_RSLOT, 0.0, -math.pi),
    ("L", (15.25, 69.5), (15.25, _Z5_YTOP)),
    ("A", (23.0, _Z5_RY), _Z5_R12, math.pi - _A12E, _A12E),
    ("L", (_Z5_WL, _Z5_RY), (_Z5_WL, 41.6045)),
    ("A", _Z5_CRL, _Z5_RR, 0.0, _A_R3L1),
    ("A", _Z5_CB, _Z5_RB, _A_TL, (_A_TR + 2 * math.pi) - _A_TL),
]


def _z5_poly():
    poly = []
    for p in _Z5_PRIMS:
        if p[0] == "L":
            (x0, y0), (x1, y1) = p[1], p[2]
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.3))
            for i in range(n):
                poly.append((x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n))
        else:
            _, c, r, a0, sw = p
            n = max(3, int(abs(sw) * r / 0.3))
            for i in range(n):
                a = a0 + sw * i / n
                poly.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return poly


_Z5_POLY = _z5_poly()


def _z5_inside(x, y):
    c = False
    x1, y1 = _Z5_POLY[-1]
    for x2, y2 in _Z5_POLY:
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
            c = not c
        x1, y1 = x2, y2
    return c


def _z5_segd(px, py, ax, ay, bx, by):
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / L2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _z5_dist_b(px, py):
    d = 1e18
    two = 2 * math.pi
    for p in _Z5_PRIMS:
        if p[0] == "L":
            d = min(d, _z5_segd(px, py, p[1][0], p[1][1], p[2][0], p[2][1]))
        else:
            _, c, r, a0, sw = p
            ang = math.atan2(py - c[1], px - c[0])
            if sw >= 0:
                inr = ((ang - a0) % two) <= sw + 1e-9
            else:
                inr = ((a0 - ang) % two) <= (-sw) + 1e-9
            if inr:
                d = min(d, abs(math.hypot(px - c[0], py - c[1]) - r))
            else:
                for aa in (a0, a0 + sw):
                    d = min(d, math.hypot(px - (c[0] + r * math.cos(aa)),
                                          py - (c[1] + r * math.sin(aa))))
    return d


def _z5_dist_island(x, y):
    if _z5_inside(x, y):
        return 0.0
    return _z5_dist_b(x, y)


# ---- 平面开粗用「封口岛」（把 U 槽口封平：槽已由 U 槽工步粗切，环线不钻槽）------------
_HULL_PRIMS = [
    ("A", _Z5_CRR, _Z5_RR, _A_R3R0, _A_R3RS),
    ("L", (_Z5_WR, 41.6045), (_Z5_WR, _Z5_RY)),
    ("A", (23.0, _Z5_RY), _Z5_R12, 0.0, _A12E),
    ("L", (30.75, _Z5_YTOP), (15.25, _Z5_YTOP)),
    ("A", (23.0, _Z5_RY), _Z5_R12, math.pi - _A12E, _A12E),
    ("L", (_Z5_WL, _Z5_RY), (_Z5_WL, 41.6045)),
    ("A", _Z5_CRL, _Z5_RR, 0.0, _A_R3L1),
    ("A", _Z5_CB, _Z5_RB, _A_TL, (_A_TR + 2 * math.pi) - _A_TL),
]


def _poly_of(prims):
    poly = []
    for p in prims:
        if p[0] == "L":
            (x0, y0), (x1, y1) = p[1], p[2]
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.3))
            for i in range(n):
                poly.append((x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n))
        else:
            _, c, r, a0, sw = p
            n = max(3, int(abs(sw) * r / 0.3))
            for i in range(n):
                a = a0 + sw * i / n
                poly.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return poly


_HULL_POLY = _poly_of(_HULL_PRIMS)


def _poly_inside(poly, x, y):
    c = False
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
            c = not c
        x1, y1 = x2, y2
    return c


def _z5_dist_hull(x, y):
    if _poly_inside(_HULL_POLY, x, y):
        return 0.0
    d = 1e18
    two = 2 * math.pi
    for p in _HULL_PRIMS:
        if p[0] == "L":
            d = min(d, _z5_segd(x, y, p[1][0], p[1][1], p[2][0], p[2][1]))
        else:
            _, c, r, a0, sw = p
            ang = math.atan2(y - c[1], x - c[0])
            if sw >= 0:
                inr = ((ang - a0) % two) <= sw + 1e-9
            else:
                inr = ((a0 - ang) % two) <= (-sw) + 1e-9
            if inr:
                d = min(d, abs(math.hypot(x - c[0], y - c[1]) - r))
            else:
                for aa in (a0, a0 + sw):
                    d = min(d, math.hypot(x - (c[0] + r * math.cos(aa)),
                                          y - (c[1] + r * math.sin(aa))))
    return d


def _iso_ring(level, n=144):
    """距封口岛 level 的等距闭合线（极点采样：O=(23,42) 在岛内，逐角度找第一次 dist≥level）。"""
    ox, oy = 23.0, 42.0
    pts = []
    for i in range(n):
        th = 2 * math.pi * i / n
        dx, dy = math.cos(th), math.sin(th)
        r0, r = 0.0, None
        while r0 < 95.0:
            r1 = r0 + 0.25
            if _z5_dist_hull(ox + dx * r1, oy + dy * r1) >= level:
                lo, hi = r0, r1
                for _ in range(26):
                    mid = (lo + hi) / 2
                    if _z5_dist_hull(ox + dx * mid, oy + dy * mid) >= level:
                        hi = mid
                    else:
                        lo = mid
                r = hi
                break
            r0 = r1
        pts.append((ox + dx * (r if r is not None else 95.0),
                    oy + dy * (r if r is not None else 95.0)))
    return pts


_RING = _iso_ring(5.1, 144)
_RING2 = _iso_ring(10.2, 144)


def _z5_offset_island(d):
    """岛屿外轮廓向空气侧等距外偏 d（含护壁臂端凸角圆弧 r=d）。返回(起点,命令表)。"""
    start = (23.0, 24.5 - (_Z5_RB + d))
    cmds = []

    def pt(c, r, a):
        return (c[0] + r * math.cos(a), c[1] + r * math.sin(a))

    def line(x, y):
        cmds.append(("L", round(x, 4), round(y, 4)))

    def arc(cx, cy, x1, y1, ccw):
        cmds.append(("A", ccw, round(x1, 4), round(y1, 4), round(cx, 4), round(cy, 4)))

    arc(_Z5_CB[0], _Z5_CB[1], *pt(_Z5_CB, _Z5_RB + d, _A_TR), True)
    arc(_Z5_CRR[0], _Z5_CRR[1], *pt(_Z5_CRR, _Z5_RR - d, math.pi), False)
    line(_Z5_WR + d, _Z5_RY)
    arc(23.0, _Z5_RY, *pt((23.0, _Z5_RY), _Z5_R12 + d, _A12E), True)
    if d > 1e-9:
        arc(30.75, _Z5_YTOP, 30.75 - d, _Z5_YTOP, True)
    line(30.75 - d, 69.5)
    arc(23.0, 69.5, 23.0 - (_Z5_RSLOT - d), 69.5, False)
    line(15.25 + d, _Z5_YTOP)
    lx, ly = pt((23.0, _Z5_RY), _Z5_R12 + d, math.pi - _A12E)
    if d > 1e-9:
        arc(15.25, _Z5_YTOP, lx, ly, True)
    arc(23.0, _Z5_RY, *pt((23.0, _Z5_RY), _Z5_R12 + d, math.pi), True)
    line(_Z5_WL - d, 41.6045)
    arc(_Z5_CRL[0], _Z5_CRL[1], *pt(_Z5_CRL, _Z5_RR - d, _A_R3L1), False)
    arc(_Z5_CB[0], _Z5_CB[1], start[0], start[1], True)
    return start, cmds


def _fmt(v, p=3):
    s = ("%." + str(p) + "f") % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _gcode_path(start, cmds, feed):
    out = []
    cx, cy = round(start[0], 3), round(start[1], 3)
    first = True
    for c in cmds:
        if c[0] == "L":
            xr, yr = round(c[1], 3), round(c[2], 3)
            line = "G1 X%s Y%s" % (_fmt(xr), _fmt(yr))
            if first:
                line += " F%d." % feed
                first = False
            out.append(line)
            cx, cy = xr, yr
        else:
            _, ccw, x, y, ax, ay = c
            xr, yr = round(x, 3), round(y, 3)
            cxx, cyy = round(ax, 3), round(ay, 3)
            ii, jj = round(cxx - cx, 3), round(cyy - cy, 3)
            line = "%s X%s Y%s I%s J%s" % ("G3" if ccw else "G2",
                                           _fmt(xr), _fmt(yr), _fmt(ii), _fmt(jj))
            if first:
                line += " F%d." % feed
                first = False
            out.append(line)
            cx, cy = xr, yr
    return out


def _d4_segs(margin=2.1):
    """D4 精平行段：Y -1.9..84.5 步 3.2（28 行），X -1.9..47.9 有效段 dist≥2.1。"""
    xs, xe = -1.9, 47.9
    rows = [round(-1.9 + 3.2 * k, 2) for k in range(28)]
    segs = []
    for y in rows:
        runs, st, x, sp = [], None, xs, 0.05
        while x <= xe + 1e-9:
            ok = _z5_dist_island(x, y) >= margin
            if ok and st is None:
                st = x
            if (not ok) and st is not None:
                runs.append((st, x - sp))
                st = None
            x += sp
        if st is not None:
            runs.append((st, xe))
        iv = []
        for a, b in runs:
            lo, hi = max(xs, a - sp), a
            for _ in range(16):
                mid = (lo + hi) / 2
                if _z5_dist_island(mid, y) >= margin:
                    hi = mid
                else:
                    lo = mid
            a2 = hi
            lo, hi = b, min(xe, b + sp)
            for _ in range(16):
                mid = (lo + hi) / 2
                if _z5_dist_island(mid, y) >= margin:
                    lo = mid
                else:
                    hi = mid
            b2 = lo
            if b2 - a2 >= 0.5:
                iv.append((round(a2, 2), round(b2, 2)))
        segs.append((y, iv))
    return segs


_D4_SEGS = _d4_segs()


# ================================================================ OP20 刀路（主视写，输出前 mirror x）
def _mill10_rough_b_lines():
    """T10 D10 粗（B 面）：U 槽 0.6/层贯通 -11.2 + 平面 Z-5 粗 0.6/层到 -4.9（连续环线）。"""
    out = []
    # ① U 槽粗：G41 D10(=5.1) 沿槽壁，0.6/层到 -11.2（F5000）
    for z in _zseq(0.0, -11.2, 0.6):
        out += ["G0 X15.25 Y92.", "G1 Z%.1f F1500." % z,
                "G41 D10 G1 X15.25 Y84.5 F5000.",
                "G1 Y69.5 F5000.",
                "G3 X30.75 Y69.5 I7.75 J0. F5000.",
                "G1 Y84.5 F5000.",
                "G1 Y91. F5000.",
                "G40 G1 X30.75 Y97. F5000.",
                "G0 Z3."]
    # ② 平面 Z-5 粗：9 层（-0.6..-4.8, -4.9），每层一条环岛线(dist 5.1) + 板外矩形框，
    #    层间不抬刀（在板外空处下刀）；D10 刀带 0.1..10.1 与矩形带(边内 4) 覆盖全平面
    zs = [round(-0.6 * k, 1) for k in range(1, 9)] + [-4.9]
    ring = _RING
    ring2 = _RING2
    r0x, r0y = ring[0]
    r2x, r2y = ring2[0]
    for i, z in enumerate(zs):
        if i == 0:
            out += ["G0 X%.2f Y%.2f" % (r0x, r0y), "G0 Z2.", "G1 Z%.1f F1000." % z]
        else:
            # 上一层末停在 ring2 起点（板外空处），原地下一层再回 ring1 起点
            out += ["G1 Z%.1f F1000." % z, "G1 X%.2f Y%.2f F5000." % (r0x, r0y)]
        for x, y in ring[1:]:
            out.append("G1 X%.2f Y%.2f" % (x, y))
        out.append("G1 X%.2f Y%.2f" % (r0x, r0y))
        # 第二圈：距岛 10.2 的等距线（刀带 5.2..15.2，覆盖板角 dist 10.1..13.9）
        out.append("G1 X%.2f Y%.2f F5000." % (r2x, r2y))
        for x, y in ring2[1:]:
            out.append("G1 X%.2f Y%.2f" % (x, y))
        out.append("G1 X%.2f Y%.2f" % (r2x, r2y))
    out.append("G0 Z3.")
    return out


def _mill_u_finish_lines():
    """T11 D10 精：U 槽单层满深 -11.3，G41 D11(=5.0)，F1000。"""
    return ["G0 X15.25 Y92.", "G0 Z2.", "G1 Z-11.3 F300.",
            "G41 D11 G1 X15.25 Y84.5 F1000.",
            "G1 Y69.5 F1000.",
            "G3 X30.75 Y69.5 I7.75 J0. F1000.",
            "G1 Y84.5 F1000.",
            "G1 Y91. F1000.",
            "G40 G1 X30.75 Y97. F1000.",
            "G0 Z3."]


def _r3_right_lines():
    """右 R3 角 D4 局部清根单层（主视）：直边 offset 2.1 → R3 偏移弧 r0.9 → 凸台偏置圆 10°。"""
    ox, oy = _Z5_CRR
    r3 = _Z5_RR - 2.1                       # 0.9
    rb = _Z5_RB + 2.1                       # 21.85
    ex = ox + r3 * math.cos(_A_R3R0)
    ey = oy + r3 * math.sin(_A_R3R0)
    ang = math.atan2(ey - _Z5_CB[1], ex - _Z5_CB[0])
    a2 = ang - math.radians(10.0)
    fx = _Z5_CB[0] + rb * math.cos(a2)
    fy = _Z5_CB[1] + rb * math.sin(a2)
    return ["G1 X%.3f Y%.3f F1200." % (_Z5_WR + 2.1, 41.6045),
            "G3 X%.3f Y%.3f I%.3f J0. F600." % (ex, ey, r3),
            "G2 X%.3f Y%.3f I%.3f J%.3f F600." % (fx, fy, _Z5_CB[0] - ex, _Z5_CB[1] - ey)]


def _mirror46_x(lines):
    """x → 46-x，I → -I，G2↔G3（用于把右 R3 局部路径复制成左 R3）。"""
    out = []
    for ln in lines:
        toks = []
        for t in ln.split(" "):
            if t == "G2":
                t = "G3"
            elif t == "G3":
                t = "G2"
            elif t and t[0] == "X":
                v = 46.0 - float(t[1:])
                t = "X" + _fmt(v)
            elif t and t[0] == "I":
                t = "I" + _fmt(-float(t[1:]))
            toks.append(t)
        out.append(" ".join(toks))
    return out


def _mill_z5_corner_lines():
    """T05 D4：R3 两角局部清根 0.3/层→-4.9 + 整面 Z-5 精平 + 岛壁单圈 Z-5 精修。"""
    out = []
    # ① R3 两角局部清根：0.3/层 17 层到 -4.9（右 + 左镜像）
    rr = _r3_right_lines()
    rl = _mirror46_x(rr)
    for z in _zseq(0.0, -4.9, 0.3):
        for seg in (rr, rl):
            x_top = seg[0].split(" ")[1]
            out += ["G0 %s Y46.6" % x_top, "G0 Z2.", "G1 Z%.1f F600." % z]
            out += seg
            out.append("G0 Z3.")
    # ② 整面 Z-5 精平：D4 行扫（Y 步 3.2，行段 dist≥2.1），F1500
    for y, iv in _D4_SEGS:
        for a, b in iv:
            out += ["G0 Z3.", "G0 X%.2f Y%.2f" % (a, y),
                    "G1 Z-5. F300.", "G1 X%.2f F1500." % b]
    out.append("G0 Z3.")
    # ③ 岛壁单圈 Z-5 精修：沿岛轮廓外偏 2.0（刀边贴壁，去 0.1 余量），F1000
    st, cmds = _z5_offset_island(2.0)
    out += ["G0 Z3.", "G0 X%s Y%s" % (_fmt(st[0]), _fmt(st[1])),
            "G1 Z-5. F300."]
    out += _gcode_path(st, cmds, 1000)
    out.append("G0 Z3.")
    return out


def _cham_b_lines():
    """T18 倒角 C0.5（B 面）：Φ14 孔口 + 凸台/护壁顶边整圈（刀心在棱边上 Z-0.5）。"""
    out = ["G0 X23. Y24.5", "G0 Z2.", "G1 Z-0.5 F200.",
           "G1 X23. Y31.5 F200.",
           "G2 I0. J-7. F200.", "G0 Z3."]
    st, cmds = _z5_offset_island(0.0)
    out += ["G0 Z3.", "G0 X%s Y%s" % (_fmt(st[0]), _fmt(st[1])),
            "G1 Z-0.5 F200."]
    out += _gcode_path(st, cmds, 200)
    out.append("G0 Z3.")
    return out


def _mirror_x(lines):
    """OP20 坐标：x → -x，I → -I，G2↔G3，G41↔G42（双面只翻 X 不翻 Y）。"""
    out = []
    for ln in lines:
        toks = []
        for t in ln.split(" "):
            if t == "G2":
                t = "G3"
            elif t == "G3":
                t = "G2"
            elif t == "G41":
                t = "G42"
            elif t == "G42":
                t = "G41"
            elif t and t[0] in "XI" and len(t) > 1 and (t[1].isdigit() or t[1] in "+-."):
                v = -float(t[1:])
                s = ("%.3f" % v).rstrip("0").rstrip(".")
                if s in ("-0", ""):
                    s = "0"
                t = t[0] + s
            toks.append(t)
        out.append(" ".join(toks))
    return out


# ================================================================ 仿真目标映射
def _sim_op20(x, y, z):
    """客户 STEP → OP20(B 面朝上) 坐标：x=-Xp（只翻 X），y=Yp，z=Zs-2.5。"""
    return (-(x + 23.0), y + 24.5, z - 2.5)


_SIM_TARGET = dict(
    step=os.path.expanduser("~/Downloads/0E26604217.STEP"),
    xform=_sim_op20,
    tol=0.25,
    edge_allow=0.55,              # 图纸「未注倒 C0.5」：STEP 未建倒角处允许 ≤0.5 边倒角
    allow_film=(-0.20, 0.0),      # 外轮廓外 0.2 连接底膜，OP20 后由人工拆件去膜
)


# ================================================================ SPEC
SPEC = Board(
    name="0E26604217", title="滚轮轴承座",
    L=46.0, W=84.5, T=24.0,
    corner=1.0,
    blank=(50.0, 88.0, 26.0),
    material="PTFE+Cabon",
    deburr=0.5,
    coord="G55",
    offset_via="macro",
    mode="table",
    volume_ref=49067.95,
    manual=(),

    conflicts=[
        "图纸标 1:1.5 与 F-F 1:1 不一致，几何一律以客户 STEP 为准",
        "技术要求写「表面电阻 10^6-10^9」「表面黑色、无油污、保持洁净」，"
        "与最新标准刀段框架里强制的 M8 切削液可能冲突，需确认干切/吹气",
        "【2026-12-21 按师傅口径重出】双面坐标都保持图纸方向、只翻 X 不翻 Y：OP10 用 (Xp,Yp)，"
        "OP20 用 x=-Xp（-46..0）、y=Yp 不变（凸台中心 (-23,24.5)，U 槽仍朝 +Y）；"
        "换装夹后按新坐标对刀（OP20 的 X 零点相对 OP10 在另一端）",
        "刀具少而集中（9 把，师傅同刀号）：T24 Φ63 面铣 / T01 中心钻 / T17 Φ5.5 钻 / "
        "T10 D10 粗 / T11 D10 精 / T06 D6 粗 / T07 D6 精 / T05 D4 清角 / T18 Φ6 倒角刀。"
        "刃长按最大深度配：D10 刃长 ≥26（TOP 到 -24.3）/ ≥13（BOT 到 -11.3）、D6 刃长 8（沉孔 -5.7）、"
        "D4 刃长 7（Z-5）、倒角刃长够到 -10.5（内角）。请确认现场 Φ63 / D10 刃长 26 / D4 / D6 备刀",
        "T10 粗刀 D10=5.1（半径 5 + 0.1 余量）用在 G41：外形/断差/孔留 0.1、U 槽留 0.1；"
        "T11 精刀 D11=5.0（G41 D11 也用于 Φ28 精铣：首件实测微调 D11，不要改 S/F 找尺寸）",
        "开粗统一 0.6/层、F5000（S 见工步）；螺旋下刀从顶面外 0.4 起 0.6/圈 F1500 留 0.1~0.15："
        "Φ20 刀心 R4.9→-9.9、Φ28 R8.9→-7.9、Φ14 R1.9→-24.1、Φ10 沉孔 D6 R1.9→-5.6；"
        "13mm 断差 D10 zigzag 0.6/层（行距 6.1）到 -12.9；外形上段 0.6/层到 -12.9（D10 G41）",
        "平面 Z-5 开粗：每层一条环岛等距线（距岛 5.1）+ 板外矩形框（±1 出板边），9 层 -0.6..-4.9 连续不抬刀；"
        "刀心出板边属有意（清凸台两侧 3.25 窄边、板边见光），板外为空不切料",
        "Φ10 沉孔深 5.7：T06 D6 螺旋粗留 0.1（0.6/圈到 -5.6）→ T07 D6 精刀心 R2.0 单层满深 -5.7 "
        "+ 整圆 0.15 重叠；不要拿 Φ5.5 钻头扩孔当沉孔",
        "【装夹已定：整面粘胶（OP10/OP20）】毛坯 50×88 四面仅留 2，虎钳钳口会挡外形走刀；"
        "Φ14/Φ5.5 钻穿后真空吸盘漏气失效；件轻（约 100 g）、PTFE 切削力小，故定整面粘胶。"
        "贴前异丙醇清洁脱脂、高粘双面胶带满贴压实（PTFE+Cabon 低表面能，禁含油脱模剂）；"
        "OP10/OP20 都用可牺牲工艺底板，Φ14 钻到 Z-24.2 可轻切底板 ≤0.2；"
        "外形精铣到 Z-23.8 留 0.2 连接，翻面 OP20 切净脱离",
        "1×45° 是外形轮廓（G41 粗/精外形）一起铣出的，倒角刀（T18）只做未注倒 C0.5；"
        "Φ20→Φ14 台阶内角（Z-10..-10.5）在 STEP 里有 C0.5 锥面，已入 cham_a；Φ28→Φ20 台阶为尖角不倒",
        "Φ14 与 Φ5.5 为贯通/完全贯穿：Φ5.5 钻 Z-22（穿 19 厚后再深 3 留钻尖避位），"
        "钻穿处直接对应底板上的胶带层，底板按可牺牲板备料；翻面前清除底面残胶",
        "【2026-12-21 清角改 D4 手术式】B 面凸台/护壁相接处：R3 过渡（r3<D10 半径）D10 进不去 → "
        "T05 D4 在 R3 两角局部 0.3/层清根到 -4.9（只走 R3 附近小段，不全线偏置），再 D4 整面 Z-5 精平"
        "（行距 3.2、离岛 ≥2.1）+ 岛壁单圈 Z-5 精修（外偏 2.0 刀边贴壁）；原 T8 Φ3 全线偏置方案取消。"
        "请确认现场 D4 平底立铣刀（刃长 7）",
        "【顺序服务刚性】TOP：面铣→中心钻（Z-0.8 浅打点）→Φ5.5 钻→全部开粗（孔螺旋/断差/外形上段）→"
        "精孔/断差→沉孔粗精→倒角→外形下段粗→精外形（Z-13 / Z-23.8 两深度带）；"
        "BOT：面铣→U 槽+平面开粗→U 槽精→D4 清根/精平/岛壁→倒角。切底/切外形都放最后",
        "精修：单层满深 + 圆弧切入/切出 + 整圈 0.15 重叠（Φ28/Φ20/Φ14/沉孔/外形）；"
        "Φ28 用 G41 D11 沿 R14 轮廓半圆切入；外形精修分 Z-13 与 Z-23.8 两条深度带整圈各一次；"
        "普通件不再多层精铣",
        "本件为复合支架，超出板类骨架，轮廓刀路为工序级骨架，需按 3D 复核后上机",
    ],

    sim=dict(
        grid=0.2,
        d_table={10: 5.1, 11: 5.0},
        jobs={
            "O0010": dict(stock=(-2.0, -1.75, 48.0, 86.25, -24.0, 2.0)),
            "O0020": dict(stock=(-48.0, -1.75, 2.0, 86.25, -24.0, 2.0),
                          xfer=dict(flip_x=0.0, flip_z=24.0),
                          target=_SIM_TARGET),
        },
    ),
    cover=[
        # ---- 倒角锥面（45°）----------------------------------------------
        ("cone", "C0.50 r7.00-7.50 z-11.50..-11.00", "cut", "cham_a"),
        ("cone", "C0.50 r7.00-7.50 z2.00..2.50", "cut", "cham_b"),
        ("cone", "C0.50 r11.50-12.00 z2.00..2.50", "cut", "cham_b"),
        ("cone", "C0.50 r19.25-19.75 z2.00..2.50", "cut", "cham_b"),
        ("cone", "C0.50 r3.00-3.50 z2.00..2.50", "cut", "cham_b"),
        # ---- 斜边平面（45°直边倒角）--------------------------------------
        ("cham_plane", "tilt0.71 z2.00..2.50", "cut", "cham_b"),
        # ---- 圆柱面：孔 / 凸台 / 护壁 / 槽壁 ---------------------------------
        ("cyl", "R14.00 z-21.50..-13.50", "cut", "mill10_finish"),
        ("cyl", "R10.00 z-13.50..-11.50", "cut", "mill10_finish"),
        ("cyl", "R7.00 z-11.00..2.00", "cut", "mill10_finish"),
        ("cyl", "R5.00 z-21.50..-15.80", "cut", "cbore10_finish"),
        ("cyl", "R2.75 z-15.80..-2.50", "cut", "drill55"),
        ("cyl", "R7.75 z-8.50..2.50", "cut", "mill_u_finish"),
        ("cyl", "R19.75 z-2.50..2.00", "cut", "mill_z5_corner"),
        ("cyl", "R12.00 z-2.50..2.00", "cut", "mill_z5_corner"),
        ("cyl", "R3.00 z-2.50..2.00", "cut", "mill_z5_corner"),
        # ---- 水平面：顶/底面、台阶底、槽底、沉孔底 ---------------------------
        ("plane_z", "z-21.50", "cut", "face_a"),
        ("plane_z", "z2.50", "cut", "face_b"),
        ("plane_z", "z-2.50", "cut", "mill_z5_corner"),
        ("plane_z", "z-13.50", "cut", "mill10_finish"),
        ("plane_z", "z-11.50", "cut", "mill10_finish"),
        ("plane_z", "z-15.80", "cut", "cbore10_finish"),
        ("plane_z", "z-8.50", "cut", "mill10_finish"),
    ],

    features=[
        dict(kind="circle", x=23.0, y=24.5, d=39.5, tag="Φ39.5 (BEI MIAN TU TAI)"),
        dict(kind="hole", x=23.0, y=24.5, d=28.0, tag="Φ28 G7 +0.03/+0.01 SHEN 8"),
        dict(kind="hole", x=23.0, y=24.5, d=20.0, tag="Φ20 SHEN 10"),
        dict(kind="hole", x=23.0, y=24.5, d=14.0, tag="Φ14 GUAN CHUAN"),
        dict(kind="cbore", x=5.5, y=5.5, d=10.0, d2=5.5,
             tag="Φ10 SHEN 5.7 / Φ5.5 WAN QUAN GUAN CHUAN"),
        dict(kind="cbore", x=40.5, y=5.5, d=10.0, d2=5.5, tag=""),
        dict(kind="cbore", x=5.5, y=43.5, d=10.0, d2=5.5, tag=""),
        dict(kind="cbore", x=40.5, y=43.5, d=10.0, d2=5.5, tag=""),
        dict(kind="uslot", x=23.0, y=69.5, r=7.75, y_top=84.5,
             tag="U XING KAI KOU KUAN 15.5 / R7.75"),
        dict(kind="rect", x0=11.0, y0=41.6, x1=35.0, y1=72.5,
             tag="LIANG CE HU BI x=±12 / R12、GAI 5"),
    ],

    jobs=[
        # ================================================================ OP10
        NCJob(
            prog="O0010", title="OP10 A 面朝上（主视图面，坐标 Xp,Yp）",
            setup="整面粘胶：毛坯 B 面朝下满贴高粘双面胶带于可牺牲工艺底板，A 面朝上；"
                  "贴前异丙醇清洁脱脂、胶带满贴压实排气泡；不夹虎钳（钳口会挡外形走刀）。"
                  "坐标保持图纸方向（Xp,Yp），不翻 Y；外形精铣到 Z-23.8 留 0.2 连接；"
                  "Φ14 钻到 Z-24.2 可轻切底板 ≤0.2",
            z0="Z0 = A 面（Zs=-21.5）；Φ28 深 8、Φ20 到底 10、Φ14 贯通 Z-24、"
               "Φ20→Φ14 台阶 C0.5（Z-10..-10.5）、13mm 断差 Z-13；Φ5.5 钻 Z-22（钻尖避位）；"
               "外形粗 Z-23.7 / 精 Z-23.8（粘胶，留 0.2 连接）",
            tag_en="OP10 A FACE UP  Xp,Yp  /  ZHENG MIAN ZHAN JIAO",
            z0_en="Z0 = A FACE (Zs=-21.5); PHI28 Z-8; PHI20 Z-10; PHI14 Z-24; "
                  "STEP CHAM C0.5 Z-10..-10.5; 13MM STEP Z-13; OUT Z-23.8 (GLUE)",
            offset=(2.5, 2.5),
            ops=[
                # ------------------------------------------------ ① 面铣
                Op(key="face_a", stock="0.00/0.00", tool=24, name="A 面见光（Φ63 面铣，一刀 Y 向）", s=2500, f=500,
                   tag_en="D63 MIAN XI A MIAN JIAN GUANG",
                   cutter="Φ63 面铣刀", holder="BT40 面铣刀柄",
                   time=0.2, note="PTFE 软材料，一刀沿 Y 一趟（Y -12..96，刀宽 63 覆盖 46 宽全板）；"
                                  "表面电阻要求，见冷却冲突报警",
                   lines=_face_lines()),
                # ------------------------------------------------ ② 中心钻（浅打点）
                Op(key="spot_a", stock="0.00/0.00", tool=1, name="Φ6 中心钻 4×Φ5.5/Φ10 孔中心孔", s=3000, f=120,
                   tag_en="D6 ZHONG XIN ZUAN 4 CHU Z-0.8",
                   cutter="Φ6 中心钻", holder="BT40 钻夹头", time=0.1,
                   note="只点 4×Φ5.5/Φ10 沉孔位置共 4 处，浅打点 Z-0.8（师傅口径）；"
                        "Φ28 中央孔不打中心钻（由 ④ D10 螺旋直接下刀）",
                   lines=_spot_lines()),
                # ------------------------------------------------ ③ Φ5.5 钻通
                Op(key="drill55", stock="0.00/0.00", tool=17, name="4×Φ5.5 完全贯穿（Z-22 钻尖避位）",
                   s=3000, f=150,
                   tag_en="D5.5 ZUAN 4 CHU Z-22 Q2 F150",
                   cutter="Φ5.5 钻头", holder="BT40 钻夹头", time=0.7,
                   note="先于 Φ10 沉孔钻通：4 孔贯穿 19 厚到 B 面平台 Z-19；"
                        "A 面 Z0 起钻，G83 深 Z-22 Q2（贯穿后再深 3，钻尖避位防残留）",
                   lines=_drill55_lines()),
                # ------------------------------------------------ ④ D10 粗：孔/断差/外形上段
                Op(key="mill10_rough", stock="0.10/0.10", tool=10, name="D10 粗铣 Φ20/Φ28/Φ14 螺旋 + 13mm 断差 + 外形上段",
                   s=6500, f=5000,
                   tag_en="D10 CU XI PHI20 PHI28 PHI14 + DUAN CHA + WAI XING SHANG DUAN",
                   cutter="Φ10 平底立铣刀（粗，刃长 26）", holder="BT40 弹簧夹头", time=7.3,
                   note="开粗 0.6/层、F5000，统一留 0.1；螺旋从顶面外 0.4 起 0.6/圈 F1500，末圈沿孔形："
                        "① Φ20 刀心 R4.9→-9.9；② Φ28 刀心 R8.9→-7.9；③ Φ14 刀心 R1.9 从 -9.9 到 -24.1；"
                        "④ 13mm 断差 Y54..84.5 行距 6.1 zigzag 0.6/层→-12.9（X -1..47 出板边，末行刀边贴壁 Y49）；"
                        "⑤ 外形上段 G41 D10(5.1) 0.6/层→-12.9（22 层）；同一把 T10 也做 ⑨ 外形下段与 B 面开粗",
                   lines=_mill10_rough_lines()),
                # ------------------------------------------------ ⑤ D10 精：孔/断差
                Op(key="mill10_finish", stock="0.00/0.00", tool=11, name="D10 精铣 Φ28(G41 D11)/Φ20/Φ14 + 13mm 断差",
                   s=8000, f=800,
                   tag_en="D10 JING XI PHI28 G41 D11 PHI20 PHI14 + DUAN CHA",
                   cutter="Φ10 平底立铣刀（精，刃长 26）", holder="BT40 弹簧夹头", time=1.0,
                   note="精修单层满深 + 弧切入/切出 + 整圈 0.15 重叠：① Φ28 G7 孔口/壁 G41 D11(=5.0) "
                        "沿 R14 轮廓半圆切入、整圆到 Z-8、0.15 重叠、G40 退回孔心空处（D11 首件实测微调）；"
                        "② Φ20 刀心 R5.0 一刀到 Z-10 + 0.15 重叠；③ Φ14 刀心 R2.0 一刀到 Z-24.2 + 0.15 重叠；"
                        "④ 13mm 断差 Z-13 单层 zigzag（行距 6.2，末行 Y84.5，X -1..47）+ 主体上边两角清根；"
                        "同一把 T11 也做 ⑩ 精外形与 B 面 U 槽精光",
                   lines=_mill10_finish_lines()),
                # ------------------------------------------------ ⑥ T06 D6 沉孔粗
                Op(key="cbore10_rough", stock="0.10/0.10", tool=6, name="4×Φ10 沉孔粗铣（D6 螺旋留 0.1）", s=5000, f=1500,
                   tag_en="D6 CU XI 4X PHI10 CHEN KONG LUO XUAN LIU 0.1",
                   cutter="Φ6 平底立铣刀（粗，刃长 8）", holder="BT40 弹簧夹头", time=0.4,
                   note="Φ5.5 通孔已钻；刀心 R1.9（D6 半径 3 → 切到 Φ9.8 留 0.1），螺旋 0.6/圈 "
                        "从顶面外 0.4 到 Z-5.6（留 0.1 底），F1500，末圈整圆清底；不拿 Φ5.5 钻头扩孔",
                   lines=_cbore10_rough_lines()),
                # ------------------------------------------------ ⑦ T07 D6 沉孔精
                Op(key="cbore10_finish", stock="0.00/0.00", tool=7, name="4×Φ10 沉孔精铣（D6 单层满深 Z-5.7）", s=6000, f=600,
                   tag_en="D6 JING XI 4X PHI10 CHEN KONG Z-5.7 DAN CENG MAN SHEN",
                   cutter="Φ6 平底立铣刀（精，刃长 8）", holder="BT40 弹簧夹头", time=0.3,
                   note="刀心 R2.0（=5-3）单层满深 Z-5.7，整圆 + 0.15 重叠；余量仅 0.1 → F600 精修",
                   lines=_cbore10_finish_lines()),
                # ------------------------------------------------ ⑧ 倒角
                Op(key="cham_a", stock="0.00/0.00", tool=18, name="A 面倒角 C0.5（Φ28 口 + 台阶内角 + 4×Φ10 口）",
                   s=3000, f=200,
                   tag_en="DAO JIAO C0.5 PHI28 + TAI JIE NEI JIAO + 4X PHI10 (1X45 BY OUTLINE)",
                   cutter="Φ6 倒角刀 90°（刃长 14）", holder="BT40 钻夹头", time=1.6,
                   note="90° V 刀倒 C0.5：刀尖 Z-0.5 时刀心在棱边上，下刀点在孔中心空处再走到棱边整圆："
                        "Φ28 孔口 r14（Z-0.5）、Φ20→Φ14 台阶内角 r7（Z-10.5）、4×Φ10 沉孔口 r5（Z-0.5）；"
                        "Φ28→Φ20 台阶（Z-8）STEP 为尖角不倒；1×45° 由外形轮廓切出",
                   lines=_cham_a_lines()),
                # ------------------------------------------------ ⑨ D10 粗外形下段
                Op(key="outline_rough", stock="0.10/0.10", tool=10, name="D10 粗铣外形下段（-13.5..-23.7，0.6/层）",
                   s=6500, f=5000,
                   tag_en="D10 CU XI WAI XING XIA DUAN 0.6/L CENG Z-23.7",
                   cutter="Φ10 平底立铣刀（粗，刃长 26）", holder="BT40 弹簧夹头", time=4.1,
                   note="与 ④ 同一把 T10（工步分开）；放在倒角之后切（工件始终被外框连着，刚性最好）："
                        "G41 D10(5.1) 沿 46×84.5 含四角 C1，0.6/层 Z-13.5..-23.7（18 层），F5000，留 0.1；"
                        "G40 在空处 X10 Y-11.5 取消",
                   lines=_outline_layers(_zseq(-12.9, OUT_ROUGH_Z, 0.6), 10, feed=5000, plunge=1500)),
                # ------------------------------------------------ ⑩ D10 精外形
                Op(key="outline_finish", stock="0.00/0.20", tool=11, name="D10 精铣外形 46×84.5（Z-13 / Z-23.8 两条深度带）",
                   s=8000, f=800,
                   tag_en="D10 JING XI WAI XING Z-13 + Z-23.8 LIANG TIAO DAI",
                   cutter="Φ10 平底立铣刀（精，刃长 26）", holder="BT40 弹簧夹头", time=0.5,
                   note="与 ⑤ 同一把 T11（工步分开），放最后：G41 D11(=5.0) 沿 46×84.5 含四角 C1，"
                        "Z-13 与 Z-23.8 两条深度带各整圈一刀 + 0.15 重叠（师傅深度带口径）；"
                        "Z-23.8 留 0.2 连接给 OP20 切净脱离；换装夹须同步改深度并重出程序",
                   lines=_outline_layers((-13.0, OUT_FINISH_Z), 11, feed=800, plunge=1500, overlap=0.15)),
            ],
        ),
        # ================================================================ OP20
        NCJob(
            prog="O0020", title="OP20 B 面朝上（背面凸台 / U 形开口；坐标 x=-Xp, y=Yp）",
            setup="绕 Y 轴翻面 180°（X 镜像、只翻 X 不翻 Y：x=-Xp，-46..0；Y 保持图纸方向），整面粘胶："
                  "已加工 A 面清洁除残胶后满贴高粘双面胶带于工艺底板，B 面朝上；不夹虎钳",
            z0="Z0 = B 面（Zs=2.5）；平面 Z-5、凸台/护壁顶 Z0、悬臂板底面 Z-11；"
               "U 槽粗 -11.2 / 精 -11.3",
            tag_en="OP20 B FACE UP  x=-Xp y=Yp  /  FAN MIAN 180 ZHI FAN X",
            z0_en="Z0 = B FACE (Zs=2.5); PING MIAN Z-5; XUAN BI DI MIAN Z-11; U SLOT Z-11.3",
            offset=(2.5, 2.5),
            ops=[
                # ------------------------------------------------ ① B 面面铣
                Op(key="face_b", stock="0.00/0.00", tool=24, name="B 面顶面见光（Φ63 面铣，一刀 Y 向）Z0",
                   s=2500, f=500,
                   tag_en="D63 MIAN XI B MIAN DING MIAN Z0",
                   cutter="Φ63 面铣刀", holder="BT40 面铣刀柄", time=0.2,
                   note="一刀沿 Y 一趟（Y -12..96）只在 Z0 切凸台/护壁顶面；平面 Z-5 由下一步清；"
                        "坐标 x=-Xp（OP20 的 X 零点在零件原右侧，即新坐标 x=0 处）",
                   lines=_mirror_x(_face_lines())),
                # ------------------------------------------------ ② T10 粗：U 槽 + 平面
                Op(key="mill10_rough_b", stock="0.10/0.10", tool=10, name="D10 粗铣 U 槽（0.6/层贯通 -11.2）+ 平面 Z-5（0.6/层到 -4.9）",
                   s=6500, f=5000,
                   tag_en="D10 CU XI U CAO 0.6/L + PING MIAN Z-5 0.6/L Z-4.9",
                   cutter="Φ10 平底立铣刀（粗，刃长 13）", holder="BT40 弹簧夹头", time=1.5,
                   note="① U 槽：G41 D10(5.1) 沿槽壁（x-15.25/-30.75、R7.75 底）0.6/层 19 层到 -11.2，F5000；"
                        "② 平面 Z-5：9 层 -0.6..-4.8/-4.9，每层一条环岛等距线（距岛 5.1）+ 板外矩形框（±1 出板边），"
                        "层间不抬刀在板外空处下刀；刀心出板边清凸台两侧 3.25 窄边；R3 过渡/岛边带留 0.1 给 T05 D4",
                   lines=_mirror_x(_mill10_rough_b_lines())),
                # ------------------------------------------------ ③ T11 U 槽精
                Op(key="mill_u_finish", stock="0.00/0.00", tool=11, name="D10 精铣 U 形开口（单层满深 -11.3）", s=8000, f=1000,
                   tag_en="D10 JING XI U CAO DAN CENG Z-11.3 G42 D11",
                   cutter="Φ10 平底立铣刀（精，刃长 13）", holder="BT40 弹簧夹头", time=0.1,
                   note="与 ⑤ T11 同一把精刀；单层满深 Z-11.3（比粗深 0.1 清底），G42 D11(=5.0) 沿槽壁"
                        "（镜像后为 G42），自槽口外 (x-15.25,y92) 切向下行 → R7.75 槽底半圆 → 回槽口外退刀；"
                        "G40 在槽口外空处 (x-30.75,y97) 取消",
                   lines=_mirror_x(_mill_u_finish_lines())),
                # ------------------------------------------------ ④ T05 D4 清角/精平/岛壁
                Op(key="mill_z5_corner", stock="0.00/0.00", tool=5, name="D4 清角 + 平面 Z-5 精平 + 岛壁单圈精修", s=6000, f=1500,
                   tag_en="D4 QING JIAO + PING MIAN Z-5 JING PING + DAO BI Z-5",
                   cutter="Φ4 平底立铣刀（刃长 7）", holder="BT40 弹簧夹头", time=3.3,
                   note="D4 手术式清角（不再全线偏置）：① R3 两角局部清根 0.3/层 17 层到 -4.9"
                        "（只走 R3 附近：直边 offset 2.1 → R3 偏移弧 r0.9 → 凸台偏置圆 10°）；"
                        "② 整面 Z-5 精平：D4 行扫 Y -1.9..84.5 步 3.2（28 行），行段须离岛 ≥2.1，F1500；"
                        "③ 岛壁单圈 Z-5 精修：沿岛轮廓外偏 2.0（刀边贴壁去 0.1 余量），F1000",
                   lines=_mirror_x(_mill_z5_corner_lines())),
                # ------------------------------------------------ ⑤ T18 倒角
                Op(key="cham_b", stock="0.00/0.00", tool=18, name="B 面倒角 C0.5（Φ14 孔口 + 凸台/护壁顶边整圈）",
                   s=3000, f=200,
                   tag_en="DAO JIAO C0.5 B MIAN KONG KOU + TU TAI HU BI DING BIAN",
                   cutter="Φ6 倒角刀 90°（刃长 14）", holder="BT40 钻夹头", time=1.5,
                   note="① Φ14 在 B 面出口 C0.5：刀尖 Z-0.5 时刀心在孔口棱边 R7，下刀点在孔中心空处；"
                        "② 凸台/护壁顶边 C0.5：刀心沿岛轮廓（不偏）Z-0.5 走整圈；坐标均已镜像 x=-Xp",
                   lines=_mirror_x(_cham_b_lines())),
            ],
        ),
    ],
)
