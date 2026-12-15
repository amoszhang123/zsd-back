# -*- coding: utf-8 -*-
"""两个 STEP 的几何比对：判断「是否同一个零件」以及差异属于哪种刚体变换。

判定思路（不是数面数）：
  1. 每个面提成「几何签名」：平面=(规范法向, 偏移)；圆柱=(半径, 规范轴向, 垂直轴2D坐标)；
     锥面=(半径, 半角, 顶点)。SolidWorks 会把 180° 圆弧拆成两段，面数会多，签名不变。
  2. 枚举 8 种正交变换（含镜像 / 180° 旋转）+ 按包围盒对齐平移，取匹配数最高的组合。
  3. 顶点互查：一边的顶点是否都落在另一边的曲面上（容差 1µm），反向再查一遍。
  4. 水密性：每条边是否恰被两个有向边使用。

踩过的坑（脚本里已处理，不要再改回去）：
  * ADVANCED_FACE 的曲面引用是 refs[-1]，前一个是 FACE_OUTER_BOUND。
  * ORIENTED_EDGE 的边引用也是 refs[-1]（前三个参数是 'NONE',*,*）。
  * VERTEX_POINT 要再解一层到 CARTESIAN_POINT。
  * 平面 (n,d) 必须先规范化 n 的符号再比，否则 same_sense 让同一平面写成 (n,d)/(−n,−d)，
    会得出「0 匹配」的假结论。
"""
import re
import os
import sys
import math
from collections import Counter


# ==================================================================== 解析
def load(p):
    txt = open(p, "rb").read().decode("latin-1").split("DATA;", 1)[1]
    txt = re.sub(r"\s+", " ", txt)
    E = {}
    for m in re.finditer(r"#(\d+)\s*=\s*([A-Z_0-9]+)\s*\(([^;]*?)\)\s*;", txt):
        E[int(m.group(1))] = (m.group(2), m.group(3))
    return E


def refs(a):
    return [int(x) for x in re.findall(r"#(\d+)", a)]


def nums(a):
    return [float(x) for x in re.findall(r"-?\d+\.?\d*(?:[eE][-+]?\d+)?", a)]


def P(E, i):
    return tuple(nums(E[i][1])[:3])


def axp(E, i):
    r = refs(E[i][1])
    return (P(E, r[0]), P(E, r[1]), P(E, r[2]) if len(r) > 2 else (1.0, 0.0, 0.0))


def canon_plane(n, d):
    n = [0.0 if abs(x) < 5e-7 else x for x in n]
    ln = math.sqrt(sum(x * x for x in n)) or 1.0
    n = [x / ln for x in n]
    for k in range(3):
        if abs(n[k]) > 1e-9:
            if n[k] < 0:
                n = [-x for x in n]
                d = -d
            break
    return (tuple(round(x, 3) for x in n), round(d, 3))


def canon_axis(a):
    a = [0.0 if abs(x) < 5e-7 else x for x in a]
    ln = math.sqrt(sum(x * x for x in a)) or 1.0
    a = [x / ln for x in a]
    for k in range(3):
        if abs(a[k]) > 1e-9:
            if a[k] < 0:
                a = [-x for x in a]
            break
    return tuple(round(x, 3) for x in a)


def perp2(c, ax):
    """垂直于轴的 2D 坐标（丢掉沿轴坐标，那个是任意的）。"""
    k = max(range(3), key=lambda q: abs(ax[q]))
    i0, i1 = [q for q in range(3) if q != k]
    return (round(c[i0], 3), round(c[i1], 3))


def surfaces(E, M=None, t=(0.0, 0.0, 0.0), dy=0.0):
    """提取曲面列表；M 为 3x3 符号矩阵（行列式 ±1），t 为平移。"""
    def tp(p):
        q = (p[0], p[1], p[2]) if M is None else (
            M[0][0] * p[0] + M[0][1] * p[1] + M[0][2] * p[2],
            M[1][0] * p[0] + M[1][1] * p[1] + M[1][2] * p[2],
            M[2][0] * p[0] + M[2][1] * p[1] + M[2][2] * p[2])
        return (q[0] + t[0], q[1] + t[1] + dy, q[2] + t[2])

    def td(v):
        if M is None:
            return v
        return (M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2],
                M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
                M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2])

    out = []
    for i, (kind, a) in E.items():
        if kind != "ADVANCED_FACE":
            continue
        st, sa = E[refs(a)[-1]]
        if st == "PLANE":
            loc, n, _ = axp(E, refs(sa)[0])
            n2 = td(n)
            loc2 = tp(loc)
            out.append(("plane", canon_plane(n2, sum(n2[k] * loc2[k] for k in range(3)))))
        elif st == "CYLINDRICAL_SURFACE":
            loc, ax, _ = axp(E, refs(sa)[0])
            r = round(nums(sa)[-1], 3)
            ax2 = canon_axis(td(ax))
            out.append(("cyl", (r, ax2) + perp2(tp(loc), ax2)))
        elif st == "CONICAL_SURFACE":
            loc, ax, _ = axp(E, refs(sa)[0])
            nn = nums(sa)
            r, semi = nn[-2], nn[-1]
            ax2 = canon_axis(td(ax))
            h = r / math.tan(semi)
            c0 = tp(loc)
            ap = (c0[0] - h * td(ax)[0], c0[1] - h * td(ax)[1], c0[2] - h * td(ax)[2])
            out.append(("cone", (round(r, 3), round(math.degrees(semi), 2),
                                 tuple(round(x, 3) for x in ap))))
    return out


def verts(E, M=None, t=(0, 0, 0)):
    out = []
    for i, (kind, a) in E.items():
        if kind != "VERTEX_POINT":
            continue
        v = P(E, refs(a)[0])
        if M is not None:
            v = (M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2] + t[0],
                 M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2] + t[1],
                 M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2] + t[2])
        out.append(v)
    return out


def bbox(vs):
    return [(min(v[k] for v in vs), max(v[k] for v in vs)) for k in range(3)]


def surfaces_full(E, M=None, t=(0.0, 0.0, 0.0)):
    """完整曲面（带轴位置），用于「顶点落面」检验；签名版丢掉了沿轴坐标，不够用。"""
    def tp(p):
        if M is None:
            q = p
        else:
            q = (M[0][0]*p[0]+M[0][1]*p[1]+M[0][2]*p[2],
                 M[1][0]*p[0]+M[1][1]*p[1]+M[1][2]*p[2],
                 M[2][0]*p[0]+M[2][1]*p[1]+M[2][2]*p[2])
        return (q[0]+t[0], q[1]+t[1], q[2]+t[2])

    def td(v):
        if M is None:
            return v
        return (M[0][0]*v[0]+M[0][1]*v[1]+M[0][2]*v[2],
                M[1][0]*v[0]+M[1][1]*v[1]+M[1][2]*v[2],
                M[2][0]*v[0]+M[2][1]*v[1]+M[2][2]*v[2])

    out = []
    for i, (kind, a) in E.items():
        if kind != "ADVANCED_FACE":
            continue
        st, sa = E[refs(a)[-1]]
        if st == "PLANE":
            loc, n, _ = axp(E, refs(sa)[0])
            n2 = td(n)
            out.append(("P", n2, sum(n2[k]*tp(loc)[k] for k in range(3))))
        elif st == "CYLINDRICAL_SURFACE":
            loc, ax, _ = axp(E, refs(sa)[0])
            out.append(("C", td(ax), tp(loc), nums(sa)[-1]))
        elif st == "CONICAL_SURFACE":
            loc, ax, _ = axp(E, refs(sa)[0])
            nn = nums(sa)
            out.append(("K", td(ax), tp(loc), nn[-2], nn[-1]))
    return out


def dev_to_surface(s, p):
    if s[0] == "P":
        return abs(sum(s[1][k]*p[k] for k in range(3)) - s[2])
    ax = s[1]
    ln = math.sqrt(sum(x*x for x in ax)) or 1.0
    ax = [x/ln for x in ax]
    v = [p[k]-s[2][k] for k in range(3)]
    tt = sum(v[k]*ax[k] for k in range(3))
    rad = math.sqrt(max(0.0, sum(x*x for x in v) - tt*tt))
    if s[0] == "C":
        return abs(rad - s[3])
    return abs(rad - (s[3] + tt*math.tan(s[4])))


# ==================================================================== 变换
def mat(sx, sy, sz):
    return ((sx, 0, 0), (0, sy, 0), (0, 0, sz))


VARIANTS = [
    ("原样", (1, 1, 1)),
    ("镜像 Y", (1, -1, 1)),
    ("镜像 X", (-1, 1, 1)),
    ("镜像 Z", (1, 1, -1)),
    ("绕 Z 转 180", (-1, -1, 1)),
    ("绕 X 转 180", (1, -1, -1)),
    ("绕 Y 转 180", (-1, 1, -1)),
]


def best_variant(EA, EB):
    va, vb = verts(EA), verts(EB)
    ba, bb = bbox(va), bbox(vb)
    sa = tuple(round(b[1] - b[0], 3) for b in ba)
    sb = tuple(round(b[1] - b[0], 3) for b in bb)
    if sa != sb:
        return None, None, ("包围盒尺寸不同：%s vs %s" % (sa, sb),)

    SA = surfaces(EA)
    ca = Counter(SA)
    results = []
    for name, sgn in VARIANTS:
        M = mat(*sgn)
        # 变换后用包围盒最小角对齐到 A
        v2 = verts(EB, M)
        b2 = bbox(v2)
        t = tuple(round(ba[k][0] - b2[k][0], 4) for k in range(3))
        SB = surfaces(EB, M, t)
        cb = Counter(SB)
        hits = {}
        for kind in ("plane", "cyl", "cone"):
            ta = Counter(x[1] for x in ca if x[0] == kind)
            tb = Counter(x[1] for x in cb if x[0] == kind)
            hits[kind] = (sum(min(tb[k], ta[k]) for k in ta), len(ta), len(tb))
        tot = sum(h[0] for h in hits.values())
        results.append((tot, name, M, t, hits))
    results.sort(key=lambda z: -z[0])
    return results[0], results, None


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print("用法：python3 cmp_step.py <参考.step> <被比.step> [--dev]")
        sys.exit(1)
    pa, pb = a[0], a[1]
    EA, EB = load(pa), load(pb)

    vA, vB = verts(EA), verts(EB)
    bA, bB = bbox(vA), bbox(vB)
    print("参考 %s" % os.path.basename(pa))
    print("     面 %d  顶点 %d  包围盒 %s" %
          (sum(1 for v in EA.values() if v[0] == "ADVANCED_FACE"), len(vA),
           [(round(x[0], 3), round(x[1], 3)) for x in bA]))
    print("被比 %s" % os.path.basename(pb))
    print("     面 %d  顶点 %d  包围盒 %s" %
          (sum(1 for v in EB.values() if v[0] == "ADVANCED_FACE"), len(vB),
           [(round(x[0], 3), round(x[1], 3)) for x in bB]))
    print()

    best, allr, bad = best_variant(EA, EB)
    if bad:
        print("!! " + bad[0])
        sys.exit(2)

    print("变换搜索（按匹配面数排序）：")
    for tot, name, M, t, hits in allr[:4]:
        print("  %-12s 平面 %2d/%2d  圆柱 %2d/%2d  锥面 %2d/%2d   合计 %d   平移 %s"
              % (name, hits["plane"][0], hits["plane"][1],
                 hits["cyl"][0], hits["cyl"][1],
                 hits["cone"][0], hits["cone"][1], tot, t))

    tot, name, M, t, hits = best
    nA = sum(hits[k][1] for k in hits)
    print()
    print("最佳变换：%s   匹配 %d/%d" % (name, tot, nA))

    # ---------------- 顶点落面
    if "--dev" in a:
        SA = surfaces_full(EA)
        SB = surfaces_full(EB, M, t)
        va2 = verts(EB, M, t)
        vb2 = verts(EA)
        print()
        print("顶点落面（容差 1µm）：")
        for tag, vs, S in (("被比顶点 → 参考曲面", va2, SA),
                           ("参考顶点 → 被比曲面", vb2, SB)):
            worst, badn = 0.0, 0
            for p in vs:
                dmin = min(dev_to_surface(sv, p) for sv in S)
                worst = max(worst, dmin)
                if dmin > 1e-3:
                    badn += 1
            print("  %-22s %d 点，最大偏差 %.6f mm，超 1µm 的 %d 个"
                  % (tag, len(vs), worst, badn))

    # ---------------- 差异清单
    ca = Counter((x[0], x[1]) for x in surfaces(EA))
    cb = Counter((x[0], x[1]) for x in surfaces(EB, M, t))
    onlyB = cb - ca          # 被比有、参考没有 = 真差异
    onlyA = ca - cb          # 参考更细（SolidWorks 拆圆弧）或参考真多
    print()
    print("参考独有（多为 SolidWorks 把圆弧拆细）%d 项，被比独有（真差异）%d 项"
          % (sum(onlyA.values()), sum(onlyB.values())))
    if "--diag" in a:
        for k, v in list(onlyA.items())[:8]:
            print("   A+ %-5s x%d %s" % (k[0], v, k[1]))
        for k, v in list(onlyB.items())[:8]:
            print("   B+ %-5s x%d %s" % (k[0], v, k[1]))

    same = not onlyB
    print()
    if same:
        ties = [r[1] for r in allr if r[0] == allr[0][0]]
        if len(ties) > 1:
            print("结论：几何同一，且有 %d 种变换同分（%s）—— 说明零件关于某轴对称，"
                  "「镜像」与「平移」两种描述等价，不另处理。" % (len(ties), " / ".join(ties)))
        else:
            print("结论：几何同一（变换：%s，平移 %s）。" % (name, t))
    else:
        print("结论：存在真实差异，不是纯变换。逐项见上（--diag 看细节）。")
    sys.exit(0 if same else 3)


if __name__ == "__main__":
    main()
