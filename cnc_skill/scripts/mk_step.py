# -*- coding: utf-8 -*-
"""spec -> STEP AP214 B-rep。

支持拓扑（其它组合会明确报错，不做静默降级）：
  A. 纯板 + 四角倒角
  B. 板 + 顶面沉窝（stadium）+ 同心贯通槽（槽顶接到沉窝底）
  C. 任意端面孔（轴线水平，带钻尖锥底）
"""
import os
import math

from geom import Fr, Band, StepWriter, stadium, circ2, outer_loop


def _end_segs(loop2d, L, W):
    """找出外轮廓里 x 或 y 为常数的四条端面段（左 x=0 / 右 x=L / 后 y=W / 前 y=0）。"""
    res = {}
    for i, g in enumerate(loop2d):
        if g[0] != 'L':
            continue
        a, b = g[1], g[2]
        if abs(a[0] - b[0]) < 1e-9:                 # 竖段 -> x 常数
            if abs(a[0]) < 1e-9:
                res['L'] = i
            elif abs(a[0] - L) < 1e-9:
                res['R'] = i
        elif abs(a[1] - b[1]) < 1e-9:               # 横段 -> y 常数
            if abs(a[1]) < 1e-9:
                res['B'] = i
            elif abs(a[1] - W) < 1e-9:
                res['F'] = i
    return res


def _wall_faces(sw, out, bd, inner=True, skip=()):
    """回转壁面。inner=True：材料在环外（孔壁），法向朝内。"""
    n = len(bd.segs)
    for i, g in enumerate(bd.segs):
        if i in skip:
            continue
        a, b = (g[1], g[2]) if g[0] == 'L' else (g[3], g[4])
        A0 = bd.fr.p(a, bd.t0)
        A1 = bd.fr.p(a, bd.t1)
        if g[0] == 'L':
            dx, dy = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(dx, dy)
            ux, uy = dx / ln, dy / ln
            if inner:
                nv = (-uy, ux)
                lp = [sw.oe(bd.e1[i], True), sw.oe(bd.ve[(i + 1) % n], False),
                      sw.oe(bd.e0[i], False), sw.oe(bd.ve[i], True)]
            else:
                nv = (uy, -ux)
                lp = [sw.oe(bd.e0[i], True), sw.oe(bd.ve[(i + 1) % n], True),
                      sw.oe(bd.e1[i], False), sw.oe(bd.ve[i], False)]
            n3 = (bd.fr.u[0] * nv[0] + bd.fr.v[0] * nv[1],
                  bd.fr.u[1] * nv[0] + bd.fr.v[1] * nv[1],
                  bd.fr.u[2] * nv[0] + bd.fr.v[2] * nv[1])
            t3 = (bd.fr.u[0] * ux + bd.fr.v[0] * uy,
                  bd.fr.u[1] * ux + bd.fr.v[1] * uy,
                  bd.fr.u[2] * ux + bd.fr.v[2] * uy)
            out.append(("wall", sw.face(sw.plane(A0, n3, t3), True, [sw.loop(lp)])))
        else:
            _, C, R, A, B, ccw = g
            # 环的走向：孔壁（inner）与直线分支保持一致用 e1 起；外轮廓用 e0 起。
            if inner:
                lp = [sw.oe(bd.e1[i], True), sw.oe(bd.ve[(i + 1) % n], False),
                      sw.oe(bd.e0[i], False), sw.oe(bd.ve[i], True)]
                same = False
            else:
                lp = [sw.oe(bd.e0[i], True), sw.oe(bd.ve[(i + 1) % n], True),
                      sw.oe(bd.e1[i], False), sw.oe(bd.ve[i], False)]
                # 外轮廓弧：凸弧（ccw=True，圆心在材料内）法向背轴心 -> True；
                #             凹弧/阴角（ccw=False）法向朝轴心 -> False。
                same = bool(ccw)
            out.append(("cyl", sw.face(sw.cyl(bd.fr.p(C, bd.t0), bd.fr.n, bd.fr.u, R),
                                       same, [sw.loop(lp)])))


def build(board, out_path, verbose=True):
    errs = board.check()
    if errs:
        raise ValueError("spec 校验失败：\n  " + "\n  ".join(errs))
    for h in board.side_holes:
        if not h.tip_deg:
            raise ValueError("side_hole.tip_deg=0（平底端面孔）暂未支持，先补平面底逻辑")

    L, W, T, C = board.L, board.W, board.T, board.corner
    sw = StepWriter(board.name, board.title)
    FR = Fr((0, 0, 0), (1, 0, 0), (0, 1, 0))          # n = +Z
    FACES = []

    OL = outer_loop(L, W, C, board.profile)
    B_OUT = Band(sw, OL, FR, 0.0, T, "out")
    B_CB = [(p, Band(sw, stadium(p.cx, p.cy, p.half, p.r), FR, T - p.depth, T, "cb"))
            for p in board.pockets]
    B_SL = [(s, Band(sw, stadium(s.cx, s.cy, s.half, s.r), FR, 0.0, board.slot_z1(s), "sl"))
            for s in board.slots]
    B_HD = [(h, Band(sw, circ2(h.cx, h.cy, h.r), FR, 0.0, T, "hd"))
            for h in board.holes]

    def mate(s):
        for p, b in B_CB:
            if abs(p.cx - s.cx) < 1e-6 and abs(p.cy - s.cy) < 1e-6:
                return b
        return None

    # ---------------- 顶面 / 台阶 / 底面
    top = ([sw.fwdloop(B_OUT.e1)] + [sw.revloop(b.e1) for _, b in B_CB]
           + [sw.revloop(b.e1) for _, b in B_HD])
    FACES.append(("top", sw.face(sw.plane((0, 0, T), (0, 0, 1), (1, 0, 0)), True, top)))

    for p, b in B_CB:
        z1 = T - p.depth
        sb = None
        for s, bs in B_SL:
            if abs(s.cx - p.cx) < 1e-6 and abs(s.cy - p.cy) < 1e-6:
                sb = bs
        if sb is None:
            raise ValueError("沉窝 (%.2f,%.2f) 没有同心槽，暂不支持盲沉窝" % (p.cx, p.cy))
        FACES.append(("step", sw.face(sw.plane((0, 0, z1), (0, 0, 1), (1, 0, 0)), True,
                                      [sw.fwdloop(b.e0), sw.revloop(sb.e1)])))

    bot = ([sw.revloop(B_OUT.e0)] + [sw.fwdloop(b.e0) for _, b in B_SL]
           + [sw.fwdloop(b.e0) for _, b in B_HD])
    FACES.append(("bot", sw.face(sw.plane((0, 0, 0), (0, 0, -1), (1, 0, 0)), True, bot)))

    # ---------------- 侧壁
    segs = _end_segs(OL, L, W)
    skip = tuple(segs.values())
    _wall_faces(sw, FACES, B_OUT, inner=False, skip=skip)
    for _, b in B_CB:
        _wall_faces(sw, FACES, b, inner=True)
    for _, b in B_SL:
        _wall_faces(sw, FACES, b, inner=True)
    for _, b in B_HD:
        _wall_faces(sw, FACES, b, inner=True)

    # ---------------- 侧面孔（L/R 沿 ±X，F/B 沿 ∓Y）
    #   四个框架的 n 都指向材料内部（与端面外法向相反），band 的 t 从 0 增长即钻进材料。
    FR_L = Fr((0, 0, 0), (0, 1, 0), (0, 0, 1))          # n = +X
    FR_R = Fr((L, 0, 0), (0, -1, 0), (0, 0, 1))         # n = -X
    FR_F = Fr((0, W, 0), (1, 0, 0), (0, 0, 1))          # n = -Y
    FR_B = Fr((0, 0, 0), (-1, 0, 0), (0, 0, 1))         # n = +Y
    FRM = {'L': FR_L, 'R': FR_R, 'F': FR_F, 'B': FR_B}
    # F/B 面里：fr.p((q0,q1)) = (q0, W-t, q1) / (-q0, t, q1)，所以 B 面 q0 要取负
    QSIGN = {'L': 1.0, 'R': -1.0, 'F': 1.0, 'B': -1.0}
    BH = []
    for h in board.side_holes:
        fr = FRM[h.face]
        q = (QSIGN[h.face] * h.y, h.z)
        BH.append((Band(sw, circ2(q[0], q[1], h.r), fr, 0.0, h.depth, "h" + h.face),
                   fr, q, h, h.face))

    def end_face(seg_i, bands):
        g = OL[seg_i]
        a, b = g[1], g[2]
        A0 = (a[0], a[1], 0.0)
        dx, dy = b[0] - a[0], b[1] - a[1]
        ln = math.hypot(dx, dy)
        ux, uy = dx / ln, dy / ln
        nv = (uy, -ux, 0.0)                       # 逆时针环的外法向
        nb = len(OL)
        lp = [sw.oe(B_OUT.e0[seg_i], True), sw.oe(B_OUT.ve[(seg_i + 1) % nb], True),
              sw.oe(B_OUT.e1[seg_i], False), sw.oe(B_OUT.ve[seg_i], False)]
        # FR 的 n 与端面外法向相反 -> 内环取正向（与顶面 revloop 相反）
        inner = [sw.fwdloop(bd.e0) for bd, _, _, _, _ in bands]
        FACES.append(("end", sw.face(sw.plane(A0, nv, (ux, uy, 0.0)), True, [sw.loop(lp)] + inner)))

    for face in ('L', 'R', 'F', 'B'):
        bands = [x for x in BH if x[4] == face]
        if face in segs:
            end_face(segs[face], bands)
        elif bands:
            raise ValueError("有 %s 面侧面孔但外轮廓找不到该端面" % face)

    # ---------------- 孔壁 + 锥底
    for bd, fr, c2, h, _side in BH:
        _wall_faces(sw, FACES, bd, inner=True)
        half = math.radians(h.tip_deg)
        tip = h.r / math.tan(half)
        apex = fr.p(c2, h.depth + tip)
        c1 = fr.p(c2, h.depth)
        ax_out = tuple(-v for v in fr.n)          # 锥面轴指向孔外
        nseg = len(bd.segs)
        rA, rB = [], []
        for g in bd.segs:
            A1 = fr.p(g[3], h.depth)
            B1 = fr.p(g[4], h.depth)
            rA.append(sw.edge(sw.line(A1, apex), A1, apex, True))
            rB.append(sw.edge(sw.line(B1, apex), B1, apex, True))
        for i in range(nseg):
            lp = [sw.oe(bd.e1[i], False), sw.oe(rA[i], True), sw.oe(rB[i], False)]
            FACES.append(("cone", sw.face(sw.cone(c1, ax_out, fr.u, h.r, half), False,
                                          [sw.loop(lp)])))

    nf, ne, nv, ne_total = sw.dump(out_path, FACES, solid_name=board.title[:40] or "PART")

    # 面类型对照表，chk_step 用来分组统计体积
    with open(os.path.join(os.path.dirname(out_path), "_faces.txt"), "w") as fh:
        for nm, fid in FACES:
            fh.write("%d %s\n" % (fid, nm))
    if verbose:
        print("faces %d  edges %d  verts %d  ents %d" % (nf, ne, nv, ne_total))
        print("->", out_path)
    return dict(faces=nf, edges=ne, verts=nv, ents=ne_total)


def main():
    import sys
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    if len(sys.argv) < 3:
        print("用法：python3 mk_step.py <spec文件> <输出目录>")
        sys.exit(1)
    sp, outdir = sys.argv[1], sys.argv[2]
    ms = importlib.util.spec_from_file_location("pspec", sp)
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    board = mod.SPEC
    os.makedirs(outdir, exist_ok=True)
    build(board, os.path.join(outdir, board.name + ".step"))


if __name__ == "__main__":
    main()
