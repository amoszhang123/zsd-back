# -*- coding: utf-8 -*-
"""STEP 特征核销（防漏加工/漏倒角）：从客户 STEP 枚举全部特征，逐项对 spec.cover 核销。

用法：
    python3 chk_cover.py <spec.py> --ref <客户标准件.step>

为什么要有它：
    人看 STEP 是「带着假设去确认」——只查自己想到的孔/倒角，没想到的台阶内角、
    凸台顶边、某层去料就永远看不见（0E26604217 两次实例：悬臂板整块漏加工、
    Φ20→Φ14 台阶内角 C0.5 漏倒）。本模块把 STEP 面按几何类型分组列出**全集**，
    spec.cover 少登记一项就报错，让「没想到」无法静默通过。

特征分组规则（kind, signature）：
    cone       倒角锥面（Z 轴 45° 为主）：C{径向差} r{小}-{大} z{z0}..{z1}
    cham_plane 非 45° 斜面/斜边倒角平面：tilt{|nz|} z{z0}..{z1}
    cyl        Z 轴圆柱面（孔/凸台/护壁/槽）：R{r} z{z0}..{z1}（多个同心无关的合并计数）
    plane_z    水平面（顶面/底面/台阶面/槽底）：z{z}
    torus      圆环面（R 角）：R{major} r{minor} z{z0}..{z1}
    other      其他（水平轴孔/锥面/样条面等，出现即需显式核销）

spec.cover 条目：(kind, signature, disp, note)
    disp = "cut"     机加工：note = 工步代号（table 模式必须在 jobs 里存在）
           "manual"  人工：note = 工步代号
           "keep"    保留不加工：note = 原因（如「毛坯自带」「非配合面不加工」）
           "confirm" 待现场确认：note = 说明（进确认项）
"""
import os
import sys
import json
import math
import tempfile
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import chk_step

KINDS = ("cone", "cham_plane", "cyl", "plane_z", "torus", "other")
DISPS = ("cut", "manual", "keep", "confirm")

_FC_CODE = r'''
import sys, json, Part
s = Part.Shape()
s.read(sys.argv[-1])
out = []
for f in s.Faces:
    su = f.Surface
    t = su.__class__.__name__
    bb = f.BoundBox
    d = {"t": t, "x0": bb.XMin, "x1": bb.XMax, "y0": bb.YMin, "y1": bb.YMax,
         "z0": bb.ZMin, "z1": bb.ZMax, "area": f.Area}
    try:
        if t == "Plane":
            a = su.Axis; d["n"] = [a.x, a.y, a.z]
        elif t == "Cylinder":
            c = su.Center; a = su.Axis
            d.update(r=su.Radius, c=[c.x, c.y, c.z], ax=[a.x, a.y, a.z])
        elif t == "Cone":
            p = su.Apex; a = su.Axis
            d.update(apex=[p.x, p.y, p.z], ang=su.SemiAngle, ax=[a.x, a.y, a.z])
        elif t == "Toroid":
            c = su.Center; a = su.Axis
            d.update(R=su.MajorRadius, r=su.MinorRadius, c=[c.x, c.y, c.z], ax=[a.x, a.y, a.z])
    except Exception as e:
        d["err"] = str(e)
    out.append(d)
print("FCJSON:" + json.dumps(out))
'''


def _faces(step_path, timeout=180):
    """用 FreeCAD/OpenCASCADE 读 STEP 并返回全部面（类型/包围盒/几何参数）。"""
    cmd = chk_step.freecad_cmd()
    if not cmd:
        return None
    fd, sp = tempfile.mkstemp(suffix=".py", text=True)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(_FC_CODE)
        p = subprocess.run([cmd, sp, os.path.abspath(step_path)],
                           capture_output=True, text=True, timeout=timeout)
        out = p.stdout
    except Exception:
        return None
    finally:
        try:
            os.unlink(sp)
        except OSError:
            pass
    for line in out.splitlines():
        if line.startswith("FCJSON:"):
            return json.loads(line[len("FCJSON:"):])
    return None


def features(step_path):
    """返回 {(kind, sig): {"count": n, "centers": set(), "z": (z0, z1)}}。"""
    faces = _faces(step_path)
    if faces is None:
        raise RuntimeError("读不到客户 STEP（需要 FreeCAD/freecadcmd）：%s" % step_path)
    g = {}

    def add(kind, sig, cx=None, cy=None, z=None):
        it = g.setdefault((kind, sig), {"count": 0, "centers": set(), "z": z})
        it["count"] += 1
        if cx is not None and cy is not None:
            it["centers"].add((round(cx, 2), round(cy, 2)))

    for f in faces:
        t = f["t"]
        z0, z1 = f["z0"], f["z1"]
        zr = (z0, z1)
        if t == "Cone":
            ax = f.get("ax", [0, 0, 1])
            if abs(ax[2]) > 0.99 and "apex" in f:
                ang = abs(f.get("ang", 0.0))
                tan = math.tan(ang)
                ap = f["apex"]
                r0 = abs(z0 - ap[2]) * tan
                r1 = abs(z1 - ap[2]) * tan
                lo, hi = sorted((r0, r1))
                deg = math.degrees(ang)
                c = abs(r1 - r0)
                if abs(deg - 45.0) < 1.0:
                    sig = "C%.2f r%.2f-%.2f z%.2f..%.2f" % (c, lo, hi, z0, z1)
                else:
                    sig = "ang%.1f d%.2f r%.2f-%.2f z%.2f..%.2f" % (deg, c, lo, hi, z0, z1)
                add("cone", sig, ap[0], ap[1], zr)
            else:
                add("other", "cone z%.2f..%.2f" % (z0, z1), None, None, zr)
        elif t == "Cylinder":
            ax = f.get("ax", [0, 0, 1])
            if abs(ax[2]) > 0.99 and "r" in f:
                c = f["c"]
                add("cyl", "R%.2f z%.2f..%.2f" % (f["r"], z0, z1), c[0], c[1], zr)
            else:
                add("other", "cyl_axis R%.2f z%.2f..%.2f" % (f.get("r", 0), z0, z1),
                    None, None, zr)
        elif t == "Plane":
            n = f.get("n", [0, 0, 1])
            nz = abs(n[2])
            if nz > 0.99:
                add("plane_z", "z%.2f" % z0, None, None, (z0, z0))
            elif 0.2 < nz < 0.95:
                add("cham_plane", "tilt%.2f z%.2f..%.2f" % (nz, z0, z1), None, None, zr)
            # 竖直平面 = 外形/槽壁，由 spec 外形尺寸与 volume 核对，不列入核销清单
        elif t == "Toroid":
            if "R" in f:
                add("torus", "R%.2f r%.2f z%.2f..%.2f" % (f["R"], f["r"], z0, z1),
                    None, None, zr)
            else:
                add("other", "torus z%.2f..%.2f" % (z0, z1), None, None, zr)
        else:
            add("other", "%s z%.2f..%.2f" % (t, z0, z1), None, None, zr)
    return g


def _fmt(kind, sig, item):
    loc = ""
    n = len(item["centers"])
    if n == 1:
        c = next(iter(item["centers"]))
        loc = " @(%.2f,%.2f)" % c
    elif n > 1:
        loc = " × %d 处" % n
    return "%-10s %-42s 面%d%s" % (kind, sig, item["count"], loc)


def verify(step_path, board):
    """核销校验：STEP 每个特征必须在 board.cover 里且处置合法。

    返回 (errs, info)：errs 非空必须停车；info 是 confirm/keep 条目（交付要列）。
    """
    errs, info = [], []
    got = features(step_path)
    cov = {}
    for i, e in enumerate(board.cover or []):
        if not isinstance(e, (tuple, list)) or len(e) != 4:
            errs.append("cover[%d] 必须是 (kind, signature, disp, note) 四元组：%r" % (i, e))
            continue
        kind, sig, disp, note = e
        kind, sig, disp, note = str(kind), str(sig), str(disp), str(note)
        if kind not in KINDS:
            errs.append("cover[%d] kind=%r 非法（可用：%s）" % (i, kind, "/".join(KINDS)))
        if disp not in DISPS:
            errs.append("cover[%d] disp=%r 非法（可用：cut/manual/keep/confirm）" % (i, disp))
        if not sig.strip() or not note.strip():
            errs.append("cover[%d] signature/note 不能为空（%s %s）" % (i, kind, sig))
        k = (kind, sig.strip())
        if k in cov:
            errs.append("cover 重复登记：%s %s" % k)
        cov[k] = (disp, note.strip())

    keys = {o.key for j in getattr(board, "jobs", []) for o in j.ops}
    # 1) STEP 有而 cover 没有 → 漏核销（核心防漏点）
    for (kind, sig), item in sorted(got.items()):
        if (kind, sig) not in cov:
            errs.append("STEP 特征未核销：%s → 在 spec.cover 登记处置（cut/manual/keep/confirm）"
                        % _fmt(kind, sig, item))
    # 2) cover 有而 STEP 没有 → 签名写错/STEP 换过；处置指向的工步必须存在
    for (kind, sig), (disp, note) in sorted(cov.items()):
        if (kind, sig) not in got:
            errs.append("spec.cover 登记了 STEP 中不存在的特征：%s %s（签名写错或 STEP 已换）"
                        % (kind, sig))
        if disp in ("cut", "manual"):
            if getattr(board, "tabled", False) and note not in keys:
                errs.append("cover %s %s 处置 %s 指向的工步 %r 不在 jobs 里（可用：%s）"
                            % (kind, sig, disp, note, "/".join(sorted(keys))))
        elif disp in ("keep", "confirm"):
            info.append((disp, kind, sig, note))
    return errs, info


def report(step_path, board=None):
    """打印 STEP 特征全集（建 spec.cover 用；已给 board 则一并核对）。"""
    got = features(step_path)
    print("STEP 特征核销清单（%s）：共 %d 组" % (os.path.basename(step_path), len(got)))
    cov = {}
    if board is not None:
        for e in (board.cover or []):
            if isinstance(e, (tuple, list)) and len(e) == 4:
                cov[(str(e[0]), str(e[1]))] = (str(e[2]), str(e[3]))
    for (kind, sig), item in sorted(got.items()):
        mark = ""
        if board is not None:
            dv = cov.get((kind, sig))
            mark = "  [%s %s]" % dv if dv else "  [!! 未核销]"
        print("  %s%s" % (_fmt(kind, sig, item), mark))
    return got


def main():
    a = sys.argv[1:]
    if not a:
        print("用法：python3 chk_cover.py <spec.py> --ref <客户标准件.step>  |  python3 chk_cover.py --ref <step>")
        sys.exit(1)
    ref = a[a.index("--ref") + 1] if "--ref" in a else None
    if not ref:
        print("!! 必须给 --ref <客户标准件.step>")
        sys.exit(1)
    board = None
    if not a[0].startswith("--"):
        import importlib.util
        ms = importlib.util.spec_from_file_location("pspec", a[0])
        mod = importlib.util.module_from_spec(ms)
        ms.loader.exec_module(mod)
        board = mod.SPEC
    report(ref, board)
    if board is not None:
        errs, info = verify(ref, board)
        for e in errs:
            print("!!", e)
        for disp, kind, sig, note in info:
            print("  [%s] %s %s → %s" % (disp, kind, sig, note))
        sys.exit(1 if errs else 0)


if __name__ == "__main__":
    main()
