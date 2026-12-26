# -*- coding: utf-8 -*-
"""STEP 自检：拓扑闭合 + 包围盒 + 面朝向 + 体积（柱面解析积分）。

用法：
    python3 chk_step.py <file.step> [--spec specs/c06.py] [--quiet]

体积是关键指标：柱面若用扇形三角化会严重偏小（折叠面），必须用解析式。
"""
import re
import os
import sys
import math
import tempfile
import subprocess

NARC = 48

FREECAD_CANDIDATES = [
    os.environ.get("FREECAD_CMD", ""),
    "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
    "/usr/bin/freecadcmd",
    "/usr/bin/FreeCADCmd",
    "/usr/local/bin/freecadcmd",
    "/usr/lib/freecad/bin/freecadcmd",
    "/usr/lib/freecad/bin/FreeCADCmd",
    "/usr/lib/freecad-python3/bin/freecadcmd",
    "/usr/lib/freecad-python3/bin/FreeCADCmd",
    "C:/Program Files/FreeCAD/bin/freecadcmd.exe",
]


def freecad_cmd():
    """FreeCAD 命令行路径：优先 FREECAD_CMD，其次各平台常见安装位置；没有就返回 None。"""
    for p in FREECAD_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return None


def volume_fc(path, timeout=180):
    """用 FreeCAD(OpenCASCADE) 独立复核体积/面积，返回 dict 或 None（未装 FreeCAD）。

    为什么要它：本文件的体积是逐面解析积分，遇到「朝向告警 > 0」的客户文件
    （面环绕向与 same_sense 矛盾、柱面被拆成整圆/半圆混合）会给出偏差值
    （实例：TMC2400-A02-006 客户 STEP 自算 7514.1，FreeCAD 实测 7146.45，差 5%）。
    这类文件一律以本函数为准，别拿自算值去和 spec 的解析体积比。
    """
    cmd = freecad_cmd()
    if not cmd:
        return None
    code = (
        "import sys, Part\n"
        "s = Part.Shape()\n"
        "s.read(sys.argv[-1])\n"
        "print('FCVOL|%.4f|%.4f|%d|%d|%d' % (s.Volume, s.Area,\n"
        "      len(s.Faces), len(s.Edges), len(s.Solids)))\n"
    )
    fd, sp = tempfile.mkstemp(suffix=".py", text=True)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(code)
        out = subprocess.run([cmd, sp, os.path.abspath(path)],
                             capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return None
    finally:
        try:
            os.unlink(sp)
        except OSError:
            pass
    for line in out.splitlines():
        if line.startswith("FCVOL|"):
            v, ar, nf, ne, ns = line.split("|")[1:]
            return dict(volume=float(v), area=float(ar), faces=int(nf),
                        edges=int(ne), solids=int(ns))
    return None


def load(path):
    txt = open(path, encoding="latin-1", errors="ignore").read()
    body = txt.split("DATA;", 1)[1].split("ENDSEC;")[0]
    ent = {}
    for m in re.finditer(r"#(\d+)\s*=\s*(.*?);\s*$", body, re.M):
        ent[int(m.group(1))] = m.group(2)
    return ent


def refs(s):
    return [int(x) for x in re.findall(r"#(\d+)", s)]


def parse(ent):
    CP, DIRV, AXP, VP = {}, {}, {}, {}
    for i, s in ent.items():
        if s.startswith("CARTESIAN_POINT"):
            v = re.search(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(([^)]*)\)", s)
            CP[i] = tuple(float(x) for x in v.group(1).split(","))
        elif s.startswith("DIRECTION"):
            v = re.search(r"DIRECTION\s*\(\s*'[^']*'\s*,\s*\(([^)]*)\)", s)
            DIRV[i] = tuple(float(x) for x in v.group(1).split(","))
        elif s.startswith("AXIS2_PLACEMENT_3D"):
            AXP[i] = refs(s)[0]
    for i, s in ent.items():
        if s.startswith("VERTEX_POINT"):
            VP[i] = CP[refs(s)[0]]

    CIR, RAD, CAX = {}, {}, {}
    for i, s in ent.items():
        if s.startswith("CIRCLE"):
            mm = re.match(r"CIRCLE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*([-0-9.Ee+]+)\s*\)", s)
            CIR[i] = int(mm.group(1))
            RAD[i] = float(mm.group(2))
            CAX[i] = DIRV[refs(ent[CIR[i]])[1]]

    PLN, CYL, CONE = {}, {}, {}
    for i, s in ent.items():
        if s.startswith("PLANE"):
            PLN[i] = refs(s)[0]
        elif s.startswith("CYLINDRICAL_SURFACE"):
            mm = re.match(r"CYLINDRICAL_SURFACE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*([-0-9.Ee+]+)\s*\)", s)
            a2 = refs(ent[int(mm.group(1))])
            CYL[i] = (CP[a2[0]], DIRV[a2[1]], DIRV[a2[2]], float(mm.group(2)))
        elif s.startswith("CONICAL_SURFACE"):
            mm = re.match(r"CONICAL_SURFACE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*([-0-9.Ee+]+)\s*,\s*([-0-9.Ee+]+)\s*\)", s)
            a2 = refs(ent[int(mm.group(1))])
            CONE[i] = (CP[a2[0]], DIRV[a2[1]], DIRV[a2[2]], float(mm.group(2)), float(mm.group(3)))

    ED, OE, LP, BD, FC = {}, {}, {}, {}, []
    for i, s in ent.items():
        if s.startswith("EDGE_CURVE"):
            r = refs(s)
            ED[i] = (r[0], r[1], r[2], ".T." in s)
        elif s.startswith("ORIENTED_EDGE"):
            OE[i] = (refs(s)[0], ".T." in s)
        elif s.startswith("EDGE_LOOP"):
            LP[i] = refs(s)
        elif s.startswith("FACE_OUTER_BOUND") or s.startswith("FACE_BOUND"):
            BD[i] = refs(s)[0]
        elif s.startswith("ADVANCED_FACE"):
            m = re.match(r"ADVANCED_FACE\s*\(\s*'[^']*'\s*,\s*\(([^)]*)\)\s*,\s*#(\d+)\s*,\s*(\.T\.|\.F\.)\s*\)", s)
            FC.append((i, [int(x) for x in re.findall(r"#(\d+)", m.group(1))],
                       int(m.group(2)), m.group(3) == ".T."))
    return dict(CP=CP, DIRV=DIRV, AXP=AXP, VP=VP, CIR=CIR, RAD=RAD, CAX=CAX,
                PLN=PLN, CYL=CYL, CONE=CONE, ED=ED, OE=OE, LP=LP, BD=BD, FC=FC)


# ------------------------------------------------------------------ 圆弧离散
_HAND = {(1, 2): 1.0, (0, 2): -1.0, (0, 1): 1.0}


def arc_pts(P, c, r, v1, v2, ccw, axis):
    """按圆轴方向决定投影平面与旋向（不能靠顶点坐标猜轴）。"""
    p0, p1 = P['VP'][v1], P['VP'][v2]
    k = max(range(3), key=lambda q: abs(axis[q]))
    i0, i1 = (1, 2) if k == 0 else ((0, 2) if k == 1 else (0, 1))
    inc = (axis[k] * _HAND[(i0, i1)] > 0) == ccw
    a0 = math.atan2(p0[i1] - c[i1], p0[i0] - c[i0])
    a1 = math.atan2(p1[i1] - c[i1], p1[i0] - c[i0])
    if inc:
        while a1 <= a0 + 1e-9:
            a1 += 2 * math.pi
    else:
        while a1 >= a0 - 1e-9:
            a1 -= 2 * math.pi
    out = []
    for j in range(NARC + 1):
        t = a0 + (a1 - a0) * j / NARC
        q = list(c)
        q[i0] = c[i0] + r * math.cos(t)
        q[i1] = c[i1] + r * math.sin(t)
        out.append(tuple(q))
    return out


def loop_poly(P, oes):
    poly = []
    for o in oes:
        ei, fwd = P['OE'][o]
        v1, v2, cid, esame = P['ED'][ei]
        if cid in P['CIR']:
            q = arc_pts(P, P['CP'][P['AXP'][P['CIR'][cid]]], P['RAD'][cid], v1, v2,
                        esame, P['CAX'][cid])
            if not fwd:
                q = q[::-1]
            poly.extend(q[1:] if poly else q)
        else:
            poly.append(P['VP'][v1] if fwd else P['VP'][v2])
    while len(poly) > 1 and max(abs(poly[-1][k] - poly[0][k]) for k in range(3)) < 1e-9:
        poly.pop()
    return poly


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def crs(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def fan_volume(poly):
    """平面/锥面的扇形积分：Σ (1/6) a·(b×c)。"""
    tot = 0.0
    for k in range(1, len(poly) - 1):
        tot += dot(poly[0], crs(poly[k], poly[k + 1])) / 6.0
    return tot


def check(path, expect_volume=None, quiet=False):
    ent = load(path)
    P = parse(ent)
    err, warn = [], []

    # ---------------------------------------------------------- 1 拓扑
    use = {}
    for ei_o, (ei, fwd) in P['OE'].items():
        use.setdefault(ei, []).append(fwd)
    for ei, lst in use.items():
        if len(lst) != 2:
            err.append("边 #%d 被使用 %d 次" % (ei, len(lst)))
        elif lst[0] == lst[1]:
            err.append("边 #%d 两次同向" % ei)
    for ei in P['ED']:
        if ei not in use:
            err.append("边 #%d 未被引用" % ei)

    inloop = {}
    for li, oes in P['LP'].items():
        for o in oes:
            inloop.setdefault(o, []).append(li)
        pts = []
        for o in oes:
            ei, fwd = P['OE'][o]
            v1, v2 = P['ED'][ei][0], P['ED'][ei][1]
            pts.append((v1, v2) if fwd else (v2, v1))
        for k in range(len(pts)):
            if pts[k][1] != pts[(k + 1) % len(pts)][0]:
                err.append("环 #%d 第 %d 条不连续" % (li, k))
    for o in P['OE']:
        if o not in inloop:
            err.append("有向边 #%d 未进环" % o)
        elif len(inloop[o]) != 1:
            err.append("有向边 #%d 进了 %d 个环" % (o, len(inloop[o])))

    # ---------------------------------------------------------- 2 包围盒
    vs = list(P['VP'].values())
    bb = [min(v[k] for v in vs) for k in range(3)] + [max(v[k] for v in vs) for k in range(3)]

    # ---------------------------------------------------------- 3 面朝向 + 体积
    NM = {}
    fn = os.path.join(os.path.dirname(path), "_faces.txt")
    if os.path.exists(fn):
        for line in open(fn):
            q = line.split()
            if len(q) == 2:
                NM[int(q[0])] = q[1]

    vol = 0.0
    grp, badp, badc = {}, 0, 0
    for fid, bs, surf, same in P['FC']:
        if not bs:
            err.append("面 #%d 无 bound" % fid)
            continue
        if surf in P['PLN']:
            ax = P['DIRV'][refs(ent[P['PLN'][surf]])[1]]
            if not same:
                ax = tuple(-v for v in ax)
            poly = loop_poly(P, P['LP'][P['BD'][bs[0]]])
            nx = ny = nz = 0.0                        # Newell
            for i in range(len(poly)):
                a2, b2 = poly[i], poly[(i + 1) % len(poly)]
                nx += (a2[1] - b2[1]) * (a2[2] + b2[2])
                ny += (a2[2] - b2[2]) * (a2[0] + b2[0])
                nz += (a2[0] - b2[0]) * (a2[1] + b2[1])
            if nx * ax[0] + ny * ax[1] + nz * ax[2] <= 1e-7:
                badp += 1
                warn.append("平面 #%d (%s) 绕向与法向不符" % (fid, NM.get(fid, "?")))
            tot = sum(fan_volume(loop_poly(P, P['LP'][P['BD'][b]])) for b in bs)

        elif surf in P['CYL']:
            c, a2, u2, r = P['CYL'][surf]
            w2 = crs(a2, u2)
            poly = loop_poly(P, P['LP'][P['BD'][bs[0]]])
            th, vv, prev, acc = [], [], None, 0.0
            for p in poly:
                d = (p[0] - c[0], p[1] - c[1], p[2] - c[2])
                vv.append(dot(d, a2))
                t0 = math.atan2(dot(d, w2), dot(d, u2))
                if prev is None:
                    acc = t0                     # 必须保留绝对角，否则 sin/cos 项失真
                else:
                    dd = t0 - prev
                    while dd > math.pi:
                        dd -= 2 * math.pi
                    while dd < -math.pi:
                        dd += 2 * math.pi
                    acc += dd
                prev = t0
                th.append(acc)
            area = (sum(th[i] * vv[i + 1] - th[i + 1] * vv[i] for i in range(len(th) - 1))
                    + th[-1] * vv[0] - th[0] * vv[-1])
            if (area > 0) != same:
                badc += 1
                warn.append("柱面 #%d (%s) (θ,v) 绕向不符 same=%s" % (fid, NM.get(fid, "?"), same))
            t0, t1 = min(th), max(th)
            v0, v1 = min(vv), max(vv)
            cu, cw = dot(c, u2), dot(c, w2)
            val = (cu * (math.sin(t1) - math.sin(t0))
                   - cw * (math.cos(t1) - math.cos(t0)) + r * (t1 - t0))
            sg = 1.0 if same else -1.0
            tot = sg * r * (v1 - v0) * val / 3.0   # 解析积分，不能扇形近似

        elif surf in P['CONE']:
            c, a2, u2, r0, ang = P['CONE'][surf]
            w2 = crs(a2, u2)
            poly = loop_poly(P, P['LP'][P['BD'][bs[0]]])
            tt, ss, pv, ac = [], [], None, 0.0
            for p in poly:
                d = (p[0] - c[0], p[1] - c[1], p[2] - c[2])
                ss.append(dot(d, a2))
                t0 = math.atan2(dot(d, w2), dot(d, u2))
                if pv is None:
                    ac = t0
                else:
                    dd = t0 - pv
                    while dd > math.pi:
                        dd -= 2 * math.pi
                    while dd < -math.pi:
                        dd += 2 * math.pi
                    ac += dd
                pv = t0
                tt.append(ac)
            ar = (sum(tt[i] * ss[i + 1] - tt[i + 1] * ss[i] for i in range(len(tt) - 1))
                  + tt[-1] * ss[0] - tt[0] * ss[-1])
            if (ar > 0) != same:
                badc += 1
                warn.append("锥面 #%d (%s) (θ,s) 绕向不符 same=%s" % (fid, NM.get(fid, "?"), same))
            tot = sum(fan_volume(loop_poly(P, P['LP'][P['BD'][b]])) for b in bs)

        else:
            tot = sum(fan_volume(loop_poly(P, P['LP'][P['BD'][b]])) for b in bs)

        vol += tot
        nm = NM.get(fid, "?")
        grp[nm] = grp.get(nm, 0.0) + tot

    dev = None
    if expect_volume:
        dev = 100.0 * (vol - expect_volume) / expect_volume

    fc = None
    if not os.environ.get("CNC_NO_FC"):
        fc = volume_fc(path)
    # 自算值只在「零朝向告警」时可与解析体积直接比；有告警时以 FreeCAD 为准
    v_ref = vol if (fc is None or not warn) else fc["volume"]
    if expect_volume and v_ref != vol:
        dev = 100.0 * (v_ref - expect_volume) / expect_volume

    if not quiet:
        print("文件 %s" % os.path.basename(path))
        print("面 %d  边 %d  顶点 %d" % (len(P['FC']), len(P['ED']), len(P['VP'])))
        print("包围盒 X %.3f..%.3f  Y %.3f..%.3f  Z %.3f..%.3f"
              % (bb[0], bb[3], bb[1], bb[4], bb[2], bb[5]))
        print("尺寸 %.3f x %.3f x %.3f" % (bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]))
        if fc:
            print("体积 %.1f mm3（FreeCAD 复核；自算 %.1f，告警 %d 条时不采信）"
                  % (fc["volume"], vol, len(warn)))
        else:
            print("体积 %.1f mm3" % vol)
        if dev is not None:
            print("解析体积 %.1f mm3   偏差 %+.2f%%   质量 %.1f g（铝 2.70）"
                  % (expect_volume, dev, v_ref * 2.70 / 1000.0))
        for k in sorted(grp):
            print("    %-6s %12.2f" % (k, grp[k]))
        print("拓扑错误 %d 条" % len(err))
        for e in err[:15]:
            print("  !", e)
        print("朝向告警 %d 条（平面 %d / 柱面锥面 %d）" % (len(warn), badp, badc))
        for w in warn[:15]:
            print("  !", w)

    return dict(faces=len(P['FC']), edges=len(P['ED']), verts=len(P['VP']),
                bbox=bb, volume=vol, volume_fc=(fc["volume"] if fc else None),
                vol_best=v_ref, expect=expect_volume, dev=dev,
                err=err, warn=warn, groups=grp)


def main():
    import importlib.util
    a = sys.argv[1:]
    if not a:
        print("用法：python3 chk_step.py <file.step> [--spec specs/c06.py] [--quiet]")
        sys.exit(1)
    path = a[0]
    spec_p = a[a.index("--spec") + 1] if "--spec" in a else None
    expect = None
    if spec_p:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        ms = importlib.util.spec_from_file_location("pspec", spec_p)
        mod = importlib.util.module_from_spec(ms)
        ms.loader.exec_module(mod)
        expect = mod.SPEC.volume_analytic
    r = check(path, expect, quiet="--quiet" in a)
    sys.exit(1 if r["err"] else 0)


if __name__ == "__main__":
    main()
