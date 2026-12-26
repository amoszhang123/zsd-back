# -*- coding: utf-8 -*-
"""NX .prt（xtopen 转出的 STEP 几何摘要）→ 表驱动工序 spec（真空吸盘标准工艺 v2）

第二版对齐 12.16 标准程序单工艺（2026-12-22）：
  * 装夹：默认优先真空吸盘（X/Y 分中、Z 顶零、G54 直接分中 offset_via="direct"）；
    整面粘胶/虎钳/502/压板等其他装夹方式保留可选（换装夹同步改深度/工单，见 process-rules 4.10）。
  * 不切穿：外形精铣留 0.2mm 底膜（03/04 留 0.25）；通孔钻到板厚-1 留膜
    （03/04/05/06/12/13 按标准入吸盘 2.5mm，through_mode="fixture"）
  * 刀具/刀号/参数按标准：T24 FD63、T1 中心钻、T18 倒角 D6；D{径}-C 粗 /
    D{径}-J 精（T2/D3-C,T3/D3-J,T4/D4-C,T5/D4-J,T6/D6-C,T7/D6-J,T8/D8-C,
    T9/D8-J,T10/D10-C,T11/D10-J）；T12~T21 钻头；G41 刀补号 = 刀号
  * 工序：面铣（大件 FD63 / 窄件 D10-J）→ 点孔 → 钻（按径分组 G83）→
    沉孔（D6 螺旋粗 + 精）→ 大孔螺旋清根 + 精修 → 外形粗（0.6/层 G41 留 0.1）
    + 精（单层满深到 0.2 膜 + 0.15 重叠）→ 外轮廓顶边倒角
  * 02 多体（主板 + 右侧两小座）；03/04 长条多块（8/6 块 60×63，节距 71）：
    上段清料留筋（到 -17）、下段切槽/清料（到 -22.7）、筋轮廓精修（-17）、
    底座轮廓精修（-22.75 留 0.25 膜）；05/06 按标准拆 4 支程序。

仍为通用几何编译器：01/07/09/11 的内部型腔/台阶/槽、05/06 的复杂侧面
只做可确定的外形/孔/大孔/沉孔；未覆盖特征写进 conflicts 与 cover(confirm)。
"""
import math
import re
from collections import defaultdict

from spec import Board, NCJob, Op


# ====================================================================== 基础
def _rdp(pts, eps):
    if len(pts) < 3:
        return pts

    def dp(a, b, arr):
        if len(arr) < 2:
            return arr
        (x1, y1), (x2, y2) = a, b
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy) or 1e-12
        dmax = -1.0
        idx = 0
        for i, p in enumerate(arr):
            d = abs((p[0] - x1) * dy - (p[1] - y1) * dx) / L
            if d > dmax:
                dmax, idx = d, i
        if dmax > eps:
            left = dp(a, arr[idx], arr[:idx])
            right = dp(arr[idx], b, arr[idx + 1:])
            return left + [arr[idx]] + right
        return []

    p0, p1 = pts[0], pts[len(pts) // 2]
    a = dp(p0, p1, pts[1:len(pts) // 2])
    b = dp(p1, p0, pts[len(pts) // 2 + 1:])
    return [p0] + a + [p1] + b


def _area(pts):
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _poly_clean(raw, eps=0.10):
    """轮廓离散点 → 闭合（不重复首点）顺时针多边形（外形材料在右，G41 左偏=外侧）。"""
    pts = [(float(p[0]), float(p[1])) for p in raw]
    if not pts:
        return []
    if len(pts) > 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
        pts = pts[:-1]
    out = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 0.02:
            out.append(p)
    if len(out) > 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < 0.05:
        out = out[:-1]
    if len(out) < 4:
        return out
    poly = _rdp(out + [out[0]], eps)
    if poly and abs(poly[0][0] - poly[-1][0]) < 1e-9 and abs(poly[0][1] - poly[-1][1]) < 1e-9:
        poly = poly[:-1]
    if len(poly) < 3:
        return poly
    if _area(poly) > 0:
        poly = poly[::-1]
    return poly


def _point_in_poly(poly, x, y):
    c = False
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
            c = not c
        x1, y1 = x2, y2
    return c


def _seg_dist(px, py, ax, ay, bx, by):
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / L2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _poly_dist(poly, x, y):
    if _point_in_poly(poly, x, y):
        return 0.0
    d = 1e18
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        d = min(d, _seg_dist(x, y, ax, ay, bx, by))
    return d


def _zseq(z0, z1, step):
    out = []
    z = z0
    while z - step > z1 + 1e-9:
        z -= step
        out.append(round(z, 2))
    if not out or abs(out[-1] - z1) > 1e-9:
        out.append(round(z1, 2))
    return out


def _fmt(v, p=2):
    s = ("%." + str(p) + "f") % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


# ---- 标准刀具/刀号 --------------------------------------------------------
MILL_DIA = {2: 3.0, 3: 3.0, 4: 4.0, 5: 4.0, 6: 6.0, 7: 6.0,
            8: 8.0, 9: 8.0, 10: 10.0, 11: 10.0}
MILL_NAME = {
    2: ("Φ3 平底立铣刀（粗）", "D3-C"), 3: ("Φ3 平底立铣刀（精）", "D3-J"),
    4: ("Φ4 平底立铣刀（粗）", "D4-C"), 5: ("Φ4 平底立铣刀（精）", "D4-J"),
    6: ("Φ6 平底立铣刀（粗）", "D6-C"), 7: ("Φ6 平底立铣刀（精）", "D6-J"),
    8: ("Φ8 平底立铣刀（粗）", "D8-C"), 9: ("Φ8 平底立铣刀（精）", "D8-J"),
    10: ("Φ10 平底立铣刀（粗）", "D10-C"), 11: ("Φ10 平底立铣刀（精）", "D10-J"),
}
# D 号 = 刀号；粗刀半径+0.1，精刀 = 半径（G41 左偏后刀心/刀边位置由 sim 仿真核对）
D_TABLE = {2: 1.6, 3: 1.5, 4: 2.1, 5: 2.0, 6: 3.1, 7: 3.0,
           8: 4.1, 9: 4.0, 10: 5.1, 11: 5.0}


def _mill_cutter(tool):
    return MILL_NAME[tool][0]


def _mill_code(tool):
    return MILL_NAME[tool][1]


def _mill_sf(tool, finish=False, small=False):
    t = tool
    if finish:
        s = {2: 8000, 3: 8000, 4: 4500, 5: 4500, 6: 4500, 7: 4500,
             8: 9000, 9: 9000, 10: 7500, 11: 7500}.get(t, 6000)
        f = {2: 600, 3: 300, 4: 500, 5: 500, 6: 1000, 7: 800,
             8: 1500, 9: 1500, 10: 1500, 11: 1500}.get(t, 1000)
        if small:
            s = min(s, 5000)
            f = min(f, 800)
        return s, f
    s = {2: 8000, 3: 8000, 4: 4500, 5: 4500, 6: 3800, 7: 4000,
         8: 7000, 9: 9000, 10: 6500, 11: 7500}.get(t, 5000)
    f = {2: 800, 3: 800, 4: 1500, 5: 1500, 6: 2200, 7: 1500,
         8: 3000, 9: 3000, 10: 3500, 11: 3500}.get(t, 2000)
    return s, f


# 标准钻头刀号（不冲突时优先）
_DRILL_STD_TOOL = {2.5: 12, 3.3: 13, 4.2: 14, 5.0: 15, 4.5: 16,
                   5.5: 17, 5.8: 17, 6.6: 21, 2.9: 19, 2.0: 22, 3.0: 23}


def _drill_sf(dia):
    if dia <= 2.5:
        return 3000, 150
    if dia <= 3.0:
        return 2800, 150
    if dia <= 3.5:
        return 2800, 200
    if dia <= 4.5:
        return 2500, 200
    if dia <= 5.0:
        return 2200, 200
    if dia <= 5.8:
        return 1800, 200
    if dia <= 6.6:
        return 1600, 200
    return 1200, 200


# ====================================================================== 时间估算
def _est(lines):
    """粗估切削用时 min（G0 12m/min；G1/G2/G3 按模态 F；G81/G83 含重复坐标行）。"""
    x = y = z = 0.0
    t = 0.0
    lf = 500.0
    cyc = None
    for raw in lines:
        b = raw.strip()
        if not b or b.startswith("("):
            continue
        if "G80" in b:
            cyc = None
            continue
        mcy = re.search(r"G(8[13])\b", b)
        if mcy:
            cyc = mcy.group(1)
            mz = re.search(r"Z(-?[\d.]+)", b)
            mf = re.search(r"F([\d.]+)", b)
            zt = float(mz.group(1)) if mz else -2.0
            if mf:
                lf = float(mf.group(1))
            t += (abs(zt) / max(lf, 20.0) * 60.0 * 1.45 + 0.22)
            continue
        if cyc and re.match(r"^[XY]", b):
            t += (2.0 / max(lf, 20.0) * 60.0 * 1.45 + 0.22)
            continue
        mgs = re.findall(r"G0?([0123])\b", b)
        if not mgs:
            continue
        gc = "G" + mgs[-1]
        pos = 0
        for m in re.finditer(r"G0?[0123]\b", b):
            pos = m.end()
        rest = b[pos:]

        def num(w):
            mo = re.search(w + r"(-?[\d.]+)", rest)
            return float(mo.group(1)) if mo else None

        nx, ny, nz, f = num("X"), num("Y"), num("Z"), num("F")
        if f:
            lf = f
        tx = x if nx is None else nx
        ty = y if ny is None else ny
        tz = z if nz is None else nz
        if gc == "G0":
            t += (math.hypot(tx - x, ty - y) + abs(tz - z)) / 12000.0 * 60.0
        elif gc == "G1":
            t += (math.hypot(tx - x, ty - y) + abs(tz - z)) / max(lf, 20.0) * 60.0
        else:
            ii, jj = num("I") or 0.0, num("J") or 0.0
            cx, cy = x + ii, y + jj
            r = math.hypot(ii, jj)
            a1 = math.atan2(y - cy, x - cx)
            a2 = math.atan2(ty - cy, tx - cx)
            sw = ((a2 - a1) % (2 * math.pi)) if gc == "G3" else -((a1 - a2) % (2 * math.pi))
            if abs(sw) < 1e-9:
                sw = 2 * math.pi
            t += (r * abs(sw) + abs(tz - z)) / max(lf, 20.0) * 60.0
        x, y, z = tx, ty, tz
    return t / 60.0


# ====================================================================== 几何解析
def _components(d):
    if d.get("components"):
        return [dict(outline=c.get("outline") or [], cv=c.get("cyl_v") or [])
                for c in d["components"]]
    return [dict(outline=d.get("outline") or [], cv=d.get("cyl_v") or [])]


def _parse_components(d, comps, T):
    top, bot = 0.0, -T
    max_bore_r = float(d.get("max_bore_r", 35.0))
    for comp in comps:
        poly = _poly_clean(comp["outline"])
        comp["poly"] = poly
        byc = defaultdict(list)
        for r, cx, cy, z0, z1, out, a in comp["cv"]:
            if out != -1:
                continue
            byc[(round(cx, 2), round(cy, 2))].append((float(r), float(z0), float(z1)))
        holes = []
        for (cx, cy), fs in sorted(byc.items()):
            if poly and not _point_in_poly(poly, cx, cy):
                continue
            fs.sort(key=lambda t: t[0])
            r_s, z0s, z1s = fs[0]
            if r_s > max_bore_r:
                continue
            through = z0s <= bot + 0.15
            blind = (not through) and abs(z1s - top) < 0.15
            if not (through or blind):
                continue
            h = dict(cx=cx, cy=cy, r=r_s, dia=round(2 * r_s, 2),
                     kind="through" if through else "blind",
                     depth=round((top - z0s) if not through else T, 2),
                     z0=z0s, z1=z1s, cbores=[], faces=[(r_s, round(z0s, 2), round(z1s, 2))])
            for r, z0, z1 in fs[1:]:
                if r > r_s + 0.2 and abs(z1 - top) < 0.15 and z0 > bot + 0.15 \
                        and r <= r_s * 2.5 + 0.5:
                    h["cbores"].append(dict(R=round(r, 2), depth=round(top - z0, 2),
                                            z0=round(z0, 2), z1=round(z1, 2)))
                    h["faces"].append((r, round(z0, 2), round(z1, 2)))
            holes.append(h)
        comp["holes"] = holes
    return comps


# ====================================================================== 刀路生成
def _lead_points(poly, lead=6.0):
    p0 = poly[0]
    p1 = poly[1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L1 = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L1, dy / L1
    leadp = (p0[0] - ux * lead, p0[1] - uy * lead)
    pe = poly[-1]
    ex, ey = p0[0] - pe[0], p0[1] - pe[1]
    Le = math.hypot(ex, ey) or 1.0
    ex, ey = ex / Le, ey / Le
    exitp = (p0[0] + ex * lead, p0[1] + ey * lead)
    return leadp, (ux, uy), exitp, (ex, ey)


def _contour_lines(poly, depths, tool, feed, plunge=300, overlap=0.0, lead=6.0):
    leadp, (ux, uy), exitp, (ex, ey) = _lead_points(poly, lead)
    out = []
    for z in depths:
        out += ["G0 X%.3f Y%.3f" % leadp, "G0 Z3.", "G1 Z%.2f F%d." % (z, plunge),
                "G41 D%d G1 X%.3f Y%.3f F%d." % (tool, poly[0][0], poly[0][1], feed)]
        for p in poly[1:]:
            out.append("G1 X%.3f Y%.3f" % p)
        if overlap > 0:
            out.append("G1 X%.3f Y%.3f F%d." % (poly[0][0] + ux * overlap,
                                                 poly[0][1] + uy * overlap, feed))
            out.append("G1 X%.3f Y%.3f" % (poly[0][0] - ux * overlap, poly[0][1] - uy * overlap))
        out += ["G1 X%.3f Y%.3f F%d." % (exitp[0], exitp[1], feed),
                "G40 G1 X%.3f Y%.3f F%d." % (exitp[0] + ex * 5.0, exitp[1] + ey * 5.0, feed),
                "G0 Z3."]
    return out


def _canned_drill(centers, zt, dia, f, s, q):
    lines = []
    if not centers:
        return lines
    lines.append("G0 X%.3f Y%.3f" % centers[0])
    lines.append("G99 G83 Z%.2f R2. Q%.1f F%d." % (zt, q, f))
    for cx, cy in centers[1:]:
        lines.append("X%.3f Y%.3f" % (cx, cy))
    lines.append("G80")
    return lines


def _canned_spot(centers, zt=-2.2, f=200, s=3000):
    if not centers:
        return []
    lines = ["G0 X%.3f Y%.3f" % centers[0], "G99 G81 Z%.2f R2. F%d." % (zt, f)]
    for cx, cy in centers[1:]:
        lines.append("X%.3f Y%.3f" % (cx, cy))
    lines.append("G80")
    return lines


def _face_lines(L, W, tool, x_margin=3.0, y_margin=2.5, step=None):
    """顶面见光（面铣或 D10-J）。刀心越出毛坯边，保证四角见光。"""
    halfL, halfW = L / 2.0, W / 2.0
    if tool == 24:
        rows = []
        y = -halfW - y_margin
        while y <= halfW + y_margin + 1e-9:
            rows.append(round(y, 2))
            y += 42.0
        if rows[-1] < halfW + y_margin - 5:
            rows.append(round(halfW + y_margin, 2))
        x0, x1 = -halfL - x_margin, halfL + x_margin
    else:
        step = step or 8.0
        rows = []
        y = -halfW - 1.5
        while y <= halfW + 1.5 + 1e-9:
            rows.append(round(y, 2))
            y += step
        if rows[-1] < halfW + 1.5 - 2:
            rows.append(round(halfW + 1.5, 2))
        x0, x1 = -halfL - 6.0, halfL + 6.0
    out = []
    cur = x0
    for i, yy in enumerate(rows):
        nx = x1 if i % 2 == 0 else x0
        if i == 0:
            out += ["G0 X%.2f Y%.2f" % (cur, yy), "G0 Z2.", "G1 Z0. F400.",
                    "G1 X%.2f F1200." % nx]
        else:
            out += ["G1 Y%.2f F1200." % yy, "G1 X%.2f F1200." % nx]
        cur = nx
    out.append("G0 Z5.")
    return out


def _circle_pocket_rough(cx, cy, R, z_top, z_floor, tool, feed=1500, step_z=0.6):
    """圆腔/沉孔螺旋逐层清根（侧/底留 0.05）。"""
    r_tool = MILL_DIA[tool] / 2.0
    rc_out = max(0.2, R - r_tool - 0.05)
    rings = [rc_out]
    r = rc_out
    while r > r_tool * 0.9:
        r = max(0.0, r - 1.4 * r_tool)
        rings.append(r if r > 0.4 else 0.0)
    if rings[-1] > 0.4:
        rings.append(0.0)
    rings = [r for r in rings if r > 0.4] or [0.5]
    out = ["G0 X%.3f Y%.3f" % (cx + rings[0], cy), "G0 Z2.", "G1 Z0.4 F600."]
    zs = _zseq(0.4, z_floor + 0.05, step_z)
    first = True
    for z in zs:
        if first:
            out.append("G1 Z%.2f F300." % z)
            first = False
        else:
            out.append("G3 I-%.3f J0. Z%.2f F%d." % (rings[0], z, feed))
        for rc in rings[1:]:
            out.append("G1 X%.3f Y%.3f F%d." % (cx + rc, cy, feed))
            out.append("G3 I-%.3f J0. F%d." % (rc, feed))
        if z != zs[-1]:
            out.append("G1 X%.3f Y%.3f F%d." % (cx + rings[0], cy, feed))
    out.append("G0 Z3.")
    return out


def _circle_finish(cx, cy, R, z_floor, tool, feed=1200, overlap=0.15):
    r_tool = MILL_DIA[tool] / 2.0
    rc = max(0.2, R - r_tool)
    out = ["G0 X%.3f Y%.3f" % (cx + rc, cy), "G0 Z2.", "G1 Z%.2f F300." % z_floor,
           "G3 I-%.3f J0. F%d." % (rc, feed)]
    if overlap > 0:
        ang = overlap / max(rc, 0.1)
        x2 = cx + rc * math.cos(ang)
        y2 = cy + rc * math.sin(ang)
        out.append("G3 X%.3f Y%.3f I-%.3f J0. F%d." % (x2, y2, rc, feed))
        out.append("G1 X%.3f Y%.3f F%d." % (cx + rc, cy, feed))
    out.append("G0 Z3.")
    return out


# ---------------------------------------------------------------- 长条多块清料
def _bisect_edge(y, xa, xb, valid_fn, va, vb):
    lo, hi = xa, xb
    vlo = va
    for _ in range(16):
        mid = (lo + hi) / 2.0
        vm = valid_fn(mid, y)
        if vm == vlo:
            lo = mid
        else:
            hi = mid
    return lo if vlo else hi


def _row_intervals(y, x0, x1, polys, margin, step=1.0):
    cand = []
    for p in polys:
        ys = [q[1] for q in p]
        if min(ys) - margin <= y <= max(ys) + margin:
            xs = [q[0] for q in p]
            cand.append((min(xs) - margin, max(xs) + margin, p))

    def valid(x, yy):
        for bx0, bx1, p in cand:
            if x < bx0 or x > bx1:
                continue
            if _poly_dist(p, x, yy) < margin:
                return False
        return True

    runs = []
    st = None
    x = x0
    while x <= x1 + 1e-9:
        ok = valid(x, y)
        if ok and st is None:
            st = x
        if (not ok) and st is not None:
            a = _bisect_edge(y, max(x0, x - step), x, valid, True, False) if x - step >= x0 else st
            runs.append((a, x - step))
            st = None
        x += step
    if st is not None:
        runs.append((st, x1))
    out = []
    for a, b in runs:
        if b - a < 0.5:
            continue
        out.append((round(a, 2), round(b, 2)))
    return out


def _clear_layers(polys, L, W, margin, zs, feed=3500, row_step=4.0,
                  x_margin=2.5, y_margin=2.5):
    x0, x1 = -L / 2.0 - x_margin, L / 2.0 + x_margin
    y0, y1 = -W / 2.0 - y_margin, W / 2.0 + y_margin
    out = []
    # 几何随高度不变：同一组 keep polys 的行区间只算一次，再逐层复用
    rows_cache = []
    y = y0
    while y <= y1 + 1e-9:
        rows_cache.append((round(y, 2), _row_intervals(y, x0, x1, polys, margin, step=1.0)))
        y += row_step
    for z in zs:
        for y, ivs in rows_cache:
            for k, (a, b) in enumerate(ivs):
                xs, xe = (a, b) if k % 2 == 0 else (b, a)
                out += ["G0 Z3.", "G0 X%.2f Y%.2f" % (xs, y),
                        "G0 Z1.", "G1 Z%.2f F450." % z,
                        "G1 X%.2f F%d." % (xe, feed)]
    out.append("G0 Z5.")
    return out


# ====================================================================== 主构建
def make_board(d):
    bbox = d["bbox"]
    X0, X1, Y0, Y1, Z0, Z1 = [float(v) for v in bbox]
    L = round(X1 - X0, 2)
    W = round(Y1 - Y0, 2)
    T = round(Z1 - Z0, 2)
    cx0, cy0 = (X0 + X1) / 2.0, (Y0 + Y1) / 2.0
    if abs(cx0) > 1e-6 or abs(cy0) > 1e-6:
        def sh(p):
            return [p[0] - cx0, p[1] - cy0]
        if d.get("outline"):
            d["outline"] = [sh(p) for p in d["outline"]]
        if d.get("components"):
            for c in d["components"]:
                c["outline"] = [sh(p) for p in c["outline"]]
                c["cyl_v"] = [[r, x - cx0, y - cy0, z0, z1, o, a]
                              for r, x, y, z0, z1, o, a in c["cyl_v"]]
        for p in d.get("ribs", []):
            for q in p:
                q[0] -= cx0
                q[1] -= cy0
        d["bbox"] = [-L / 2.0, L / 2.0, -W / 2.0, W / 2.0, Z0, Z1]
    top, bot = 0.0, -T
    name = d.get("name", "part")
    title = d.get("title", name)
    rail = d.get("rail")
    through_mode = d.get("through_mode", "film")
    film = 0.25 if rail else 0.20
    profile_tools = d.get("profile_tools")
    if not profile_tools:
        if rail:
            profile_tools = [10, 9]
        elif L >= 150 and W >= 45:
            profile_tools = [10, 11]
        elif max(L, W) >= 180 or W >= 50:
            profile_tools = [8, 9]
        elif T <= 6:
            profile_tools = [8, 7]
        elif W <= 36:
            profile_tools = [8, 9]
        elif max(L, W) <= 150:
            profile_tools = [8, 7]
        else:
            profile_tools = [8, 9]
    tool_rough, tool_finish = profile_tools

    comps = _components(d)
    comps = _parse_components(d, comps, T)

    all_holes = []
    for ci, comp in enumerate(comps):
        for h in comp["holes"]:
            h = dict(h)
            h["comp"] = ci
            all_holes.append(h)
    drill_holes, bore_holes, cbore_holes = [], [], []
    for h in all_holes:
        if h["cbores"]:
            cbore_holes.append(h)
            drill_holes.append(h)
        elif h["dia"] > 12.0 and h["r"] >= 5.9:
            bore_holes.append(h)
        else:
            drill_holes.append(h)

    dgroups = defaultdict(list)
    for h in drill_holes:
        key = (round(h["dia"], 1), h["kind"],
               round(h["depth"], 1) if h["kind"] == "blind" else 0.0)
        dgroups[key].append(h)
    dkeys = sorted(dgroups.keys(), key=lambda k: (k[0], k[1], k[2]))

    drill_tool_of = {}
    used_tools = {1, 18, 24} | set(range(2, 12))
    if rail:
        used_tools |= {10, 11}
    pool = [12, 13, 14, 15, 16, 17, 19, 21, 22, 23]
    for key in dkeys:
        cand = _DRILL_STD_TOOL.get(key[0])
        if cand is not None and cand not in used_tools:
            drill_tool_of[key] = cand
            used_tools.add(cand)
    for key in dkeys:
        if key in drill_tool_of:
            continue
        for t in pool:
            if t not in used_tools:
                drill_tool_of[key] = t
                used_tools.add(t)
                break
        else:
            raise ValueError("%s 钻头规格过多：%s" % (name, dkeys))

    ops = []

    def add_op(key, tool, name_cn, s, f, cutter, holder, tag_en, note, lines, stock="0.00/0.00"):
        if not lines:
            return False
        clean = []
        for ln in lines:
            if clean and ln == clean[-1] and ln.startswith(("G1 ", "G0 ")):
                continue
            clean.append(ln)
        if not clean:
            return False
        ops.append(dict(key=key, tool=tool, name=name_cn, s=s, f=f, cutter=cutter,
                        holder=holder, tag_en=tag_en[:36], note=note,
                        lines=clean, stock=stock))
        return True

    # ------------------------------------------------------------ 1 面铣
    has_face = False
    if L * W >= 18000 and T >= 8:
        has_face = True
        add_op("face", 24, "顶面见光（FD63 面铣）", 3500, 1200,
               "Φ63 面铣刀", "BT40 面铣刀柄", "D63 FACE MILL",
               "顶面 Z0 见光；FD63 S3500/F1200 余0.20/0.00；吸盘吸附",
               _face_lines(L, W, 24), "0.20/0.00")
    elif L * W >= 5000 and T >= 8:
        has_face = True
        add_op("face_d10", 11, "顶面见光（D10-J 面铣）", 3500, 1200,
               _mill_cutter(11), "BT40 弹簧夹头", "D10 FACE MILL",
               "窄长件不用 FD63：D10-J 行距 8mm 走顶面见光，S3500/F1200 余0.20/0.00",
               _face_lines(L, W, 11, step=8.0), "0.20/0.00")

    # ------------------------------------------------------------ 2 点孔
    seen = set()
    sc = []
    for h in drill_holes:
        k = (round(h["cx"], 2), round(h["cy"], 2))
        if k not in seen:
            seen.add(k)
            sc.append(k)
    if sc:
        zsp = -2.5 if (rail or T >= 20) else -2.2
        add_op("spot", 1, "中心钻点孔 %d 处 Z%.1f" % (len(sc), zsp), 3000, 200,
               "Φ6 中心钻", "BT40 钻夹头", "SPOT DRILL",
               "中心钻只浅打点 Z%.1f（标准 05: -2.7 / 其余 -2.2~-2.5），S3000/F200" % zsp,
               _canned_spot(sc, zt=zsp, f=200, s=3000))

    # ------------------------------------------------------------ 3 钻孔
    drill_face_map = {}
    z_through = (bot - 2.5) if through_mode == "fixture" else (bot + 1.0)
    for key in dkeys:
        dia, kind, dep = key
        hs = dgroups[key]
        tool = drill_tool_of[key]
        s, f = _drill_sf(dia)
        q = 2.0 if dia <= 3.5 else 3.0
        centers = []
        for h in hs:
            centers.append((h["cx"], h["cy"]))
        if kind == "through":
            zt = z_through
        else:
            if abs(hs[0]["z0"] - bot) < 0.2:
                zt = z_through
            else:
                zt = round(hs[0]["z0"], 2)
        base_key = "drill_d%s_%s" % (_fmt(dia, 1).replace(".", ""),
                                     "t" if kind == "through" else "b")
        keyn = base_key
        if any(o["key"] == keyn for o in ops):
            keyn += "_h%s" % _fmt(dep, 1).replace(".", "")
        for h in hs:
            for r, z0, z1 in h["faces"]:
                drill_face_map[(round(r, 2), round(z0, 2), round(z1, 2))] = keyn
        nm = "%d×Φ%s %s（Z%.2f）" % (len(hs), _fmt(dia, 1),
                                    "通孔" if kind == "through" else "盲孔深%.1f" % dep, zt)
        note = "G83 Q%.1f R2 啄钻 %d 处；S%d/F%d；%s" % (
            q, len(hs), s, f,
            "通孔留 1.0mm 底膜防漏真空" if kind == "through" and through_mode != "fixture"
            else ("通孔按标准单钻至 Z%.1f（入吸盘 2.5，吸盘需对应避空）" % z_through
                  if kind == "through" else "盲孔按 STEP 孔底深度"))
        add_op(keyn, tool, nm, s, f, "Φ%s 合金钻头" % _fmt(dia, 1), "BT40 钻夹头",
               "DRILL D%s" % _fmt(dia, 1), note,
               _canned_drill(centers, zt, dia, f, s, q))

    # ------------------------------------------------------------ 4 沉孔
    if cbore_holes:
        cb_groups = defaultdict(list)
        for h in cbore_holes:
            for cb in h["cbores"]:
                R = cb["R"]
                if R <= 3.1:
                    continue
                tool_r = 6 if R > 3.3 else 4
                cb_groups[tool_r].append((h["cx"], h["cy"], R, cb["depth"]))
        for tool_r in sorted(cb_groups):
            arr = cb_groups[tool_r]
            rough_lines, fin_lines = [], []
            for cx, cy, R, dep in arr:
                zf = round(-dep, 2)
                rough_lines += _circle_pocket_rough(cx, cy, R, 0.0, zf, tool_r,
                                                    feed=1500, step_z=0.5)
                fin_lines += _circle_finish(cx, cy, R, zf, tool_r + 1, feed=1200, overlap=0.15)
            sr, fr = _mill_sf(tool_r, finish=False)
            sf, ff = _mill_sf(tool_r + 1, finish=True)
            add_op("cbore_rough_d%d" % tool_r, tool_r,
                   "%d×沉孔粗铣（D%d 螺旋 0.5/层留 0.05）" % (len(arr), MILL_DIA[tool_r]),
                   sr, fr, _mill_cutter(tool_r), "BT40 钻夹头",
                   "%s CBORE ROUGH" % _mill_code(tool_r),
                   "沉孔 D%d 螺旋下刀，每层 0.5，留侧/底 0.05；口部倒角另列确认" % MILL_DIA[tool_r],
                   rough_lines, "0.05/0.05")
            add_op("cbore_finish_d%d" % (tool_r + 1), tool_r + 1,
                   "%d×沉孔精修（D%d 单层满深 +0.15 重叠）" % (len(arr), MILL_DIA[tool_r + 1]),
                   sf, ff, _mill_cutter(tool_r + 1), "BT40 钻夹头",
                   "%s CBORE FINISH" % _mill_code(tool_r + 1),
                   "沉孔精修单层满深 + 0.15 重叠；刀心 R-刀半径（刀补号 D%d）" % (tool_r + 1),
                   fin_lines, "0.00/0.00")

    # ------------------------------------------------------------ 5 大孔
    bore_finish_map = {}
    if bore_holes:
        bg = defaultdict(list)
        for h in bore_holes:
            if h["cbores"]:
                continue
            t_rough = 10 if h["r"] >= 8.0 else 8
            bg[t_rough].append(h)
        for t_rough in sorted(bg):
            arr = bg[t_rough]
            rlines, flines = [], []
            for h in arr:
                if h["kind"] == "through":
                    zf = round(bot + film, 2)
                else:
                    zf = round(h["z0"], 2)
                    if zf < bot + 0.05:
                        zf = round(bot + film, 2)
                rlines += _circle_pocket_rough(h["cx"], h["cy"], h["r"], 0.0, zf,
                                               t_rough, feed=2000, step_z=0.6)
                t_fin = t_rough + 1
                flines += _circle_finish(h["cx"], h["cy"], h["r"], zf, t_fin,
                                         feed=800, overlap=0.15)
                for r, z0, z1 in h["faces"]:
                    if r >= h["r"] - 0.05:
                        bore_finish_map[(round(r, 2), round(z0, 2), round(z1, 2))] = \
                            "bore_finish_d%d" % t_fin
            sr, fr = _mill_sf(t_rough, finish=False)
            add_op("bore_rough_d%d" % t_rough, t_rough,
                   "%d×大孔螺旋清根（D%d，0.6/层留 0.1）" % (len(arr), MILL_DIA[t_rough]),
                   sr, fr, _mill_cutter(t_rough), "BT40 弹簧夹头",
                   "%s BORE ROUGH" % _mill_code(t_rough),
                   "大孔 D%d 螺旋逐圈清根 0.6/层，留侧/底 0.05~0.1；通孔留 0.2 底膜"
                   % MILL_DIA[t_rough], rlines, "0.05/0.10")
            sf, ff = _mill_sf(t_rough + 1, finish=True)
            add_op("bore_finish_d%d" % (t_rough + 1), t_rough + 1,
                   "%d×大孔精修（D%d 单层满深 +0.15 重叠）" % (len(arr), MILL_DIA[t_rough + 1]),
                   sf, ff, _mill_cutter(t_rough + 1), "BT40 弹簧夹头",
                   "%s BORE FINISH" % _mill_code(t_rough + 1),
                   "大孔精修单层满深 + 0.15 重叠，预偏置刀心；通孔到 Z%.2f 留膜" % (bot + film),
                   flines, "0.00/0.20")

    # ------------------------------------------------------------ 6 03/04 长条多块
    if rail:
        rib_polys = [_poly_clean(p, 0.08) for p in d.get("ribs", [])]
        base_polys = [c["poly"] for c in comps if c["poly"]]
        z_rib = -16.9
        s10r, f10r = _mill_sf(10, finish=False)
        add_op("rib_clear_d10", 10,
               "上段清料（D10-C 0.6/层到 Z%.1f，留筋）" % z_rib, s10r, f10r,
               _mill_cutter(10), "BT40 弹簧夹头", "D10 CLEAR RIB AREA",
               "距筋轮廓外偏 5.1（侧留 0.1）光栅清料 0.6/层到 Z-16.9；S6500/F3500",
               _clear_layers(rib_polys, L, W, margin=5.1, zs=_zseq(0.0, z_rib, 0.6),
                             feed=3500, row_step=8.0), "0.10/0.10")
        z_low = round(bot + 0.3, 2)
        zs_low = [round(-17.0 - 0.6 * k, 2) for k in range(1, 12)]
        zs_low = [z for z in zs_low if z >= z_low - 1e-9]
        if not zs_low or abs(zs_low[-1] - z_low) > 1e-9:
            zs_low.append(z_low)
        add_op("base_clear_d10", 10,
               "下段清料/切槽（D10-C 0.6/层到 Z%.2f）" % z_low, s10r, f10r,
               _mill_cutter(10), "BT40 弹簧夹头", "D10 CLEAR BASE AREA",
               "底座轮廓外偏 5.1 清料至 Z%.2f（侧留 0.1、底留 0.25）；块间槽一并切开，S6500/F3500"
               % z_low,
               _clear_layers(base_polys, L, W, margin=5.1, zs=zs_low,
                             feed=3500, row_step=8.0), "0.10/0.25")
        if rib_polys:
            rib_fin = []
            for p in rib_polys:
                rib_fin += _contour_lines(p, [-17.0], 11, feed=1500, plunge=300,
                                          overlap=0.0, lead=3.0)
            s11, f11 = _mill_sf(11, finish=True)
            add_op("rib_finish_d10j", 11,
                   "筋轮廓精修（D10-J 单层 Z-17.0）", s11, f11,
                   _mill_cutter(11), "BT40 弹簧夹头", "D10 FINISH RIBS",
                   "沿筋轮廓 G41 D11=5.0 单层满深 Z-17.0；S7500/F1500", rib_fin, "0.00/0.00")
        base_fin = []
        for p in base_polys:
            base_fin += _contour_lines(p, [round(bot + film, 2)], tool_finish,
                                       feed=1500, plunge=300, overlap=0.15, lead=5.0)
        sf9, ff9 = _mill_sf(tool_finish, finish=True)
        add_op("base_finish_d8j", tool_finish,
               "底座外形精修（D%d 单层满深 Z%.2f 留 0.25 膜）"
               % (MILL_DIA[tool_finish], bot + film),
               sf9, ff9, _mill_cutter(tool_finish), "BT40 弹簧夹头",
               "%s FINISH BASE" % _mill_code(tool_finish),
               "沿底座外形 G41 D%d=4.0 单层满深 Z%.2f（留 0.25 底膜）+0.15 重叠"
               % (tool_finish, bot + film), base_fin, "0.00/0.25")

    # ------------------------------------------------------------ 7 普通件外形粗/精
    if not rail:
        polys = [c["poly"] for c in comps if c["poly"]]
        if polys:
            z_rough = round(bot + 0.3, 2)
            pstep = float(d.get("profile_step", 0.6))
            rz = _zseq(0.0, z_rough, pstep)
            rough_lines = []
            for p in polys:
                rough_lines += _contour_lines(
                    p, rz, tool_rough,
                    feed=3500 if tool_rough in (8, 10) else 2500,
                    plunge=300, overlap=0.0, lead=6.0)
            sr, fr = _mill_sf(tool_rough, finish=False)
            add_op("profile_rough_d%d" % tool_rough, tool_rough,
                   "外形粗铣（%s 0.6/层到 Z%.2f 留 0.1）" % (_mill_code(tool_rough), z_rough),
                   sr, fr, _mill_cutter(tool_rough), "BT40 弹簧夹头",
                   "%s ROUGH PROFILE" % _mill_code(tool_rough),
                   "G41 D%d=%.1f 沿外形 0.6/层到 Z%.2f（侧留 0.1 / 底留 0.3），S%d/F%d；"
                   "吸盘吸附留底膜" % (tool_rough, D_TABLE[tool_rough], z_rough, sr, fr),
                   rough_lines, "0.10/0.30")
            z_fin = round(bot + film, 2)
            fin_lines = []
            for p in polys:
                fin_lines += _contour_lines(p, [z_fin], tool_finish,
                                            feed=1500, plunge=300, overlap=0.15, lead=6.0)
            sf, ff = _mill_sf(tool_finish, finish=True)
            add_op("profile_finish_d%d" % tool_finish, tool_finish,
                   "外形精铣（%s 单层满深 Z%.2f 留 %.2f 膜）"
                   % (_mill_code(tool_finish), z_fin, film),
                   sf, ff, _mill_cutter(tool_finish), "BT40 弹簧夹头",
                   "%s FINISH PROFILE" % _mill_code(tool_finish),
                   "G41 D%d=%.1f 单层满深 Z%.2f（留 %.2f 底膜不切穿）+0.15 重叠，S%d/F%d"
                   % (tool_finish, D_TABLE[tool_finish], z_fin, film, sf, ff),
                   fin_lines, "0.00/0.20")

    # ------------------------------------------------------------ 8 外轮廓顶边倒角 T18
    if not rail:
        polys = [c["poly"] for c in comps if c["poly"]]
        if polys:
            ch_lines = []
            for p in polys:
                p0, p1 = p[0], p[1]
                dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                L1 = math.hypot(dx, dy) or 1.0
                ux, uy = dx / L1, dy / L1
                lead = (p0[0] - ux * 5.0, p0[1] - uy * 5.0)
                pe = p[-1]
                ex, ey = p0[0] - pe[0], p0[1] - pe[1]
                Le = math.hypot(ex, ey) or 1.0
                ex, ey = ex / Le, ey / Le
                exitp = (p0[0] + ex * 5.0, p0[1] + ey * 5.0)
                ch_lines += ["G0 X%.3f Y%.3f" % lead, "G0 Z3.", "G1 Z-0.5 F300.",
                             "G1 X%.3f Y%.3f F2000." % (p0[0], p0[1])]
                for q in p[1:]:
                    ch_lines.append("G1 X%.3f Y%.3f" % q)
                ch_lines += ["G1 X%.3f Y%.3f" % exitp,
                             "G1 X%.3f Y%.3f" % (exitp[0] + ex * 4.0, exitp[1] + ey * 4.0),
                             "G0 Z3."]
            small = max(L, W) <= 60
            add_op("chamfer_outer", 18,
                   "外轮廓顶边倒角 C0.5（T18 D6 倒角刀）", 5000 if small else 7500,
                   600 if small else 2000, "Φ6 倒角刀 90°", "BT40 钻夹头",
                   "D6 CHAMFER OUTER",
                   "90° V 刀刀尖对零 Z-0.5、刀心在棱边（不偏 0.5）沿外形走一圈；"
                   "孔口/锪锥面另列确认", ch_lines, "0.00/0.00")

    # ------------------------------------------------------------ 9 拆 4 支程序
    n_prog = int(d.get("n_prog", 1) or 1)
    job_list = []
    if n_prog <= 1 or len(ops) <= n_prog:
        job_list = [dict(prog="O0010", title="OP10 顶面朝上（吸盘）", ops=ops)]
    else:
        main_keys = ("face", "spot", "profile_", "rib_", "base_", "chamfer")
        main_ops, other = [], []
        for o in ops:
            if any(o["key"].startswith(pre) for pre in main_keys):
                main_ops.append(o)
            else:
                other.append(o)
        take = max(1, len(other) // 4) if other else 0
        j1 = main_ops + other[:take]
        rest = other[take:]
        groups = [j1]
        left = n_prog - 1
        for g in range(left):
            cnt = int(math.ceil(len(rest) / float(left - g)))
            groups.append(rest[:cnt])
            rest = rest[cnt:]
        for gi, grp in enumerate(groups):
            if not grp:
                continue
            prog = "O%04d" % (10 * (gi + 1))
            job_list.append(dict(prog=prog,
                                 title="OP10 顶面朝上（吸盘，工件层 %d）" % (gi + 1),
                                 ops=grp))
        job_list = [j for j in job_list if j["ops"]]

    # ------------------------------------------------------------ 10 工步对象
    def _op(o):
        return Op(key=o["key"], tool=o["tool"], name=o["name"], s=o["s"], f=o["f"],
                  cutter=o["cutter"], holder=o["holder"],
                  time=round(max(0.1, _est(o["lines"])), 1),
                  note=o["note"], lines=o["lines"], stock=o.get("stock", "0.00/0.00"),
                  tag_en=o["tag_en"])
    setup_txt = ("真空吸盘吸附，X/Y 分中，Z 顶零（G54 直接分中；04 标准单 X 见示意图，本版按 bbox 居中）"
                 if "A07-006" in name else "真空吸盘吸附，X/Y 分中，Z 顶零（G54 直接分中）")
    job_objs = []
    for j in job_list:
        job_objs.append(NCJob(
            prog=j["prog"], title=j["title"], setup=setup_txt,
            z0="Z0 = 顶面（零件厚 %.1f，底面 Z%.1f）；外形留 %.2f 底膜不切穿" % (T, bot, film),
            tag_en=("OP10 TOP FACE UP / VACUUM CHUCK / LAYER %s" % j["prog"][-2:]),
            z0_en="Z0 = TOP FACE; BOTTOM Z%.1f; %.2f FILM LEFT" % (bot, film),
            offset=(0.0, 0.0),
            ops=[_op(o) for o in j["ops"]]))

    # ------------------------------------------------------------ 11 cover 核销
    face_key = "face" if any(o["key"] == "face" for o in ops) else (
        "face_d10" if any(o["key"] == "face_d10" for o in ops) else None)
    prof_fin_key = None
    for o in ops:
        if o["key"].startswith("base_finish") or o["key"].startswith("profile_finish"):
            prof_fin_key = o["key"]
    cbore_fin_keys = [o["key"] for o in ops if o["key"].startswith("cbore_finish")]
    cbore_fin = cbore_fin_keys[0] if cbore_fin_keys else None
    cylmap = {}
    for k, v in drill_face_map.items():
        cylmap[k] = v
    for k, v in bore_finish_map.items():
        cylmap[k] = v
    if cbore_holes and cbore_fin:
        for h in cbore_holes:
            for r, z0, z1 in h["faces"]:
                if any(abs(r - cb["R"]) < 0.05 for cb in h["cbores"]):
                    cylmap[(round(r, 2), round(z0, 2), round(z1, 2))] = cbore_fin
    cover = []
    missing_feats = []
    for ent in d.get("cover_feats", []):
        (kind, sig) = ent[0]
        cnt = ent[1] if len(ent) > 1 else 1
        disp, note = "confirm", "通用编译器未自动加工（见工单确认项）"
        if kind == "plane_z":
            try:
                z = float(sig.replace("z", ""))
                if abs(z - top) < 0.05:
                    if face_key:
                        disp, note = "cut", face_key
                    else:
                        disp, note = "keep", "顶面为来料基准面（标准单本件不面铣），Z0 顶零"
                elif abs(z - bot) < 0.05:
                    disp, note = "keep", "底面为吸盘基准；外形精铣留 %.2f 膜不切穿" % film
                else:
                    disp, note = "confirm", "台阶/型腔底面 Z%.2f：本版未自动清根（见确认项）" % z
            except Exception:
                pass
        elif kind == "cyl":
            m = re.match(r"R([\d.]+)\s+z(-?[\d.]+)\.\.(-?[\d.]+)", sig)
            if m:
                rr = round(float(m.group(1)), 2)
                za = round(float(m.group(2)), 2)
                zb = round(float(m.group(3)), 2)
                kk = cylmap.get((rr, za, zb))
                if kk and any(o["key"] == kk for o in ops):
                    disp, note = "cut", kk
                else:
                    disp, note = "confirm", (
                        "柱面 R%.2f Z%.2f..%.2f 未匹配到自动工步（台阶/型腔/边界弧，见确认项）"
                        % (rr, za, zb))
        elif kind == "cone":
            disp, note = "confirm", "STEP 已有锥面/倒角（锪口/倒角边），本版仅外轮廓顶边倒角；其余待按图补或人工"
        elif kind == "cham_plane":
            disp, note = "confirm", "斜面/倒角边：本版未自动加工（见确认项）"
        else:
            disp, note = "confirm", "非Z轴柱面/圆环/其他面：本版未自动加工（侧孔/槽等，见确认项）"
        if disp == "confirm":
            missing_feats.append("%s %s" % (kind, sig))
        cover.append((kind, sig, disp, note))

    # ------------------------------------------------------------ 12 features/conflicts
    feats = []
    for h in all_holes:
        if h["cbores"]:
            cb = h["cbores"][0]
            feats.append(dict(kind="cbore", x=h["cx"], y=h["cy"], d=2 * cb["R"],
                              d2=h["dia"], tag="Φ%s 沉孔深 %.1f / Φ%s"
                              % (_fmt(2 * cb["R"], 1), cb["depth"], _fmt(h["dia"], 1))))
        else:
            feats.append(dict(kind="hole", x=h["cx"], y=h["cy"], d=h["dia"],
                              tag="Φ%s %s" % (_fmt(h["dia"], 1),
                                              "通" if h["kind"] == "through"
                                              else "盲深%.1f" % h["depth"])))
    fseen = set()
    f2 = []
    for f in feats:
        k = (round(f["x"], 2), round(f["y"], 2), round(f["d"], 2))
        if k not in fseen:
            fseen.add(k)
            f2.append(f)
    feats = f2
    blank = (round(L + 5.0, 1), round(W + 5.0, 1), round(T + 2.0, 1))
    conflicts = []
    conflicts.append(
        "【输入与二版口径】NX .prt 经 xtopen 解析 XT 流→STEP→几何编译；本版按 2026-12-22 标准程序单工艺升级："
        "吸盘/X/Y 分中/Z 顶零、G54 直接分中、不切穿留底膜（外形 %.2f，通孔 %s）、"
        "D-刀号/参数/刀补号=刀号（T24 FD63、T1 中心钻、T18 倒角、D2~D11 粗/精、T12~T21 钻头）。"
        % (film, "按标准入吸盘 2.5" if through_mode == "fixture" else "留 1.0 膜"))
    conflicts.append(
        "【毛坯与装夹】毛坯 %s×%s×%s 假设（单边 2.5、厚 +2）；吸盘吸附底面（可牺牲吸盘表面），"
        "X/Y 分中、Z 顶零；外形四周留 %.2f 底膜不切穿，拆件后去膜/去毛刺；通孔%s。"
        % (_fmt(blank[0], 0), _fmt(blank[1], 0), _fmt(blank[2], 0), film,
           "按标准单钻至板厚下 2.5（吸盘对应位需避空/可牺牲）" if through_mode == "fixture"
           else "钻到板厚-1 留 1.0 底膜防漏真空，拆件后铰/通"))
    if rail:
        conflicts.append(
            "【长条多块】03/04 为同一毛坯上 %d 块 60×63×23 辅助支撑块（节距 71、间隙 11）："
            "上段 D10-C 清料留 4 条筋（到 Z-16.9）、D10-J 筋轮廓 Z-17.0；下段 D10-C 清料/切槽到 Z-22.7、"
            "D8-J 底座外形单层 Z-22.75 留 0.25 膜。倒角/4R0.5 未自动生成（列确认项）；"
            "STEP 特征核销以单块为基准（体积 %.0f，整板 %d 块）。"
            % (rail["n"], d.get("vol", 0.0), rail["n"]))
    if d.get("components") and not rail:
        conflicts.append(
            "【多体排版】02 一板多件：主板（130×117）+ 右侧两小座（38×57.5），同板 178×125×10 上分别钻/沉孔/铣外形；"
            "Φ50 座孔与 Φ49.6 垫片未纳入自动刀路（列确认项），需确认是否另序加工。")
    if n_prog > 1:
        conflicts.append(
            "【程序拆分】05/06 按标准单拆 %d 支程序（O0010~O00%d，工件层 1~%d）；本版按工步类型拆分并共用同一次"
            "吸盘装夹，标准单 4 个工件层为 NX 工艺分层，具体层间对应需按现场刀具寿命/程序管理确认。"
            % (n_prog, n_prog * 10, n_prog))
    if not rail:
        conflicts.append(
            "【未自动覆盖的几何】01/07/09/11 等件的内部型腔/台阶/槽、05/06 的复杂侧面/槽系（03/04 的筋已清）、"
            "02 的座孔垫片：通用编译器只生成可确定的顶面孔/沉孔/大孔/外轮廓；cover 中 confirm 项（%d 组）须按图/3D"
            " 确认后另补，不要直接按本程序切完全部特征。" % len(missing_feats))
    conflicts.append(
        "【倒角/去毛刺】本版 T18 只走外轮廓顶边 C0.5（刀尖对零 Z-0.5、刀心在棱边）；孔口/沉孔口/台阶内角/型腔边"
        "未倒角（STEP 已有锥面记 cover confirm）；未注倒角与去毛刺是否人工请在首件前确认。")
    conflicts.append(
        "【备刀/参数】需备：FD63 面铣（T24，大件）、D10 粗/精（T10/T11）、D8 粗/精（T8/T9）、D6 粗/精（T6/T7，沉孔）、"
        "D4 粗/精备用（T4/T5）、Φ6 中心钻（T1）、Φ6 倒角刀 90°（T18）、钻头按各件工步表（T12~T23）；"
        "开粗 F3500/F3000、精修 F1500 为铝件标准单口径，6061/待确认材料首件试切微调 S/F 与刀补 D 值。")
    if through_mode == "fixture":
        conflicts.append(
            "【吸盘避空】本件通孔按标准单钻到板厚下 2.5mm（入吸盘）；吸盘表面对应孔位需有避空槽/牺牲层，"
            "否则漏真空或钻伤吸盘；若现场吸盘不能避空，请改 through_mode=film 重出（通孔留 1mm 膜）。")
    conflicts.append(
        "【工时口径】「切削用时」仅工步时间列求和（程控切削），装夹/去毛刺/首检/手攻无定额依据不计入；"
        "本版按 F/S 估算，仅作排产参考，现场按实际上浮。")

    sim_grid = 0.8 if rail else (0.25 if L * W < 15000 else (0.4 if L * W < 90000 else 0.6))
    stock_zt = 1.0 if has_face else 0.0
    st = (round(-L / 2 - 2.5, 2), round(-W / 2 - 2.5, 2),
          round(L / 2 + 2.5, 2), round(W / 2 + 2.5, 2),
          round(bot - 1.0, 2), round(top + stock_zt, 2))
    sim_jobs = {j.prog: dict(stock=st) for j in job_objs}

    board = Board(
        name=name, title=title,
        L=L, W=W, T=T,
        corner=0.0,
        blank=blank,
        material=d.get("material", "6061（待确认）"),
        deburr=0.0,
        coord="G54",
        offset_via="direct",
        mode="table",
        volume_ref=d.get("vol"),
        conflicts=conflicts,
        features=feats,
        cover=cover,
        jobs=job_objs,
        sim=dict(grid=sim_grid, d_table=D_TABLE, jobs=sim_jobs,
                 floor_allow=(2.0 if through_mode == "fixture" else 0.5)),
    )
    board.gen_view = True
    board.max_bore_r = float(d.get("max_bore_r", 35.0))
    return board
