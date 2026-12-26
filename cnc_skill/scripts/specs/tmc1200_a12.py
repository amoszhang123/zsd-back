# -*- coding: utf-8 -*-
"""TMC1200-09M-A12-A 气缸固定板1 — 6061 铝板 50×182×10（客户 STEP 体积 86070.16）

来源：图纸 TMC1200-09M-A12-A 气缸固定板1.pdf（1:3，2026/4/16）+ 客户 STEP。
STEP 坐标：X -25..25（50）、Y -91..91（182）、Z 0..10（10，Z=10 面开沉孔）。
工序坐标：OP10 顶面（Φ10 沉孔面）朝上，原点 = 板中心、Z0 = 顶面；
  X = 图纸 50 向（居中 x-25），Y = 图纸 182 向（居中 y-91），底部 Z-10。

图纸读表（逐项核对 STEP 相符）：
  * 外形 50×182×10：主矩形 X0..50/Y10..172 + 上下两凸耳 X10..50/Y0..10 与 Y172..182；
    STEP 轮廓 (z=0 面 16 边实测，居中取自 OUTLINE)：(-25,-80)(-24,-81)(-16,-81)(-15,-82)
    (-15,-90)(-14,-91)(24,-91)(25,-90)(25,90)(24,91)(-14,91)(-15,90)(-15,82)(-16,81)
    (-24,81)(-25,80)；8 处 C1×45° 竖向倒角（外 4 角 + 缺口内外角 + 凸耳左角），
    图纸主视图引线 "C1"。
  * 顶面 4×Φ5.50 贯穿 + ⌴ Φ10 深 5.70（STEP R5.00 z4.30..10.00 / R2.75 z0..4.30）；
    图纸位置：Y=102/80，X 距右 21.25/43.25（= X 28.75/6.75）→ 居中 (-18.25/3.75, ±11)。
  * 两端面 4×M5-6H ↧10 / Φ4.20 ↧12.40（Y=182 与 Y=0 端面各 2 孔）：
    X=22.5 / 43.5（居中 -2.5 / 18.5），厚度居中 Z=5；STEP 圆柱段深 12.4（y 78.6..91 与
    -91..-78.6）+ 118° 钻尖 1.26 → 钻尖到 13.66；M5 螺纹深 10 人工手攻。
  * 技术要求：未注公差 GB/T1804-m；「除特殊标注外，锐边及孔口倒角 C0.2-0.5」→ 按 C0.5 做
    顶面外轮廓顶边、4×Φ10 沉孔口、4×Φ4.2 端面孔口；底面（吸盘面）棱边/Φ5.5 膜未倒 → 翻面倒角破膜+人工去毛刺。

工艺（按 2026-12-22 标准程序单工艺，v0.3.20 规则 4.10/4.18）：
  * 毛坯 55×187×11 6061（单边 2.5、顶面留 1.0 见光；底面 = 吸盘基准不加工）。
  * 装夹：OP10 真空吸盘吸附底面（Φ5.5 螺旋铣到 Z-9.90 留 0.10 底膜 → 不漏真空）；X/Y 分中、Z 顶零、
    G54 direct、无宏无 G52；OP20/OP30 平口钳立装。
    OP10 顶面（沉孔面）朝上；OP20 +Y 端面朝上（工件立起 182 高，平口钳夹 10 厚两大面）；
    OP30 -Y 端面朝上（翻面同夹）。
  * 切穿控制（吸盘保真空）：外形精铣到 Z-9.80 留 0.20 底膜；4×Φ5.5 孔不用钻头——D4精光（r2.0）
    螺旋铣（刀心 R0.75，4+2×0.75=Φ5.5）到 Z-9.90 **留 0.10 底膜不铣穿**；翻面（背面）孔口倒角 C0.5
    切掉膜边即贯穿（人工/后续翻面倒角）；拆件去 0.2 外轮廓膜。
  * 刀具：T11 D10精光 面铣 → T5 D4精光 螺旋铣 4×Φ5.5（留 0.10 底膜，无中心钻/无钻头）→
    T6/T7 D6开粗/精光 沉孔（粗末圈底面整圆、精孔中心下刀）→ T8/T9 D8开粗/精光 外形
    （**刀心轨迹直接预偏置 R4.1 / R4.0，不用 G41/G40**）→ T3 D3精光 缺口清根（内角留 R1.5 需客户确认）→
    T18 D8倒角刀；端面 T1 D6 中心钻/T14 ZT4.2/T18 + 手攻 M5。
  * 2026-12-24 第一轮评审整改：单 S（去 S5000）、Φ5.5 钻穿、粗末圈整圆、精孔中心下刀、攻牙人工。
  * 2026-12-24 第二轮（修改建议1224）：① 外形刀心轨迹直出、不靠 G41/D（否则核查按轨迹切外形小 8mm）；
    ② 内角 R1.5 交客户确认；③ 最终口径（用户 12-24 晚）：**恢复真空吸盘**，孔按专家备选② 用 **D4精光螺旋铣**
    （不用中心钻、不用 Φ5.5 钻头），**不铣穿留 0.10 底膜**（Z-9.90，保真空），翻面一倒角破膜即贯穿。
  * 攻丝人工：manual=("tap_m5",)（两条端面程序各 2 孔）。
"""
import math
import os

from spec import Board, NCJob, Op
from prt_build import (_contour_lines, _circle_pocket_rough, _circle_finish,
                       _canned_spot, _canned_drill, _face_lines, _poly_clean,
                       _est, _fmt, _mill_sf, _mill_cutter, _drill_sf)

# ---------------------------------------------------------------- 尺寸 / 坐标
L, W, T = 50.0, 182.0, 10.0
FILM = 0.20                       # 外形底膜
Z_FIN = round(-(T - FILM), 2)     # -9.80 外形精铣
Z_ROUGH = round(-(T - 0.30), 2)   # -9.70 外形粗铣底
BLANK = (55.0, 187.0, 11.0)       # 单边 2.5，顶面留 1.0 见光
VOL_REF = 86070.16                # 客户 STEP FreeCAD 体积

# 轮廓（居中坐标，逆时针；STEP z=0 面 16 条边实测）
OUTLINE = [
    (-25.0, -80.0), (-24.0, -81.0), (-16.0, -81.0), (-15.0, -82.0),
    (-15.0, -90.0), (-14.0, -91.0), (24.0, -91.0), (25.0, -90.0),
    (25.0, 90.0), (24.0, 91.0), (-14.0, 91.0), (-15.0, 90.0),
    (-15.0, 82.0), (-16.0, 81.0), (-24.0, 81.0), (-25.0, 80.0),
]
# 顶面 4×（Φ10 沉孔深 5.70 + Φ5.5 贯穿）——居中坐标 = STEP 实测
CB = [(-18.25, 11.0), (3.75, 11.0), (-18.25, -11.0), (3.75, -11.0)]
CB_R, CB_D = 5.0, 5.70
THRU_R, THRU_D = 2.75, 5.5
# 4×Φ5.5：D4精光（r2.0）螺旋铣，刀心 R0.75 → 4+2×0.75=Φ5.5；铣到 Z-9.90 留 0.10 底膜（不铣穿，吸盘不漏真空）
Z_HOLE = round(-(T - 0.10), 2)                    # -9.90 留 0.10 底膜
D4_J_R = 2.0                                      # T5 D4精光 半径
HOLE_RC = round(THRU_R - D4_J_R, 3)               # 0.75 刀心螺旋半径
# 端面 2×M5-6H（每个端面 2 孔，装夹坐标 X 同 = -2.5 / 18.5、厚度居中 Y=0）
M5 = [(-2.5, 0.0), (18.5, 0.0)]
M5_D = 4.2
M5_FLAT = 12.4                    # 圆柱段深（STEP）
M5_TIP = round(M5_FLAT + (M5_D / 2.0) / math.tan(math.radians(59.0)), 2)  # 13.66 钻尖
M5_THREAD = 10.0                  # 螺纹深（图纸 ↧10，人工手攻）
CHAM = 0.5                        # 未注倒角 C0.5

D_TABLE = {6: 3.1, 7: 3.0, 8: 4.1, 9: 4.0}   # 历史 G41 刀补（外形已改刀心轨迹，不再用）


def _ti(lines):
    return round(max(0.1, _est(lines)), 1)


# ---------------------------------------------------------------- 刀路
def _cham_outer(poly, f=2000):
    """顶面外轮廓顶边 C0.5：90° V 刀刀尖 Z-0.5、刀心在棱边沿轮廓一圈（无刀补）。

    起刀沿第一条边反向延长线 5mm（在毛坯外空处），走完整圈后回起刀点，
    再沿第一条边 0.15 重叠后取消；抬刀点选在缺口空处（不斜切棱角）。
    """
    p0, p1 = poly[0], poly[1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    l1 = math.hypot(dx, dy) or 1.0
    ux, uy = dx / l1, dy / l1
    lead = (p0[0] - ux * 5.0, p0[1] - uy * 5.0)
    out = ["G0 X%.3f Y%.3f" % lead, "G0 Z3.", "G1 Z-0.5 F300.",
           "G1 X%.3f Y%.3f F%d." % (p0[0], p0[1], f)]
    for q in poly[1:]:
        out.append("G1 X%.3f Y%.3f" % q)
    out.append("G1 X%.3f Y%.3f" % (p0[0], p0[1]))          # 闭合回起刀点
    out.append("G1 X%.3f Y%.3f F%d." % (p0[0] + ux * 0.15, p0[1] + uy * 0.15, f))  # 0.15 重叠
    out += ["G0 Z5."]
    return out


def _cham_circle(pts, r, f=2000):
    """孔口 C0.5：90° V 刀刀尖 Z-0.5、刀心在孔口棱边（半径 r）走整圆 + 0.15 重叠。

    下刀点在孔中心空处（孔已钻/沉孔已铣出）→ G1 到孔口棱边 → G2 整圆。
    """
    out = []
    a = 0.15 / r
    for x, y in pts:
        out += ["G0 X%s Y%s" % (_fmt(x, 3), _fmt(y, 3)), "G0 Z2.",
                "G1 Z-0.5 F300.",
                "G1 X%s Y%s F%d." % (_fmt(x, 3), _fmt(y + r, 3), f),
                "G2 I0. J-%s F%d." % (_fmt(r, 3), f),
                "G2 X%s Y%s I0. J-%s F%d." % (_fmt(x + r * math.sin(a), 3),
                                              _fmt(y + r * math.cos(a), 3),
                                              _fmt(r, 3), f),
                "G0 Z5."]
    return out


def _profile_finish_lines(poly, z, tool, feed=1500, plunge=300, overlap=0.15):
    """外形精铣：G41 左偏（轮廓顺时针、材料在右→左偏=外侧），单层满深 + 0.15 重叠。

    起刀 = 第一条边反向延长 6mm（毛坯外），沿轮廓走整圈回起刀点，
    再沿第一条边 0.15 重叠，G40 取消到缺口空处（不斜切棱角）。
    """
    p0, p1 = poly[0], poly[1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    l1 = math.hypot(dx, dy) or 1.0
    ux, uy = dx / l1, dy / l1
    lead = (p0[0] - ux * 6.0, p0[1] - uy * 6.0)
    out = ["G0 X%.3f Y%.3f" % lead, "G0 Z3.", "G1 Z%.2f F%d." % (z, plunge),
           "G41 D%d G1 X%.3f Y%.3f F%d." % (tool, p0[0], p0[1], feed)]
    for q in poly[1:]:
        out.append("G1 X%.3f Y%.3f" % q)
    out.append("G1 X%.3f Y%.3f" % (p0[0], p0[1]))
    if overlap > 0:
        out.append("G1 X%.3f Y%.3f F%d." % (p0[0] + ux * overlap,
                                            p0[1] + uy * overlap, feed))
    out += ["G40 G1 X-28.500 Y83.000 F%d." % feed, "G0 Z3."]
    return out


def _offset_loop(poly, r):
    """顺时针闭合轮廓的外偏刀心轨迹（不用 G41，半径直接算进坐标）。

    凸角：以顶点为圆心半径 r 的 G2 顺时针过渡圆弧；凹角：相邻偏置线求交修剪（miter）；
    短边（C1 1.41mm）被相邻偏置吞掉时删边、前后两条偏移线直接求交（如缺口 C1 处）。
    返回 primitives：("M",x,y) 起点 / ("G1",x,y) / ("G2",x,y,i,j)，最后一段回到起点。
    """
    n = len(poly)
    E = []
    for k in range(n):
        p, q = poly[k], poly[(k + 1) % n]
        ux, uy = q[0] - p[0], q[1] - p[1]
        L = math.hypot(ux, uy)
        ux, uy = ux / L, uy / L
        nx, ny = -uy, ux                      # 顺时针 → 左法线=外侧
        E.append(dict(p=p, q=q, u=(ux, uy), L=L,
                      A=(p[0] + r * nx, p[1] + r * ny), t0=0.0, t1=L))

    def cr(u, v):
        return u[0] * v[1] - u[1] * v[0]

    def inter(a, b):
        (x1, y1), (x2, y2) = a["u"], b["u"]
        (ax, ay), (bx, by) = a["A"], b["A"]
        det = x1 * (-y2) - y1 * (-x2)
        if abs(det) < 1e-12:
            return None
        t = ((bx - ax) * (-y2) - (by - ay) * (-x2)) / det
        return (ax + x1 * t, ay + y1 * t)

    def param(e, pt):
        return (pt[0] - e["A"][0]) * e["u"][0] + (pt[1] - e["A"][1]) * e["u"][1]

    def join(i, j):
        if cr(E[i]["u"], E[j]["u"]) > 1e-9:   # 凹角：求交并修剪
            Q = inter(E[i], E[j])
            if Q is None:
                return
            E[i]["t1"] = param(E[i], Q)
            E[j]["t0"] = param(E[j], Q)
        else:                                  # 凸角(圆弧) / 平直：不动端点
            E[i]["t1"] = E[i]["L"]
            E[j]["t0"] = 0.0

    nxt = [(i + 1) % n for i in range(n)]
    prv = [(i - 1) % n for i in range(n)]
    kept = set(range(n))
    for i in range(n):
        join(i, (i + 1) % n)
    changed = True
    while changed:
        changed = False
        for k in list(kept):
            if E[k]["t0"] > E[k]["t1"] + 1e-7:     # 短边被吞：删边，前后直接衔接
                i, j = prv[k], nxt[k]
                kept.discard(k)
                nxt[i], prv[j] = j, i
                join(i, j)
                changed = True
                break

    start = [i for i in kept if E[i]["p"][0] < -20 and E[i]["u"][1] > 0.9][0]

    def pt(i, t):
        return (E[i]["A"][0] + E[i]["u"][0] * t, E[i]["A"][1] + E[i]["u"][1] * t)

    prims = []
    k = start
    first = True
    while True:
        a, b = pt(k, E[k]["t0"]), pt(k, E[k]["t1"])
        if first:
            prims.append(("M", a[0], a[1]))
            first = False
        else:
            if math.hypot(a[0] - last[0], a[1] - last[1]) > 1e-6:
                prims.append(("G1", a[0], a[1]))
        if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6:
            prims.append(("G1", b[0], b[1]))
        last = b
        j = nxt[k]
        if j == start:
            end = prims[0]
            if cr(E[k]["u"], E[j]["u"]) < -1e-9:   # 闭合凸角圆弧回起点
                c = E[j]["p"]
                prims.append(("G2", end[1], end[2], c[0] - b[0], c[1] - b[1]))
            elif math.hypot(b[0] - end[1], b[1] - end[2]) > 1e-6:
                prims.append(("G1", end[1], end[2]))
            break
        na = pt(j, E[j]["t0"])
        if cr(E[k]["u"], E[j]["u"]) < -1e-9:       # 凸角：绕顶点 G2 圆弧
            c = E[j]["p"]
            prims.append(("G2", na[0], na[1], c[0] - b[0], c[1] - b[1]))
        elif math.hypot(b[0] - na[0], b[1] - na[1]) > 1e-6:
            prims.append(("G1", na[0], na[1]))
        last = (na[0], na[1])                      # 下一段起点=本衔接终点（防重复点）
        k = j
    return prims


def _profile_center_lines(poly, r, zs, feed=3000, plunge=300, overlap=0.0, lead=12.0):
    """外形粗/精铣：刀心轨迹（预偏置 r，无 G41/D 表依赖）+ 每层切入/切出在毛坯外空处。

    专家 2026-12-24：核查/仿真按「程序轨迹=刀心」；轮廓坐标必须自己把刀半径算进去
    （粗 r=刀半径+侧留 0.1、精 r=刀半径），凸角 G2 圆弧、凹角求交，G40 彻底不用。
    """
    loop = _offset_loop(poly, r)
    sx, sy = loop[0][1], loop[0][2]
    ax, ay = sx - lead, sy
    out = []
    for z in zs:
        out += ["G0 X%.3f Y%.3f" % (ax, ay), "G0 Z3.",
                "G1 Z%.2f F%d." % (z, plunge),
                "G1 X%.3f Y%.3f F%d." % (sx, sy, feed)]
        for q in loop[1:]:
            if q[0] == "G1":
                out.append("G1 X%.3f Y%.3f" % (q[1], q[2]))
            else:
                out.append("G2 X%.3f Y%.3f I%.3f J%.3f" % (q[1], q[2], q[3], q[4]))
        if overlap > 0:
            out.append("G1 X%.3f Y%.3f F%d." % (sx, sy + overlap, feed))
        out.append("G1 X%.3f Y%.3f F%d." % (ax, sy + overlap, feed))
        out.append("G0 Z3.")
    return out


def _corner_clear_lines(sy, zs, feed=300, plunge=200):
    """缺口内凹角清根（D3 刀心预偏置 1.5 = 半径）：刀心沿肩部偏置线 → C1 斜边偏置线 → 壁偏置线。

    sy=+1/-1 为上/下缺口（镜像）。粗/精 D8 半径 4 进不去 1mm C1 斜边与肩端（残留 ≤1.0 竖条），
    D3（r1.5）零间隙贴肩部/C1 斜边/壁走一刀，逐层 0.6 下到 Z-9.8。
    """
    path = [(-23.0, 82.5 * sy), (-16.62, 82.5 * sy),
            (-16.5, 82.62 * sy), (-16.5, 84.5 * sy)]
    out = []
    for z in zs:
        out += ["G0 X%.2f Y%.2f" % path[0], "G0 Z1.", "G1 Z%.2f F%d." % (z, plunge)]
        for q in path[1:]:
            out.append("G1 X%.2f Y%.2f F%d." % (q[0], q[1], feed))
        out.append("G0 Z2.")
    return out


def _mill_hole_lines(cx, cy, rc=HOLE_RC, z_end=Z_HOLE, feed=500, plunge=300, step=0.5):
    """4×Φ5.5 孔：D4精光（r2.0）螺旋铣（不用钻头/中心钻）。

    刀心绕孔心半径 rc=0.75（4+2×0.75=Φ5.5）：从 Z0.2 起每 0.5 一圈下到 Z-9.90（留 0.10 底膜不铣穿，
    吸盘真空不漏），末圈底面平走整圆再抬刀。翻面（背面）孔口倒角 C0.5 切掉膜边即贯穿。
    """
    out = ["G0 X%.3f Y%.3f" % (cx + rc, cy), "G0 Z2.", "G1 Z0.2 F%d." % plunge]
    z = 0.2
    while z > z_end + 1e-9:
        z = max(z_end, round(z - step, 2))
        out.append("G3 I-%.3f J0. Z%.2f F%d." % (rc, z, feed))
    out.append("G3 I-%.3f J0. F%d." % (rc, feed))
    out.append("G0 Z3.")
    return out


def _cbore_rough_lines(cx, cy, R=CB_R, depth=CB_D, tool_r=3.0, feed=1200, step_z=0.5,
                       stock=0.05):
    """Φ10 沉孔粗铣（D6 r3）：螺旋 0.5/层到 -5.65（留侧/底 0.05）；最后一圈沿底面整圆再抬刀。

    专家 2026-12-24：螺旋铣最后一圈要沿形状绕一圈（清底、余量均匀），不能螺旋到底直接抬刀。
    孔心 Φ5.5 已先由 D4 螺旋铣到 -9.90（留 0.10 膜），本步只把 Φ10 环形铣到 -5.65/-5.70。
    """
    rc = round(R - tool_r - stock, 3)             # 1.95
    z_end = round(-(depth - stock), 2)            # -5.65
    out = ["G0 X%.3f Y%.3f" % (cx + rc, cy), "G0 Z2.", "G1 Z0.4 F600.", "G1 Z-0.10 F300."]
    z = -0.10
    while z > z_end + 1e-9:
        z = max(z_end, round(z - step_z, 2))
        out.append("G3 I-%.3f J0. Z%.2f F%d." % (rc, z, feed))
    out.append("G3 I-%.3f J0. F%d." % (rc, feed))  # 末圈：底面平走一整圈
    out.append("G0 Z3.")
    return out


def _cbore_finish_lines(cx, cy, R=CB_R, z_floor=-CB_D, tool_r=3.0, feed=800, plunge=300,
                        overlap=0.15):
    """Φ10 沉孔精修（D6 r3、刀心 R2.0）：孔中心下刀（不贴壁插铣）→ 走到 R2.0 → 整圆 + 0.15 重叠 → 回中心抬刀。

    专家 2026-12-24：精铣不要直接插铣，在圆孔中心下刀。
    """
    rc = round(R - tool_r, 3)                     # 2.00
    ang = overlap / rc
    x2 = cx + rc * math.cos(ang)
    y2 = cy + rc * math.sin(ang)
    return ["G0 X%.3f Y%.3f" % (cx, cy), "G0 Z2.", "G1 Z%.2f F%d." % (z_floor, plunge),
            "G1 X%.3f Y%.3f F%d." % (cx + rc, cy, feed),
            "G3 I-%.3f J0. F%d." % (rc, feed),
            "G3 X%.3f Y%.3f I-%.3f J0. F%d." % (x2, y2, rc, feed),
            "G1 X%.3f Y%.3f F%d." % (cx, cy, feed),
            "G0 Z3."]


# ================================================================ SPEC
SPEC = Board(
    name="TMC1200-09M-A12-A",
    title="气缸固定板1（6061 铝板 50×182×10）",
    L=L, W=W, T=T,
    corner=0.0,
    blank=BLANK,
    material="6061",
    deburr=CHAM,
    coord="G54",
    offset_via="direct",
    mode="table",
    volume_ref=VOL_REF,
    manual=("tap_m5_py", "tap_m5_my"),

    conflicts=[
        "【毛坯/装夹/通孔】毛坯 55×187×11（6061 板，单边 2.5、顶面留 1.0 见光；底面 = 真空吸盘基准面不加工；"
        "成品厚 10）；若来料为 10 厚成品板，请取消 OP10 面铣（face_d10）后重出。**OP10 用真空吸盘**（X/Y 分中、Z 顶零）："
        "4×Φ5.5 孔**不用钻头、不用中心钻**——D4精光（r2.0）螺旋铣（刀心 R0.75，孔 Φ5.5）到 **Z-9.90 留 0.10 底膜**"
        "（不铣穿，吸盘不漏真空）；外形精铣到 Z-9.80 留 0.20 底膜；**翻面（背面）孔口倒角 C0.5 切掉膜边即贯穿**"
        "（人工/后续翻面倒角工序），拆件去外轮廓膜、去毛刺。"
        "（若坚持用钻头打穿需改 502 粘胶装夹；本版按用户 12-24 晚定用吸盘+螺旋铣留 0.10。）",
        "【图纸/STEP 一致】逐项核对相符：50×182×10、4×(Φ5.5 贯穿+Φ10↧5.70)（X 6.75/28.75、Y 80/102）、"
        "4×M5-6H↧10/Φ4.2↧12.40（两端面各 2 孔，X 22.5/43.5、厚中线）、轮廓 8 处 C1（外 4 角+缺口内外角+凸耳左角）、"
        "两缺口 10×10（凹角处 STEP 带 1mm 斜边填充，按 STEP 轮廓走刀）。",
        "【C1 倒角】STEP 8 处 C1×45° 为竖向棱边倒角（不是顶边倒角）：已含在轮廓折线内，"
        "由 D8 外形粗/精（刀心轨迹预偏置 R4.1/R4.0，不用 G41）和 T18 顶边倒角沿轮廓一次带出，无单独倒角工步。",
        "【未注倒角范围】按通用技术要求「除特殊标注外，锐边及孔口倒角 C0.2-0.5」取 C0.5 程序化："
        "①顶面外轮廓顶边一圈（T18 刀尖 Z-0.5、刀心在棱边）；②顶面 4×Φ10 沉孔口 C0.5（刀心 R5.0 整圆）；"
        "③端面 4×M5 孔口（Φ4.2 口，刀心 R2.1）C0.5。STEP 未建这些 C0.5 锥面（图纸未注），"
        "仿真以 edge_allow=0.55 放行；底面（吸盘面）棱边与 Φ5.5 出口未倒 → 翻面倒角破膜 + 拆件后人工去毛刺/倒钝。",
        "【端面 M5】4×M5-6H↧10 / Φ4.20↧12.40 在两窄端面（Y=0 与 Y=182）：STEP 圆柱段深 12.4 + 118° 钻尖 1.26"
        " → 程序钻尖 Z-13.66（圆柱段 12.4）；螺纹深 10 在 12.4 底孔内；M5 攻丝全部人工（tap_m5，两端面各 2 孔），"
        "手攻需备 M5-6H 丝锥、加切削油分次进刀排屑。",
        "【坐标/装夹映射】三支程序均 G54 direct（X/Y 分中、Z 顶零，无宏无 G52）："
        "OP10 顶面（沉孔面）朝上 — X=图纸 50 向、Y=图纸 182 向，原点=板中心；"
        "OP20 +Y 端面朝上（工件立起 182 高，平口钳夹 10 厚两大面）— X 仍 50 向、装夹 Y=厚度 10 向（厚居中 Y0），"
        "孔位 (-2.5, 0)/(18.5, 0)；OP30 -Y 端面朝上（翻面同夹）— 同坐标 (-2.5, 0)/(18.5, 0)。",
        "【装夹 2/3】OP20/OP30 立装：平口钳夹 10 厚两侧（50×182 立面，钳口夹下部 ≥35mm、钳口垫铜皮/铝片防啃伤），"
        "顶部端面露出加工，钻削轴向力经工件压向钳口/垫铁；每次翻转重新 X/Y 分中、Z 顶零打表 ≤0.05。",
        "【刀具（刀库习惯名）】T11 D10精光 面铣（S3500/F1200 行距 8 余 0.20/0.00）→ "
        "T5 D4精光 螺旋铣 4×Φ5.5 孔（刀心 R0.75，0.5/圈到 Z-9.90 留 0.10 底膜，末圈整圆，S4500/F500；"
        "**不用中心钻、不用 Φ5.5 钻头**）→ T6 D6开粗 / T7 D6精光（Φ10 沉孔：螺旋 0.5/层到 -5.65 + 末圈整圆；"
        "精修孔中心下刀 → R2.0 整圆 +0.15 重叠）→ T8 D8开粗（刀心轨迹预偏置 R4.1 0.6/层到 Z-9.70）/ "
        "T9 D8精光（刀心轨迹 R4.0 单层 Z-9.80 留 0.2 膜 +0.15 重叠）→ T3 D3精光 两缺口内角清根（0.6/层到 Z-9.80，"
        "刀心偏 1.5，留 R1.5）→ T18 D8倒角刀（90°，S7500/F2000）；"
        "端面 T1 D6 中心钻 → T14 ZT4.2（G83 Q3 Z-13.66 S2500/F200）→ T18 → 手攻 M5（M5 丝锥）。",
        "【缺口内角清根 / R1.5 确认】轮廓缺口内凹角（C1 斜边 1×1 + 肩部末端）D8 进不去，加 T3 D3精光 清根"
        "（刀心偏 1.5 贴肩部/C1 斜边/壁，0.6/层到 Z-9.80）；**圆刀几何极限：凹角处留下与壁和 C1 斜边相切的 R1.5 内圆角**"
        "（沿两边各 ≈0.62mm，无法清成尖角）→ 需与客户确认 R1.5 可行（本轮未改刀路）；不接受时：加 D1(R0.5)/D1.5 小刀"
        "（刀库暂无，需补刀与参数）或钳工修锉/电火花；原“≤0.12”是弧顶到顶点距离、不是圆角半径，已更正。",
        "【2026-12-24 编程专家评审整改（最终口径）】第一轮：每把刀只出一个工艺 S（删重复 S5000）；沉孔粗铣末圈底面整圆；"
        "沉孔精改孔中心下刀；M5 攻牙保持人工手攻（不写 G84）。第二轮（修改建议1224）：① 外形粗/精改**刀心轨迹直接预偏置 "
        "R4.1/R4.0**（凸角 G2 过渡圆弧、凹角求交、不用 G41/G40），专家按轨迹核查不再出现“外形小 8mm”；② 缺口内角留 R1.5 "
        "与客户确认（未改刀路）。③ 用户定（12-24 晚）：**保留真空吸盘**，Φ5.5 孔按专家备选② **D4精光螺旋铣**（不用中心钻/"
        "钻头）**留 0.10 底膜 Z-9.90**，翻面一倒角破膜即贯穿；OP10 不用 502 粘胶。",
        "【工时口径】切削用时仅工步表时间列求和（程控切削）；装夹、去毛刺、首检、人工手攻无定额依据不计入，"
        "现场按实际上浮；首件试切按 6061 排屑/毛刺微调 S/F 与轮廓偏置量（粗 R4.1、精 R4.0）。",
    ],

    features=[
        dict(kind="cbore", x=-18.25, y=11.0, d=10.0, d2=5.5, tag="Φ10 沉孔深5.7 / Φ5.5 贯穿"),
        dict(kind="cbore", x=3.75, y=11.0, d=10.0, d2=5.5, tag="Φ10 沉孔深5.7 / Φ5.5 贯穿"),
        dict(kind="cbore", x=-18.25, y=-11.0, d=10.0, d2=5.5, tag="Φ10 沉孔深5.7 / Φ5.5 贯穿"),
        dict(kind="cbore", x=3.75, y=-11.0, d=10.0, d2=5.5, tag="Φ10 沉孔深5.7 / Φ5.5 贯穿"),
        # 端面 M5 孔顶视投影带（沿 Y 深 12.4：+Y 端 y 78.6..91；-Y 端 y -91..-78.6）
        dict(kind="rect", x0=-4.6, y0=78.6, x1=-0.4, y1=91.0, tag="+Y 端 M5 投影"),
        dict(kind="rect", x0=16.4, y0=78.6, x1=20.6, y1=91.0, tag="+Y 端 M5 投影"),
        dict(kind="rect", x0=-4.6, y0=-91.0, x1=-0.4, y1=-78.6, tag="-Y 端 M5 投影"),
        dict(kind="rect", x0=16.4, y0=-91.0, x1=20.6, y1=-78.6, tag="-Y 端 M5 投影"),
        dict(kind="side", x=-2.5, z=5.0, d=4.2, depth=12.4, face="+Y",
             tag="+Y 端面 M5-6H↧10 / Φ4.2↧12.4（人工手攻）"),
        dict(kind="side", x=18.5, z=5.0, d=4.2, depth=12.4, face="+Y",
             tag="+Y 端面 M5-6H↧10 / Φ4.2↧12.4（人工手攻）"),
        dict(kind="side", x=-2.5, z=5.0, d=4.2, depth=12.4, face="-Y",
             tag="-Y 端面 M5-6H↧10 / Φ4.2↧12.4（人工手攻）"),
        dict(kind="side", x=18.5, z=5.0, d=4.2, depth=12.4, face="-Y",
             tag="-Y 端面 M5-6H↧10 / Φ4.2↧12.4（人工手攻）"),
    ],

    cover=[
        ("cyl", "R2.75 z0.00..4.30", "cut", "mill55"),
        ("cyl", "R5.00 z4.30..10.00", "cut", "cbore_finish_d6"),
        ("other", "cone z2.90..7.10", "cut", "drill42_py"),
        ("other", "cyl_axis R2.10 z2.90..7.10", "cut", "drill42_py"),
        ("plane_z", "z0.00", "keep", "底面 = 真空吸盘基准面，不加工；外形精铣留 0.20 底膜、Φ5.5 留 0.10 底膜（翻面倒角破膜）"),
        ("plane_z", "z10.00", "cut", "face_d10"),
        ("plane_z", "z4.30", "cut", "cbore_finish_d6"),
    ],
)

# ================================================================ 工序
_POLY = _poly_clean(OUTLINE)

# ---- OP10：顶面（Φ10 沉孔面）朝上，真空吸盘（Φ5.5 留 0.10 膜，不漏真空）----
_face = _face_lines(L, W, 11, step=8.0)
_h55, _cbr, _cbf = [], [], []
for _cx, _cy in CB:
    _h55 += _mill_hole_lines(_cx, _cy)
    _cbr += _cbore_rough_lines(_cx, _cy, feed=1200, step_z=0.5)
    _cbf += _cbore_finish_lines(_cx, _cy, feed=800, overlap=0.15)
_pr = _profile_center_lines(_POLY, 4.1, [round(-0.6 * i, 2) for i in range(1, 16)] + [Z_ROUGH],
                            feed=3000, plunge=300, overlap=0.0, lead=12.0)
_pf = _profile_center_lines(_POLY, 4.0, [Z_FIN], feed=1500, plunge=300, overlap=0.15, lead=12.0)
_cham_i = _cham_circle(CB, CB_R, f=2000) + _cham_outer(_POLY, f=2000)
_zc = [round(-0.6 * i, 2) for i in range(1, 17)] + [Z_FIN]
_corner = _corner_clear_lines(1.0, _zc) + _corner_clear_lines(-1.0, _zc)

# ---- OP20 / OP30：端面 M5（装夹坐标 (-2.5,0)/(18.5,0)）----
_s5 = _canned_spot(M5, zt=-2.2, f=200, s=3000)
_d5 = _canned_drill(M5, zt=-M5_TIP, dia=M5_D, f=200, s=2500, q=3.0)
_c5 = _cham_circle(M5, M5_D / 2.0, f=2000)


def _end_ops(sf):
    """sf = "py"（OP20 +Y 端朝上）/ "my"（OP30 -Y 端朝上，翻面）。"""
    return [
        Op(key="spot_" + sf, tool=1, name="2×M5 底孔中心钻点孔（Φ6 中心钻 Z-2.2）",
           s=3000, f=200, cutter="Φ6 中心钻", holder="BT40 钻夹头",
           tag_en="D6 ZHONG XIN ZUAN 2 CHU Z-2.2", time=_ti(_s5),
           note="点孔 2 处 (-2.5,0)/(18.5,0)（图纸 X 22.5/43.5、厚中线），浅打点 Z-2.2，G81 G99",
           lines=_s5, stock="0.00/0.00"),
        Op(key="drill42_" + sf, tool=14, name="2×M5 底孔 Φ4.2 钻深 12.4（钻尖 Z-13.66）",
           s=2500, f=200, cutter="Φ4.2 合金钻头", holder="BT40 钻夹头",
           tag_en="D4.2 ZUAN SHEN 12.4 JIAN Z-13.66 Q3", time=_ti(_d5),
           note="M5-6H 底孔 Φ4.2：圆柱段深 12.4 + 118° 钻尖 1.26 → 钻尖 Z-13.66；G83 Q3 S2500/F200；"
                "螺纹深 10 在底孔内（人工手攻）",
           lines=_d5, stock="0.00/0.00"),
        Op(key="cham_" + sf, tool=18, name="2×M5 孔口倒角 C0.5（Φ6 倒角刀 90°）",
           s=7500, f=2000, cutter="Φ6 倒角刀 90°", holder="BT40 钻夹头",
           tag_en="D6 DAO JIAO PHI4.2 KOU C0.5", time=_ti(_c5),
           note="未注倒角 C0.5：刀尖 Z-0.5、刀心在孔口棱边 R2.1 走整圆（G2 I0 J-2.1 +0.15 重叠），"
                "下刀点在孔中心空处；切出孔口 Φ5.2×45°",
           lines=_c5, stock="0.00/0.00"),
        Op(key="tap_m5_" + sf, tool=23, name="2×M5-6H 深 10 攻丝（人工手攻）",
           s=300, f=50, cutter="M5-6H 丝锥（手攻）", holder="手用",
           tag_en="REN GONG TAP M5-6H SHEN 10", time=0.0,
           note="人工手攻 M5-6H 螺纹深 10（图纸 M5-6H ↧10，底孔 Φ4.2 深 12.4 已钻、孔口已倒 C0.5）；"
                "加切削油分次进刀排屑，攻后清牙",
           lines=["G0 X-2.5 Y0.", "G0 X18.5 Y0."], stock="0.00/0.00"),
    ]


SPEC.jobs = [
    NCJob(
        prog="O0010",
        title="OP10 顶面（沉孔面）朝上：面铣 + 4×Φ5.5 D4螺旋铣(留0.10膜) + Φ10 沉孔深 5.7 + 外形/倒角（吸盘）",
        setup="真空吸盘吸附底面（Φ5.5 螺旋铣至 Z-9.90 留 0.10 底膜不漏真空），X/Y 分中、Z 顶零（G54 direct，无宏无 G52）；顶面（Φ10 沉孔面）朝上",
        z0="Z0 = 顶面（STEP z=10）；板底 Z-10；外形留 0.20 底膜（Z-9.80）；Φ5.5 D4螺旋铣至 Z-9.90 留 0.10 底膜（翻面倒角破膜贯穿）",
        tag_en="OP10 TOP FACE UP / VACUUM CHUCK / X0Y0 CENTER / Z0 TOP",
        z0_en="Z0 = TOP FACE (STEP Z10); BOTTOM Z-10; PROFILE Z-9.80 FILM 0.20; D5.5 HELIX MILL D4 Z-9.90 FILM 0.10",
        offset=(0.0, 0.0),
        ops=[
            Op(key="face_d10", tool=11, name="顶面见光（D10-J 面铣去 1.0）",
               s=3500, f=1200, cutter=_mill_cutter(11), holder="BT40 弹簧夹头",
               tag_en="D10 FACE MILL Z0", time=_ti(_face),
               note="窄长件不用 FD63：D10-J 行距 8mm 走顶面见光（毛坯顶 +1.0 → Z0），"
                    "S3500/F1200；余量 0.20/0.00",
               lines=_face, stock="0.20/0.00"),
            Op(key="mill55", tool=5, name="4×Φ5.5 贯穿孔螺旋铣（D4精光 孔心R0.75，留 0.10 底膜）",
               s=4500, f=500, cutter=_mill_cutter(5), holder="BT40 弹簧夹头",
               tag_en="D4 HELIX MILL D5.5 Z-9.90 FILM 0.10", time=_ti(_h55),
               note="4×Φ5.5 孔不用钻头/中心钻：D4精光（r2.0）螺旋铣，刀心半径 R0.75（4+2×0.75=Φ5.5），"
                    "从 Z0.2 起每 0.5 一圈到 Z-9.90（**留 0.10 底膜不铣穿**，吸盘真空不漏），末圈底面平走整圆，S4500/F500；"
                    "翻面（背面）孔口倒角 C0.5 切掉膜边即贯穿（人工/后续翻面倒角），拆件去膜",
               lines=_h55, stock="0.00/0.10"),
            Op(key="cbore_rough_d6", tool=6, name="4×Φ10 沉孔粗铣（D6 螺旋 0.5/层 + 末圈底面整圆）",
               s=3800, f=1200, cutter=_mill_cutter(6), holder="BT40 钻夹头",
               tag_en="D6 CBORE ROUGH Z-5.65", time=_ti(_cbr),
               note="Φ10 沉孔深 5.70（R5.0）粗铣：D6 螺旋下刀（刀心 R1.95，0.5/层到 Z-5.65），"
                    "侧/底留 0.05；到 -5.65 后沿底面平走一整圈（G3 I-1.95）再抬刀（专家评审：末圈沿形状绕一圈）；孔心 Φ5.5 已由 D4 螺旋铣至 -9.90（留 0.10 膜）",
               lines=_cbr, stock="0.05/0.05"),
            Op(key="cbore_finish_d6", tool=7, name="4×Φ10 沉孔精修（D6 孔中心下刀，单层满深 +0.15 重叠）",
               s=4500, f=800, cutter=_mill_cutter(7), holder="BT40 钻夹头",
               tag_en="D6 CBORE FINISH Z-5.70", time=_ti(_cbf),
               note="沉孔精修：D6 在孔中心下刀（G1 Z-5.70，不贴壁插铣）→ G1 到半径 2.0（R5.0−3.0）→ "
                    "整圆 + 0.15 重叠 → 回中心抬刀，S4500/F800；孔底平面/侧壁（专家评审④）",
               lines=_cbf, stock="0.00/0.00"),
            Op(key="profile_rough_d8", tool=8, name="外形粗铣（D8开粗 刀心轨迹 R4.1，0.6/层到 Z-9.70 留 0.1）",
               s=7000, f=3000, cutter=_mill_cutter(8), holder="BT40 弹簧夹头",
               tag_en="D8 PROFILE ROUGH Z-9.70", time=_ti(_pr),
               note="外形轮廓（含 8 处 C1 折线）：**刀心轨迹直接预偏置 R4.1**（D8 半径 4.0 + 侧留 0.1，不用 G41/G40、"
                    "不靠机台 D 表；凸角 G2 圆弧、凹角求交、C1 短边回溯交会）0.6/层到 Z-9.70（底留 0.30），S7000/F3000；"
                    "起刀/退刀在毛坯外空处（X-41.1 Y-80），留 0.20 底膜不切穿（吸盘面）",
               lines=_pr, stock="0.10/0.30"),
            Op(key="profile_finish_d8", tool=9, name="外形精铣（D8精光 刀心轨迹 R4.0，单层 Z-9.80 留 0.20 膜）",
               s=9000, f=1500, cutter=_mill_cutter(9), holder="BT40 弹簧夹头",
               tag_en="D8 PROFILE FINISH Z-9.80", time=_ti(_pf),
               note="**刀心轨迹直接预偏置 R4.0**（D8 半径，无 G41/G40）单层满深 Z-9.80（留 0.20 底膜）+ 0.15 重叠，"
                    "S9000/F1500；凸角 G2 过渡、凹角求交；C1 倒角由轮廓折线带出",
               lines=_pf, stock="0.00/0.20"),
            Op(key="corner_clear_d3", tool=3, name="两缺口内角清根（D3-J 0.6/层到 Z-9.80）",
               s=8000, f=300, cutter=_mill_cutter(3), holder="BT40 弹簧夹头",
               tag_en="D3 CORNER CLEAR Z-9.80", time=_ti(_corner),
               note="两缺口内凹角（C1 斜边 + 肩端）：D8 半径 4.1 进不去，留 ≤1.0 竖条残料；"
                    "D3-J 刀心预偏置 1.5（0 间隙贴肩部/C1 斜边/壁）逐层 0.6 到 Z-9.80，"
                    "S8000/F300；刀心轨迹 (-23,82.5)→(-16.62,82.5)→(-16.5,82.62)→(-16.5,84.5)（下缺口镜像）",
               lines=_corner, stock="0.00/0.20"),
            Op(key="chamfer", tool=18, name="C0.5 倒角：顶面外轮廓顶边 + 4×Φ10 沉孔口（T18 D6 倒角刀）",
               s=7500, f=2000, cutter="Φ6 倒角刀 90°", holder="BT40 钻夹头",
               tag_en="D6 CHAMFER C0.5 OUTER + 4 CBORE", time=_ti(_cham_i),
               note="90° V 刀刀尖对零 Z-0.5：①4×Φ10 沉孔口刀心 R5.0 整圆（G2 +0.15 重叠，"
                    "下刀点在孔中心空处）；②外轮廓顶边刀心在棱边沿轮廓一圈（起刀在毛坯外，"
                    "闭合回起刀点后 0.15 重叠抬刀）；切出 C0.5×45°",
               lines=_cham_i, stock="0.00/0.00"),
        ],
    ),
    NCJob(
        prog="O0020",
        title="OP20 +Y 端面朝上：2×M5-6H 底孔 Φ4.2 钻深 12.4 + 孔口 C0.5 + 手攻 M5",
        setup="工件立起 182 高，平口钳夹 10 厚两大面（钳口垫铜皮，夹下部 ≥35mm）；+Y 端面朝上；"
              "G54 X/Y 分中、Z 顶零（direct）",
        z0="Z0 = +Y 端面（STEP y=91）；孔位 X=-2.5/18.5（图纸 X 22.5/43.5）、厚度居中 Y=0；"
           "Φ4.2 圆柱段深 12.4 + 钻尖 → Z-13.66",
        tag_en="OP20 PLUS-Y END UP / VISE 10 THK / X0Y0 CENTER / Z0 END FACE",
        z0_en="Z0 = PLUS-Y END FACE (STEP Y91); D4.2 FLAT 12.4 TIP Z-13.66; HOLES X-2.5/18.5 Y0",
        offset=(0.0, 0.0),
        ops=_end_ops("py"),
    ),
    NCJob(
        prog="O0030",
        title="OP30 -Y 端面朝上（翻面）：2×M5-6H 底孔 Φ4.2 钻深 12.4 + 孔口 C0.5 + 手攻 M5",
        setup="翻面：平口钳夹 10 厚两大面（同 OP20，垫铜皮），-Y 端面朝上；"
              "G54 X/Y 分中、Z 顶零（direct）",
        z0="Z0 = -Y 端面（STEP y=-91）；孔位 X=-2.5/18.5、厚度居中 Y=0；Φ4.2 圆柱段深 12.4 + 钻尖 → Z-13.66",
        tag_en="OP30 MINUS-Y END UP FLIP / VISE 10 THK / X0Y0 CENTER / Z0 END FACE",
        z0_en="Z0 = MINUS-Y END FACE (STEP Y-91); D4.2 FLAT 12.4 TIP Z-13.66; HOLES X-2.5/18.5 Y0",
        offset=(0.0, 0.0),
        ops=_end_ops("my"),
    ),
]

SPEC.gen_view = True          # 孔位图走 views._draw_generic_plate（cbore + rect + side）
SPEC.outline2d = OUTLINE      # 通用孔位图按 STEP 实际轮廓（含两缺口/8 处 C1）画外形


# ================================================================ 仿真配置
_STEP = os.environ.get(
    "CNC_STEP",
    "/Users/amos.zhang/Downloads/加工件/TMC1200-09M-A12-A 气缸固定板1.step")


def _xf10(x, y, z):
    """OP10：STEP (z 0..10, 顶=10) → 机加工 Z0 顶、向下为负。"""
    return (x, y, z - T)


def _xf20(x, y, z):
    """OP20：STEP → 装夹坐标（+Y 端面朝上）：X=x、Y=5−z、Z=y−91。"""
    return (x, 5.0 - z, y - 91.0)


def _xf30(x, y, z):
    """OP30：STEP → 装夹坐标（-Y 端面朝上，翻面）：X=x、Y=z−5、Z=−y−91。"""
    return (x, z - 5.0, -y - 91.0)


_T10 = dict(step=_STEP, xform=_xf10, fill=(-T, Z_FIN),      # 件外切到 Z-9.8 的 0.20 底膜
            fill_band=3.0,                                   # 只比零件轮廓外 3mm 带；带外空白角是废料
            allow_film=(-T, -9.89),                          # Φ5.5 螺旋铣留 0.10 底膜（-10..-9.9；翻面倒角破膜）
            tol=0.25, edge_allow=0.55)
_T20 = dict(step=_STEP, xform=_xf20, tol=0.25, edge_allow=0.55)
_T30 = dict(step=_STEP, xform=_xf30, tol=0.25, edge_allow=0.55)
# OP20/OP30 立装：毛坯 = OP10 已铣好轮廓的零件外形。方块毛坯里按列修正：
# 两缺口带（主体 Z -172..-10）+ C1 竖向倒角带（1mm 取中线；偏差 ≤0.5 由 edge_allow 覆盖）
_COLS = [(-25.0, -24.0, -T / 2, T / 2, -171.5, -10.5),
         (-24.0, -16.0, -T / 2, T / 2, -172.0, -10.0),
         (-16.0, -15.0, -T / 2, T / 2, -172.5, -9.5),
         (-15.0, -14.0, -T / 2, T / 2, -181.5, -0.5),
         (24.0, 25.0, -T / 2, T / 2, -181.5, -0.5)]

SPEC.sim = dict(
    grid=0.25,
    d_table=D_TABLE,
    floor_allow=0.5,                  # 外形/沉孔 0.2~0.1 膜 + Φ5.5 留 0.10 膜，均不切穿毛坯底 -10
    jobs={
        "O0010": dict(stock=(-BLANK[0] / 2, -BLANK[1] / 2, BLANK[0] / 2, BLANK[1] / 2,
                             -T, round(BLANK[2] - T, 2)), target=_T10),
        # OP20 立装：毛坯 = 零件外形（无孔）→ 钻 +Y 端 2 孔（位置/深度由 O0030 链式比对验）
        "O0020": dict(stock=(-L / 2, -T / 2, L / 2, T / 2, -W, 0.0), stock_cols=_COLS),
        # OP30 翻面：由 O0020 高度场翻转（X 同向、Y/Z 反向）后钻 -Y 端 2 孔，再与成品目标逐格比对
        "O0030": dict(stock=(-L / 2, -T / 2, L / 2, T / 2, -W, 0.0),
                      xfer=dict(flip_y=0.0, flip_z=W), target=_T30),
    },
)
