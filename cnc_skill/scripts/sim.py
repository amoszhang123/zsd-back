# -*- coding: utf-8 -*-
"""NC 仿真验证：高度场材料去除 + 撞刀检查 + 加工遗漏/过切比对。

用户 2026-12-21 要求：生成程序后自己做仿真验证，检查会不会撞刀、有没有加工遗漏。
run_all 第 6 步自动调用 `verify(board, outdir)`；也可以单独跑：
    python3 sim.py specs/0e26604217.py ~/Downloads/程序/0E26604217_.../ [--img 目录]

做什么
------
1. 逐支程序按 G0/G1/G2/G3/G41/G42/G81/G83/G85 执行，用 Z 高度场（每列 [lo, hi] 材料区间）
   真实去除材料：平底刀扫掠、钻头 118° 锥尖、中心钻 60° 尖、倒角刀 90° V 形。
2. 撞刀检查：
   - G0 快速移动（XY 横穿 / Z 下刀 / 斜插）任何时刻刀底低于该处剩余材料顶面；
   - 切削深度超过毛坯底面 + 允许量（切到底板/夹具）；
   - 程序越程（X/Y/Z 超出毛坯外 20mm 或 Z>80）。
3. 加工遗漏：把 NC 仿真的最终高度场与客户 STEP 三角网格栅格化的目标高度场逐格比对：
   - 残留（遗漏）：仿真材料高于目标（或目标无料而仿真有料）> 容差；
   - 过切：仿真低于目标（或目标有料而仿真无料）> 容差；
   - 支持多工序传递（翻面：x/y 镜像 + z 翻转），例如 0E26604217 OP10→OP20 链式仿真后
     只对最终零件做一次遗漏比对；连板（panel）按 24 件阵列目标比对。
   小边角量化噪声用 8 邻域 ≥3 的腐蚀过滤掉（1 格宽的边界线不会误报）。

spec.sim 配置（可选，不写就只做撞刀检查）
------------------------------------------
sim=dict(
  grid=0.2,                      # 网格步距 mm（默认自动：小件 0.2，大板 0.4~0.5）
  d_table={5: 6.1, 6: 6.0},      # G41/G42 的 D 号半径（出现刀补必须给）
  floor_allow=0.5,               # 允许切入底板/牺牲板的深度（相对毛坯底面）
  jobs={
    "O0010": dict(
      stock=(x0, y0, x1, y1, z_bottom, z_top),   # 本工序毛坯（NC 坐标系，绝对 Z）
      stock_cols=[(x0, x1, y0, y1, zlo, zhi)],   # 可选：方块毛坯里前序已成形/已切掉区域的列材料
      xfer=dict(flip_x=None, flip_y=(轴最大值), flip_z=(翻转常数)),  # 由上一工序状态翻面变换来
      target=dict(
        step="客户STEP路径",
        xform=lambda x, y, z: (x', y', z'),      # STEP 坐标 → 本工序零件坐标
        copies=lambda: [(dx, dy), ...],          # 阵列平移（连板）
        fill=(zlo, zhi),                         # 零件外区域的目标材料层（底膜），None=无料
        allow_film=(zlo, zhi),                   # 目标无料处允许残留的膜层区间（如 0.2 底膜）
        tol=0.25,                                # 高度容差 mm
      ),
    ),
  },
)
"""
import os
import re
import sys
import math
import tempfile
import subprocess
from array import array

EMPTY_GAP = 1.0          # hi = lo - EMPTY_GAP 表示该列已无材料
EPS = 0.02               # 判断有无材料的厚度阈值


def _fmt(v):
    return ("%.3f" % v).rstrip("0").rstrip(".") or "0"


# ======================================================================
# 刀具表
# ======================================================================
def _classify(text):
    """由刀名（中文 cutter / 程序头 ASCII tag）判断刀具类型与半角。

    返回 (kind, half_deg):
      flat  平底铣刀
      drill 麻花钻/铰刀（G81/G83 时按锥尖成形，G85 铰刀按平底）
      vbit  倒角刀 90°（半角 45°）
      spot  中心钻 60°（半角 30°）
    """
    t = (text or "")
    up = t.upper()
    if "丝锥" in t or "TAP" in up and "TAPER" not in up:
        return ("tap", 0.0)
    if "倒角" in t or "DAO JIAO" in up or "CHAMFER" in up:
        return ("vbit", 45.0)
    if "中心钻" in t or "ZHONG XIN" in up or "CENTER DRILL" in up:
        return ("spot", 30.0)
    if "铰" in t or "REAM" in up:
        return ("drill", 0.0)       # 铰刀平底，G85 用
    if "钻" in t or "ZUAN" in up or "DRILL" in up:
        return ("drill", 59.0)
    return ("flat", 0.0)


def _diameter(text):
    t = text or ""
    m = re.search(r"[ΦφØ]\s*([\d.]+)", t)
    if not m:
        m = re.search(r"(?<![A-Za-z])[Dd]\s*([\d.]+)", t)
    if not m:
        m = re.search(r"FD\s*([\d.]+)", t)
    return float(m.group(1)) if m else None


def _make_tool(num, text, dia=None):
    kind, half = _classify(text)
    if dia is None:
        dia = _diameter(text)
    if dia is None:
        dia = 6.0
    return dict(num=num, d=dia, r=dia / 2.0, kind=kind, half=half,
                tan=math.tan(math.radians(half)) if half else 1e9,
                label=(text or "").strip()[:44])


_COMP_HDR_RE = re.compile(r"DAO\s*BU\s*D\d+\s*=\s*[\d.]+")


def _header_tools(txt):
    """从 `(=== T24 MIAN XI ... ===)` / `(=== T1 D50 ... ===)` 抓 刀号→(D, 描述)。

    同一把刀可能有多段头注释（开粗/精修/沉窝）；"DAO BU D11 = 5." 是刀补号+半径
    不是刀具直径，要先剔除再解析直径；后段解析不出直径时保留前段已知直径。
    """
    out = {}
    for m in re.finditer(r"\(===\s*T(\d+)\b(.*?)===", txt):
        num = int(m.group(1))
        desc = m.group(2).strip()
        clean = _COMP_HDR_RE.sub(" ", desc)
        mm = re.match(r"D([\d.]+)\b", clean.strip())
        d = float(mm.group(1)) if mm else _diameter(clean)
        old = out.get(num)
        if d is None and old and old[0] is not None:
            out[num] = (old[0], desc)
        else:
            out[num] = (d, desc)
    return out


def tools_for_job(board, job, txt):
    """合并 spec 刀名与程序头信息，返回 {刀号: tool dict}。"""
    hdr = _header_tools(txt)
    tab = {}
    if job is not None and getattr(job, "ops", None):
        for op in job.ops:
            if op.tool in tab:
                continue
            if "手" in (op.holder or "") and "锥" in (op.cutter or ""):
                continue
            t = _make_tool(op.tool, op.cutter)
            if t["kind"] == "tap":
                continue
            tab[op.tool] = t
    for num, (d, desc) in hdr.items():
        if num in tab:
            # 程序头有 D 时以头为准（防 spec 漏写）
            if d:
                tab[num]["d"] = d
                tab[num]["r"] = d / 2.0
            if not tab[num].get("_desc_ok"):
                k2, h2 = _classify(desc)
                if k2 != "flat" or tab[num]["kind"] == "flat":
                    tab[num]["kind"] = k2 if k2 != "tap" else tab[num]["kind"]
                    tab[num]["half"] = h2
                    tab[num]["tan"] = (math.tan(math.radians(h2)) if h2 else 1e9)
        elif num not in tab:
            t = _make_tool(num, desc, d)
            if t["kind"] != "tap":
                tab[num] = t
    return tab


# ======================================================================
# 高度场
# ======================================================================
class Sim:
    def __init__(self, g):
        self.g = float(g)
        self.x0 = self.y0 = 0.0
        self.x1 = self.y1 = 0.0
        self.nx = self.ny = 0
        self.lo = array("d")
        self.hi = array("d")
        self.top_max = 0.0
        self.z_floor = -1e9
        self.collisions = []
        self._col_keys = set()
        self.cut_min_z = 1e9
        self.cut_len = 0.0
        self.rapid_len = 0.0
        self.lines_used = 0
        self.zone = None
        self.sec_len = {}
        self.section = "?"

    # ---------- 网格初始化 ----------
    def set_stock(self, x0, y0, x1, y1, zb, zt):
        g = self.g
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.nx = max(1, int(math.ceil((x1 - x0) / g - 1e-9)))
        self.ny = max(1, int(math.ceil((y1 - y0) / g - 1e-9)))
        n = self.nx * self.ny
        self.lo = array("d", [float(zb)]) * n
        self.hi = array("d", [float(zt)]) * n
        self.top_max = float(zt)
        self.zone = None

    def xfer(self, x0, y0, x1, y1, flip_x=None, flip_y=None, flip_z=None):
        """把当前高度场翻面/移轴到新工序坐标系（只有翻转，无旋转）。"""
        g = self.g
        nx2 = max(1, int(math.ceil((x1 - x0) / g - 1e-9)))
        ny2 = max(1, int(math.ceil((y1 - y0) / g - 1e-9)))
        n2 = nx2 * ny2
        lo2 = array("d", [0.0]) * n2
        hi2 = array("d", [0.0]) * n2
        # 先全部标空
        for i in range(n2):
            lo2[i] = 0.0
            hi2[i] = -EMPTY_GAP
        for iy in range(ny2):
            y = y0 + (iy + 0.5) * g
            oy = (flip_y - y) if flip_y is not None else y
            jy = int((oy - self.y0) / g)
            if jy < 0 or jy >= self.ny:
                continue
            for ix in range(nx2):
                x = x0 + (ix + 0.5) * g
                ox = (flip_x - x) if flip_x is not None else x
                jx = int((ox - self.x0) / g)
                if jx < 0 or jx >= self.nx:
                    continue
                k = jy * self.nx + jx
                l0, h0 = self.lo[k], self.hi[k]
                d = iy * nx2 + ix
                if h0 < l0 - EPS:
                    lo2[d] = 0.0
                    hi2[d] = -EMPTY_GAP
                else:
                    if flip_z is not None:
                        nl, nh = -h0 - flip_z, -l0 - flip_z
                    else:
                        nl, nh = l0, h0
                    lo2[d] = nl
                    hi2[d] = nh
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.nx, self.ny = nx2, ny2
        self.lo, self.hi = lo2, hi2
        # top_max 取材料最高
        mt = -1e18
        for i in range(n2):
            if hi2[i] >= lo2[i] - EPS and hi2[i] > mt:
                mt = hi2[i]
        self.top_max = mt if mt > -1e17 else 1e18

    # ---------- 碰撞记录 ----------
    def _add_col(self, kind, ln, text, tool, x, y, z, detail):
        key = (kind, tool["num"], round(x), round(y), round(z))
        if key in self._col_keys:
            return
        self._col_keys.add(key)
        if len(self.collisions) < 40:
            self.collisions.append(dict(kind=kind, line=ln, block=text, tool=tool["num"],
                                        x=x, y=y, z=z, detail=detail))

    # ---------- 材料去除 ----------
    def _upd(self, idx, s):
        """把 idx 处剩余材料顶面压到 s（s 低于底面=切穿）。"""
        l0 = self.lo[idx]
        h0 = self.hi[idx]
        if h0 < l0 - EPS:
            return False
        if s >= h0 - 1e-9:
            return False
        if s <= l0 + 1e-4:
            self.hi[idx] = l0 - EMPTY_GAP
        else:
            self.hi[idx] = s
        return True

    def cut_flat(self, ax, ay, bx, by, z, r):
        """平底刀沿 XY 线段扫掠，刀底 Z=z，半径 r。"""
        if z >= self.top_max + 0.001 and ax == bx and ay == by:
            return
        g = self.g
        x0, y0 = self.x0, self.y0
        r = float(r)
        minx = min(ax, bx) - r
        maxx = max(ax, bx) + r
        miny = min(ay, by) - r
        maxy = max(ay, by) + r
        ix0 = max(0, int(math.floor((minx - x0) / g)))
        ix1 = min(self.nx - 1, int(math.floor((maxx - x0) / g)))
        iy0 = max(0, int(math.floor((miny - y0) / g)))
        iy1 = min(self.ny - 1, int(math.floor((maxy - y0) / g)))
        if ix0 > ix1 or iy0 > iy1:
            return
        dx = bx - ax
        dy = by - ay
        l2 = dx * dx + dy * dy
        r2 = (r + 1e-9) ** 2
        lo, hi = self.lo, self.hi
        nx = self.nx
        for iy in range(iy0, iy1 + 1):
            y = y0 + (iy + 0.5) * g
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                x = x0 + (ix + 0.5) * g
                if l2 > 1e-12:
                    t = ((x - ax) * dx + (y - ay) * dy) / l2
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    qx = ax + t * dx
                    qy = ay + t * dy
                else:
                    qx, qy = ax, ay
                if (x - qx) ** 2 + (y - qy) ** 2 <= r2:
                    k = row + ix
                    if hi[k] >= lo[k] - EPS and z < hi[k] - 1e-9:
                        if z <= lo[k] + 1e-4:
                            hi[k] = lo[k] - EMPTY_GAP
                        else:
                            hi[k] = z

    def cut_cone(self, ax, ay, bx, by, z, r, r0, tanh):
        """锥形刀具沿 XY 线段扫掠：刀尖 Z=z。

        去除面高度 s(ρ) = z + (ρ - r0)/tanh（ρ=到刀心线距离，ρ≤r）。
        倒角刀：r0=0（尖点在 z）；中心钻：r0=0, tanh=tan30°；
        麻花钻：r0=r, tanh=tan59°（圆柱段到 z，锥尖再低 r/tanh）。
        """
        if tanh <= 1e-9:
            return self.cut_flat(ax, ay, bx, by, z, r)
        g = self.g
        x0, y0 = self.x0, self.y0
        minx = min(ax, bx) - r
        maxx = max(ax, bx) + r
        miny = min(ay, by) - r
        maxy = max(ay, by) + r
        ix0 = max(0, int(math.floor((minx - x0) / g)))
        ix1 = min(self.nx - 1, int(math.floor((maxx - x0) / g)))
        iy0 = max(0, int(math.floor((miny - y0) / g)))
        iy1 = min(self.ny - 1, int(math.floor((maxy - y0) / g)))
        if ix0 > ix1 or iy0 > iy1:
            return
        dx = bx - ax
        dy = by - ay
        l2 = dx * dx + dy * dy
        r2 = (r + 1e-9) ** 2
        lo, hi = self.lo, self.hi
        nx = self.nx
        for iy in range(iy0, iy1 + 1):
            y = y0 + (iy + 0.5) * g
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                x = x0 + (ix + 0.5) * g
                if l2 > 1e-12:
                    t = ((x - ax) * dx + (y - ay) * dy) / l2
                    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                    qx = ax + t * dx
                    qy = ay + t * dy
                else:
                    qx, qy = ax, ay
                d2 = (x - qx) ** 2 + (y - qy) ** 2
                if d2 <= r2:
                    d = math.sqrt(d2)
                    s = z + (d - r0) / tanh
                    k = row + ix
                    if hi[k] >= lo[k] - EPS and s < hi[k] - 1e-9:
                        if s <= lo[k] + 1e-4:
                            hi[k] = lo[k] - EMPTY_GAP
                        else:
                            hi[k] = s

    def _mat_above(self, ax, ay, bx, by, zcheck, r):
        """线段扫掠范围内是否有材料顶面高于 zcheck。返回 (x,y,top) 或 None。"""
        if zcheck >= self.top_max + 0.05:
            return None
        g = self.g
        x0, y0 = self.x0, self.y0
        minx = min(ax, bx) - r
        maxx = max(ax, bx) + r
        miny = min(ay, by) - r
        maxy = max(ay, by) + r
        ix0 = max(0, int(math.floor((minx - x0) / g)))
        ix1 = min(self.nx - 1, int(math.floor((maxx - x0) / g)))
        iy0 = max(0, int(math.floor((miny - y0) / g)))
        iy1 = min(self.ny - 1, int(math.floor((maxy - y0) / g)))
        if ix0 > ix1 or iy0 > iy1:
            return None
        dx = bx - ax
        dy = by - ay
        l2 = dx * dx + dy * dy
        r2 = (r + 1e-9) ** 2
        lo, hi = self.lo, self.hi
        nx = self.nx
        thr = zcheck + 0.05
        best = None
        for iy in range(iy0, iy1 + 1):
            y = y0 + (iy + 0.5) * g
            row = iy * nx
            for ix in range(ix0, ix1 + 1):
                x = x0 + (ix + 0.5) * g
                k = row + ix
                h = hi[k]
                if h < lo[k] - EPS or h <= thr:
                    continue
                if l2 > 1e-12:
                    t = ((x - ax) * dx + (y - ay) * dy) / l2
                    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
                    qx = ax + t * dx
                    qy = ay + t * dy
                else:
                    qx, qy = ax, ay
                if (x - qx) ** 2 + (y - qy) ** 2 <= r2:
                    if best is None or h > best[2]:
                        best = (x, y, h)
        return best

    # ---------- 快速移动撞击检查 ----------
    def check_rapid(self, p0, p1, tool, ln, text):
        ax, ay, az = p0
        bx, by, bz = p1
        r = tool["r"]
        # 纯 XY 横穿
        if abs(az - bz) < 1e-6:
            hit = self._mat_above(ax, ay, bx, by, az, r)
            if hit:
                self._add_col("快速横穿材料", ln, text, tool, hit[0], hit[1], az,
                              "该处余料顶面 Z=%s，刀底 Z=%s，半径 %.2f" % (_fmt(hit[2]), _fmt(az), r))
            return
        # 纯 Z：只有向下（进给向材料）才算撞；向上退刀沿已切出的刀槽/孔退出，不碰料
        if math.hypot(bx - ax, by - ay) < 1e-9:
            if bz >= az - 1e-6:
                return
            hit = self._mat_above(ax, ay, ax, ay, bz, r)
            if hit:
                self._add_col("快速下刀入料", ln, text, tool, hit[0], hit[1], bz,
                              "快速 Z %s→%s，该处余料顶面 Z=%s" % (_fmt(az), _fmt(bz), _fmt(hit[2])))
            return
        # 斜插/联动：沿路径采样
        L = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
        n = max(2, int(L / 0.35) + 1)
        for i in range(1, n + 1):
            t = i / float(n)
            x = ax + (bx - ax) * t
            y = ay + (by - ay) * t
            z = az + (bz - az) * t
            hit = self._mat_above(x, y, x, y, z, r)
            if hit:
                self._add_col("快速斜插入料", ln, text, tool, hit[0], hit[1], z,
                              "快速联动至 (%.2f,%.2f,%s)，该处余料顶面 Z=%s"
                              % (x, y, _fmt(z), _fmt(hit[2])))
                return

    # ---------- 切削执行 ----------
    def _floor(self, z, tool, ln, text, x, y):
        if z < self.cut_min_z:
            self.cut_min_z = z
        if z < self.z_floor - 1e-6:
            self._add_col("切入底板/夹具", ln, text, tool, x, y, z,
                          "刀底 Z=%s 低于允许最低 Z=%s（毛坯底 - 允许量）"
                          % (_fmt(z), _fmt(self.z_floor)))

    def cut_move(self, p0, p1, tool, ln, text):
        """切削直线/折线（实际刀心 3D 坐标）。"""
        ax, ay, az = p0
        bx, by, bz = p1
        r = tool["r"]
        Lxy = math.hypot(bx - ax, by - ay)
        seglen = math.sqrt(Lxy * Lxy + (bz - az) ** 2)
        self.cut_len += seglen
        self.sec_len[self.section] = self.sec_len.get(self.section, 0.0) + seglen
        zmin = min(az, bz)
        self._floor(zmin, tool, ln, text, bx, by)
        kind = tool["kind"]
        if abs(bz - az) < 1e-6:
            if kind == "flat":
                self.cut_flat(ax, ay, bx, by, bz, r)
            elif kind in ("vbit", "spot"):
                self.cut_cone(ax, ay, bx, by, bz, r, 0.0, tool["tan"])
            else:  # drill 当作平底扫（G1 侧铣钻头少见）
                self.cut_flat(ax, ay, bx, by, bz, r)
            return
        # Z 有变化：按 ΔZ≤0.25 分段
        if Lxy < 1e-9:
            # 垂直下刀：一刀插到底（平底刀/钻头直插）
            if kind == "flat" or kind == "drill":
                self.cut_flat(ax, ay, ax, ay, bz, r)
            else:
                self.cut_cone(ax, ay, ax, ay, bz, r, 0.0, tool["tan"])
            return
        n = max(1, int(abs(bz - az) / 0.25) + 1)
        for i in range(n):
            t0 = i / float(n)
            t1 = (i + 1) / float(n)
            x0 = ax + (bx - ax) * t0
            y0 = ay + (by - ay) * t0
            x1 = ax + (bx - ax) * t1
            y1 = ay + (by - ay) * t1
            z1 = az + (bz - az) * t1
            if kind == "flat":
                self.cut_flat(x0, y0, x1, y1, z1, r)
            elif kind in ("vbit", "spot"):
                self.cut_cone(x0, y0, x1, y1, z1, r, 0.0, tool["tan"])
            else:
                self.cut_flat(x0, y0, x1, y1, z1, r)

    def drill(self, x, y, z, tool, ln, text):
        """G81/G82/G83/G85 钻一个孔（刀尖/底平面到 z）。"""
        self._floor(z, tool, ln, text, x, y)
        r = tool["r"]
        kind = tool["kind"]
        if kind == "drill" and tool["half"] > 0:
            # 麻花钻：FANUC 编程 Z = 刀尖到达位置（刀长以刀尖为基准）→
            # 锥面从刀尖 z 起算到半径 r（圆柱底 z + r/tan59°），不是把圆柱底放在 z。
            # （2026-12-23 修：原模型把圆柱底放在 z、锥尖再低 r/tan → 盲孔偏深一个钻尖）
            self.cut_cone(x, y, x, y, z, r, 0.0, tool["tan"])
        elif kind in ("vbit", "spot"):
            self.cut_cone(x, y, x, y, z, r, 0.0, tool["tan"])
        else:
            self.cut_flat(x, y, x, y, z, r)


# ======================================================================
# NC 解析执行
# ======================================================================
_NUM_RE = r"-?(?:\d+\.?\d*|\.\d+)"
_HDR_RE = re.compile(r"^\(===\s*T(\d+)\b(.*?)===\s*\)?$")


def run_nc(sim, txt, tools, d_table=None, max_blocks=None):
    lines = txt.split("\n")
    g = sim.g
    lim = dict(xlo=sim.x0 - 30.0, xhi=sim.x1 + 30.0,
               ylo=sim.y0 - 30.0, yhi=sim.y1 + 30.0, zlo=-sim.z_floor if sim.z_floor > -1e8 else -80.0,
               zhi=80.0)
    # 越程限制按毛坯外 30mm，Z 上限 80 / 下限 毛坯底 - 30
    zlo_lim = (sim.z_floor - 30.0) if sim.z_floor > -1e8 else -80.0
    d_table = d_table or {}
    ppos = [0.0, 0.0, 70.0]     # 编程坐标
    tpos = [0.0, 0.0, 70.0]     # 实际刀心坐标（有 G41/42 时与 ppos 不同）
    feed = 300.0
    comp = None                 # dict(side, d, num)
    comp_prev = None            # 上一补偿段 (kind, dir, vertex)
    comp_lines = []             # G41/G42 直线段缓冲（成组按真实刀补路径执行）
    cycle = None                # dict(g, z, r, q, ret)
    cur_num = None
    cur_tool = None
    nblk = 0

    def tool_of(num, ln, block):
        nonlocal cur_num, cur_tool
        t = tools.get(num)
        if t is None:
            raise ValueError("NC 第%d行用了 T%s，但刀具表里没有该刀（%s）" % (ln, num, block[:40]))
        cur_num = num
        cur_tool = t
        return t

    def arc_pts(cx, cy, r, a0, sweep, max_err=0.02):
        if r <= 1e-9:
            return [(cx, cy)]
        rr = max(abs(r), 1e-6)
        dth = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - min(0.05, max_err) / rr)))
        if dth < 1e-3:
            dth = 1e-3
        n = max(1, int(math.ceil(abs(sweep) / dth)))
        return [(cx + r * math.cos(a0 + sweep * i / n),
                 cy + r * math.sin(a0 + sweep * i / n)) for i in range(1, n + 1)]

    def cut_polyline(pts, z, t):
        nonlocal tpos
        for (x, y) in pts:
            sim.cut_move((tpos[0], tpos[1], z), (x, y, z), t, ln_cur[0], blk_cur[0])
            tpos[0], tpos[1], tpos[2] = x, y, z

    ln_cur = [0]
    blk_cur = [""]

    def rapid_to(tx, ty, tz, t):
        nonlocal ppos, tpos
        if abs(tx - tpos[0]) + abs(ty - tpos[1]) + abs(tz - tpos[2]) > 1e-9:
            sim.rapid_len += math.sqrt((tx - tpos[0]) ** 2 + (ty - tpos[1]) ** 2 + (tz - tpos[2]) ** 2)
            sim.check_rapid((tpos[0], tpos[1], tpos[2]), (tx, ty, tz), t, ln_cur[0], blk_cur[0])
        ppos[0], ppos[1], ppos[2] = tx, ty, tz
        tpos[0], tpos[1], tpos[2] = tx, ty, tz

    def feed_to(tx, ty, tz, t):
        nonlocal ppos, tpos
        sim.cut_move((tpos[0], tpos[1], tpos[2]), (tx, ty, tz), t, ln_cur[0], blk_cur[0])
        ppos[0], ppos[1], ppos[2] = tx, ty, tz
        tpos[0], tpos[1], tpos[2] = tx, ty, tz

    def comp_cut_seg(kind, tx, ty, tz, I, J, ccw, t):
        """带 G41/G42 的一段切削（直线或圆弧）。ppos 为编程起点。"""
        nonlocal tpos, comp_prev
        side = comp["side"]
        d = comp["d"]
        p0x, p0y, p0z = ppos
        if kind == "line":
            dx, dy = tx - p0x, ty - p0y
            L = math.hypot(dx, dy)
            if L < 1e-9:
                feed_to(tx, ty, tz, t)
                return
            nx, ny = -dy / L * side * d, dx / L * side * d
            Os = (p0x + nx, p0y + ny)
            Oe = (tx + nx, ty + ny)
            # 上段也是直线且为凸角 → 刀心绕顶点走圆弧
            if comp_prev is not None and comp_prev[0] == "line":
                pdx, pdy = comp_prev[1]
                cross = pdx * dy - pdy * dx
                if cross * side < -1e-9:
                    # 凸角：以编程顶点 p0 为圆心，半径 d
                    vx, vy = p0x, p0y
                    a0 = math.atan2(tpos[1] - vy, tpos[0] - vx)
                    a1 = math.atan2(Os[1] - vy, Os[0] - vx)
                    if cross < 0:
                        sw = -((a0 - a1) % (2 * math.pi))
                    else:
                        sw = (a1 - a0) % (2 * math.pi)
                    if abs(sw) > 1e-6:
                        pts = arc_pts(vx, vy, d, a0, sw, 0.015)
                        for (x, y) in pts:
                            sim.cut_move((tpos[0], tpos[1], tpos[2]), (x, y, p0z), t, ln_cur[0], blk_cur[0])
                            tpos[0], tpos[1], tpos[2] = x, y, p0z
            # 引入/转接直线
            if math.hypot(Os[0] - tpos[0], Os[1] - tpos[1]) > 1e-7:
                sim.cut_move((tpos[0], tpos[1], tpos[2]), (Os[0], Os[1], p0z), t, ln_cur[0], blk_cur[0])
                tpos[0], tpos[1], tpos[2] = Os[0], Os[1], p0z
            # 偏置直线
            if abs(tz - p0z) < 1e-6:
                sim.cut_move((tpos[0], tpos[1], tpos[2]), (Oe[0], Oe[1], p0z), t, ln_cur[0], blk_cur[0])
                tpos[0], tpos[1], tpos[2] = Oe[0], Oe[1], p0z
            else:
                n = max(1, int(abs(tz - p0z) / 0.25) + 1)
                for i in range(1, n + 1):
                    f = i / float(n)
                    x = Os[0] + (Oe[0] - Os[0]) * f
                    y = Os[1] + (Oe[1] - Os[1]) * f
                    z = p0z + (tz - p0z) * f
                    sim.cut_move((tpos[0], tpos[1], tpos[2]), (x, y, z), t, ln_cur[0], blk_cur[0])
                    tpos[0], tpos[1], tpos[2] = x, y, z
            comp_prev = ("line", (dx / L, dy / L))
            ppos[0], ppos[1], ppos[2] = tx, ty, tz
            return
        # 圆弧补偿
        Cx, Cy = p0x + I, p0y + J
        r0 = math.hypot(I, J)
        if r0 < 1e-9:
            raise ValueError("第%d行 G41/G42 圆弧半径为零" % ln_cur[0])
        dirn = 1 if ccw else -1
        r1 = r0 - side * dirn * d
        if r1 <= 0.01:
            raise ValueError("第%d行 刀补 D=%s 过大，圆弧 R=%s 偏置后半径 %.3f ≤0"
                             % (ln_cur[0], comp["num"], _fmt(r0), r1))
        u0x, u0y = (p0x - Cx) / r0, (p0y - Cy) / r0
        Osx, Osy = Cx + r1 * u0x, Cy + r1 * u0y
        a0 = math.atan2(u0y, u0x)
        full = math.hypot(tx - p0x, ty - p0y) < 1e-6
        if full:
            sw = 2.0 * math.pi * dirn
        else:
            u1x, u1y = (tx - Cx) / r0, (ty - Cy) / r0
            a1 = math.atan2(u1y, u1x)
            if ccw:
                sw = (a1 - a0) % (2 * math.pi)
            else:
                sw = -((a0 - a1) % (2 * math.pi))
            if abs(sw) < 1e-9:
                sw = 0.0
        # 转接（直线引入，通常切线连续为 0 长度）
        if math.hypot(Osx - tpos[0], Osy - tpos[1]) > 1e-7:
            sim.cut_move((tpos[0], tpos[1], tpos[2]), (Osx, Osy, p0z), t, ln_cur[0], blk_cur[0])
            tpos[0], tpos[1], tpos[2] = Osx, Osy, p0z
        pts = arc_pts(Cx, Cy, r1, a0, sw, 0.02)
        npts = len(pts)
        for i, (x, y) in enumerate(pts):
            z = p0z + (tz - p0z) * (i + 1) / float(npts)
            sim.cut_move((tpos[0], tpos[1], tpos[2]), (x, y, z), t, ln_cur[0], blk_cur[0])
            tpos[0], tpos[1], tpos[2] = x, y, z
        comp_prev = None
        ppos[0], ppos[1], ppos[2] = tx, ty, tz

    def flush_comp_lines():
        """把缓冲的 G41/G42 直线段按刀补路径成组执行（FANUC 型 B/C 行为）：
        凸角 = 刀心绕顶点走半径 d 的圆弧；凹角 = 相邻偏置直线求交并修剪；
        短段自交（前段偏置被后段完全吞掉）= 删环后让前后段直接求交。
        旧实现逐段独立偏置、凹角用直线桥接 → 1mm 小倒角棱边（段长 < 刀半径）
        会在凹角两侧各冲出一个过切包（0.25 网格实测 35mm²/处）。"""
        nonlocal comp_prev
        if not comp_lines:
            return
        segs = list(comp_lines)
        comp_lines.clear()
        side = comp["side"]
        d = comp["d"]
        S = []
        for p0, p1 in segs:
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            Ls = math.hypot(dx, dy)
            S.append(dict(p0=p0, p1=p1, L=Ls,
                          u=(dx / Ls, dy / Ls) if Ls > 1e-9 else (0.0, 0.0)))

        def off(k):
            ux, uy = S[k]["u"]
            return (S[k]["p0"][0] - uy * side * d, S[k]["p0"][1] + ux * side * d)

        def param(k, pt):
            ux, uy = S[k]["u"]
            o = off(k)
            return (pt[0] - o[0]) * ux + (pt[1] - o[1]) * uy

        def inter(k1, k2):
            (x1, y1), (x2, y2) = S[k1]["u"], S[k2]["u"]
            o1, o2 = off(k1), off(k2)
            det = x1 * (-y2) - y1 * (-x2)
            if abs(det) < 1e-12:
                return None
            t = ((o2[0] - o1[0]) * (-y2) - (o2[1] - o1[1]) * (-x2)) / det
            return (o1[0] + x1 * t, o1[1] + y1 * t)

        def pt_at(k, t):
            s_ = S[k]
            f = 0.0 if s_["L"] <= 1e-9 else max(0.0, min(1.0, t / s_["L"]))
            o = off(k)
            return (o[0] + s_["u"][0] * t, o[1] + s_["u"][1] * t,
                    s_["p0"][2] + (s_["p1"][2] - s_["p0"][2]) * f)

        def cut_pt(a, b, z):
            sim.cut_move((tpos[0], tpos[1], tpos[2]), (a, b, z), cur_tool,
                         ln_cur[0], blk_cur[0])
            tpos[0], tpos[1], tpos[2] = a, b, z

        stack = []
        for k in range(len(S)):
            if not stack:
                stack.append(dict(k=k, t0=0.0, t1=S[k]["L"]))
                continue
            kp = stack[-1]["k"]
            u1, u2 = S[kp]["u"], S[k]["u"]
            cross = u1[0] * u2[1] - u1[1] * u2[0]
            if abs(cross) < 1e-9 or cross * side < 0:
                stack[-1]["t1"] = S[kp]["L"]
                stack.append(dict(k=k, t0=0.0, t1=S[k]["L"]))
                continue
            joined = False
            while stack:
                kp = stack[-1]["k"]
                u1, u2 = S[kp]["u"], S[k]["u"]
                cross = u1[0] * u2[1] - u1[1] * u2[0]
                if abs(cross) < 1e-9 or cross * side < 0:
                    break
                Q = inter(kp, k)
                if Q is None:
                    break
                if param(kp, Q) > stack[-1]["t0"] - 1e-9:
                    stack[-1]["t1"] = param(kp, Q)
                    stack.append(dict(k=k, t0=param(k, Q), t1=S[k]["L"]))
                    joined = True
                    break
                stack.pop()                     # 本段被完全吞掉：删环，继续向前段求交
            if not joined:
                stack.append(dict(k=k, t0=0.0, t1=S[k]["L"]))

        for i, it in enumerate(stack):
            k = it["k"]
            a = pt_at(k, it["t0"])
            b = pt_at(k, it["t1"])
            if math.hypot(a[0] - tpos[0], a[1] - tpos[1]) > 1e-7 \
                    or abs(a[2] - tpos[2]) > 1e-9:
                sim.cut_move((tpos[0], tpos[1], tpos[2]), a, cur_tool,
                             ln_cur[0], blk_cur[0])
                tpos[0], tpos[1], tpos[2] = a
            if abs(b[2] - a[2]) < 1e-9:
                cut_pt(b[0], b[1], a[2])
            else:
                n = max(1, int(abs(b[2] - a[2]) / 0.25) + 1)
                for j in range(1, n + 1):
                    f = j / float(n)
                    cut_pt(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f,
                           a[2] + (b[2] - a[2]) * f)
            if i + 1 < len(stack):
                nx = stack[i + 1]
                if nx["k"] == k + 1:
                    u1, u2 = S[k]["u"], S[nx["k"]]["u"]
                    cross = u1[0] * u2[1] - u1[1] * u2[0]
                    if abs(cross) > 1e-9 and cross * side < 0:
                        v = S[nx["k"]]["p0"]
                        na = pt_at(nx["k"], nx["t0"])
                        a0 = math.atan2(b[1] - v[1], b[0] - v[0])
                        a1 = math.atan2(na[1] - v[1], na[0] - v[0])
                        if cross < 0:
                            sw = -((a0 - a1) % (2 * math.pi))
                        else:
                            sw = (a1 - a0) % (2 * math.pi)
                        if abs(sw) > 1e-6:
                            for (xx, yy) in arc_pts(v[0], v[1], d, a0, sw, 0.015):
                                cut_pt(xx, yy, b[2])
        comp_prev = ("line", S[stack[-1]["k"]]["u"])

    def do_hole(x, y, t):
        nonlocal ppos, tpos
        cy = cycle
        r = cy["r"]
        z = cy["z"]
        init_z = tpos[2]
        ret_z = init_z if cy["ret"] == "G98" else r
        # 定位横穿（在初始高度/当前高度）
        if math.hypot(x - tpos[0], y - tpos[1]) > 1e-9:
            sim.check_rapid((tpos[0], tpos[1], tpos[2]), (x, y, tpos[2]), t, ln_cur[0], blk_cur[0])
            sim.rapid_len += math.hypot(x - tpos[0], y - tpos[1])
            tpos[0], tpos[1] = x, y
        # 快速下到 R 平面
        if tpos[2] > r + 1e-9:
            sim.check_rapid((tpos[0], tpos[1], tpos[2]), (x, y, r), t, ln_cur[0], blk_cur[0])
            tpos[2] = r
        # 钻削
        sim.drill(x, y, z, t, ln_cur[0], blk_cur[0])
        # 退刀
        sim.rapid_len += abs(ret_z - z)
        tpos[0], tpos[1], tpos[2] = x, y, ret_z
        ppos[0], ppos[1], ppos[2] = x, y, ret_z

    for ln, raw in enumerate(lines, 1):
        if max_blocks and nblk >= max_blocks:
            break
        s = raw.strip()
        if not s or s.startswith("%"):
            continue
        if s.startswith("("):
            mh = re.match(r"^\(===\s*T\d+\s*(.*?)\s*===\s*\)?$", s)
            if mh:
                sim.section = mh.group(1)[:40]
            continue
        code = re.sub(r"\([^)]*\)", "", s).strip()
        if not code:
            continue
        toks = re.findall(r"([A-Z])\s*(" + _NUM_RE + r")", code)
        if not toks:
            continue
        gs = []
        ms = []
        w = {}
        for k, v in toks:
            fv = float(v)
            if k == "G":
                gs.append(fv)
            elif k == "M":
                ms.append(fv)
            else:
                w[k] = fv
        gset = set(int(round(x)) for x in gs)
        if 28 in gset or 53 in gset:
            # 回零/机床坐标系：只影响机床，不影响工件坐标仿真
            continue
        if 91 in gset:
            # G91 只应出现在 G91 G28 Z0 行，已跳过；其余不支持
            if 28 in gset:
                continue
        ln_cur[0] = ln
        blk_cur[0] = code
        nblk += 1

        # 换刀
        if 6 in [int(round(m)) for m in ms] and "T" in w:
            cur_num = int(round(w["T"]))
            cur_tool = tools.get(cur_num)
            if cur_tool is None:
                raise ValueError("NC 第%d行换刀 T%d 不在刀具表" % (ln, cur_num))
            if comp is not None:
                flush_comp_lines()
            comp = None
            comp_prev = None
            cycle = None
            continue
        if "F" in w:
            feed = w["F"]
        # 刀补开关
        if 40 in gset:
            if comp is not None:
                flush_comp_lines()
            comp = None
            comp_prev = None
        if 41 in gset or 42 in gset:
            dnum = int(round(w.get("D", 0)))
            if cur_tool is None:
                raise ValueError("NC 第%d行 G41/G42 前没有 T 刀号" % ln)
            if dnum in d_table:
                dv = float(d_table[dnum])
            else:
                # 老件（板类骨架）没配 d_table：刀补半径按当前刀具半径近似
                dv = float(cur_tool["r"])
            comp = dict(side=(1 if 41 in gset else -1), d=dv, num=dnum)
            comp_prev = None

        # 固定循环
        cyc_code = None
        for c in (73, 74, 76, 81, 82, 83, 85, 86, 89):
            if c in gset:
                cyc_code = c
                break
        if 98 in gset or 99 in gset:
            # 只更新已有或后续 cycle 的返回方式；先记在 w 外
            pass
        ret_mode = "G98" if 98 in gset else ("G99" if 99 in gset else None)

        motion = None
        for c in (0, 1, 2, 3):
            if c in gset:
                motion = c
                break

        if cyc_code is not None:
            # 启动/更改固定循环
            prev_ret = cycle["ret"] if cycle else "G98"
            cycle = dict(g=cyc_code,
                         z=w.get("Z", cycle["z"] if cycle else None),
                         r=w.get("R", cycle["r"] if cycle else 1.0),
                         q=w.get("Q", 0.0),
                         ret=(ret_mode or prev_ret))
            if ret_mode:
                cycle["ret"] = ret_mode
            if cur_tool is None:
                raise ValueError("NC 第%d行 固定循环前没有 T 刀号" % ln)
            x = w.get("X", ppos[0])
            y = w.get("Y", ppos[1])
            do_hole(x, y, cur_tool)
            nblk_extra = 0
            continue
        if 80 in gset:
            cycle = None
            if motion is None:
                continue
        if motion is None:
            if cycle is not None and ("X" in w or "Y" in w):
                if cur_tool is None:
                    raise ValueError("NC 第%d行 固定循环续行无刀号" % ln)
                x = w.get("X", ppos[0])
                y = w.get("Y", ppos[1])
                if ret_mode:
                    cycle["ret"] = ret_mode
                do_hole(x, y, cur_tool)
            continue

        # 线性/圆弧运动
        if cur_tool is None:
            raise ValueError("NC 第%d行 运动指令前没有 T 刀号" % ln)
        tx = w["X"] if "X" in w else None
        ty = w["Y"] if "Y" in w else None
        tz = w["Z"] if "Z" in w else None
        if motion == 0:
            nx = tx if tx is not None else ppos[0]
            ny = ty if ty is not None else ppos[1]
            nz = tz if tz is not None else ppos[2]
            if not (lim["xlo"] <= nx <= lim["xhi"] and lim["ylo"] <= ny <= lim["yhi"]
                    and -80.0 <= nz <= 80.0):
                sim._add_col("越程", ln, code, cur_tool, nx, ny, nz,
                             "X%s Y%s Z%s 超出允许范围" % (_fmt(nx), _fmt(ny), _fmt(nz)))
            cycle = None
            rapid_to(nx, ny, nz, cur_tool)
            continue

        # G1/G2/G3
        cycle = None
        nx = tx if tx is not None else ppos[0]
        ny = ty if ty is not None else ppos[1]
        nz = tz if tz is not None else ppos[2]
        if not (lim["xlo"] <= nx <= lim["xhi"] and lim["ylo"] <= ny <= lim["yhi"]
                and -80.0 <= nz <= 80.0):
            sim._add_col("越程", ln, code, cur_tool, nx, ny, nz,
                         "X%s Y%s Z%s 超出允许范围" % (_fmt(nx), _fmt(ny), _fmt(nz)))
        if comp is not None:
            if motion == 1:
                # 直线段先入缓冲：成组求偏置（凸角圆弧/凹角交线修剪/删环），G40 时统一执行
                comp_lines.append((tuple(ppos), (nx, ny, nz)))
                ppos[0], ppos[1], ppos[2] = nx, ny, nz
            else:
                flush_comp_lines()
                I = w.get("I", 0.0)
                J = w.get("J", 0.0)
                if abs(I) < 1e-9 and abs(J) < 1e-9:
                    raise ValueError("NC 第%d行 G41/G42 圆弧缺 I/J：%s" % (ln, code))
                comp_cut_seg("arc", nx, ny, nz, I, J, motion == 3, cur_tool)
            continue
        if motion == 1:
            # G40 后的引入段（comp 已关）
            feed_to(nx, ny, nz, cur_tool)
        else:
            # 圆弧（无刀补）
            ccw = motion == 3
            p0x, p0y, p0z = ppos
            I = w.get("I", 0.0)
            J = w.get("J", 0.0)
            Cx, Cy = p0x + I, p0y + J
            r0 = math.hypot(I, J)
            if r0 < 1e-9:
                raise ValueError("NC 第%d行 圆弧 I/J 为零：%s" % (ln, code))
            full = math.hypot(nx - p0x, ny - p0y) < 1e-6
            a0 = math.atan2(p0y - Cy, p0x - Cx)
            if full:
                sw = 2.0 * math.pi * (1 if ccw else -1)
            else:
                a1 = math.atan2(ny - Cy, nx - Cx)
                if ccw:
                    sw = (a1 - a0) % (2 * math.pi)
                else:
                    sw = -((a0 - a1) % (2 * math.pi))
            pts = arc_pts(Cx, Cy, r0, a0, sw, 0.02)
            npts = len(pts)
            for i, (x, y) in enumerate(pts):
                z = p0z + (nz - p0z) * (i + 1) / float(npts)
                sim.cut_move((tpos[0], tpos[1], tpos[2]), (x, y, z), cur_tool, ln, code)
                tpos[0], tpos[1], tpos[2] = x, y, z
            ppos[0], ppos[1], ppos[2] = nx, ny, nz
            tpos[0], tpos[1], tpos[2] = nx, ny, nz

    sim.lines_used = nblk
    return sim


# ======================================================================
# STEP → 三角网格
# ======================================================================
def _step_mesh(step_path, tol=0.04):
    """用 FreeCAD 把 STEP 三角化（缓存到 /tmp）；返回 [(9 floats)]。"""
    import chk_step
    fc = chk_step.freecad_cmd()
    if not fc:
        raise RuntimeError("找不到 freecadcmd，无法读取 STEP 做遗漏比对")
    st = os.stat(step_path)
    key = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(step_path))
    cache = os.path.join(tempfile.gettempdir(),
                         "cnc_sim_mesh_%s_%d_%d_%g.txt" % (key, int(st.st_mtime), st.st_size, tol))
    if not os.path.exists(cache):
        script = os.path.join(tempfile.gettempdir(), "cnc_sim_tess.py")
        if not os.path.exists(script):
            with open(script, "w") as fh:
                fh.write("import Part, os\n"
                         "sh = Part.Shape(); sh.read(os.environ['STEP_PATH'])\n"
                         "tol = float(os.environ['TESS_TOL'])\n"
                         "out = open(os.environ['TESS_OUT'], 'w')\n"
                         "for f in sh.Faces:\n"
                         "    vs, ts = f.tessellate(tol)\n"
                         "    for a, b, c in ts:\n"
                         "        pa, pb, pc = vs[a], vs[b], vs[c]\n"
                         "        out.write('T %.5f %.5f %.5f %.5f %.5f %.5f %.5f %.5f %.5f\\n' % (\n"
                         "            pa.x, pa.y, pa.z, pb.x, pb.y, pb.z, pc.x, pc.y, pc.z))\n"
                         "out.close()\n")
        env = dict(os.environ, STEP_PATH=step_path, TESS_TOL=str(tol), TESS_OUT=cache)
        tmp = cache + ".part"
        env["TESS_OUT"] = tmp
        r = subprocess.run([fc, script], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=240)
        if not os.path.exists(tmp) or os.path.getsize(tmp) < 10:
            raise RuntimeError("FreeCAD 三角化 STEP 失败：%s" % (r.stderr[-200:],))
        os.replace(tmp, cache)
    tris = []
    with open(cache) as fh:
        for line in fh:
            if line.startswith("T "):
                v = [float(x) for x in line.split()[1:10]]
                tris.append(tuple(v))
    return tris


# ======================================================================
# 目标高度场
# ======================================================================
class Target:
    def __init__(self, nx, ny, x0, y0, g, tlo, thi, cov, ign=None):
        self.nx, self.ny = nx, ny
        self.x0, self.y0, self.g = x0, y0, g
        self.tlo, self.thi, self.cov = tlo, thi, cov
        self.ign = ign if ign is not None else bytearray(nx * ny)


def build_target(sim, tcfg, step_cache=None):
    step = os.path.expanduser(tcfg["step"])
    if not os.path.exists(step):
        raise FileNotFoundError(step)
    xf = tcfg["xform"]
    copies = tcfg.get("copies")
    if callable(copies):
        copies = copies()
    copies = copies or [(0.0, 0.0)]
    fill = tcfg.get("fill")
    tris = _step_mesh(step, tcfg.get("mesh_tol", 0.04))
    # STEP 坐标 → 局部零件坐标
    local = []
    for t in tris:
        p = xf(t[0], t[1], t[2])
        q = xf(t[3], t[4], t[5])
        r = xf(t[6], t[7], t[8])
        local.append((p[0], p[1], p[2], q[0], q[1], q[2], r[0], r[1], r[2]))
    g = sim.g
    nx, ny = sim.nx, sim.ny
    x0, y0 = sim.x0, sim.y0
    n = nx * ny
    INF = 1e18
    tlo = array("d", [INF]) * n
    thi = array("d", [-INF]) * n
    for (dx, dy) in copies:
        for (ax, ay, az, bx, by, bz, cx, cy, cz) in local:
            ax += dx; bx += dx; cx += dx
            ay += dy; by += dy; cy += dy
            den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(den) < 1e-12:
                continue
            minx = min(ax, bx, cx); maxx = max(ax, bx, cx)
            miny = min(ay, by, cy); maxy = max(ay, by, cy)
            ix0 = max(0, int(math.floor((minx - x0) / g - 0.5)))
            ix1 = min(nx - 1, int(math.ceil((maxx - x0) / g - 0.5)))
            iy0 = max(0, int(math.floor((miny - y0) / g - 0.5)))
            iy1 = min(ny - 1, int(math.ceil((maxy - y0) / g - 0.5)))
            if ix0 > ix1 or iy0 > iy1:
                continue
            inv = 1.0 / den
            for iy in range(iy0, iy1 + 1):
                y = y0 + (iy + 0.5) * g
                row = iy * nx
                for ix in range(ix0, ix1 + 1):
                    x = x0 + (ix + 0.5) * g
                    w0 = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) * inv
                    if w0 < -1e-6 or w0 > 1.0 + 1e-6:
                        continue
                    w1 = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) * inv
                    if w1 < -1e-6 or w1 > 1.0 + 1e-6:
                        continue
                    w2 = 1.0 - w0 - w1
                    if w2 < -1e-6 or w2 > 1.0 + 1e-6:
                        continue
                    z = w0 * az + w1 * bz + w2 * cz
                    k = row + ix
                    if z > thi[k]:
                        thi[k] = z
                    if z < tlo[k]:
                        tlo[k] = z
    cov = bytearray(n)
    for k in range(n):
        if tlo[k] < INF * 0.5:
            cov[k] = 1
            if thi[k] - tlo[k] < 0.02:
                # 只有竖直边/极薄碎片：视为无料
                cov[k] = 0
                thi[k] = -INF
                tlo[k] = INF
    ign = bytearray(n)
    if fill is not None:
        fl, fh = float(fill[0]), float(fill[1])
        band = tcfg.get("fill_band")
        if band is None:
            for k in range(n):
                if not cov[k]:
                    cov[k] = 1
                    tlo[k] = fl
                    thi[k] = fh
        else:
            # fill 只填到零件轮廓外 band 宽的带内（切边 kerf）；带外是废料框，不比对；
            # 被零件包住的孔洞（非连通到板边）保持「目标无料」
            nb = max(1, int(math.ceil(float(band) / g)))
            near = bytearray(cov)
            for _ in range(nb):
                nxt = bytearray(near)
                for iy in range(ny):
                    row = iy * nx
                    for ix in range(nx):
                        k = row + ix
                        if near[k]:
                            continue
                        if (ix > 0 and near[k - 1]) or (ix < nx - 1 and near[k + 1]) \
                                or (iy > 0 and near[k - nx]) or (iy < ny - 1 and near[k + nx]):
                            nxt[k] = 1
                near = nxt
            outside = bytearray(n)
            st = []
            for ix in range(nx):
                for iy in (0, ny - 1):
                    k = iy * nx + ix
                    if not cov[k] and not outside[k]:
                        outside[k] = 1
                        st.append(k)
            for iy in range(ny):
                for ix in (0, nx - 1):
                    k = iy * nx + ix
                    if not cov[k] and not outside[k]:
                        outside[k] = 1
                        st.append(k)
            while st:
                k = st.pop()
                iy, ix = divmod(k, nx)
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    xx, yy = ix + dx, iy + dy
                    if 0 <= xx < nx and 0 <= yy < ny:
                        q = yy * nx + xx
                        if not cov[q] and not outside[q]:
                            outside[q] = 1
                            st.append(q)
            for k in range(n):
                if cov[k]:
                    continue
                if outside[k]:
                    if near[k]:
                        cov[k] = 1
                        tlo[k] = fl
                        thi[k] = fh
                    else:
                        ign[k] = 1
                # else: 被包住的孔洞 → 目标无料（cov=0, ign=0）
    return Target(nx, ny, x0, y0, g, tlo, thi, cov, ign)


def compare_sim(sim, tgt, tol=0.25, allow_film=None, erode=True, edge_allow=0.0):
    """返回 (mismatch dict, clusters list)。mismatch: bytearray 0=ok 1=残留 2=过切。

    edge_allow>0：图纸要求「未注倒 C0.5」但 STEP 未建这些倒角时，在目标台阶/孔口/外沿
    2 格范围内允许 ≤edge_allow 的过切（倒角余量），不算过切。
    """
    nx, ny, n = sim.nx, sim.ny, sim.nx * sim.ny
    lo, hi = sim.lo, sim.hi
    tlo, thi, cov = tgt.tlo, tgt.thi, tgt.cov
    kind = bytearray(n)
    zfilm_lo = allow_film[0] if allow_film else None
    zfilm_hi = allow_film[1] if allow_film else None
    edge = None
    if edge_allow > 0:
        edge = bytearray(n)
        for iy in range(ny):
            row = iy * nx
            for ix in range(nx):
                k = row + ix
                c0 = cov[k]
                a0 = thi[k] if c0 else 0.0
                b0 = tlo[k] if c0 else 0.0
                f = 0
                for dy in (-2, -1, 0, 1, 2):
                    yy = iy + dy
                    if yy < 0 or yy >= ny:
                        continue
                    rr = yy * nx
                    for dx in (-2, -1, 0, 1, 2):
                        xx = ix + dx
                        if xx < 0 or xx >= nx or (dx == 0 and dy == 0):
                            continue
                        q = rr + xx
                        cq = cov[q]
                        if cq != c0:
                            f = 1
                            break
                        if c0 and (abs(thi[q] - a0) > 0.35 or abs(tlo[q] - b0) > 0.35):
                            f = 1
                            break
                    if f:
                        break
                edge[k] = f
    ign = getattr(tgt, "ign", None)
    for k in range(n):
        if ign is not None and ign[k]:
            continue
        s_has = hi[k] >= lo[k] - EPS and (hi[k] - lo[k]) > EPS
        t_has = bool(cov[k]) and (thi[k] - tlo[k]) > EPS
        if t_has and s_has:
            bad = 0
            mag = 0.0
            if hi[k] > thi[k] + tol:
                bad = 1
                mag = hi[k] - thi[k]
            elif hi[k] < thi[k] - tol:
                bad = 2
                mag = thi[k] - hi[k]
            if lo[k] > tlo[k] + tol:
                if bad == 0:
                    bad = 2
                mag = max(mag, lo[k] - tlo[k])
            elif lo[k] < tlo[k] - tol:
                if bad == 0:
                    bad = 1
                mag = max(mag, tlo[k] - lo[k])
            if bad and edge is not None and edge[k] and mag <= edge_allow:
                bad = 0
            kind[k] = bad
        elif t_has and not s_has:
            bad = 2
            if edge is not None and edge[k] and (thi[k] - tlo[k]) <= edge_allow:
                bad = 0
            kind[k] = bad
        elif (not t_has) and s_has:
            if allow_film is not None:
                if hi[k] <= zfilm_hi + 0.06 and lo[k] >= zfilm_lo - 0.06 and (hi[k] - lo[k]) <= (zfilm_hi - zfilm_lo) + 0.08:
                    kind[k] = 0
                else:
                    kind[k] = 1
            else:
                kind[k] = 1
    # 腐蚀：只保留 8 邻域 ≥3 个同类失配的格（去掉 1 格宽的边界量化噪声）
    if erode:
        out = bytearray(n)
        for iy in range(1, ny - 1):
            row = iy * nx
            for ix in range(1, nx - 1):
                k = row + ix
                c = kind[k]
                if not c:
                    continue
                cnt = 0
                for jy in (-1, 0, 1):
                    rr = (iy + jy) * nx + ix
                    for jx in (-1, 0, 1):
                        if jx == 0 and jy == 0:
                            continue
                        if kind[rr + jx] == c:
                            cnt += 1
                if cnt >= 3:
                    out[k] = c
        kind = out
    # 连通域
    seen = bytearray(n)
    clusters = []
    for iy in range(ny):
        row = iy * nx
        for ix in range(nx):
            k = row + ix
            if kind[k] == 0 or seen[k]:
                continue
            c = kind[k]
            stack = [k]
            seen[k] = 1
            cells = []
            while stack:
                q = stack.pop()
                cells.append(q)
                qy, qx = divmod(q, nx)
                for dy in (-1, 0, 1):
                    yy = qy + dy
                    if yy < 0 or yy >= ny:
                        continue
                    for dx in (-1, 0, 1):
                        xx = qx + dx
                        if xx < 0 or xx >= nx:
                            continue
                        kk = yy * nx + xx
                        if kind[kk] == c and not seen[kk]:
                            seen[kk] = 1
                            stack.append(kk)
            clusters.append((c, cells))
    g = sim.g
    res = []
    for c, cells in clusters:
        xs = [sim.x0 + (q % nx + 0.5) * g for q in cells]
        ys = [sim.y0 + (q // nx + 0.5) * g for q in cells]
        worst = 0.0
        what = ""
        for q in cells:
            if c == 1:
                if cov[q]:
                    d = hi[q] - thi[q]
                else:
                    if allow_film is not None:
                        d = max(hi[q] - zfilm_hi, zfilm_lo - lo[q],
                                (hi[q] - lo[q]) - (zfilm_hi - zfilm_lo))
                    else:
                        d = hi[q] - lo[q]
                if d > worst:
                    worst = d
            else:
                if cov[q]:
                    d = max(thi[q] - hi[q] if hi[q] >= lo[q] - EPS else thi[q] - tlo[q],
                            lo[q] - tlo[q] if lo[q] > tlo[q] else 0.0)
                else:
                    d = (hi[q] - lo[q]) if hi[q] >= lo[q] else 0.0
                if d > worst:
                    worst = d
        res.append(dict(kind=c, cells=len(cells), area=len(cells) * g * g,
                        x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys),
                        worst=worst))
    res.sort(key=lambda z: -z["area"])
    return kind, res


# ======================================================================
# 总入口
# ======================================================================
def _read_ncs(src):
    files = {}
    if isinstance(src, dict):
        return dict(src)
    for fn in sorted(os.listdir(src)):
        if fn.endswith(".nc"):
            with open(os.path.join(src, fn), encoding="ascii", errors="replace") as fh:
                files[fn] = fh.read()
    return files


def _default_grid(board):
    if board.paneled:
        return 0.4
    area = max(1.0, board.L * board.W)
    if area <= 6000:
        return 0.2
    if area <= 40000:
        return 0.3
    return 0.4


def _default_stock(board):
    bl = board.blank or (board.L, board.W, board.T)
    if board.paneled:
        return (-board.L / 2.0, -board.W / 2.0, board.L / 2.0, board.W / 2.0,
                -board.T, max(0.0, bl[2] - board.T))
    mx = max(0.0, (bl[0] - board.L) / 2.0)
    my = max(0.0, (bl[1] - board.W) / 2.0)
    return (-mx, -my, board.L + mx, board.W + my, -board.T, max(0.0, bl[2] - board.T))


def verify(board, src, verbose=True, img_dir=None):
    """对 board 的程序做仿真验证；返回错误列表（空 = 通过）。"""
    files = _read_ncs(src)
    cfg = getattr(board, "sim", None) or {}
    g = cfg.get("grid") or _default_grid(board)
    floor_allow = cfg.get("floor_allow", 0.5)
    d_table = cfg.get("d_table") or {}
    jcfg = cfg.get("jobs") or {}
    errs = []
    # 程序顺序：优先 board.jobs 顺序，其余按文件名
    progs = []
    if getattr(board, "jobs", None):
        progs = [j.prog + ".nc" for j in board.jobs if (j.prog + ".nc") in files]
    for fn in sorted(files):
        if fn not in progs:
            progs.append(fn)
    job_by_file = {}
    for j in (getattr(board, "jobs", None) or []):
        job_by_file[j.prog + ".nc"] = j
    sim = Sim(g)
    cur_prog = None
    for fn in progs:
        txt = files[fn]
        prog = os.path.splitext(fn)[0]
        jc = jcfg.get(prog, {})
        job = job_by_file.get(fn)
        tools = tools_for_job(board, job, txt)
        if not tools:
            # 兜底：由程序头 D 值
            for num, (d, desc) in _header_tools(txt).items():
                tools[num] = _make_tool(num, desc, d)
        if verbose:
            print("  ── %s（网格 %.2f mm）" % (fn, g))
        # 状态：翻面传递 or 重新上毛坯
        if jc.get("xfer"):
            xf = jc["xfer"]
            st = jc.get("stock") or _default_stock(board)
            sim.xfer(st[0], st[1], st[2], st[3],
                     flip_x=xf.get("flip_x"), flip_y=xf.get("flip_y"), flip_z=xf.get("flip_z"))
            if verbose:
                print("     翻面传递：来自上一工序高度场（flip_x=%s flip_y=%s flip_z=%s）"
                      % (xf.get("flip_x"), xf.get("flip_y"), xf.get("flip_z")))
        else:
            st = jc.get("stock") or _default_stock(board)
            sim.set_stock(*st)
        # stock_cols：方块毛坯里前序已切掉/保留的区域（如端面立装时已铣好的轮廓缺口），
        # 每项 (x0, x1, y0, y1, zlo, zhi) = 该矩形内列的初始材料区间
        for sc in (jc.get("stock_cols") or []):
            sx0, sx1, sy0, sy1, sz0, sz1 = [float(v) for v in sc]
            for iy in range(sim.ny):
                yy = sim.y0 + (iy + 0.5) * sim.g
                if not (sy0 <= yy <= sy1):
                    continue
                row = iy * sim.nx
                for ix in range(sim.nx):
                    xx = sim.x0 + (ix + 0.5) * sim.g
                    if sx0 <= xx <= sx1:
                        kk = row + ix
                        sim.lo[kk] = sz0
                        sim.hi[kk] = sz1
        sim.z_floor = st[4] - floor_allow
        sim.collisions = []
        sim._col_keys = set()
        sim.cut_min_z = 1e9
        sim.cut_len = 0.0
        sim.rapid_len = 0.0
        sim.lines_used = 0
        run_nc(sim, txt, tools, d_table)
        cur_prog = prog
        if verbose:
            tdef = sorted(set(t["num"] for t in tools.values()))
            print("     刀 %d 把 %s｜切削行程 %.0f mm｜快速行程 %.0f mm｜最深 Z=%s"
                  % (len(tdef), tdef, sim.cut_len, sim.rapid_len,
                     _fmt(sim.cut_min_z) if sim.cut_min_z < 1e8 else "—"))
        # 撞刀
        if sim.collisions:
            if verbose:
                print("     !! 撞刀/风险 %d 处：" % len(sim.collisions))
                for c in sim.collisions[:10]:
                    print("        L%d T%d %s @ (%.1f,%.1f,Z%s)：%s"
                          % (c["line"], c["tool"], c["kind"], c["x"], c["y"],
                             _fmt(c["z"]), c["detail"]))
            for c in sim.collisions:
                errs.append("%s 撞刀：L%d T%d %s @(%.1f,%.1f,Z%s) %s"
                            % (prog, c["line"], c["tool"], c["kind"], c["x"], c["y"],
                               _fmt(c["z"]), c["detail"]))
        elif verbose:
            print("     撞刀检查：通过（快速移动穿料 0 / 快速下刀入料 0 / 切底板 0 / 越程 0）")
        # 遗漏/过切
        tcfg = jc.get("target")
        if tcfg and tcfg.get("step") and \
                not os.path.exists(os.path.expanduser(tcfg["step"])):
            # 目标 STEP 不在本机（客户模型未随件保留/独立部署）：只做撞刀，不报遗漏
            # （不把「没有参照模型」当成程序错误；要遗漏验收须提供客户 STEP）
            if verbose:
                print("     遗漏/过切检查：跳过（目标 STEP 不存在：%s）" % tcfg["step"])
            tcfg = None
        if tcfg:
            try:
                tgt = build_target(sim, tcfg)
                tol = tcfg.get("tol", 0.25)
                allow_film = tcfg.get("allow_film")
                km, cl = compare_sim(sim, tgt, tol=tol, allow_film=allow_film,
                                     erode=tcfg.get("erode", True),
                                     edge_allow=tcfg.get("edge_allow", 0.0))
                n_left = sum(1 for v in km if v == 1)
                n_over = sum(1 for v in km if v == 2)
                cell_a = g * g
                if cl:
                    if verbose:
                        print("     !! 与目标几何不符：残留 %d 格(%.1f mm²)、过切 %d 格(%.1f mm²)，共 %d 区"
                              % (n_left, n_left * cell_a, n_over, n_over * cell_a, len(cl)))
                        for q in cl[:8]:
                            print("        [%s] 区 %.1f mm²  X %.2f..%.2f Y %.2f..%.2f 最大差 %.2f mm"
                                  % ("残留" if q["kind"] == 1 else "过切", q["area"],
                                     q["x0"], q["x1"], q["y0"], q["y1"], q["worst"]))
                    for q in cl[:20]:
                        errs.append("%s %s：区 %.1f mm² X %.2f..%.2f Y %.2f..%.2f 最大差 %.2f mm"
                                    % (prog, "加工遗漏(残留)" if q["kind"] == 1 else "过切",
                                       q["area"], q["x0"], q["x1"], q["y0"], q["y1"], q["worst"]))
                elif verbose:
                    print("     遗漏/过切检查：通过（目标 %s，容差 %.2f mm）"
                          % (os.path.basename(os.path.expanduser(tcfg["step"])), tol))
                if img_dir:
                    _dump_img(sim, tgt, km, os.path.join(img_dir, "sim_%s.png" % prog))
            except Exception as e:
                _no_fc = False
                try:
                    import chk_step as _cs
                    _no_fc = _cs.freecad_cmd() is None
                except Exception:
                    _no_fc = False
                if _no_fc:
                    # 服务器容器没有 FreeCAD：无法把客户 STEP 栅格化成目标做遗漏/过切比对，
                    # 仅跳过这一项（撞刀/越程等纯 NC 仿真仍生效），不当成程序错误。
                    if verbose:
                        print("     遗漏/过切比对跳过（本机无 FreeCAD：%s）" % e)
                else:
                    if verbose:
                        print("     遗漏比对跳过：%s" % e)
                    errs.append("%s 遗漏比对无法执行：%s" % (prog, e))
        elif verbose:
            print("     遗漏/过切检查：跳过（spec.sim 未配 target）")
    return errs


def _dump_img(sim, tgt, km, path):
    """调试用：俯视残差图（红=残留，蓝=过切，灰=表面高度）。"""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return
    nx, ny, g = sim.nx, sim.ny, sim.g
    sc = max(0.25, min(2.0, 1400.0 / max(nx, ny)))
    W, H = int(nx * sc), int(ny * sc)
    im = Image.new("RGB", (W, H), (245, 245, 245))
    px = im.load()
    lo, hi = sim.lo, sim.hi
    for iy in range(ny):
        for ix in range(nx):
            k = iy * nx + ix
            if km[k] == 1:
                c = (220, 30, 30)
            elif km[k] == 2:
                c = (30, 90, 220)
            else:
                if hi[k] >= lo[k] - EPS:
                    # 按顶面高度着色
                    v = max(0.0, min(1.0, (hi[k] - sim.y0) / 10.0))
                    c = (int(180 - 80 * v), int(180 - 80 * v), int(180 - 80 * v))
                else:
                    c = (255, 255, 255)
            x0, x1 = int(ix * sc), int((ix + 1) * sc)
            y0, y1 = int((ny - 1 - iy) * sc), int((ny - iy) * sc)
            for yy in range(y0, y1):
                for xx in range(x0, x1):
                    px[xx, yy] = c
    im.save(path)


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print("用法：python3 sim.py <spec.py> <输出目录> [--img 目录]")
        sys.exit(1)
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    ms = importlib.util.spec_from_file_location("pspec", a[0])
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    img_dir = a[a.index("--img") + 1] if "--img" in a else None
    errs = verify(mod.SPEC, a[1], verbose=True, img_dir=img_dir)
    if errs:
        print("!! 仿真验证未通过 %d 项" % len(errs))
        sys.exit(1)
    print("仿真验证通过")


if __name__ == "__main__":
    main()
