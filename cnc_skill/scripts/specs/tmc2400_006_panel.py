# -*- coding: utf-8 -*-
"""TMC2400-A02-006-A-V2.0 惰轮固定板 —— 24 件连板（6 列 × 4 行）单次装夹程序

排版（与厂内标准加工单 300×128×15 一致，X/Y 分中、Z 顶零）：
    整板 300 × 128 × 15；单件 40 × 23 × 15，24 件同向；
    X 列中心：-130 / -78 / -26 / 26 / 78 / 130（列距 52，筋 12）
    Y 行中心：-52.5 / -17.5 / 17.5 / 52.5（行距 35，筋 12）
    边距 0：最外列/最外行与板边齐平（6×40+5×12=300，4×23+3×12=128）
    G54 X/Y 分中（板中心 = 0,0），Z 顶零（板顶面 Z0、底面 Z-15）；不使用 G52/宏偏置。

单件坐标系（局部，左下角 0,0，顶面 Z0）：
    外形 40×23，四角 C3；凸台 X0~12 × Y0~23 高到 Z0（四角 C3），台阶面 Z-7；
    2× 腰形槽 4.5×17.5 中心 (26,6)/(26,17)，从台阶面 Z-7 贯穿到底（留 0.2 底膜 Z-14.8）；
    M8 底孔 Φ6.8 中心 (6,11.5)，贯穿 15；倒角 C0.5：凸台顶边/孔口/台阶外沿（槽口人工去毛刺）。

工序按厂内标准单 11 个机加工步 + 1 个人工攻丝行：
    1 FD63 T24 面铣 Z0.00
    2 中心钻 D6 T1 点孔 24 处 Z-2.00
    3 ZT6.8 钻 M8 底孔 24 处 贯穿 Z-17.5 刀尖（圆柱底 -15.46 穿 15 板入底板 0.46；标准单写 Z-14.00 留膜）
    4 D10-C T10 粗铣台阶面 + 外形通道（留 0.2 侧 / 0.15 底；最深 Z-14.01）
    5 D4-C T4 粗铣 48 条槽（分层到 Z-14.80，留 0.2 底膜）
    6 D8-J T9 精铣台阶面 Z-7.00 + 凸台侧壁
    7 D4-J T5 精铣 48 条槽（轮廓刀心 R0.25，到 Z-14.80 留 0.2 底膜）
    8 D8-J T9 精铣外轮廓至 Z-14.01（留底）
    9 倒角 D6 T18 C0.5（凸台顶边 Z-0.5 / M8 孔口 / 台阶外沿 Z-7.5）
   10 D10-C T10 清底粗铣至 Z-14.60
   11 D8-J T9 精铣外轮廓至 Z-14.80（留 0.20 底膜保持整板连接）
   12 人工 M8 攻丝 24 处（拆件后手攻；程序裁段留 REN GONG 标记）

说明：标准单没有端面 2×M4 工序；连板一次装夹无法做端面孔，本程序只出板面加工，
拆件后的端面 M4 另处理（确认项）。
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from spec import Board, NCJob, Op

# ---------------------------------------------------------------- 几何常量
PART_L, PART_W, PART_T = 40.0, 23.0, 15.0
NCOL, NROW = 6, 4
PITCH_X, PITCH_Y = 52.0, 35.0
BOARD_L = NCOL * PART_L + (NCOL - 1) * (PITCH_X - PART_L)   # 300
BOARD_W = NROW * PART_W + (NROW - 1) * (PITCH_Y - PART_W)   # 128

STEP_Z = -7.0
BOT_Z = -15.0
SKIN_Z = -14.80          # 槽/外形留 0.20 底部连接层
ROUGH_FLOOR_Z = -14.01   # 粗/半精最深（留 0.99 底）
FLOOR2_Z = -14.60        # D10 二次清底（留 0.40）

# 局部轮廓（逆时针，四角 C3 直倒角）
BASE_PTS = [(3.0, 0.0), (37.0, 0.0), (40.0, 3.0), (40.0, 20.0),
            (37.0, 23.0), (3.0, 23.0), (0.0, 20.0), (0.0, 3.0)]
BOSS_PTS = [(3.0, 0.0), (9.0, 0.0), (12.0, 3.0), (12.0, 20.0),
            (9.0, 23.0), (3.0, 23.0), (0.0, 20.0), (0.0, 3.0)]
SLOTS = [(26.0, 6.0), (26.0, 17.0)]
M8_LOCAL = (6.0, 11.5)
M8_R = 3.4

COLS = [-125.0 + 2.5 * 0 + i * PITCH_X for i in range(NCOL)]  # 占位，下面重算
COLS = [-(BOARD_L / 2.0) + PART_L / 2.0 + i * PITCH_X for i in range(NCOL)]   # -130..130
ROWS = [-(BOARD_W / 2.0) + PART_W / 2.0 + j * PITCH_Y for j in range(NROW)]   # -52.5..52.5


def _origins():
    for cy in ROWS:
        for cx in COLS:
            yield cx - PART_L / 2.0, cy - PART_W / 2.0


def _n(v, d=3):
    s = ("%." + str(d) + "f") % v
    if "." in s:
        s = s.rstrip("0")
    if s.endswith("."):
        return s
    return s + "." if "." not in s else s


def _xy(x, y):
    return "X%s Y%s" % (_n(x), _n(y))


def _offset_poly(pts, d):
    """凸多边形（CCW）向外等距 d 的偏移多边形（直线交点法，用于刀心轨迹）。"""
    n = len(pts)
    lines = []
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy)
        ux, uy = dx / L, dy / L
        nx, ny = uy, -ux          # CCW 外侧 = 右法向
        lines.append(((x1 + nx * d, y1 + ny * d), (ux, uy)))
    out = []
    for i in range(n):
        p1, d1 = lines[i - 1]
        p2, d2 = lines[i]
        cr = d1[0] * d2[1] - d1[1] * d2[0]
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / cr
        out.append((p1[0] + t * d1[0], p1[1] + t * d1[1]))
    return out


def _loop_g(pts, x0, y0):
    return [(x0 + x, y0 + y) for x, y in pts]


def _emit_loop_z(L, pts, z, feed, plunge_f=300.0, first_z_line=True):
    """在已给的全局多边形 pts 上，从当前安全高度扎到 z 走一圈回起点再抬刀。"""
    x, y = pts[0]
    L.append("G0 " + _xy(x, y))
    L.append("G0 Z2.")
    L.append("G1 Z%s F%d." % (_n(z, 2), int(plunge_f)))
    for (px, py) in list(pts[1:]) + [pts[0]]:
        L.append("G1 %s F%d." % (_xy(px, py), int(feed)))
    L.append("G0 Z5.")


def _emit_raster_z(L, x0, y0, z, xa, xb, ys, feed):
    L.append("G0 " + _xy(x0 + xa, y0 + ys[0]))
    L.append("G0 Z2.")
    L.append("G1 Z%s F300." % _n(z, 2))
    for k, yv in enumerate(ys):
        tx = xb if k % 2 == 0 else xa
        L.append("G1 %s F%d." % (_xy(x0 + tx, y0 + yv), int(feed)))
        if k < len(ys) - 1:
            L.append("G1 %s F%d." % (_xy(x0 + tx, y0 + ys[k + 1]), int(feed)))
    L.append("G0 Z5.")


# ================================================================ 工序正文
def _face_lines():
    L = []
    for k, yy in enumerate((-42.0, 0.0, 42.0)):
        xa, xb = (-166.0, 166.0) if k % 2 == 0 else (166.0, -166.0)
        L += ["G0 " + _xy(xa, yy), "G0 Z2.", "G1 Z0. F300.",
              "G1 X%s F1500." % _n(xb), "G0 Z2."]
    return L


def _holes_g():
    return [(x0 + M8_LOCAL[0], y0 + M8_LOCAL[1]) for x0, y0 in _origins()]


def _spot_lines():
    H = _holes_g()
    L = ["G0 " + _xy(H[0][0], H[0][1]), "G0 Z5.",
         "G98 G81 %s Z-2. R2. F200." % _xy(H[0][0], H[0][1])]
    for x, y in H[1:]:
        L.append(_xy(x, y))
    L += ["G80", "G0 Z5."]
    return L


def _drill_lines():
    H = _holes_g()
    L = ["G0 " + _xy(H[0][0], H[0][1]), "G0 Z5.",
         "G98 G83 %s Z-17.5 R2. Q4. F200." % _xy(H[0][0], H[0][1])]
    for x, y in H[1:]:
        L.append(_xy(x, y))
    L += ["G80", "G0 Z5."]
    return L


def _rough_step_out_lines():
    L = []
    base_off = _offset_poly(BASE_PTS, 5.2)
    boss_off = _offset_poly(BOSS_PTS, 5.2)
    z_all = [-2.0, -4.0, -6.0, -6.85, -8.0, -10.0, -12.0, ROUGH_FLOOR_Z]
    z_top = [-2.0, -4.0, -6.0, -6.85]
    rows = [4.0, 11.5, 19.0]
    for x0, y0 in _origins():
        bg = _loop_g(base_off, x0, y0)
        gg = _loop_g(boss_off, x0, y0)
        for z in z_all:
            _emit_loop_z(L, bg, z, 3500)
            if z in z_top:
                _emit_loop_z(L, gg, z, 3500)
                _emit_raster_z(L, x0, y0, z, 17.2, 44.0, rows, 3500)
    return L


def _rough_slot_lines():
    L = []
    zs = [-8.6, -10.2, -11.8, -13.4, SKIN_Z]
    for x0, y0 in _origins():
        for slx, sly in SLOTS:
            cy = y0 + sly
            xl, xr = x0 + 19.25, x0 + 32.75
            L += ["G0 " + _xy(xl, cy), "G0 Z-6.5"]
            for k, z in enumerate(zs):
                L.append("G1 Z%s F200." % _n(z, 2))
                L.append("G1 X%s F2000." % _n(xr))
                if k == len(zs) - 1:
                    L.append("G0 Z5.")
                else:
                    L += ["G0 Z-6.5", "G0 X%s" % _n(xl)]
    return L


def _finish_step_lines():
    L = []
    boss_off = _offset_poly(BOSS_PTS, 4.0)
    rows = [4.0, 11.5, 19.0]
    for x0, y0 in _origins():
        gg = _loop_g(boss_off, x0, y0)
        _emit_loop_z(L, gg, STEP_Z, 1500)
        _emit_raster_z(L, x0, y0, STEP_Z, 16.5, 44.0, rows, 1500)
    return L


def _finish_slot_lines():
    L = []
    for x0, y0 in _origins():
        for slx, sly in SLOTS:
            cy = y0 + sly
            xl = x0 + 19.25
            xa = x0 + 19.5
            xb = x0 + 32.5
            L += ["G0 " + _xy(xa, cy),
                  "G0 Z-14.0",
                  "G1 Z%s F300." % _n(SKIN_Z, 2),
                  "G1 %s F1000." % _xy(xl, cy),
                  "G3 %s I0.25 J0. F1000." % _xy(xa, cy - 0.25),
                  "G1 %s F1000." % _xy(xb, cy - 0.25),
                  "G3 %s I0. J0.25 F1000." % _xy(xb, cy + 0.25),
                  "G1 %s F1000." % _xy(xa, cy + 0.25),
                  "G3 %s I0. J-0.25 F1000." % _xy(xl, cy),
                  "G0 Z5."]
    return L


def _finish_outline_lines():
    L = []
    off = _offset_poly(BASE_PTS, 4.0)
    for x0, y0 in _origins():
        _emit_loop_z(L, _loop_g(off, x0, y0), ROUGH_FLOOR_Z, 1500)
    return L


def _chamfer_lines():
    L = []
    c = 0.5
    rc = M8_R - c
    for x0, y0 in _origins():
        # 1) M8 孔口 C0.5（Z-0.5，刀心圆 r-c）
        hx, hy = x0 + M8_LOCAL[0], y0 + M8_LOCAL[1]
        L += ["G0 " + _xy(hx - rc, hy), "G0 Z3.",
              "G1 Z-0.5 F300.",
              "G3 %s I%s J0. F2000." % (_xy(hx - rc, hy), _n(rc)),
              "G0 Z3."]
        # 2) 凸台顶边一圈（沿轮廓，Z-0.5）
        L += ["G0 " + _xy(x0 - 6.0, y0), "G0 Z2.", "G1 Z-0.5 F300.",
              "G1 %s F2000." % _xy(x0 + BOSS_PTS[0][0], y0 + BOSS_PTS[0][1])]
        for px, py in list(BOSS_PTS[1:]) + [BOSS_PTS[0]]:
            L.append("G1 %s F2000." % _xy(x0 + px, y0 + py))
        L += ["G1 %s F2000." % _xy(x0 + 3.0, y0 - 5.0), "G0 Z5."]
        # 3) 台阶外沿（底板顶边）C0.5：Z-7.5，从 (9,0) 沿外形到 (9,23)
        L += ["G0 " + _xy(x0 + 9.0, y0 - 4.0), "G0 Z-6.5",
              "G1 Z-7.5 F300.", "G1 %s F2000." % _xy(x0 + 9.0, y0)]
        for px, py in [(37.0, 0.0), (40.0, 3.0), (40.0, 20.0),
                       (37.0, 23.0), (9.0, 23.0)]:
            L.append("G1 %s F2000." % _xy(x0 + px, y0 + py))
        L += ["G1 %s F2000." % _xy(x0 + 9.0, y0 + 27.0), "G0 Z5."]
    return L


def _rough_floor_lines():
    L = []
    off = _offset_poly(BASE_PTS, 5.2)
    for x0, y0 in _origins():
        pts = _loop_g(off, x0, y0)
        L += ["G0 " + _xy(pts[0][0], pts[0][1]), "G0 Z-13.5",
              "G1 Z%s F300." % _n(FLOOR2_Z, 2)]
        for px, py in list(pts[1:]) + [pts[0]]:
            L.append("G1 %s F3000." % _xy(px, py))
        L.append("G0 Z5.")
    return L


def _finish_cut_lines():
    L = []
    off = _offset_poly(BASE_PTS, 4.0)
    for x0, y0 in _origins():
        pts = _loop_g(off, x0, y0)
        L += ["G0 " + _xy(pts[0][0], pts[0][1]), "G0 Z-14.0",
              "G1 Z%s F300." % _n(SKIN_Z, 2)]
        for px, py in list(pts[1:]) + [pts[0]]:
            L.append("G1 %s F1500." % _xy(px, py))
        L.append("G0 Z5.")
    return L


# ================================================================ 工时估算
def _est_time(lines, rapid=12000.0, drill_min=None):
    """按 NC 路径长度 / 进给估算程控切削时间（min）。无依据的装夹/毛刺不计。"""
    x = y = z = 0.0
    t = 0.0
    has_cycle = False
    for raw in lines:
        b = raw.strip()
        if not b or b.startswith("("):
            continue
        if "G81" in b or "G83" in b or "G73" in b:
            has_cycle = True
            continue
        if "G80" in b:
            continues = False
            continue
        # 取坐标
        import re
        mx = re.search(r"X(-?[\d.]+)", b)
        my = re.search(r"Y(-?[\d.]+)", b)
        mz = re.search(r"Z(-?[\d.]+)", b)
        mf = re.search(r"F([\d.]+)", b)
        nx = float(mx.group(1)) if mx else x
        ny = float(my.group(1)) if my else y
        nz = float(mz.group(1)) if mz else z
        if b.startswith("G0") or "G0 " in b:
            d = math.hypot(nx - x, ny - y) + abs(nz - z)
            t += d / rapid
        elif b.startswith("G1") or b.startswith("G2") or b.startswith("G3"):
            f = float(mf.group(1)) if mf else 1000.0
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
            t += d / f
        x, y, z = nx, ny, nz
    if has_cycle and drill_min is not None:
        t += drill_min
    return t


def _mk_ops():
    ops = []
    lf = _face_lines()
    ops.append(Op(key="face", tool=24, name="面铣顶面 Z0",
                  s=5500, f=1500, lines=lf,
                  time=round(_est_time(lf), 1),
                  cutter="FD63 面铣刀 D63", stock="0.00/0.00", tag_en="MIAN XI D63 Z0"))
    ls = _spot_lines()
    t_spot = len(_holes_g()) * (2.0 / 200.0 + 0.01)
    ops.append(Op(key="spot", tool=1, name="中心钻点孔 24 处",
                  s=3000, f=200, lines=ls,
                  time=round(t_spot, 1),
                  cutter="中心钻 D6", stock="0.00/0.00", tag_en="ZHONG XIN ZUAN D6 24 CHU"))
    ld = _drill_lines()
    t_drill = len(_holes_g()) * (17.5 / 200.0 + 0.01)
    ops.append(Op(key="drill68", tool=17, name="钻 M8 底孔 Φ6.8 贯穿 24 处",
                  s=1300, f=200, lines=ld,
                  time=round(t_drill, 1),
                  cutter="ZT6.8 钻头 Φ6.8", stock="0.00/0.00", tag_en="ZUAN D6.8 TONG 24 CHU"))
    l4 = _rough_step_out_lines()
    ops.append(Op(key="rough_step_out", tool=10, name="粗铣台阶面+外形通道（留0.2）",
                  s=6500, f=3500, lines=l4,
                  time=round(_est_time(l4), 1),
                  cutter="D10-C 平底铣刀 Φ10", stock="0.20/0.15", tag_en="CU XI TAI JIE + WAI XING"))
    l5 = _rough_slot_lines()
    ops.append(Op(key="rough_slot", tool=4, name="粗铣 2×腰形槽 48 条",
                  s=8000, f=2000, lines=l5,
                  time=round(_est_time(l5), 1),
                  cutter="D4-C 平底铣刀 Φ4", stock="0.25/0.00", tag_en="CU XI CAO 48 TIAO"))
    l6 = _finish_step_lines()
    ops.append(Op(key="finish_step", tool=9, name="精铣台阶面 Z-7 + 凸台",
                  s=7500, f=1500, lines=l6,
                  time=round(_est_time(l6), 1),
                  cutter="D8-J 平底铣刀 Φ8", stock="0.00/0.00", tag_en="JING XI TAI JIE Z-7"))
    l7 = _finish_slot_lines()
    ops.append(Op(key="finish_slot", tool=5, name="精铣 2×腰形槽 48 条",
                  s=8000, f=1000, lines=l7,
                  time=round(_est_time(l7), 1),
                  cutter="D4-J 平底铣刀 Φ4", stock="0.00/0.00", tag_en="JING XI CAO 48 TIAO"))
    l8 = _finish_outline_lines()
    ops.append(Op(key="finish_outline", tool=9, name="精铣外形至 Z-14.01",
                  s=9000, f=1500, lines=l8,
                  time=round(_est_time(l8), 1),
                  cutter="D8-J 平底铣刀 Φ8", stock="0.00/0.79", tag_en="JING XI WAI XING Z-14.01"))
    l9 = _chamfer_lines()
    ops.append(Op(key="chamfer", tool=18, name="倒角 C0.5（顶边+孔口+台阶沿）",
                  s=7500, f=2000, lines=l9,
                  time=round(_est_time(l9), 1),
                  cutter="倒角刀 D6 90°", stock="0.00/0.00", tag_en="DAO JIAO D6 C0.5"))
    l10 = _rough_floor_lines()
    ops.append(Op(key="rough_floor", tool=10, name="清底粗铣至 Z-14.60",
                  s=6500, f=3000, lines=l10,
                  time=round(_est_time(l10), 1),
                  cutter="D10-C 平底铣刀 Φ10", stock="0.20/0.20", tag_en="QING DI CU XI Z-14.6"))
    l11 = _finish_cut_lines()
    ops.append(Op(key="finish_cut", tool=9, name="精铣外形至 Z-14.80（留0.2膜）",
                  s=9000, f=1500, lines=l11,
                  time=round(_est_time(l11), 1),
                  cutter="D8-J 平底铣刀 Φ8", stock="0.00/0.00", tag_en="JING XI WAI XING Z-14.8"))
    ops.append(Op(key="tap_m8", tool=23, name="M8 攻丝（人工 24 处）",
                  s=400, f=500, lines=["G0 " + _xy(-144.0, -52.5) + " ; REN GONG M8"],
                  time=0.0, cutter="手用 M8 丝锥（M8 P1.25）",
                  holder="手用",
                  note="24 处通孔手攻；拆件后攻，程序已裁段", tag_en="REN GONG M8 TAP 24"))
    return ops


OPS = _mk_ops()

SPEC = Board(
    name="TMC2400-A02-006-A-V2.0",
    title="惰轮固定板（24 件连板 6×4）",
    L=BOARD_L, W=BOARD_W, T=PART_T, corner=0.0,
    blank=(BOARD_L, BOARD_W, PART_T),
    material="6061",
    mode="panel",
    panel={"part_l": PART_L, "part_w": PART_W,
           "nx": NCOL, "ny": NROW, "pitch_x": PITCH_X, "pitch_y": PITCH_Y},
    volume_ref=24 * 7146.4,       # 单件客户 STEP OpenCASCADE 7146.4 × 24
    jobs=[NCJob(
        prog="O0010",
        title="OP10 连板 6×4 一次装夹",
        setup="整板底面满贴高粘双面胶于可牺牲底板；G54 X/Y 分中、Z 顶零",
        z0="板顶面 Z0，底面 Z-15",
        ops=OPS,
        offset=(0.0, 0.0),
        tag_en="24-UP PANEL 6X4 300X128X15  G54 X/Y CENTER Z TOP",
        z0_en="BOARD TOP Z0, BOTTOM Z-15; G54 X0 Y0 = BOARD CENTER",
    )],
    coord="G54",
    offset_via="direct",
    manual=("tap_m8",),
    conflicts=[
        "标准单 24 连板无端面 2×M4 工序；本程序仅板面加工，拆件后 48 处端面 M4 需另做（确认项）",
        "标准单 ZT6.8 刀号写 24（与 FD63 面铣重号），本单按现场刀库改 T17（空位/常备）",
        "标准单 ZT6.8 标 Z-14.00（15 板厚留 1mm 膜）；本单按通孔钻至刀尖 Z-17.5（118° 钻尖 2.04，圆柱底 -15.46 穿板 0.46），便于手攻 M8",
        "标准单倒角 D6 标 Z-8.20；本单按 90° 刀尖对零：凸台顶边/孔口 Z-0.5、台阶外沿 Z-7.5",
        "槽与外形切至 Z-14.80 留 0.20 底膜，拆件后需去膜/去毛刺；槽口倒角人工修",
    ],
)
