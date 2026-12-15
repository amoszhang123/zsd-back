# -*- coding: utf-8 -*-
"""STEP AP214 手写 B-rep 的底座：实体池 + 坐标系 + 带（圆柱/棱柱）封装。

踩过的坑（不要再改）：
  * 实体池必须是实例，不能是模块全局，否则多次调用串号。
  * 圆弧的 axis 用 fr.n、ref 用 fr.u；平面由 axis 最大分量决定，不能靠顶点坐标猜轴。
  * Band 的 e0 在 t0 面、e1 在 t1 面；ve 是母线。
  * 端面内环方向与顶面内环相反（FR.n 与端面外法向相反），顶面用 revloop、端面用 fwdloop。
"""
import math


def f(v):
    s = "%.6f" % (v + 0.0)
    s = s.rstrip("0").rstrip(".")
    if s in ("-0", "", "-"):
        s = "0"
    return s + "." if "." not in s else s


def cross(u, v):
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


class Fr:
    """平面坐标框架：原点 o，局部轴 u / v，法向 n = u × v。"""

    def __init__(self, o, u, v):
        self.o, self.u, self.v = o, u, v
        self.n = cross(u, v)

    def p(self, q, t=0.0):
        return (self.o[0] + self.u[0] * q[0] + self.v[0] * q[1] + self.n[0] * t,
                self.o[1] + self.u[1] * q[0] + self.v[1] * q[1] + self.n[1] * t,
                self.o[2] + self.u[2] * q[0] + self.v[2] * q[1] + self.n[2] * t)


class StepWriter:
    def __init__(self, name, title):
        self.name, self.title = name, title
        self.E = []
        self._cp, self._vp, self._dr, self._vv = {}, {}, {}, {}
        self._ax, self._pl, self._cy, self._co = {}, {}, {}, {}
        self._ci, self._ln, self._ec = {}, {}, {}

    # ---------------------------------------------------------------- 池
    def add(self, s):
        self.E.append(s)
        return len(self.E)

    def cp(self, p):
        k = tuple(round(v, 6) for v in p)
        if k not in self._cp:
            self._cp[k] = self.add("CARTESIAN_POINT('',(%s));" % ",".join(f(v) for v in k))
        return self._cp[k]

    def vp(self, p):
        k = tuple(round(v, 6) for v in p)
        if k not in self._vp:
            self._vp[k] = self.add("VERTEX_POINT('',#%d);" % self.cp(k))
        return self._vp[k]

    def dr(self, d):
        k = tuple(round(v, 9) for v in d)
        if k not in self._dr:
            self._dr[k] = self.add("DIRECTION('',(%s));" % ",".join(f(v) for v in k))
        return self._dr[k]

    def vec(self, d):
        k = tuple(round(v, 9) for v in d)
        if k not in self._vv:
            self._vv[k] = self.add("VECTOR('',#%d,1.);" % self.dr(k))
        return self._vv[k]

    def ax(self, loc, axis, ref):
        k = (tuple(round(v, 6) for v in loc), tuple(round(v, 9) for v in axis),
             tuple(round(v, 9) for v in ref))
        if k not in self._ax:
            self._ax[k] = self.add("AXIS2_PLACEMENT_3D('',#%d,#%d,#%d);"
                                   % (self.cp(k[0]), self.dr(k[1]), self.dr(k[2])))
        return self._ax[k]

    def plane(self, loc, axis, ref):
        k = self.ax(loc, axis, ref)
        if k not in self._pl:
            self._pl[k] = self.add("PLANE('',#%d);" % k)
        return self._pl[k]

    def cyl(self, loc, axis, ref, r):
        k = (self.ax(loc, axis, ref), round(r, 6))
        if k not in self._cy:
            self._cy[k] = self.add("CYLINDRICAL_SURFACE('',#%d,%s);" % (k[0], f(r)))
        return self._cy[k]

    def cone(self, loc, axis, ref, r, ang):
        k = (self.ax(loc, axis, ref), round(r, 6), round(ang, 9))
        if k not in self._co:
            self._co[k] = self.add("CONICAL_SURFACE('',#%d,%s,%s);" % (k[0], f(r), f(ang)))
        return self._co[k]

    def circle(self, loc, axis, ref, r):
        k = (self.ax(loc, axis, ref), round(r, 6))
        if k not in self._ci:
            self._ci[k] = self.add("CIRCLE('',#%d,%s);" % (k[0], f(r)))
        return self._ci[k]

    def line(self, p, q):
        d = tuple(q[i] - p[i] for i in range(3))
        ln = math.sqrt(sum(x * x for x in d))
        if ln < 1e-12:                       # 退化：用点做键，方向随便给
            k = ("D", tuple(round(v, 6) for v in p))
            if k not in self._ln:
                self._ln[k] = self.add("LINE('',#%d,#%d);" % (self.cp(p), self.vec((1., 0., 0.))))
            return self._ln[k]
        d = tuple(x / ln for x in d)
        if d not in self._ln:
            self._ln[d] = self.add("LINE('',#%d,#%d);" % (self.cp(p), self.vec(d)))
        return self._ln[d]

    # ---------------------------------------------------------------- 拓扑
    def edge(self, cid, p, q, same):
        k = (cid, tuple(round(v, 6) for v in p), tuple(round(v, 6) for v in q), same)
        if k not in self._ec:
            self._ec[k] = self.add("EDGE_CURVE('',#%d,#%d,#%d,%s);"
                                   % (self.vp(p), self.vp(q), cid, ".T." if same else ".F."))
        return self._ec[k]

    def oe(self, eid, fwd=True):
        return self.add("ORIENTED_EDGE('',*,*,#%d,%s);" % (eid, ".T." if fwd else ".F."))

    def loop(self, oes):
        return self.add("EDGE_LOOP('',(%s));" % ",".join("#%d" % o for o in oes))

    def face(self, surf, same, loops):
        bs = [self.add("%s('',#%d,.T.);" % ("FACE_OUTER_BOUND" if i == 0 else "FACE_BOUND", lp))
              for i, lp in enumerate(loops)]
        return self.add("ADVANCED_FACE('',(%s),#%d,%s);"
                        % (",".join("#%d" % b for b in bs), surf, ".T." if same else ".F."))

    def revloop(self, edges):
        return self.loop([self.oe(edges[i], False) for i in range(len(edges) - 1, -1, -1)])

    def fwdloop(self, edges):
        return self.loop([self.oe(e, True) for e in edges])

    # ---------------------------------------------------------------- 输出
    def dump(self, path, faces, solid_name="PART"):
        shell = self.add("CLOSED_SHELL('',(%s));" % ",".join("#%d" % fid for _, fid in faces))
        msb = self.add("MANIFOLD_SOLID_BREP('%s',#%d);" % (solid_name, shell))
        u1 = self.add("(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));")
        u2 = self.add("(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));")
        u3 = self.add("(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());")
        unc = self.add("UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),#%d,"
                       "'distance_accuracy_value','confusion accuracy');" % u1)
        ctx = self.add("(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#%d)) "
                       "GLOBAL_UNIT_ASSIGNED_CONTEXT((#%d,#%d,#%d)) REPRESENTATION_CONTEXT('',''));"
                       % (unc, u1, u2, u3))
        rep = self.add("ADVANCED_BREP_SHAPE_REPRESENTATION('',(#%d),#%d);" % (msb, ctx))
        pre = ("ISO-10303-21;\nHEADER;\n"
               "FILE_DESCRIPTION(('%s %s'),'2;1');\n"
               "FILE_NAME('%s.step','%s',(''),(''),'','WorkBuddy','');\n"
               "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
               "#1 = APPLICATION_CONTEXT('automotive design');\n"
               "#2 = APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#1);\n"
               "#3 = PRODUCT_CONTEXT('',#1,'');\n"
               "#4 = PRODUCT('%s','%s','',(#3));\n"
               "#5 = PRODUCT_DEFINITION_FORMATION('','',#4);\n"
               "#6 = PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
               "#7 = PRODUCT_DEFINITION('design','',#5,#6);\n"
               "#8 = PRODUCT_DEFINITION_SHAPE('','',#7);\n"
               % (self.name, self.title, self.name, "2000-01-01T00:00:00",
                  self.name, self.title))
        self.add("SHAPE_DEFINITION_REPRESENTATION(#8,#%d);" % rep)
        body = "\n".join("#%d = %s" % (i + 1, s) for i, s in enumerate(self.E))
        with open(path, "w", encoding="ascii", errors="ignore") as fh:
            fh.write(pre + body + "\nENDSEC;\nEND-ISO-10303-21;\n")
        return len(faces), len(self._ec), len(self._vp), len(self.E)


# ==================================================================== 2D 轮廓
def stadium(cx, cy, half, r, ccw=True):
    """stadium：逆时针一圈。ccw=False 给顺时针（做孔口内环时用不到，保留）。

    half=0 时是正圆：直接走 circ2，否则会生成两段零长直边（撞 _wall_faces 除零、
    并在 Band 里产生重合顶点导致拓扑错误）。
    """
    if half <= 1e-9:
        return circ2(cx, cy, r) if ccw else rev_segs(circ2(cx, cy, r))
    s = [('L', (cx - half, cy - r), (cx + half, cy - r)),
         ('A', (cx + half, cy), r, (cx + half, cy - r), (cx + half, cy + r), True),
         ('L', (cx + half, cy + r), (cx - half, cy + r)),
         ('A', (cx - half, cy), r, (cx - half, cy + r), (cx - half, cy - r), True)]
    return s if ccw else rev_segs(s)


def circ2(cx, cy, r):
    """整圆拆两半（STEP 不允许 360° 圆弧）。"""
    return [('A', (cx, cy), r, (cx + r, cy), (cx - r, cy), True),
            ('A', (cx, cy), r, (cx - r, cy), (cx + r, cy), True)]


def rev_segs(segs):
    out = []
    for s in reversed(segs):
        if s[0] == 'L':
            out.append(('L', s[2], s[1]))
        else:
            out.append(('A', s[1], s[2], s[4], s[3], not s[5]))
    return out


def outer_loop(L, W, c, profile=None):
    """外形一圈（逆时针）：c>0 八段含四角 C 倒角，c=0 四段矩形。

    profile 不为 None 时直接用它（异形轮廓），格式同本函数返回值：
      ('L', a, b)                 直线 a→b
      ('A', C, R, a, b, ccw)      圆弧，圆心 C 半径 R，从 a 到 b，ccw=True 表示逆时针走
    约定：外环逆时针（材料在左）。圆弧的凸凹由 ccw 体现——凸弧（圆心在材料内）ccw=True，
    凹弧（阴角，圆心在空腔）ccw=False。mk_step 依此定柱面 same_sense。
    """
    if profile is not None:
        return list(profile)
    if c <= 1e-9:
        return [('L', (0, 0), (L, 0)), ('L', (L, 0), (L, W)),
                ('L', (L, W), (0, W)), ('L', (0, W), (0, 0))]
    return [('L', (c, 0), (L - c, 0)), ('L', (L - c, 0), (L, c)),
            ('L', (L, c), (L, W - c)), ('L', (L, W - c), (L - c, W)),
            ('L', (L - c, W), (c, W)), ('L', (c, W), (0, W - c)),
            ('L', (0, W - c), (0, c)), ('L', (0, c), (c, 0))]


class Band:
    """把一圈 2D 轮廓沿法向从 t0 拉到 t1，生成两圈边 + 母线。"""

    def __init__(self, sw, loop2d, fr, t0, t1, name):
        self.sw, self.segs, self.fr, self.t0, self.t1, self.name = sw, loop2d, fr, t0, t1, name
        n = len(loop2d)
        self.v2 = [(g[1] if g[0] == 'L' else g[3]) for g in loop2d]
        self.e0, self.e1, self.ve = [], [], []
        for g in loop2d:
            a, b = (g[1], g[2]) if g[0] == 'L' else (g[3], g[4])
            A0, B0 = fr.p(a, t0), fr.p(b, t0)
            A1, B1 = fr.p(a, t1), fr.p(b, t1)
            if g[0] == 'L':
                self.e0.append(sw.edge(sw.line(A0, B0), A0, B0, True))
                self.e1.append(sw.edge(sw.line(A1, B1), A1, B1, True))
            else:
                _, C, R, A, B, ccw = g
                self.e0.append(sw.edge(sw.circle(fr.p(C, t0), fr.n, fr.u, R), A0, B0, ccw))
                self.e1.append(sw.edge(sw.circle(fr.p(C, t1), fr.n, fr.u, R), A1, B1, ccw))
        for v in self.v2:
            V0, V1 = fr.p(v, t0), fr.p(v, t1)
            self.ve.append(sw.edge(sw.line(V0, V1), V0, V1, True))
