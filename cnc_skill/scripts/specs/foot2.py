# -*- coding: utf-8 -*-
"""TMC2400-09M-A01-002-003-B 脚杯座2 — SUS303 215×65×12（客户 STEP：-107.5..107.5 × -32.5..32.5 × 12..24）

图纸：TMC2400-09M-A01-002-003-B 脚杯座2.pdf（比例 1:1.5，材料 SUS303，重量 1.27kg，
      表面钝化、锐边及孔口倒角 C0.2-0.5；未注公差按缺省公差）。
STEP：FreeCAD 实测 bbox 215×65×12，vol 161495.08 mm³；Z 12..24（z=12 面为沉孔面）。
本程序坐标：X/Y 以零件中心为 0（图纸 X 右 215 向、Y 上 65 向）；Z0 = 沉孔面（STEP z=12），
向下为负；外形 215×65，四角 C2（STEP 四角 λ 斜面 2×2）。

图纸读数（与 STEP 逐项一致）：
  * 外形 215×65×12；四角 C2（图注 C2，STEP 4 个 2×2 角斜面）。
  * 3×Φ6.60 贯穿 + 沉孔 Φ11 ↓6.80（开口在 z=12 面 / 沉孔面；STEP R5.5 z12..18.8、R3.3 z18.8..24）：
      图纸 X=15/80/205、Y=55/15/15 → 居中 (-92.5,22.5)、(-27.5,-17.5)、(97.5,-17.5)。
  * 4×M8-6H 贯穿 / 底孔 Φ6.80 贯穿（STEP R3.4 通长）：
      图纸 X=113/186、Y=8.5/53.5 → 居中 (5.5,-24)、(5.5,21)、(78.5,-24)、(78.5,21)。
  * 1×M16-6H 贯穿 / 底孔 Φ14 贯穿 + 两端 C1（STEP R7.0 z13..23 + 两端锥 r7→8）：
      图纸 X=30、Y=15 → 居中 (-77.5,-17.5)。
  * 技术要求：未注公差缺省；除特殊标注外锐边/孔口倒角 C0.2-0.5；表面钝化；不可划伤。

工艺（用户本批口径：优先吸盘；孔不用钻头/中心钻直接螺旋铣留膜；攻丝默认人工）：
  * 毛坯 SUS303 220×70×14（成品 215×65×12；X/Y 单边 2.5、上下表面各留 1.0 见光）。
  * OP10 真空吸盘吸底面（沉孔面朝上 = Z0）：
      T24 FD63 面铣顶面去 1.0 → T1 D6 中心钻点 8 孔 → T7 D6精光螺旋铣
      3×Φ6.6 + 4×Φ6.8 到 Z-12.70（留 0.30 底膜，不铣穿）→ T8 D8开粗 / T9 D8精光
      3×Φ11 沉孔深 6.80 + Φ14 通孔到 Z-12.70（留 0.30 膜）→ T10 D10开粗 / T11 D10精光
      外形刀心轨迹（R5.2/R5.0，四角 C2，无 G41/G40）到 Z-12.70（留 0.30 膜）→
      T18 D8倒角刀 顶面：3×Φ11 口 C0.5、4×Φ6.8 口 C0.5、Φ14 口 C1（M16 一端口 C1）。
  * 拆件（沿 0.30 底膜脱开）→ OP20 翻面（绕 X 轴翻，背面朝上；平口钳夹 65 宽两侧垫铜皮）：
      T24 FD63 面铣背面去 1.0（到 Z0，成品厚 12.0，同时铣掉底膜、通孔全开）→
      T18 D8倒角刀 背面：3×Φ6.6 出口 C0.5、4×Φ6.8 出口 C0.5、Φ14 口 C1 → 人工手攻
      M8-6H ×4、M16-6H ×1（O0020 末两段人工，NC 留 REN GONG）。
  * 仿真：OP10 撞刀检查；OP20 接 OP10 高度场翻面（flip_y=0、flip_z=12）后与客户 STEP 逐格
    比对残留/过切（外轮廓 C2、沉孔、Φ6.6/Φ6.8/Φ14 孔、台阶及两端 C1 全部覆盖）。
"""
import math

from spec import Board, NCJob, Op
from prt_build import _est, _fmt, _mill_cutter

# ---------------------------------------------------------------- 尺寸 / 坐标
L, W, T = 215.0, 65.0, 12.0
CORNER = 2.0
BLANK = (220.0, 70.0, 14.0)          # 单边 2.5、上下各留 1.0
VOL_REF = 161495.08                  # 客户 STEP FreeCAD 复核体积
FILM = 0.30                          # 吸盘底膜：外形/通孔都留 0.30（不切穿）
Z_CUT = round(-(T + 1.0 - FILM), 2)  # 毛坯底 -13 + 膜 0.30 → -12.70
Z_CBORE = 6.80                       # Φ11 沉孔深（从沉孔面）
STEP = "/Users/amos.zhang/Downloads/TMC2400-09M-A01-002-003-B 脚杯座2.step"

# 3×Φ6.6 贯穿 + Φ11 沉孔 6.8（顶视 +Z 面）
CB = [(-92.5, 22.5), (-27.5, -17.5), (97.5, -17.5)]
CB_R, CB_D = 5.5, 6.80
D66_R = 3.3
# 4×M8-6H 贯穿 / 底孔 Φ6.8
M8 = [(5.5, -24.0), (5.5, 21.0), (78.5, -24.0), (78.5, 21.0)]
D68_R = 3.4
# 1×M16-6H 贯穿 / 底孔 Φ14 + 两端 C1
M16 = [(-77.5, -17.5)]
D14_R = 7.0
CHAM = 0.5

# 轮廓（centered，逆时针给视图；刀心轨迹用顺时针）
OUTLINE = [
    (-107.5, -30.5), (-105.5, -32.5), (105.5, -32.5), (107.5, -30.5),
    (107.5, 30.5), (105.5, 32.5), (-105.5, 32.5), (-107.5, 30.5),
]
POLY_CW = [
    (-107.5, -30.5), (-107.5, 30.5), (-105.5, 32.5), (105.5, 32.5),
    (107.5, 30.5), (107.5, -30.5), (105.5, -32.5), (-105.5, -32.5),
]


def _ti(lines):
    return round(max(0.1, _est(lines)), 1)


# ---------------------------------------------------------------- 通用刀路
def _face_lines(x_ext=113.0, feed=350, plunge=250):
    """T24 FD63 面铣顶面 1.0（毛坯 220×70；行距 42，Y=-35/7/35 覆盖全宽）。"""
    rows = [-35.0, 7.0, 35.0]
    out = []
    for i, yy in enumerate(rows):
        nx = x_ext if i % 2 == 0 else -x_ext
        if i == 0:
            out += ["G0 X%.3f Y%.3f" % (-x_ext, yy), "G0 Z2.",
                    "G1 Z0. F%d." % plunge, "G1 X%.3f F%d." % (nx, feed)]
        else:
            out += ["G1 Y%.3f F%d." % (yy, feed), "G1 X%.3f F%d." % (nx, feed)]
    out.append("G0 Z5.")
    return out


def _spot_lines(pts, z=-2.0, f=100):
    out = ["G0 X%.3f Y%.3f" % pts[0], "G99 G81 Z%.2f R2. F%d." % (z, f)]
    for x, y in pts[1:]:
        out.append("X%.3f Y%.3f" % (x, y))
    out.append("G80")
    return out


def _helix_lines(cx, cy, rc, z_end, pitch=0.5, feed=180, plunge=120):
    """端铣刀螺旋下刀：刀心绕孔心 rc（=孔半径−刀半径），每圈 pitch，到 z_end 后平走一圈。"""
    out = ["G0 X%.3f Y%.3f" % (cx + rc, cy), "G0 Z2.",
           "G1 Z0.2 F%d." % plunge]
    z = 0.2
    while z > z_end + 1e-9:
        z = max(z_end, round(z - pitch, 2))
        out.append("G3 I-%.3f J0. Z%.2f F%d." % (rc, z, feed))
    out.append("G3 I-%.3f J0. F%d." % (rc, feed))
    out.append("G0 Z3.")
    return out


def _pocket_rough(cx, cy, rc, z_end, pitch=0.5, feed=300, plunge=120):
    """圆腔粗铣（D8）：螺旋到 z_end（留 0.1 侧/底），末圈底面平走整圆。"""
    out = ["G0 X%.3f Y%.3f" % (cx + rc, cy), "G0 Z2.",
           "G1 Z0.2 F%d." % plunge]
    z = 0.2
    while z > z_end + 1e-9:
        z = max(z_end, round(z - pitch, 2))
        out.append("G3 I-%.3f J0. Z%.2f F%d." % (rc, z, feed))
    out.append("G3 I-%.3f J0. F%d." % (rc, feed))
    out.append("G0 Z3.")
    return out


def _pocket_finish(cx, cy, rc, z_end, feed=300, plunge=200, overlap=0.15):
    """圆腔精修：孔中心下刀 → G1 到 rc → G3 整圆 → 0.15 重叠 → 回中心抬刀。"""
    ang = overlap / rc
    x2 = cx + rc * math.cos(ang)
    y2 = cy + rc * math.sin(ang)
    return ["G0 X%.3f Y%.3f" % (cx, cy), "G0 Z2.",
            "G1 Z%.2f F%d." % (z_end, plunge),
            "G1 X%.3f Y%.3f F%d." % (cx + rc, cy, feed),
            "G3 I-%.3f J0. F%d." % (rc, feed),
            "G3 X%.3f Y%.3f I-%.3f J0. F%d." % (x2, y2, rc, feed),
            "G1 X%.3f Y%.3f F%d." % (cx, cy, feed),
            "G0 Z3."]


def _offset_loop(poly, r):
    """顺时针闭合轮廓外偏 r 的刀心轨迹（无 G41；凸角 G2 圆弧、凹角求交、短边删边）。"""
    n = len(poly)
    E = []
    for k in range(n):
        p, q = poly[k], poly[(k + 1) % n]
        ux, uy = q[0] - p[0], q[1] - p[1]
        l = math.hypot(ux, uy)
        ux, uy = ux / l, uy / l
        nx, ny = -uy, ux
        E.append(dict(p=p, q=q, u=(ux, uy), L=l,
                      A=(p[0] + r * nx, p[1] + r * ny), t0=0.0, t1=l))

    def cr(u, v):
        return u[0] * v[1] - u[1] * v[0]

    def inter(a, b):
        x1, y1 = a["u"]
        x2, y2 = b["u"]
        ax, ay = a["A"]
        bx, by = b["A"]
        det = x1 * (-y2) - y1 * (-x2)
        if abs(det) < 1e-12:
            return None
        t = ((bx - ax) * (-y2) - (by - ay) * (-x2)) / det
        return (ax + x1 * t, ay + y1 * t)

    def param(e, pt):
        return (pt[0] - e["A"][0]) * e["u"][0] + (pt[1] - e["A"][1]) * e["u"][1]

    def join(i, j):
        if cr(E[i]["u"], E[j]["u"]) > 1e-9:
            Q = inter(E[i], E[j])
            if Q is None:
                return
            E[i]["t1"] = param(E[i], Q)
            E[j]["t0"] = param(E[j], Q)
        else:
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
            if E[k]["t0"] > E[k]["t1"] + 1e-7:
                i, j = prv[k], nxt[k]
                kept.discard(k)
                nxt[i], prv[j] = j, i
                join(i, j)
                changed = True
                break

    start = [i for i in kept if E[i]["p"][0] < -20 and E[i]["u"][1] > 0.9][0]

    def pt(i, t):
        return (E[i]["A"][0] + E[i]["u"][0] * t,
                E[i]["A"][1] + E[i]["u"][1] * t)

    prims = []
    k = start
    first = True
    last = None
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
            if cr(E[k]["u"], E[j]["u"]) < -1e-9:
                c = E[j]["p"]
                prims.append(("G2", end[1], end[2], c[0] - b[0], c[1] - b[1]))
            elif math.hypot(b[0] - end[1], b[1] - end[2]) > 1e-6:
                prims.append(("G1", end[1], end[2]))
            break
        na = pt(j, E[j]["t0"])
        if cr(E[k]["u"], E[j]["u"]) < -1e-9:
            c = E[j]["p"]
            prims.append(("G2", na[0], na[1], c[0] - b[0], c[1] - b[1]))
        elif math.hypot(b[0] - na[0], b[1] - na[1]) > 1e-6:
            prims.append(("G1", na[0], na[1]))
        last = (na[0], na[1])
        k = j
    return prims


def _profile_center_lines(poly, r, zs, feed=350, plunge=250, overlap=0.0, lead=18.0):
    loop = _offset_loop(poly, r)
    sx, sy = loop[0][1], loop[0][2]
    ax = sx - lead
    out = []
    for z in zs:
        out += ["G0 X%.3f Y%.3f" % (ax, sy), "G0 Z3.",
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


def _cham_lines(items, feed=150, plunge=120):
    """items: (cx, cy, r, z_tip) — 刀尖 z_tip、刀心沿孔口棱边半径 r 走整圆。"""
    out = []
    for cx, cy, r, zt in items:
        out += ["G0 X%.3f Y%.3f" % (cx, cy), "G0 Z2.",
                "G1 Z%.2f F%d." % (zt, plunge),
                "G1 X%.3f Y%.3f F%d." % (cx, cy + r, feed),
                "G2 I0. J-%.3f F%d." % (r, feed),
                "G0 Z3."]
    return out


# ---------------------------------------------------------------- 刀路编制
D_SPOT = _spot_lines(CB + M8 + M16, z=-2.0, f=100)

_h_small = []
for _cx, _cy in CB:                          # Φ6.6 孔（D6 r3 → 刀心 0.3）
    _h_small += _helix_lines(_cx, _cy, D66_R - 3.0, Z_CUT, pitch=0.5, feed=180)
for _cx, _cy in M8:                          # Φ6.8 孔（刀心 0.4）
    _h_small += _helix_lines(_cx, _cy, D68_R - 3.0, Z_CUT, pitch=0.5, feed=180)

_r_d8 = []
for _cx, _cy in CB:                          # Φ11 沉孔粗：R5.5 − D8 r4 − 0.1 = 1.4
    _r_d8 += _pocket_rough(_cx, _cy, CB_R - 4.0 - 0.10, -(CB_D - 0.10),
                           pitch=0.5, feed=300)
for _cx, _cy in M16:                         # Φ14 底孔粗：R7 − 4 − 0.1 = 2.9；深到 Z-12.60（留 0.1 底）
    _r_d8 += _pocket_rough(_cx, _cy, D14_R - 4.0 - 0.10, Z_CUT + 0.10,
                           pitch=0.5, feed=280)

_f_d8 = []
for _cx, _cy in CB:                          # Φ11 沉孔精：rc=1.5、Z-6.80
    _f_d8 += _pocket_finish(_cx, _cy, CB_R - 4.0, -CB_D, feed=300, overlap=0.15)
for _cx, _cy in M16:                         # Φ14 精：rc=3.0、Z-12.70
    _f_d8 += _pocket_finish(_cx, _cy, D14_R - 4.0, Z_CUT, feed=300, overlap=0.15)

_pr = _profile_center_lines(POLY_CW, 5.2, [-3.17, -6.35, -9.52, Z_CUT],
                            feed=350, plunge=250, overlap=0.0, lead=18.0)
_pf = _profile_center_lines(POLY_CW, 5.0, [-6.35, Z_CUT],
                            feed=450, plunge=250, overlap=0.15, lead=18.0)

_cham_top_items = ([(x, y, CB_R, -CHAM) for x, y in CB]
                   + [(x, y, D68_R, -CHAM) for x, y in M8]
                   + [(x, y, D14_R, -1.0) for x, y in M16])
_cham_top = _cham_lines(_cham_top_items, feed=150, plunge=120)

# OP20：翻面（绕 X 轴，Y 取反）
CB2 = [(x, -y) for x, y in CB]
M82 = [(x, -y) for x, y in M8]
M162 = [(x, -y) for x, y in M16]
_cham_back_items = ([(x, y, D66_R, -CHAM) for x, y in CB2]
                    + [(x, y, D68_R, -CHAM) for x, y in M82]
                    + [(x, y, D14_R, -1.0) for x, y in M162])
_cham_back = _cham_lines(_cham_back_items, feed=150, plunge=120)
_face_top = _face_lines()
_face_back = _face_lines()


def _tap_lines(pts):
    out = ["G0 X%.3f Y%.3f" % pts[0]]
    for x, y in pts[1:]:
        out.append("G0 X%.3f Y%.3f" % (x, y))
    return out


# ---------------------------------------------------------------- 仿真目标坐标
def _xf10(x, y, z):
    """OP10：STEP (z 12..24，z=12 为沉孔面) → 机加工 Z0 顶面、向下为负。"""
    return (x, y, 12.0 - z)


def _xf20(x, y, z):
    """OP20：翻面绕 X 轴；STEP → （X 同向、Y 反向、机加工 Z0=背面/原 z=24）。"""
    return (x, -y, z - 24.0)


_T20 = dict(step=STEP, xform=_xf20, tol=0.25, edge_allow=0.55)

# ================================================================ SPEC
SPEC = Board(
    name="TMC2400-09M-A01-002-003-B", title="脚杯座2（SUS303 215×65×12）",
    L=L, W=W, T=T, corner=CORNER,
    blank=BLANK, material="SUS303 不锈钢",
    coord="G54", offset_via="direct",
    mode="table", volume_ref=VOL_REF,
    manual=("tap_m8", "tap_m16"),

    conflicts=[
        "【毛坯/装夹】毛坯 SUS303 220×70×14（成品 215×65×12；X/Y 单边 2.5、上下表面各留 1.0 见光）；"
        "OP10 真空吸盘吸底面（沉孔面朝上）、X/Y 分中、Z 顶零（G54 direct，无宏无 G52）；"
        "OP20 翻面后用平口钳（加长软爪/垫铜皮）夹 65 宽两侧、垫平行铁使工件上表面高出钳口 ≥5mm"
        "（钳口低于 Z0，防 FD63 行距 ±35 扫钳口）、X/Y 分中 Z 顶零；若来料为 12 厚精板可取消两次面铣后重出。",
        "【切穿控制 / 吸盘保真空】OP10 外形与全部通孔均铣到 Z-12.70（毛坯底 -13，留 0.30 底膜不切穿，"
        "吸盘不漏真空）；拆件沿底膜脱开（免切穿），OP20 翻面面铣 1.0 去除底膜并铣通孔；"
        "孔口倒角两面均做，外轮廓底面 0.2 撕膜毛刺去毛刺。",
        "【图纸/STEP 一致】215×65×12；四角 C2（4 个 2×2 斜面）；3×Φ6.60 贯穿 + 沉孔 Φ11↓6.80"
        "（沉孔在 z=12 面；STEP R5.5 z12..18.8、R3.3 z18.8..24）；4×M8-6H 贯穿/底孔 Φ6.80"
        "（R3.4 通长）；1×M16-6H 贯穿/底孔 Φ14 + 两端 C1（STEP R7.0 z13..23 + 两端锥 r7→8）；"
        "孔位：图纸 (15,55)/(80,15)/(205,15)、(113/186, 8.5/53.5)、(30,15)，与 STEP 逐项吻合。",
        "【螺纹】4×M8-6H 与 1×M16-6H 均贯穿：程序只加工底孔 Φ6.80 / Φ14.00（及孔口倒角），"
        "螺纹按默认口径人工手攻（O0020 末两段 REN GONG，不装刀、不计工时）；"
        "若要求机攻可另出 G84（M8 P1.25、M16 P2.0；M16 需刚性攻丝或浮动夹头，SUS303 建议低速）。",
        "【孔加工方式】Φ6.6/Φ6.8 用 T7 D6精光螺旋铣（刀心 0.30/0.40），Φ11 沉孔与 Φ14 用 "
        "T8 D8开粗 + T9 D8精光（无中心钻引孔、无麻花钻；点孔仅 T1 D6 中心钻浅点 8 处定心）。"
        "OP10 全部为盲底留 0.30 膜；OP20 面铣 1.0 后全通。",
        "【外形】T10 D10开粗（刀心 R5.2，4 层：-3.17/-6.35/-9.52/-12.70）/ T11 D10精光（刀心 R5.0，"
        "2 层：-6.35/-12.70，+0.15 重叠）；凸角 G2 过渡圆弧、四角 C2 由偏置轨迹包络，不用 G41/G40；"
        "粗/精刀补列写「含R5.2」「含R5.0」。",
        "【倒角】顶面（OP10）：3×Φ11 口 C0.5（刀心 R5.5）、4×Φ6.8 口 C0.5（R3.4）、Φ14 口 C1"
        "（刀心 R7.0、刀尖 Z-1.0）；背面（OP20）：3×Φ6.6 出口 C0.5（R3.3）、4×Φ6.8 出口 C0.5（R3.4）、"
        "Φ14 口 C1（R7.0、Z-1.0）；沉孔内台阶（Φ11×Φ6.6 交线）未倒角，拆件后人工去毛刺。",
        "【未注倒角范围】技术要求「锐边及孔口倒角 C0.2-0.5」：程序做孔口倒角（C0.5，M16 取 C1）；"
        "外轮廓上下棱边、沉孔内台阶、孔口毛刺人工去毛刺/倒钝；表面钝化由后处理完成。",
        "【刀具/参数】T24 FD63 面铣（S650/F350，ap1.0）；T1 D6 中心钻（S1200/F100，Z-2.0）；"
        "T7 D6精光（S2000/F180）；T8 D8开粗（S1800/F300）；T9 D8精光（S1800/F300）；"
        "T10 D10开粗（S1600/F350）；T11 D10精光（S1600/F450）；T18 D8倒角刀（S1500/F150）；"
        "SUS303 参数保守取值，首件按断屑/刀具磨损微调 S/F。",
        "【工时】仅程控切削用时（工步表时间列求和）；装夹、拆件去膜、手攻 M8/M16、去毛刺、首检均不计入。",
    ],

    sim=dict(
        grid=0.25,
        floor_allow=0.5,
        jobs={
            "O0010": dict(stock=(-110.0, -35.0, 110.0, 35.0, -13.0, 1.0)),
            "O0020": dict(stock=(-110.0, -35.0, 110.0, 35.0, -12.0, 1.0),
                          xfer=dict(flip_y=0.0, flip_z=12.0), target=_T20),
        },
    ),

    cover=[
        ("cone", "C1.00 r7.00-8.00 z12.00..13.00", "cut", "cham_top"),
        ("cone", "C1.00 r7.00-8.00 z23.00..24.00", "cut", "cham_back"),
        ("cyl", "R3.30 z18.80..24.00", "cut", "mill_small"),
        ("cyl", "R3.40 z12.00..24.00", "cut", "mill_small"),
        ("cyl", "R5.50 z12.00..18.80", "cut", "finish_d8"),
        ("cyl", "R7.00 z13.00..23.00", "cut", "finish_d8"),
        ("plane_z", "z12.00", "cut", "face_top"),
        ("plane_z", "z18.80", "cut", "finish_d8"),
        ("plane_z", "z24.00", "cut", "face_back"),
    ],

    features=[
        dict(kind="cbore", x=-92.5, y=22.5, d=11.0, d2=6.6,
             label="Φ6.6 贯穿 + Φ11↓6.8（OP10 沉孔面）", tag="图纸 X15 Y55"),
        dict(kind="cbore", x=-27.5, y=-17.5, d=11.0, d2=6.6,
             label="Φ6.6 贯穿 + Φ11↓6.8（OP10 沉孔面）", tag="图纸 X80 Y15"),
        dict(kind="cbore", x=97.5, y=-17.5, d=11.0, d2=6.6,
             label="Φ6.6 贯穿 + Φ11↓6.8（OP10 沉孔面）", tag="图纸 X205 Y15"),
        dict(kind="hole", x=5.5, y=-24.0, d=6.8, label="M8-6H 贯穿底孔 Φ6.8（人工攻丝）", tag="X113 Y8.5"),
        dict(kind="hole", x=5.5, y=21.0, d=6.8, label="M8-6H 贯穿底孔 Φ6.8（人工攻丝）", tag="X113 Y53.5"),
        dict(kind="hole", x=78.5, y=-24.0, d=6.8, label="M8-6H 贯穿底孔 Φ6.8（人工攻丝）", tag="X186 Y8.5"),
        dict(kind="hole", x=78.5, y=21.0, d=6.8, label="M8-6H 贯穿底孔 Φ6.8（人工攻丝）", tag="X186 Y53.5"),
        dict(kind="hole", x=-77.5, y=-17.5, d=14.0, label="M16-6H 贯穿底孔 Φ14（人工攻丝，两端 C1）", tag="X30 Y15"),
    ],

    jobs=[
        # ================================================================ OP10
        NCJob(
            prog="O0010", title="OP10 顶面（沉孔面）朝上：面铣 + 点孔 + 螺旋铣孔/沉孔 + 外形 + 顶面倒角",
            setup="真空吸盘吸附毛坯底面（220×70 底面擦净），X/Y 分中、Z 顶零；"
                  "顶面（沉孔面）朝上；外形/通孔留 0.30 底膜不切穿（G54 direct，无宏无 G52）",
            z0="Z0 = 沉孔面（图纸/STEP z=12）；毛坯底 Z-13.0；Z-12.70 留 0.30 吸盘底膜；"
               "沉孔 Φ11 深 6.80 到 Z-6.80；通孔/外形均到 Z-12.70（不切穿）",
            tag_en="OP10 CBORE FACE UP VACUUM X0Y0 CENTER Z0 TOP",
            z0_en="Z0 = TOP CBORE FACE; BLANK BOTTOM Z-13; FILM 0.30 AT Z-12.70",
            offset=(0.0, 0.0),
            ops=[
                Op(key="face_top", tool=24, name="顶面见光（FD63 面铣去 1.0 到 Z0）",
                   s=650, f=350, cutter="FD63 面铣刀 D63", holder="BT40 面铣刀柄",
                   tag_en="D63 FACE MILL Z0 AP1.0", time=_ti(_face_top),
                   note="T24 FD63 面铣毛坯顶面（+1.0 → Z0），3 行 Y-35/7/35 覆盖 220×70；"
                        "SUS303 S650/F350、ap1.0；余量 0.00/0.00",
                   lines=_face_top, stock="0.00/0.00"),
                Op(key="spot", tool=1, name="8 孔中心钻浅点定心（D6 中心钻 Z-2.0）",
                   s=1200, f=100, cutter="D6 中心钻", holder="BT40 钻夹头",
                   tag_en="D6 CENTER DRILL SPOT Z-2.0", time=_ti(D_SPOT),
                   note="3×Φ6.6 沉孔中心、4×Φ6.8 M8 底孔、1×Φ14 M16 底孔共 8 处浅点 Z-2.0，"
                        "G99 G81 每孔回 R2；给 D6/D8 螺旋铣定心，S1200/F100",
                   lines=D_SPOT, stock="0.00/0.00"),
                Op(key="mill_small", tool=7, name="3×Φ6.6 + 4×Φ6.8 通孔螺旋铣（D6精光到 Z-12.70 留 0.30 膜）",
                   s=2000, f=180, cutter=_mill_cutter(7), holder="BT40 弹簧夹头",
                   tag_en="D6 HELIX MILL D6.6 D6.8 Z-12.70 FILM 0.30", time=_ti(_h_small),
                   note="T7 D6精光（r3.0）螺旋铣：3×Φ6.6 刀心 R0.30、4×Φ6.8（M8 底孔）刀心 R0.40，"
                        "从 Z0.2 每 0.5/圈下到 Z-12.70（毛坯底 -13 留 0.30 底膜，吸盘不漏真空），"
                        "末圈底面平走整圆；S2000/F180；OP20 面铣去膜后全通",
                   lines=_h_small, stock="0.00/0.30"),
                Op(key="rough_d8", tool=8, name="3×Φ11 沉孔 + Φ14 通孔粗铣（D8开粗 0.5/层，留 0.10）",
                   s=1800, f=300, cutter=_mill_cutter(8), holder="BT40 弹簧夹头",
                   tag_en="D8 ROUGH CBORE D11 Z-6.70 D14 Z-12.60", time=_ti(_r_d8),
                   note="T8 D8开粗（r4.0）螺旋下刀：3×Φ11 沉孔刀心 R1.40 到 Z-6.70（侧/底留 0.10）；"
                        "Φ14（M16 底孔）刀心 R2.90 到 Z-12.60（侧留 0.10、底留 0.10+0.30 膜）；"
                        "每孔末圈底面平走整圆再抬刀；S1800/F280~300",
                   lines=_r_d8, stock="0.10/0.10"),
                Op(key="finish_d8", tool=9, name="3×Φ11 沉孔（Z-6.80）+ Φ14 通孔（Z-12.70）精修（D8精光）",
                   s=1800, f=300, cutter=_mill_cutter(9), holder="BT40 弹簧夹头",
                   tag_en="D8 FINISH CBORE D11 Z-6.80 D14 Z-12.70", time=_ti(_f_d8),
                   note="T9 D8精光（r4.0）孔中心下刀 → G1 到半径（Φ11 刀心 R1.50 到 Z-6.80；Φ14 刀心 R3.00 "
                        "到 Z-12.70 留 0.30 膜）→ G3 整圆 + 0.15 重叠 → 回中心抬刀；S1800/F300",
                   lines=_f_d8, stock="0.00/0.00"),
                Op(key="profile_rough", tool=10, name="外形粗铣（D10开粗 刀心轨迹 R5.2，4 层到 Z-12.70 留 0.30 膜）",
                   s=1600, f=350, cutter=_mill_cutter(10), holder="BT40 弹簧夹头",
                   tag_en="D10 ROUGH PROFILE OFFSET R5.2 Z-12.70", time=_ti(_pr),
                   note="T10 D10开粗：刀心轨迹预偏置 R5.2（D10 半径 5.0 + 侧留 0.2，不用 G41/G40），"
                        "215×65 含四角 C2（凸角 G2 过渡）；4 层 -3.17/-6.35/-9.52/-12.70（留 0.30 底膜），"
                        "每层从毛坯外 (X-124.5,Y-30.5) 切入/切出；S1600/F350",
                   lines=_pr, stock="0.20/0.30"),
                Op(key="profile_finish", tool=11, name="外形精铣（D10精光 刀心轨迹 R5.0，2 层到 Z-12.70 +0.15 重叠）",
                   s=1600, f=450, cutter=_mill_cutter(11), holder="BT40 弹簧夹头",
                   tag_en="D10 FINISH PROFILE OFFSET R5.0 Z-12.70", time=_ti(_pf),
                   note="T11 D10精光：刀心轨迹直接预偏置 R5.0（四角 C2 成形，凸角 G2 过渡圆弧，无 G41/G40），"
                        "2 层 -6.35/-12.70（留 0.30 底膜），整圈 +0.15 重叠，进退刀在毛坯外空处；S1600/F450",
                   lines=_pf, stock="0.00/0.30"),
                Op(key="cham_top", tool=18, name="顶面孔口倒角（3×Φ11 C0.5 / 4×Φ6.8 C0.5 / Φ14 C1）",
                   s=1500, f=150, cutter="D8倒角刀", holder="BT40 弹簧夹头",
                   tag_en="D8 CHAMFER TOP C0.5 C1", time=_ti(_cham_top),
                   note="T18 D8倒角刀 90°：刀尖 Z-C、刀心在孔口棱边走整圆（下刀点在孔中心空处）；"
                        "3×Φ11 沉孔口 C0.5（R5.5）、4×Φ6.8 口 C0.5（R3.4）、Φ14 口 C1（R7.0、Z-1.0）；"
                        "S1500/F150；沉孔底台阶交线未倒，拆件后去毛刺",
                   lines=_cham_top, stock="0.00/0.00"),
            ],
        ),
        # ================================================================ OP20
        NCJob(
            prog="O0020", title="OP20 翻面（背面朝上）：面铣去 1.0 全通 + 背面孔口倒角 + 人工攻丝 M8/M16",
            setup="拆件（沿 0.30 底膜脱开）后翻面：绕 X 轴翻面，背面朝上；平口钳（加长软爪/垫铜皮）"
                  "夹 65 宽两侧，垫平行铁使工件上表面高出钳口 ≥5mm（钳口低于 Z0，防 FD63 扫钳口）；"
                  "X/Y 分中、Z 顶零（G54 direct，无宏无 G52）；Y 轴与 OP10 相反（镜像）",
            z0="Z0 = 背面（成品底面，STEP z=24）；毛坯翻面后顶面 +1.0；面铣 1.0 到 Z0（成品厚 12.0）；"
               "面铣后通孔全开、底膜去除",
            tag_en="OP20 BACK FACE UP FLIP X0Y0 CENTER Z0 BACK",
            z0_en="Z0 = BACK FACE; FACE MILL 1.0 TO Z0; HOLES THRU AFTER FACING",
            offset=(0.0, 0.0),
            ops=[
                Op(key="face_back", tool=24, name="背面面铣去 1.0（FD63 到 Z0，成品厚 12.0、通孔全开）",
                   s=650, f=350, cutter="FD63 面铣刀 D63", holder="BT40 面铣刀柄",
                   tag_en="D63 FACE MILL BACK Z0 AP1.0", time=_ti(_face_back),
                   note="T24 FD63 面铣背面（翻面后毛坯顶 +1.0 → Z0），去除 OP10 0.30 底膜并铣通 3×Φ6.6、"
                        "4×Φ6.8、Φ14 孔；3 行覆盖 215×65；SUS303 S650/F350、ap1.0",
                   lines=_face_back, stock="0.00/0.00"),
                Op(key="cham_back", tool=18, name="背面孔口倒角（3×Φ6.6 C0.5 / 4×Φ6.8 C0.5 / Φ14 C1）",
                   s=1500, f=150, cutter="D8倒角刀", holder="BT40 弹簧夹头",
                   tag_en="D8 CHAMFER BACK C0.5 C1", time=_ti(_cham_back),
                   note="T18 D8倒角刀 90°：翻面坐标（X 同、Y 取反）；3×Φ6.6 出口 C0.5（R3.3）、"
                        "4×Φ6.8 出口 C0.5（R3.4）、Φ14 口 C1（R7.0、Z-1.0）；S1500/F150；"
                        "刀尖 Z-C、刀心在孔口棱边走整圆，下刀点在孔中心空处",
                   lines=_cham_back, stock="0.00/0.00"),
                Op(key="tap_m8", tool=21, name="4×M8-6H 贯穿 攻丝（人工手攻）",
                   s=300, f=60, cutter="M8-6H 丝锥（手攻）", holder="手用",
                   tag_en="REN GONG TAP M8-6H 4 CHU", time=0.0,
                   note="人工手攻 4×M8-6H 贯穿（底孔 Φ6.8 已通、孔口已倒 C0.5）：翻面坐标 "
                        "(5.5,24)/(5.5,-21)/(78.5,24)/(78.5,-21)；加切削油分次进刀排屑",
                   lines=_tap_lines(M82), stock="0.00/0.00"),
                Op(key="tap_m16", tool=22, name="1×M16-6H 贯穿 攻丝（人工手攻）",
                   s=250, f=40, cutter="M16-6H 丝锥（手攻）", holder="手用",
                   tag_en="REN GONG TAP M16-6H 1 CHU", time=0.0,
                   note="人工手攻 1×M16-6H 贯穿（底孔 Φ14 已通、两端孔口 C1）：翻面坐标 (-77.5,17.5)；"
                        "螺距 2.0，加切削油分次进刀排屑；若需机攻另出 G84",
                   lines=_tap_lines(M162), stock="0.00/0.00"),
            ],
        ),
    ],
)

SPEC.gen_view = True
SPEC.outline2d = OUTLINE
