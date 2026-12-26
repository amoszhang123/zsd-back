# -*- coding: utf-8 -*-
"""TMC6000SDT-76M-C05-001-007-A 滑块安装板 —— 24 件连板（4 列 × 6 行）一次装夹。

依据：图纸 PDF（TMC6000SDT-76M-C05-001-007-A）+ 客户 STEP（FreeCAD 面枚举复核：
体积 51550.64 mm3，包围盒 71×101.5×9.5；坐标按图纸方向：u 沿 101.5、v 沿 71、w 厚度）。

零件几何（图纸坐标 u,v,w；w=9.5 顶面，w=0 底面）：
  - 外形：窄臂在左 u 0..44（v 14.5..56.5，宽 42），宽段在右 u 46..101.5（v 0..71）；
    C2 倒角 4 处（窄臂左端 2 + 台阶转宽段 2），R2 内圆角 2 处（(42,12.5)/(42,58.5)）。
  - 顶面通长槽 12 (0/+0.1) × 深 1.5（地板 v 29.5..41.5），槽口两边 C0.2。
  - 7×M4-6H 完全贯穿：Φ3.3 通孔 (61,11)(61,60)(6,35.5)(55,35.5)；
    4×M3-6H 完全贯穿：Φ2.5 (13.25,35.5)(38.25,35.5)(63.25,35.5)(88.25,35.5)（槽底穿 8 网壁）；
    6×Φ4.5 贯穿 + Ø8 沉孔深 4.6（顶面）：(6,18.25)(30.5,18.25)(55,18.25)(6,52.75)(30.5,52.75)(55,52.75)。
  - 侧面 4×M4-6H↧8（Φ3.3↧10.1 + Ø6×90° 锪口近端）：u=18.75 两壁 v=14.5/56.5、
    u=81.5 两壁 v=0/71，厚度中线 w=4.75；端面 u=101.5 处 3×M4-6H↧5（Φ3.3↧7.1）v=5.5/35.5/65.5。
    水平孔三轴一次装夹做不了：拆件后单件二次装夹，列人工行 side_m4。

排板：4 列 × 6 行，同向（长边沿 X），筋 12 齐边：板 442×486，毛坯厚 10（面铣 0.5 → 9.5）。
G54 板中心 X/Y 分中、Z 顶零；槽/外形切到 Z-9.30 留 0.20 底膜。
"""
import math
import os

from spec import Board, NCJob, Op

PL, PW, PT = 101.5, 71.0, 9.5
NCOL, NROW = 4, 6
GUT = 12.0
PITCH_X, PITCH_Y = PL + GUT, PW + GUT
BOARD_L = NCOL * PL + (NCOL - 1) * GUT          # 442
BOARD_W = NROW * PW + (NROW - 1) * GUT          # 486
SKIN_Z = -9.30            # 槽/外形底留 0.20 底膜（板底 -9.5）
CBORE_Z = -4.60           # Ø8 沉孔深 4.6
GROOVE_Z = -1.50          # 槽深 1.5
GROOVE_HW = 6.0           # 槽半宽（地板 12）
CHAM_Z = -0.20            # 槽口 C0.2


# ================================================================ 轮廓与偏置
# 图纸坐标（u=x 沿 101.5，v=y 沿 71），逆时针，材料在左。
OUTLINE_START = (0.0, 16.5)
OUTLINE = [
    ("L", (2.0, 14.5)),                              # 左端 C2
    ("L", (42.0, 14.5)),                             # 窄臂下边
    ("A", (42.0, 12.5), 2.0, True, (44.0, 12.5)),    # R2 内圆角（下）
    ("L", (44.0, 2.0)),                              # 台阶台肩
    ("L", (46.0, 0.0)),                              # C2（宽段左下）
    ("L", (101.5, 0.0)),                             # 宽段下边
    ("L", (101.5, 71.0)),                            # 右端
    ("L", (46.0, 71.0)),                             # 宽段上边
    ("L", (44.0, 69.0)),                             # C2（宽段左上）
    ("L", (44.0, 58.5)),                             # 台阶台肩（上）
    ("A", (42.0, 58.5), 2.0, True, (42.0, 56.5)),    # R2 内圆角（上）
    ("L", (2.0, 56.5)),                              # 窄臂上边
    ("L", (0.0, 54.5)),                              # 左端 C2
    ("L", (0.0, 16.5)),                              # 左端面（闭合）
]

# 粗铣外形拆两段开链，让开 R2 内圆角（Ø10 进不去 R2，硬走会过切成品）
# 端点取 44±(5.2) 之外：y=9.3 与 61.7 正好是 D10 刀边离臂边 0.2 的位置
CH_A_START = (44.0, 9.3)
CH_A = [("L", (44.0, 2.0)), ("L", (46.0, 0.0)), ("L", (101.5, 0.0)),
        ("L", (101.5, 71.0)), ("L", (46.0, 71.0)), ("L", (44.0, 69.0)),
        ("L", (44.0, 61.7))]
CH_B_START = (38.8, 56.5)
CH_B = [("L", (2.0, 56.5)), ("L", (0.0, 54.5)), ("L", (0.0, 16.5)),
        ("L", (2.0, 14.5)), ("L", (38.8, 14.5))]


def _unit(vx, vy):
    L = math.hypot(vx, vy)
    return vx / L, vy / L


def _seg_info(cur, seg, d):
    """返回 (offset_start, offset_end, t_in, t_out, arc)（局部坐标）。"""
    if seg[0] == "L":
        q = seg[1]
        tx, ty = _unit(q[0] - cur[0], q[1] - cur[1])
        nx, ny = ty, -tx                      # 右侧法向 = 轮廓外侧
        s = (cur[0] + nx * d, cur[1] + ny * d)
        e = (q[0] + nx * d, q[1] + ny * d)
        return s, e, (tx, ty), (tx, ty), None
    _, c, r, cw, q = seg
    u0 = _unit(cur[0] - c[0], cur[1] - c[1])
    u1 = _unit(q[0] - c[0], q[1] - c[1])
    r2 = r - d
    s = (c[0] + u0[0] * r2, c[1] + u0[1] * r2)
    e = (c[0] + u1[0] * r2, c[1] + u1[1] * r2)
    # 顺时针弧（cw=True）切线 (sin a, -cos a)
    sgn = -1.0 if cw else 1.0
    t0 = (u0[1] * sgn * 1.0, -u0[0] * sgn * 1.0)
    t1 = (u1[1] * sgn * 1.0, -u1[0] * sgn * 1.0)
    return s, e, t0, t1, (c, r2, cw)


def _offset_path(start, segs, d, closed):
    """轮廓等距偏置（直线偏 d、内圆角弧半径 r-d）；凸角处补 G3 圆角 r=d。

    返回 (起点, 命令表)；命令: ("L",x,y) / ("A",ccw,x,y,cx,cy)。
    """
    n = len(segs)
    cur = start
    infos = []
    for seg in segs:
        inf = _seg_info(cur, seg, d)
        infos.append(inf)
        cur = seg[1] if seg[0] == "L" else seg[4]
    p0 = infos[0][0]
    cmds = []
    pos = p0
    for i in range(n):
        s, e, t_in, t_out, arc = infos[i]
        # 到本段起点
        if abs(pos[0] - s[0]) > 1e-6 or abs(pos[1] - s[1]) > 1e-6:
            cmds.append(("L", s[0], s[1]))
            pos = s
        if arc is None:
            cmds.append(("L", e[0], e[1]))
            pos = e
        else:
            c, r2, cw = arc
            if r2 > 1e-6:
                cmds.append(("A", not cw, e[0], e[1], c[0], c[1]))
                pos = e
            # r2 == 0：退化成点（Ø4 过 R2 圆心），不前进一步
        # 与下一段的夹角
        if i + 1 < n:
            nxt = infos[i + 1]
            if closed or i + 1 < n:
                vtx = None
                if segs[i][0] == "L":
                    vtx = segs[i][1]
                else:
                    vtx = segs[i][4]
                cross = t_out[0] * nxt[2][1] - t_out[1] * nxt[2][0]
                if cross > 1e-7:
                    cmds.append(("A", True, nxt[0][0], nxt[0][1], vtx[0], vtx[1]))
                    pos = nxt[0]
        elif closed:
            # 闭合顶点：最后一段终点 → 第一段偏置起点
            vtx = start
            cross = t_out[0] * infos[0][2][1] - t_out[1] * infos[0][2][0]
            if cross > 1e-7:
                cmds.append(("A", True, infos[0][0][0], infos[0][0][1],
                             vtx[0], vtx[1]))
                pos = infos[0][0]
    return p0, cmds


def _offset_loop(segs, start, d):
    """闭轮廓偏置，把闭合弧后的落点接回起点（若有微差补 G1）。"""
    p0, cmds = _offset_path(start, segs, d, True)
    return p0, cmds


def _sample_contour(start, segs, n_arc=10):
    """外形采样折线（画图用）。"""
    pts = [start]
    cur = start
    for seg in segs:
        if seg[0] == "L":
            cur = seg[1]
            pts.append(cur)
        else:
            _, c, r, cw, q = seg
            a0 = math.atan2(cur[1] - c[1], cur[0] - c[0])
            a1 = math.atan2(q[1] - c[1], q[0] - c[0])
            if cw:
                while a1 > a0:
                    a1 -= 2 * math.pi
            else:
                while a1 < a0:
                    a1 += 2 * math.pi
            for k in range(1, n_arc + 1):
                a = a0 + (a1 - a0) * k / n_arc
                pts.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
            cur = q
    return pts


# ================================================================ 孔位（局部）
M3_HOLES = [(13.25, 35.5), (38.25, 35.5), (63.25, 35.5), (88.25, 35.5)]
M4_HOLES = [(61.0, 11.0), (61.0, 60.0), (6.0, 35.5), (55.0, 35.5)]
D45_HOLES = [(6.0, 18.25), (30.5, 18.25), (55.0, 18.25),
             (6.0, 52.75), (30.5, 52.75), (55.0, 52.75)]
CB_HOLES = D45_HOLES
SPOT_HOLES = M4_HOLES + M3_HOLES + D45_HOLES


def _origins():
    """件原点（左下角）列表，按行（Y 从小到大）再列。"""
    out = []
    for j in range(NROW):
        oy = -BOARD_W / 2.0 + j * PITCH_Y
        for i in range(NCOL):
            ox = -BOARD_L / 2.0 + i * PITCH_X
            out.append((ox, oy))
    return out


def _n(v, p=3):
    s = ("%." + str(p) + "f") % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _xy(x, y):
    return "X%s Y%s" % (_n(x), _n(y))


# ================================================================ 刀路
def _face_lines():
    L = []
    ys = [-211.5 + k * 52.875 for k in range(9)]
    for k, y in enumerate(ys):
        # 刀心 X 走到板边外 1mm（±222）：面铣刀 D63 半径 31.5 → 四角不漏铣
        x0, x1 = (-222.0, 222.0) if k % 2 == 0 else (222.0, -222.0)
        L += ["G0 " + _xy(x0, y), "G0 Z2.", "G1 Z0. F300.",
              "G1 X%s F1500." % _n(x1), "G0 Z2."]
    return L


def _groove_lines():
    L = []
    for ox, oy in _origins():
        yc = oy + 35.5
        # D10 两刀：中心 ±1.02 → 槽宽 12.04（图纸 12 +0.1/0，取中值）
        for dy in (-1.02, 1.02):
            y = yc + dy
            L += ["G0 " + _xy(ox - 6.0, y), "G0 Z1.", "G1 Z%s F300." % _n(GROOVE_Z),
                  "G1 X%s F1800." % _n(ox + PL + 6.0), "G0 Z5."]
    return L


def _cham_groove_lines():
    L = []
    for ox, oy in _origins():
        for ey in (oy + 29.5, oy + 41.5):
            L += ["G0 " + _xy(ox - 6.0, ey), "G0 Z1.",
                  "G1 Z%s F300." % _n(CHAM_Z),
                  "G1 X%s F2000." % _n(ox + PL + 6.0), "G0 Z5."]
    return L


def _holes_all(pts):
    H = []
    for ox, oy in _origins():
        for px, py in pts:
            H.append((ox + px, oy + py))
    return H


def _spot_lines():
    H = _holes_all(SPOT_HOLES)
    L = ["G0 " + _xy(H[0][0], H[0][1]), "G0 Z5.",
         "G98 G81 %s Z-2.5 R2. F200." % _xy(H[0][0], H[0][1])]
    for x, y in H[1:]:
        L.append(_xy(x, y))
    L.append("G80")
    return L


def _drill_lines(pts, q, z=-10.9):
    H = _holes_all(pts)
    L = ["G0 " + _xy(H[0][0], H[0][1]), "G0 Z5.",
         "G98 G83 %s Z%s R2. Q%s F200." % (_xy(H[0][0], H[0][1]), _n(z), _n(q))]
    for x, y in H[1:]:
        L.append(_xy(x, y))
    L.append("G80")
    return L


def _cbore_lines():
    L = []
    for ox, oy in _origins():
        for px, py in CB_HOLES:
            x, y = ox + px, oy + py
            L += ["G0 " + _xy(x, y), "G0 Z1.",
                  "G1 Z%s F120." % _n(CBORE_Z), "G0 Z5."]
    return L


def _emit_cmds(cmds, ox, oy, z=None, feed=None):
    """把局部偏置命令转成板坐标 NC 行（G1/G2/G3）。

    feed 给定时第一行带 F（后续模态沿用）；z 给定时第一行同时带 Z。
    """
    out = []
    cx, cy = 0.0, 0.0
    first = True
    for cmd in cmds:
        if cmd[0] == "L":
            nx, ny = ox + cmd[1], oy + cmd[2]
            tail = ""
            if first and z is not None:
                tail += " Z%s" % _n(z)
            if first and feed:
                tail += " F%d." % int(feed)
            out.append(("G1 %s" % _xy(nx, ny)) + tail)
            cx, cy = nx, ny
        else:
            _, ccw, ex, ey, acx, acy = cmd
            gx, gy = ox + ex, oy + ey
            gcx, gcy = ox + acx, oy + acy
            tail = " F%d." % int(feed) if (first and feed) else ""
            out.append("%s %s I%s J%s%s" % ("G3" if ccw else "G2",
                                            _xy(gx, gy), _n(gcx - cx), _n(gcy - cy), tail))
            cx, cy = gx, gy
        first = False
    return out


def _rough_outline_lines2(pa, ca, pb, cb):
    L = []
    for ox, oy in _origins():
        for z in (-3.1, -6.2, -9.3):
            for (sp, cmds) in ((pa, ca), (pb, cb)):
                sx, sy = ox + sp[0], oy + sp[1]
                L += ["G0 Z5.", "G0 " + _xy(sx, sy), "G0 Z1.",
                      "G1 Z%s F300." % _n(z)]
                L += _emit_cmds(cmds, ox, oy, feed=2200)
        L.append("G0 Z5.")
    return L


def _finish_outline_lines():
    L = []
    p0, cmds = _offset_loop(OUTLINE, OUTLINE_START, 2.0)
    for ox, oy in _origins():
        sx, sy = ox + p0[0], oy + p0[1]
        L += ["G0 " + _xy(sx, sy), "G0 Z1."]
        for z in (-3.1, -6.2, -9.3):
            L += ["G1 Z%s F250." % _n(z)]
            L += _emit_cmds(cmds, ox, oy, feed=1100)
        L.append("G0 Z5.")
    return L


# 槽/外形等：单步工时估算（min）
def _est_time(lines, rapid=12000.0):
    import re
    x = y = z = 0.0
    t = 0.0
    last_f = 1000.0
    for raw in lines:
        b = raw.strip()
        if not b or b.startswith("("):
            continue
        if "G81" in b or "G83" in b:
            continue
        if b.startswith("G80"):
            continue
        mx = re.search(r"X(-?[\d.]+)", b)
        my = re.search(r"Y(-?[\d.]+)", b)
        mz = re.search(r"Z(-?[\d.]+)", b)
        mf = re.search(r"F([\d.]+)", b)
        if mf and not b.startswith("G0"):
            last_f = float(mf.group(1))
        nx = float(mx.group(1)) if mx else x
        ny = float(my.group(1)) if my else y
        nz = float(mz.group(1)) if mz else z
        if b.startswith("G0"):
            t += (math.hypot(nx - x, ny - y) + abs(nz - z)) / rapid
        elif b.startswith(("G1", "G2", "G3")):
            f = float(mf.group(1)) if mf else last_f
            if b.startswith("G1"):
                d = math.hypot(nx - x, ny - y) + abs(nz - z)
            else:
                mi = re.search(r"I(-?[\d.]+)", b)
                mj = re.search(r"J(-?[\d.]+)", b)
                ii = float(mi.group(1)) if mi else 0.0
                jj = float(mj.group(1)) if mj else 0.0
                cx, cy = x + ii, y + jj
                r = math.hypot(ii, jj)
                a1 = math.atan2(y - cy, x - cx)
                a2 = math.atan2(ny - cy, nx - cx)
                if b.startswith("G3"):
                    sw = (a2 - a1) % (2 * math.pi)
                else:
                    sw = -((a1 - a2) % (2 * math.pi))
                if abs(sw) < 1e-9:
                    sw = 2 * math.pi
                d = r * abs(sw) + abs(nz - z)
            if f <= 0:
                f = 1000.0
            t += d / f
        x, y, z = nx, ny, nz
    return t


def _mk_ops():
    ops = []
    lf = _face_lines()
    ops.append(Op(key="face", tool=24, name="面铣顶面 Z0（去 0.5）",
                  s=5500, f=1500, lines=lf, time=round(_est_time(lf), 1),
                  cutter="FD63 面铣刀 D63", stock="0.00/0.00",
                  tag_en="MIAN XI DING MIAN Z0"))
    l2 = _groove_lines()
    ops.append(Op(key="groove", tool=10, name="铣槽 12×1.5（24 件通长）",
                  s=6000, f=1800, lines=l2, time=round(_est_time(l2), 1),
                  cutter="D10-C 平底铣刀 Φ10", stock="0.00/0.00",
                  tag_en="XI CAO 12X1.5"))
    l3 = _cham_groove_lines()
    ops.append(Op(key="cham_groove", tool=18, name="槽口倒角 C0.2（两边）",
                  s=7500, f=2000, lines=l3, time=round(_est_time(l3), 1),
                  cutter="倒角刀 D6 90°", stock="0.00/0.00",
                  tag_en="DAO JIAO CAO KOU C0.2"))
    ls = _spot_lines()
    t_spot = len(_holes_all(SPOT_HOLES)) * (2.5 / 200.0 + 0.012)
    ops.append(Op(key="spot", tool=1, name="中心钻点孔 14 处/件",
                  s=3000, f=200, lines=ls, time=round(t_spot, 1),
                  cutter="中心钻 D6", stock="0.00/0.00",
                  tag_en="ZHONG XIN ZUAN 14 CHU"))
    l5 = _drill_lines(M3_HOLES, 3.0, z=-10.6)   # Φ2.5 刀尖：圆柱底 -9.85 穿 9.5 板
    t5 = len(_holes_all(M3_HOLES)) * (8.6 / 200.0 + 0.02)
    ops.append(Op(key="drill_m3", tool=2, name="钻 Φ2.5（M3 底孔）4 处/件",
                  s=3300, f=200, lines=l5, time=round(t5, 1),
                  cutter="Φ2.5 钻头", stock="0.00/0.00",
                  tag_en="ZUAN D2.5 M3 4 CHU"))
    l6 = _drill_lines(M4_HOLES, 3.0, z=-10.9)   # Φ3.3 刀尖：圆柱底 -9.91
    t6 = len(_holes_all(M4_HOLES)) * (10.0 / 200.0 + 0.02)
    ops.append(Op(key="drill_m4", tool=3, name="钻 Φ3.3（M4 底孔）4 处/件",
                  s=2800, f=200, lines=l6, time=round(t6, 1),
                  cutter="Φ3.3 钻头", stock="0.00/0.00",
                  tag_en="ZUAN D3.3 M4 4 CHU"))
    l7 = _drill_lines(D45_HOLES, 3.0, z=-11.2)  # Φ4.5 刀尖：圆柱底 -9.85
    t7 = len(_holes_all(D45_HOLES)) * (10.0 / 200.0 + 0.02)
    ops.append(Op(key="drill45", tool=4, name="钻 Φ4.5 通孔 6 处/件",
                  s=2200, f=200, lines=l7, time=round(t7, 1),
                  cutter="Φ4.5 钻头", stock="0.00/0.00",
                  tag_en="ZUAN D4.5 6 CHU"))
    l8 = _cbore_lines()
    ops.append(Op(key="cbore", tool=9, name="铣 Φ8 沉孔 深 4.6（6 处/件）",
                  s=6000, f=180, lines=l8, time=round(_est_time(l8), 1),
                  cutter="D8-J 平底铣刀 Φ8", stock="0.00/0.00",
                  tag_en="XI D8 CHEN KONG 4.6"))
    pa, ca = _offset_path(CH_A_START, CH_A, 5.2, False)
    pb, cb = _offset_path(CH_B_START, CH_B, 5.2, False)
    l9 = _rough_outline_lines2(pa, ca, pb, cb)
    ops.append(Op(key="rough_outline", tool=10, name="粗铣外形（留 0.2，分 3 层）",
                  s=6500, f=2200, lines=l9, time=round(_est_time(l9), 1),
                  cutter="D10-C 平底铣刀 Φ10", stock="0.20/0.20",
                  tag_en="CU XI WAI XING LIU 0.2"))
    l10 = _finish_outline_lines()
    ops.append(Op(key="finish_outline", tool=5, name="精铣外形至 Z-9.30（留 0.2 底膜）",
                  s=8000, f=1100, lines=l10, time=round(_est_time(l10), 1),
                  cutter="D4-J 平底铣刀 Φ4", stock="0.00/0.00",
                  tag_en="JING XI WAI XING Z-9.3"))
    ops.append(Op(key="tap_m3", tool=21, name="M3 攻丝 4 处/件（人工）",
                  s=400, f=500, lines=["G0 X-210. Y-207.5 ; REN GONG M3"],
                  time=0.0, cutter="手用 M3 丝锥（M3 P0.5）", holder="手用",
                  note="96 处（4/件，槽底穿 8 网壁）；拆件后手攻，程序已裁段",
                  tag_en="REN GONG M3 TAP"))
    ops.append(Op(key="tap_m4", tool=22, name="M4 攻丝 4 处/件（人工）",
                  s=400, f=500, lines=["G0 X-210. Y-207.5 ; REN GONG M4"],
                  time=0.0, cutter="手用 M4 丝锥（M4 P0.7）", holder="手用",
                  note="96 处（4/件：2 通 9.5 + 2 槽底通 8）；拆件后手攻，程序已裁段",
                  tag_en="REN GONG M4 TAP"))
    ops.append(Op(key="side_m4", tool=23, name="侧面/端面 M4 钻攻（人工，拆件后）",
                  s=400, f=500, lines=["G0 X-210. Y-207.5 ; REN GONG SIDE M4"],
                  time=0.0, cutter="手用 M4 丝锥 + Φ3.3 钻 + Ø6 锪钻", holder="手用",
                  note="每件 7 处：侧壁 4×M4↧8（Φ3.3↧10.1+Ø6×90° 锪口）+ 端面 3×M4↧5（Φ3.3↧7.1）；一次装夹做不了侧面",
                  tag_en="REN GONG CE MIAN M4"))
    return ops


OPS = _mk_ops()

# ================================================================ 孔位图数据
_PTS = _sample_contour(OUTLINE_START, OUTLINE)
_CIRCLES = []
for (px, py) in CB_HOLES:
    _CIRCLES.append((px, py, 4.0))
    _CIRCLES.append((px, py, 2.25))
for (px, py) in M4_HOLES:
    _CIRCLES.append((px, py, 1.65))
for (px, py) in M3_HOLES:
    _CIRCLES.append((px, py, 1.25))
PANEL_VIEW = {
    "outline": _PTS,
    "circles": _CIRCLES,
    "rects": [(0.0, 29.5, 101.5, 41.5)],
    "title": "TMC6000SDT-76M-C05-001-007-A 滑块安装板 — 孔位图（4×6 连板）",
    "subtitle": "整板 442×486×9.5（毛坯厚 10，面铣 0.5）　G54 X/Y 分中（板中心 0,0）　Z 顶零　一次装夹",
    "detail_lines": [
        "外形：窄臂 u0~44（v14.5~56.5）+ 宽段 u46~101.5（v0~71）",
        "C2 倒角 4 处；R2 内圆角 2 处 (42,12.5)/(42,58.5) 由 D4 精铣成形",
        "顶面通长槽 12(0/+0.1)×1.5：v29.5~41.5，槽口两边 C0.2",
        "4×M4 通孔 Φ3.3：(61,11)(61,60)(6,35.5)(55,35.5)",
        "4×M3 通孔 Φ2.5（槽底）：v35.5，u13.25/38.25/63.25/88.25",
        "6×Ø4.5 通孔 + Ø8 沉孔深 4.6：(u6/30.5/55, v18.25/52.75)",
        "窄臂 4 个 Ø8 沉孔破外壁 0.25（与外形自然形成）",
        "侧面 4×M4↧8 + 端面 3×M4↧5：拆件后单件二次装夹",
        "M3/M4 攻丝全部人工手攻（拆件后）",
    ],
    "notes": [
        "① 排板：4 列 × 6 行 = 24 件同向（长边沿 X）；板 442×486，单件 101.5×71，筋 12 齐边（边距 0）",
        "② 节距：X 113.5（101.5+12）/ Y 83（71+12）；列原点 X −221/−107.5/6/119.5，行原点 Y −243/−160/−77/6/89/172",
        "③ 全程序 G54：X/Y 分中（板中心）、Z 顶零；槽/外形切至 Z-9.30 留 0.20 底膜，拆件后去膜去毛刺",
        "④ M3/M4 螺纹人工手攻；侧面/端面 M4 水平孔拆件后二次装夹钻攻；比例见页脚，A4 100% 打印",
        "⑤ 几何基准：客户 STEP（OpenCASCADE 51550.64 mm3）；孔位/外形已按 STEP 面全集核对",
    ],
}

# ================================================================ 仿真目标（STEP→单件）
def _sim_part(x, y, z):
    """客户 STEP → 单件 NC 坐标（u,v,w→Z 顶零，板底 Z=-9.5）。"""
    return (50.75 - y, 35.5 + x, z - 4.75)


_SIM_TARGET = dict(
    step=os.path.expanduser(
        "~/Downloads/加工件-铝件A/TMC6000SDT-76M-C05-001-007-A 滑块安装板.step"),
    xform=_sim_part,
    copies=lambda: _origins(),
    fill=(-PT, -PT + 0.2),          # 件外轮廓 3mm 带内切到底膜（0.2 底膜）
    fill_band=3.0,                  # 带外是废料框（不切），不比对
    tol=0.30,
)


SPEC = Board(
    name="TMC6000SDT-76M-C05-001-007-A",
    title="滑块安装板（24 件连板 4×6）",
    L=BOARD_L, W=BOARD_W, T=PT, corner=0.0,
    blank=(BOARD_L, BOARD_W, 10.0), material="6061",
    mode="panel",
    panel={"part_l": PL, "part_w": PW,
           "nx": NCOL, "ny": NROW, "pitch_x": PITCH_X, "pitch_y": PITCH_Y},
    panel_view=PANEL_VIEW,
    sim=dict(
        grid=0.5,
        floor_allow=2.0,                 # 通孔刀尖钻到板底 -9.5 以下 1.1~1.7（入牺牲底板）
        jobs={"O0010": dict(
            stock=(-BOARD_L / 2, -BOARD_W / 2, BOARD_L / 2, BOARD_W / 2, -PT, 10.0 - PT),
            target=_SIM_TARGET,
        )},
    ),
    volume_ref=24 * 51550.64,
    jobs=[NCJob(
        prog="O0010",
        title="OP10 连板 4×6 一次装夹",
        setup="整板底面满贴高粘双面胶于可牺牲底板；G54 X/Y 分中、Z 顶零",
        z0="板顶面 Z0，底面 Z-9.5",
        ops=OPS,
        offset=(0.0, 0.0),
        tag_en="24-UP PANEL 4X6 442X486X9.5 G54 X/Y CENTER Z TOP",
        z0_en="BOARD TOP Z0, BOTTOM Z-9.5; G54 X0 Y0 = BOARD CENTER",
    )],
    coord="G54",
    offset_via="direct",
    manual=("tap_m3", "tap_m4", "side_m4"),
    conflicts=[
        "侧面 4×M4↧8（u18.75 壁 v14.5/56.5、u81.5 壁 v0/71，厚中线 w4.75；Φ3.3↧10.1+Ø6×90°锪口）"
        "+ 端面 3×M4↧5（u101.5，v5.5/35.5/65.5，Φ3.3↧7.1）不含在本程序：一次装夹顶面朝上，"
        "三轴做不了水平孔；拆件后单件二次装夹钻攻（已列人工行 side_m4）",
        "6×Ø8 沉孔中窄臂 4 处（v18.25/52.75）按 STEP 破外壁 0.25：由 Ø8 沉孔与外形铣自然形成，不许补焊/打磨",
        "窄臂两处 R2 内圆角：Ø10 粗铣让开该角（分两段开链），精铣用 D4-J（Φ4）过圆角中心成形 R2",
        "毛坯 442×486×10（面铣去 0.5 到 Z0）；槽/外形切到 Z-9.30 留 0.20 底膜，拆件后去膜去毛刺",
        "4×M4 通孔中 2 处位于槽底 (6,35.5)/(55,35.5)：从槽底钻穿 8mm 网壁；M3 4 处同样钻穿网壁",
        "M3/M4 螺纹全部人工手攻（默认口径）；槽口两侧 C0.2 由倒角刀成型，其余未注棱边拆件后倒钝去毛刺",
        "毛坯厚度 10 为按 2 面余量假设（面铣去 0.5 到 Z0）；来料若已定厚 9.5 则取消面铣或改面铣见光",
    ],
)
