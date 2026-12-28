# -*- coding: utf-8 -*-
"""程序加工单主视图（范本式 XYZ 轴视图）：前视（X-Z）+ 俯视（X-Y）+ 轴测（XYZ 轴）。

参考 26485 TMC2400-A02-006-A-V2.0 惰轮固定板_step.pdf 的视图区：
  * 左上：前视（从 -Y 面看，X 向右、Z 向上），标 Z 0.00 / -T；孔用实线/虚线（背面）。
  * 左下：俯视（+Z 面，X 向右、Y 向上），标 X ±L/2、Y ±W/2，原点 0；水平孔投影虚线带。
  * 右侧：轴测线框（客户 STEP 经 FreeCAD TechDraw.projectEx 消隐），带 X/Y/Z 轴箭头。
  * 右下：注意 | 下机前尺寸全检；底部核对提示。

几何来源：Board（L/W/T + features: hole / side / rect）。轴向数据可由 step 现算或给缓存 json。
"""
import os
import sys
import json
import math
import hashlib
import tempfile
import subprocess

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

_FONTS = [os.environ.get("CNC_FONT", ""),
          "/System/Library/Fonts/Hiragino Sans GB.ttc",
          "/System/Library/Fonts/PingFang.ttc",
          "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
          "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
          "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
          "C:/Windows/Fonts/msyh.ttc"]


def _fp():
    for p in _FONTS:
        if p and os.path.exists(p):
            return p
    raise SystemExit("找不到中文字体，请设 CNC_FONT")


def _font(sz):
    return ImageFont.truetype(_fp(), sz)


# ---------------------------------------------------------------- 绘图基础
def _dash(d, p0, p1, fill=0, width=1, dash=7, gap=4):
    x0, y0 = p0
    x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1e-6:
        return
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    t = 0.0
    while t < L:
        t2 = min(L, t + dash)
        d.line([(x0 + ux * t, y0 + uy * t), (x0 + ux * t2, y0 + uy * t2)],
               fill=fill, width=width)
        t = t2 + gap


def _dashdot(d, p0, p1, fill=0, width=1):
    """中心线：长划-点。"""
    x0, y0 = p0
    x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1e-6:
        return
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    t = 0.0
    while t < L:
        t2 = min(L, t + 12.0)
        d.line([(x0 + ux * t, y0 + uy * t), (x0 + ux * t2, y0 + uy * t2)],
               fill=fill, width=width)
        t = t2 + 4.0
        if t < L:
            d.line([(x0 + ux * t, y0 + uy * t), (x0 + ux * (t + 2), y0 + uy * (t + 2))],
                   fill=fill, width=width)
            t += 2 + 4.0


def _dashed_circle(d, cx, cy, r, fill=0, width=1):
    n = max(18, int(2 * math.pi * r / 9.0))
    for i in range(0, n, 2):
        a0 = 2 * math.pi * i / n
        a1 = 2 * math.pi * (i + 1) / n
        d.line([(cx + r * math.cos(a0), cy - r * math.sin(a0)),
                (cx + r * math.cos(a1), cy - r * math.sin(a1))], fill=fill, width=width)


def _arrow(d, p0, p1, fill=(30, 30, 30), width=2, head=11):
    x0, y0 = p0
    x1, y1 = p1
    ang = math.atan2(y1 - y0, x1 - x0)
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1e-6:
        return
    ux, uy = math.cos(ang), math.sin(ang)
    bx, by = x1 - ux * head, y1 - uy * head
    d.line([(x0, y0), (bx, by)], fill=fill, width=width)
    px, py = -uy, ux
    d.polygon([(x1, y1), (bx + px * head * 0.36, by + py * head * 0.36),
               (bx - px * head * 0.36, by - py * head * 0.36)], fill=fill)


# ---------------------------------------------------------------- STEP → 轴测线框
_FC_ISO = r'''
import sys, json, math, Part, FreeCAD
sh = Part.Shape(); sh.read(sys.argv[-1])
rot = sys.argv[-2] if len(sys.argv) >= 3 else "x-90"
m = FreeCAD.Matrix()
if rot == "x-90":
    m.rotateX(-math.pi / 2.0)      # old Z -> new Y（图上 Z 竖直向上）
elif rot == "none":
    pass                            # 零件长轴本身就是 STEP Y（立板）：直接投影即竖放
s2 = sh.transformGeometry(m)

def _iso_all(shape):
    # 后备：TechDraw HLR 不可用（老版 FreeCAD）时，直接等轴测投影全部边（线框）
    dd = FreeCAD.Vector(1, 1, 1)
    ln = math.sqrt(3.0)
    d = FreeCAD.Vector(dd.x / ln, dd.y / ln, dd.z / ln)
    upw = FreeCAD.Vector(0, 0, 1)
    rt = d.cross(upw)               # 右方向
    rt.normalize()
    up = rt.cross(d)                # 上方向
    up.normalize()
    out = []
    for e in shape.Edges:
        try:
            pts = e.discretize(0.2)
        except Exception:
            pts = [v.Point for v in e.Vertexes]
        if len(pts) >= 2:
            out.append([[round(float(p.dot(rt)), 3),
                         round(float(p.dot(up)), 3)] for p in pts])
    return out

es = None
try:
    import TechDraw
    r = TechDraw.projectEx(s2, FreeCAD.Vector(1, 1, 1))
    es = []
    for idx in (0, 1, 2):                               # 可见锐边 / 光边 / 外轮廓
        for e in r[idx].Edges:
            try:
                pts = e.discretize(0.2)
            except Exception:
                pts = [v.Point for v in e.Vertexes]
            if len(pts) >= 2:
                es.append([[round(p.x, 3), round(p.y, 3)] for p in pts])
except Exception:
    es = None
if not es:
    try:
        es = _iso_all(s2)
    except Exception:
        es = []
print("ISOJSON:" + json.dumps(es))
'''


def iso_edges(step_path, cache_dir=None, rot="x-90"):
    """客户 STEP 的等轴测可见线框（FreeCAD HLR），返 [[(u,v),...], ...]（v 向上）。

    rot="x-90"：绕 X 转 -90°（STEP Z 为厚度/竖轴的板件，如 29×18×14 块）；
    rot="none"：直接投影（STEP Y 为长轴的立板，如 50×182×10）。
    """
    key = hashlib.md5((os.path.abspath(step_path) + rot + str(os.path.getmtime(step_path))).encode()).hexdigest()[:12]
    cd = cache_dir or tempfile.gettempdir()
    os.makedirs(cd, exist_ok=True)
    cp = os.path.join(cd, "sheet_iso_%s.json" % key)
    if os.path.exists(cp):
        return json.load(open(cp))
    import chk_step
    cmd = chk_step.freecad_cmd()
    if not cmd:
        return None
    sp = os.path.join(cd, "sheet_iso_%s.py" % key)
    with open(sp, "w") as fh:
        fh.write(_FC_ISO)
    try:
        p = subprocess.run([cmd, sp, rot, step_path], capture_output=True, text=True, timeout=240)
    finally:
        try:
            os.unlink(sp)
        except OSError:
            pass
    edges = None
    for ln in p.stdout.splitlines():
        if ln.startswith("ISOJSON:"):
            edges = json.loads(ln[len("ISOJSON:"):])
            break
    if edges is None:
        return None
    json.dump(edges, open(cp, "w"))
    return edges


# ---------------------------------------------------------------- 主函数
def make_sheet_view(board, step_path, out_png, iso_json=True, W=1500, H=650):
    """画程序加工单主视图区（范本式）：前视 + 俯视 + 轴测 + 注意/全检 + 提示行。"""
    L, W_, T = float(board.L), float(board.W), float(board.T)
    feats = board.features or []
    top_holes = [g for g in feats if g.get("kind") == "hole"]
    side_holes = [g for g in feats if g.get("kind") == "side"]
    rects = [g for g in feats if g.get("kind") == "rect"]

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    BK = (0, 0, 0)
    GY = (90, 90, 90)

    # ---------------- 前视（X-Z，从 -Y 面看；X 右、Z 上；顶面 Z=0，底 Z=-T）
    S = 10.5
    fx = 140.0                    # 视图左边 px（X=-L/2）
    fy = 70.0                     # 顶面（Z=0）px
    fw, fh = L * S, T * S
    d.rectangle([fx, fy, fx + fw, fy + fh], outline=BK, width=2)
    # 中心/轴：原点在 (X=0, Z=-T/2)
    fyc = fy + fh / 2.0
    ox = fx + (L / 2.0) * S
    # 孔（side）：face -Y 实线，+Y 虚线；同时画对侧虚线
    zc0 = {}
    for g in side_holes:
        gx = g["x"]
        gz = g.get("z", T / 2.0) - T          # STEP z（0..T，向上）→ 机加工 Z（顶零，向下为负）
        cx = fx + (gx + L / 2.0) * S
        cy = fy + (-gz) * S
        r = g["d"] / 2.0 * S
        _dashed_circle(d, cx, cy, r, fill=(60, 60, 60), width=2)
        zc0[(round(gx, 2), round(g["d"], 2))] = (cx, cy, r)
    for g in side_holes:
        gx = g["x"]
        gz = g.get("z", T / 2.0) - T
        cx = fx + (gx + L / 2.0) * S
        cy = fy + (-gz) * S
        r = g["d"] / 2.0 * S
        if g.get("face") == "-Y":
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=BK, width=2)
        # 中心线
        _dashdot(d, (cx - r - 10, cy), (cx + r + 10, cy), fill=BK)
        _dashdot(d, (cx, cy - r - 10), (cx, cy + r + 10), fill=BK)
    # 轴：自中心向 +X、+Z（箭头在视图外）
    _arrow(d, (ox, fyc), (fx + fw + 46, fyc), fill=(30, 30, 30), width=1, head=10)
    _arrow(d, (ox, fyc), (ox, fy - 28), fill=(30, 30, 30), width=1, head=10)
    d.text((fx + fw + 50, fyc - 11), "X", font=_font(20), fill=BK)
    d.text((ox + 8, fy - 54), "Z", font=_font(20), fill=BK)
    # Z 标注（左）：0.00 / -T
    for lab, yy in (("0.00", fy), ("-%.2f" % T, fy + fh)):
        d.line([(fx - 20, yy), (fx, yy)], fill=GY, width=1)
        d.text((fx - 20 - 62, yy - 12), lab, font=_font(19), fill=BK)
    d.text((40, fy - 40), "前视（-Y 面）X-Z", font=_font(15), fill=GY)
    d.text((fx, fy + fh + 8), "Φ4.2 实线（-Y M5 底孔）／Φ7.9 虚线（+Y 1/8 Rc）",
           font=_font(13), fill=GY)

    # ---------------- 俯视（X-Y，+Z 面；X 右、Y 上）
    tx = fx
    ty = 310.0
    tw, th = L * S, W_ * S
    c = 0.3                                  # 四角 C0.3（STEP 四棱）
    pts = [(tx + c * S, ty), (tx + tw - c * S, ty), (tx + tw, ty + c * S),
           (tx + tw, ty + th - c * S), (tx + tw - c * S, ty + th),
           (tx + c * S, ty + th), (tx, ty + th - c * S), (tx, ty + c * S)]
    d.polygon(pts, outline=BK, width=2)
    # 水平孔投影带（rects）
    for g in rects:
        x0 = tx + (g["x0"] + L / 2.0) * S
        x1 = tx + (g["x1"] + L / 2.0) * S
        _dash(d, (x0, ty), (x0, ty + th), fill=GY, width=1, dash=6, gap=4)
        _dash(d, (x1, ty), (x1, ty + th), fill=GY, width=1, dash=6, gap=4)
    # 顶面孔（实线圆 + 中心十字）
    for g in top_holes:
        cx = tx + (g["x"] + L / 2.0) * S
        cy = ty + (W_ / 2.0 - g["y"]) * S
        r = g["d"] / 2.0 * S
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=BK, width=2)
        _dashdot(d, (cx - r - 8, cy), (cx + r + 8, cy), fill=BK)
        _dashdot(d, (cx, cy - r - 8), (cx, cy + r + 8), fill=BK)
    # 轴：X 右、Y 上（过中心）
    tcx, tcy = tx + tw / 2.0, ty + th / 2.0
    _arrow(d, (tcx, tcy), (tx + tw + 46, tcy), fill=(30, 30, 30), width=1, head=10)
    _arrow(d, (tcx, tcy), (tcx, ty - 22), fill=(30, 30, 30), width=1, head=10)
    d.text((tx + tw + 50, tcy - 11), "X", font=_font(20), fill=BK)
    d.text((tcx + 8, ty - 50), "Y", font=_font(20), fill=BK)
    d.text((tcx + 6, tcy + 6), "0", font=_font(12), fill=(60, 60, 60))
    # 标注：左 Y 上/中/下；下 X 左/中/右
    for lab, yy in (("+%.2f" % (W_ / 2), ty), ("0.00", tcy), ("-%.2f" % (W_ / 2), ty + th)):
        d.line([(tx - 18, yy), (tx, yy)], fill=GY, width=1)
        d.text((tx - 62, yy - 10), lab, font=_font(16), fill=BK)
    for lab, xx in (("-%.2f" % (L / 2), tx), ("0.00", tcx), ("+%.2f" % (L / 2), tx + tw)):
        d.line([(xx, ty + th), (xx, ty + th + 16)], fill=GY, width=1)
        wl = d.textlength(lab, font=_font(16))
        d.text((xx - wl / 2.0, ty + th + 18), lab, font=_font(16), fill=BK)
    d.text((40, ty - 48), "俯视（+Z 面）X-Y", font=_font(15), fill=GY)
    d.text((tx + tw + 70, tcy - 34), "G54 原点 0：X/Y 分中\nZ 顶零（顶面 0.00）", font=_font(13), fill=GY)
    if rects:
        g0 = rects[0]
        xb = tx + (g0["x0"] + L / 2.0) * S
        d.text((min(xb + 2, tx + tw - 155), ty + th - 26), "水平孔投影（虚线）", font=_font(12), fill=GY)

    # ---------------- 轴测（STEP HLR 可见线框 + XYZ 轴）
    iso_box = (760.0, 34.0, 1460.0, 400.0)
    edges = iso_edges(step_path) if (iso_json and step_path) else None
    if edges:
        us = [p[0] for e in edges for p in e]
        vs = [p[1] for e in edges for p in e]
        umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
        bx0, by0, bx1, by1 = iso_box
        sc = min((bx1 - bx0 - 30) / max(umax - umin, 1e-6),
                 (by1 - by0 - 30) / max(vmax - vmin, 1e-6))
        ocx = (umin + umax) / 2.0
        ocy = (vmin + vmax) / 2.0
        pcx = (bx0 + bx1) / 2.0
        pcy = (by0 + by1) / 2.0
        def U(u, v):
            return (pcx + (u - ocx) * sc, pcy - (v - ocy) * sc)
        for e in edges:
            d.line([U(p[0], p[1]) for p in e], fill=BK, width=2, joint="curve")
        # XYZ 轴方向标（轴测左侧空白处；投影方向：X→右下、Y→右上、Z→上）
        lx0, ly0 = 800.0, 235.0
        LA = 62.0
        for dv, nm in (((0.707, -0.408), "X"), ((0.707, 0.408), "Y"), ((0.0, 1.0), "Z")):
            ex, ey = lx0 + dv[0] * LA, ly0 - dv[1] * LA
            _arrow(d, (lx0, ly0), (ex, ey), fill=(30, 30, 30), width=2, head=11)
            d.text((ex + (6 if dv[0] > 0.3 else -4), ey - 10), nm, font=_font(20), fill=BK)
        d.text((lx0 - 26, ly0 + 34), "轴测（参考）", font=_font(14), fill=GY)
        d.text((880, 408), "XYZ 轴方向标（Z 顶面 = 0.00）", font=_font(13), fill=GY)
    # ---------------- 注意 | 下机前尺寸全检（右下，仿范本双格框）
    bx0, by0, bx1, by1 = 980, 468, 1480, 566
    d.rectangle([bx0, by0, bx1, by1], outline=BK, width=2)
    d.line([(bx0 + 185, by0), (bx0 + 185, by1)], fill=BK, width=2)
    f1 = _font(34)
    s1 = "注　意"
    w1 = d.textlength(s1, font=f1)
    d.text((bx0 + (185 - w1) / 2.0, by0 + 24), s1, font=f1, fill=BK)
    s2 = "下机前尺寸全检"
    f2 = _font(32)
    w2 = d.textlength(s2, font=f2)
    d.text((bx0 + 185 + ((bx1 - bx0 - 185) - w2) / 2.0, by0 + 26), s2, font=f2, fill=BK)
    # ---------------- 底部提示行
    d.text((40, H - 38),
           "核对程序单后再加工，有疑问及时沟通交流，首件试切确认 S/F/刀补/孔深　｜　"
           "红色十字 = 孔中心；虚线 = 水平孔/背面轮廓；数字单位 mm（范本：视图 0 点 = 取数点）",
           font=_font(15), fill=(40, 40, 40))

    img.save(out_png)
    return (W, H)


# ---------------------------------------------------------------- 立式长板版式（A4 竖向单页，品字型三视图）
def make_sheet_view_plate(board, step_path, out_png, W=800, H=458,
                          front_cap="", top_cap="", front_title=""):
    """立式长板（W ≫ L，如 50×182×10 气缸固定板）A4 竖向单页的紧凑品字型三视图（仿 NX 范本）：
      上中：前视（-Y 面，X-Z 横条）；下左：俯视（+Z 面，X-Y 按 board.outline2d 竖放）；
      下右：轴测（STEP HLR 消隐）+ XYZ 轴标；底部提示行。视图不标中文标题，靠 X/Y/Z 轴箭头与尺寸辨识。
      画布 800×458 px → 嵌入加工单 737 px 宽时高 ≈422 px（≈316 pt），整页 A4 竖向 1 页（缩放 ≈0.90）。
    board.features 支持 kind=cbore（d 外圆 d2 底孔）、side（x, z, d, face）、rect。
    """
    L, W_, T = float(board.L), float(board.W), float(board.T)
    feats = board.features or []
    cbores = [g for g in feats if g.get("kind") == "cbore"]
    sides = [g for g in feats if g.get("kind") == "side"]
    rects = [g for g in feats if g.get("kind") == "rect"]
    poly = getattr(board, "outline2d", None)

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    BK = (0, 0, 0)
    GY = (90, 90, 90)
    DK = (30, 30, 30)

    # ---------------- 前视（X-Z，-Y 面看）：上中横条
    S2 = 2.65
    fw, fh = L * S2, T * S2
    fx, fy = (W - fw) / 2.0, 42.0
    d.rectangle([fx, fy, fx + fw, fy + fh], outline=BK, width=2)

    def FX(xp):
        return fx + (xp + L / 2.0) * S2

    seen = set()
    for g in sides:
        k = (round(g["x"], 2), round(g.get("z", 5.0), 2), round(g["d"], 2))
        if k in seen:
            continue
        seen.add(k)
        cx = FX(g["x"])
        cy = fy + (T - g.get("z", 5.0)) * S2
        r = g["d"] / 2.0 * S2
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=BK, width=2)
        _dashdot(d, (cx - r - 6, cy), (cx + r + 6, cy), fill=BK)
        _dashdot(d, (cx, cy - r - 6), (cx, cy + r + 6), fill=BK)
    fcx, fcy = FX(0.0), fy + fh / 2.0
    _arrow(d, (fcx, fcy), (fx + fw + 20, fcy), fill=DK, width=1, head=8)
    _arrow(d, (fcx, fcy), (fcx, fy - 16), fill=DK, width=1, head=8)
    d.text((fx + fw + 24, fcy - 9), "X", font=_font(15), fill=BK)
    d.text((fcx + 7, fy - 34), "Z", font=_font(15), fill=BK)
    for lab, yy in (("0.00", fy), ("-%.1f" % T, fy + fh)):
        d.line([(fx - 8, yy), (fx, yy)], fill=GY, width=1)
        d.text((fx - 11 - d.textlength(lab, font=_font(11)), yy - 7), lab, font=_font(11), fill=BK)
    for lab, xx in (("-%.1f" % (L / 2), fx), ("+%.1f" % (L / 2), fx + fw)):
        d.line([(xx, fy + fh), (xx, fy + fh + 6)], fill=GY, width=1)
        wl = d.textlength(lab, font=_font(11))
        d.text((xx - wl / 2.0, fy + fh + 9), lab, font=_font(11), fill=BK)
    if front_cap:
        d.text((14.0, 6.0), front_cap, font=_font(10), fill=GY)

    # ---------------- 俯视（X-Y，+Z 面）：下左竖放
    S1 = 286.0 / max(W_, 1.0)          # 182 → 286 px
    tx, ty = 140.0, 108.0
    tw, th = L * S1, W_ * S1

    def TX(xp):
        return tx + (xp + L / 2.0) * S1

    def TY(yp):
        return ty + (W_ / 2.0 - yp) * S1

    if poly:
        pts = [(TX(px), TY(py)) for px, py in poly]
        d.line(pts + [pts[0]], fill=BK, width=2)
    else:
        d.rectangle([tx, ty, tx + tw, ty + th], outline=BK, width=2)
    for g in rects:                           # 端面 M5 投影带（虚线小矩形）
        x0, x1 = TX(g["x0"]), TX(g["x1"])
        y0, y1 = TY(g["y1"]), TY(g["y0"])
        _dash(d, (x0, y0), (x1, y0), fill=GY, width=1, dash=4, gap=2)
        _dash(d, (x1, y0), (x1, y1), fill=GY, width=1, dash=4, gap=2)
        _dash(d, (x1, y1), (x0, y1), fill=GY, width=1, dash=4, gap=2)
        _dash(d, (x0, y1), (x0, y0), fill=GY, width=1, dash=4, gap=2)
    for g in cbores:                          # Φ10 外圆 + Φ5.5 内圆
        cx, cy = TX(g["x"]), TY(g["y"])
        r1 = g["d"] / 2.0 * S1
        r2 = g.get("d2", 0.0) / 2.0 * S1
        d.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], outline=BK, width=2)
        if r2 > 0.3:
            d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=BK, width=1)
        _dashdot(d, (cx - r1 - 5, cy), (cx + r1 + 5, cy), fill=BK)
        _dashdot(d, (cx, cy - r1 - 5), (cx, cy + r1 + 5), fill=BK)
    tcx, tcy = TX(0.0), TY(0.0)
    _arrow(d, (tcx, tcy), (tx + tw + 20, tcy), fill=DK, width=1, head=8)
    _arrow(d, (tcx, tcy), (tcx, ty - 14), fill=DK, width=1, head=8)
    d.text((tx + tw + 24, tcy - 9), "X", font=_font(15), fill=BK)
    d.text((tcx + 7, ty - 36), "Y", font=_font(15), fill=BK)
    d.text((tcx + 4, tcy + 4), "0", font=_font(10), fill=(60, 60, 60))
    for lab, yy in ((u"+%.1f" % (W_ / 2), ty), ("0.00", tcy), ("-%.1f" % (W_ / 2), ty + th)):
        d.line([(tx - 9, yy), (tx, yy)], fill=GY, width=1)
        d.text((tx - 12 - d.textlength(lab, font=_font(11)), yy - 7), lab, font=_font(11), fill=BK)
    for lab, xx in (("-%.1f" % (L / 2), tx), ("0.00", tcx), ("+%.1f" % (L / 2), tx + tw)):
        d.line([(xx, ty + th), (xx, ty + th + 6)], fill=GY, width=1)
        wl = d.textlength(lab, font=_font(11))
        d.text((xx - wl / 2.0, ty + th + 8), lab, font=_font(11), fill=BK)
    if top_cap:
        d.text((14, ty + th + 22), top_cap, font=_font(10), fill=GY)

    # ---------------- 轴测（STEP HLR 可见线框，立放）+ XYZ 轴：下右
    box = (258.0, 96.0, 790.0, 432.0)
    edges = iso_edges(step_path, rot="none")
    if edges:
        us = [p[0] for e in edges for p in e]
        vs = [p[1] for e in edges for p in e]
        umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
        bx0, by0, bx1, by1 = box
        sc = min((bx1 - bx0 - 18) / max(umax - umin, 1e-6),
                 (by1 - by0 - 18) / max(vmax - vmin, 1e-6))
        ocx, ocy = (umin + umax) / 2.0, (vmin + vmax) / 2.0
        pcx, pcy = (bx0 + bx1) / 2.0 + 18.0, (by0 + by1) / 2.0

        def U(u, v):
            return (pcx + (u - ocx) * sc, pcy - (v - ocy) * sc)

        for e in edges:
            d.line([U(p[0], p[1]) for p in e], fill=BK, width=2, joint="curve")
        # XYZ 轴方向标（轴测左下空白）
        lx0, ly0 = 274.0, 360.0
        LA = 32.0
        for dv, nm in (((0.707, -0.408), "X"), ((0.707, 0.408), "Y"), ((0.0, 1.0), "Z")):
            ex, ey = lx0 + dv[0] * LA, ly0 - dv[1] * LA
            _arrow(d, (lx0, ly0), (ex, ey), fill=DK, width=2, head=8)
            d.text((ex + (4 if dv[0] > 0.3 else -3), ey - 8), nm, font=_font(14), fill=BK)
        d.text((260.0, 386.0), "轴测（参考）", font=_font(9.5), fill=GY)
        d.text((260.0, 399.0), "Z 顶面 = 0.00", font=_font(9.5), fill=GY)

    # ---------------- 底部提示行
    d.text((12, H - 20),
           "核对程序单后再加工，有疑问及时沟通交流；首件试切确认 S/F/刀补/孔深　｜　"
           "虚线=端面 M5 孔投影；双圆=Φ10 沉孔 / Φ5.5 贯穿；单位 mm，G54 X/Y 分中、Z 顶零",
           font=_font(9.5), fill=(40, 40, 40))
    img.save(out_png)
    return (W, H)


# ---------------------------------------------------------------- 宽板版式（A4 竖向单页，品字型三视图）
def make_sheet_view_wide(board, step_path, out_png, W=800, H=470,
                         front_cap="", top_cap="", front_title=""):
    """宽板（L ≫ W，如 215×65×12 脚杯座2）A4 竖向单页的紧凑品字三视图：
      左上：俯视（+Z 面 X-Y，按 board.outline2d 实际轮廓 + 孔口倒角/沉孔/M8/M16 双圆）；
      左下：前视（-Y 面 X-Z，板厚 12 放大 3× 示意，虚线为沉孔/通孔）；
      右上：轴测（STEP HLR 消隐）+ XYZ 轴标；底部提示行。
      画布 800×470 px → 嵌入加工单约 737 px 宽（≈195 mm）。
    """
    L, W_, T = float(board.L), float(board.W), float(board.T)
    feats = board.features or []
    cbores = [g for g in feats if g.get("kind") == "cbore"]
    holes = [g for g in feats if g.get("kind") == "hole"]
    poly = getattr(board, "outline2d", None)

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    BK = (0, 0, 0)
    GY = (90, 90, 90)
    DK = (30, 30, 30)

    # ---------------- 俯视（+Z 面，X-Y）：左上大图
    S1 = 2.45
    tx, ty = 60.0, 74.0
    tw, th = L * S1, W_ * S1

    def TX(xp):
        return tx + (xp + L / 2.0) * S1

    def TY(yp):
        return ty + (W_ / 2.0 - yp) * S1

    if poly:
        pts = [(TX(px), TY(py)) for px, py in poly]
        d.line(pts + [pts[0]], fill=BK, width=2)
    else:
        d.rectangle([tx, ty, tx + tw, ty + th], outline=BK, width=2)
    for g in cbores:
        cx, cy = TX(g["x"]), TY(g["y"])
        r1 = g["d"] / 2.0 * S1
        r2 = g.get("d2", 0.0) / 2.0 * S1
        d.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], outline=BK, width=2)
        if r2 > 0.3:
            d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=BK, width=1)
    for g in holes:
        cx, cy = TX(g["x"]), TY(g["y"])
        r = g["d"] / 2.0 * S1
        if g["d"] > 10.0:
            # M16 底孔 Φ14，两端口 C1 → 外圆 Φ16（倒角口）
            r1 = (g["d"] / 2.0 + 1.0) * S1
            d.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], outline=BK, width=1)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=BK, width=2)
        if g["d"] <= 7.0:
            # M8 螺纹公称 Φ8 细线圆
            rt = 4.0 * S1
            d.ellipse([cx - rt, cy - rt, cx + rt, cy + rt], outline=GY, width=1)
    # 轴 X/Y（过中心）
    tcx, tcy = TX(0.0), TY(0.0)
    _arrow(d, (tcx, tcy), (tx + tw + 34, tcy), fill=DK, width=1, head=9)
    _arrow(d, (tcx, tcy), (tcx, ty - 26), fill=DK, width=1, head=9)
    d.text((tx + tw + 38, tcy - 10), "X", font=_font(17), fill=BK)
    d.text((tcx + 7, ty - 50), "Y", font=_font(17), fill=BK)
    d.text((tcx + 5, tcy + 5), "0", font=_font(10), fill=(60, 60, 60))
    for lab, yy in (("+%.1f" % (W_ / 2), ty), ("0.00", tcy), ("-%.1f" % (W_ / 2), ty + th)):
        d.line([(tx - 12, yy), (tx, yy)], fill=GY, width=1)
        d.text((tx - 15 - d.textlength(lab, font=_font(11)), yy - 7), lab, font=_font(11), fill=BK)
    for lab, xx in (("-%.1f" % (L / 2), tx), ("0.00", tcx), ("+%.1f" % (L / 2), tx + tw)):
        d.line([(xx, ty + th), (xx, ty + th + 7)], fill=GY, width=1)
        wl = d.textlength(lab, font=_font(11))
        d.text((xx - wl / 2.0, ty + th + 9), lab, font=_font(11), fill=BK)
    d.text((14, 8), "俯视（+Z 沉孔面）X-Y　S=2.45px/mm", font=_font(11), fill=GY)

    # ---------------- 前视（X-Z，-Y 面看）：左下，Z 向放大 3× 示意
    S2 = 2.45
    SZ = 3.0
    fx, fy = tx, 330.0
    fw, fh = L * S2, T * S2 * SZ
    d.rectangle([fx, fy, fx + fw, fy + fh], outline=BK, width=2)

    def FX(xp):
        return fx + (xp + L / 2.0) * S2

    # 孔投影：沉孔（Φ11 从顶面向下 6.8 + Φ6.6 通）、M8/M16 通孔
    for g in cbores:
        cx = FX(g["x"])
        r1 = g["d"] / 2.0 * S2
        r2 = g.get("d2", 0.0) / 2.0 * S2
        zc = fy + 6.8 * S2 * SZ
        for sgn in (-1, 1):
            _dash(d, (cx + sgn * r1, fy), (cx + sgn * r1, zc), fill=GY, width=1, dash=4, gap=2)
            _dash(d, (cx + sgn * r2, zc), (cx + sgn * r2, fy + fh), fill=GY, width=1, dash=4, gap=2)
        _dash(d, (cx - r1, zc), (cx + r1, zc), fill=GY, width=1, dash=4, gap=2)
        _dashdot(d, (cx, fy - 5), (cx, fy + fh + 5), fill=GY, width=1)
    for g in holes:
        cx = FX(g["x"])
        r = g["d"] / 2.0 * S2
        for sgn in (-1, 1):
            _dash(d, (cx + sgn * r, fy), (cx + sgn * r, fy + fh), fill=GY, width=1, dash=4, gap=2)
        _dashdot(d, (cx, fy - 5), (cx, fy + fh + 5), fill=GY, width=1)
    # 轴 X/Z
    fcx, fcy = FX(0.0), fy + fh / 2.0
    _arrow(d, (fcx, fcy), (fx + fw + 14, fcy), fill=DK, width=1, head=8)
    _arrow(d, (fcx, fcy), (fcx, fy - 22), fill=DK, width=1, head=8)
    d.text((fx + fw + 18, fcy - 9), "X", font=_font(16), fill=BK)
    d.text((fcx + 7, fy - 44), "Z", font=_font(16), fill=BK)
    for lab, yy in (("0.00", fy), ("-12.0", fy + fh)):
        d.line([(fx - 10, yy), (fx, yy)], fill=GY, width=1)
        d.text((fx - 13 - d.textlength(lab, font=_font(11)), yy - 7), lab, font=_font(11), fill=BK)
    d.text((14, 300), "前视（-Y 面）X-Z（厚度向放大 3× 示意）", font=_font(11), fill=GY)
    if front_cap:
        d.text((14, 424), front_cap, font=_font(10), fill=GY)
    if top_cap:
        d.text((14, 440), top_cap, font=_font(10), fill=GY)

    # ---------------- 轴测（STEP HLR）+ XYZ 轴：右上
    box = (612.0, 40.0, 792.0, 266.0)
    edges = iso_edges(step_path, rot="none")
    if edges:
        us = [p[0] for e in edges for p in e]
        vs = [p[1] for e in edges for p in e]
        umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
        bx0, by0, bx1, by1 = box
        sc = min((bx1 - bx0 - 10) / max(umax - umin, 1e-6),
                 (by1 - by0 - 10) / max(vmax - vmin, 1e-6))
        ocx, ocy = (umin + umax) / 2.0, (vmin + vmax) / 2.0
        pcx, pcy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0

        def U(u, v):
            return (pcx + (u - ocx) * sc, pcy - (v - ocy) * sc)

        for e in edges:
            d.line([U(p[0], p[1]) for p in e], fill=BK, width=1, joint="curve")
        # XYZ 轴方向标（轴测下方空白）
        lx0, ly0 = 650.0, 314.0
        LA = 30.0
        for dv, nm in (((0.707, -0.408), "X"), ((0.707, 0.408), "Y"), ((0.0, 1.0), "Z")):
            ex, ey = lx0 + dv[0] * LA, ly0 - dv[1] * LA
            _arrow(d, (lx0, ly0), (ex, ey), fill=DK, width=2, head=8)
            d.text((ex + (4 if dv[0] > 0.3 else -3), ey - 8), nm, font=_font(13), fill=BK)
        d.text((612.0, 334.0), "轴测（参考）＋ XYZ 轴　Z 顶面 = 0.00", font=_font(10), fill=GY)

    # ---------------- 底部提示行
    d.text((12, H - 22),
           "核对程序单后再加工，有疑问及时沟通；首件试切确认 S/F/刀补/孔深　｜　"
           "双圆=沉孔 Φ11/Φ6.6（深6.8）；细圆=M8/M16螺纹；虚线=前视孔投影；mm，G54 X/Y 分中 Z 顶零",
           font=_font(9), fill=(40, 40, 40))
    img.save(out_png)
    return (W, H)


# ---------------------------------------------------------------- 通用板件三视图（任意 Board spec）
def _generic_features(board):
    """把 Board（板类 holes/slots/pockets/side_holes 或 table 模式 features）统一成绘图特征。"""
    raw = getattr(board, "features", None)
    if raw:
        return list(raw)
    L, W_ = float(board.L), float(board.W)
    feats = []
    for h in getattr(board, "holes", None) or []:
        feats.append({"kind": "hole", "x": h.cx - L / 2.0, "y": h.cy - W_ / 2.0, "d": 2.0 * h.r})
    for s in getattr(board, "slots", None) or []:
        feats.append({"kind": "slot", "x": s.cx - L / 2.0, "y": s.cy - W_ / 2.0,
                      "w": 2.0 * s.r, "l": 2.0 * (s.half + s.r)})
    for p in getattr(board, "pockets", None) or []:
        feats.append({"kind": "pocket", "x": p.cx - L / 2.0, "y": p.cy - W_ / 2.0,
                      "w": 2.0 * p.r, "l": 2.0 * (p.half + p.r), "depth": p.depth})
    for sh in getattr(board, "side_holes", None) or []:
        if sh.face in ("F", "B"):
            x = float(getattr(sh, "y", 0.0)) - L / 2.0
        else:
            x = 0.0
        feats.append({"kind": "side", "face": sh.face, "x": x,
                      "z": float(getattr(sh, "z", 0.0)), "d": 2.0 * sh.r})
    return feats


def _outline_poly_generic(board):
    poly = getattr(board, "outline2d", None)
    if poly:
        return [(float(x), float(y)) for x, y in poly]
    L, W_, C = float(board.L), float(board.W), float(getattr(board, "corner", 0.0) or 0.0)
    hx, hy = L / 2.0, W_ / 2.0
    if C > 1e-6:
        c = min(C, hx, hy)
        return [(hx - c, -hy), (hx, -hy + c), (hx, hy - c), (hx - c, hy),
                (-hx + c, hy), (-hx, hy - c), (-hx, -hy + c), (-hx + c, -hy)]
    return [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]


def make_sheet_view_generic(board, step_path, out_png, W=None, H=None,
                            front_cap="", top_cap=""):
    """任意板件/块类 spec 的三视图（俯视 + 前视 + 轴测），不依赖具体零件文案。

    布局自适应：三张图用同一 mm→px 比例（轴测只在放不下时缩小，绝不放大于正投影），
    画布按实际内容裁剪到紧凑尺寸，避免小零件被固定大画布包住、各视图大小失衡。
    俯视画 holes / slots / pockets / side_holes（或 table 模式 features），
    前视投影厚度向虚线，轴测用 STEP HLR。
    """
    L, W_, T = max(float(board.L), 1e-6), max(float(board.W), 1e-6), max(float(board.T), 1e-6)
    feats = _generic_features(board)
    poly = _outline_poly_generic(board)
    BK, GY, DK = (0, 0, 0), (90, 90, 90), (30, 30, 30)

    # ---------------- 统一比例：三张图共用 S（px/mm），小零件自动放大、大零件自动缩小
    MARGIN_L = 12.0
    LABEL_W = 42.0          # 左侧尺寸标注留白
    LEFT_MAX_W = 430.0
    TOP_MAX_H = 150.0
    FRONT_MAX_H = 170.0
    S = min(8.0, LEFT_MAX_W / L, TOP_MAX_H / W_, FRONT_MAX_H / T)
    S = max(S, 0.05)

    tw, th = L * S, W_ * S
    fw = L * S
    # 薄件前视厚度若太薄看不清孔投影，按需放大（只放大不缩小；厚件保持真实比例）
    raw_fh = T * S
    SZ = 1.0 if raw_fh >= 60.0 else min(3.0, 60.0 / max(raw_fh, 1e-6))
    SZ = max(SZ, 1.0)
    fh = raw_fh * SZ

    x0 = MARGIN_L + LABEL_W
    top_y = 62.0
    tx, ty = x0, top_y
    gap_tf = 78.0
    fx, fy = x0, ty + th + gap_tf

    # ---------------- 轴测图几何（mm）：与正投影同比例，放不下时才等比缩小
    edges = iso_edges(step_path, rot="none") if step_path else None
    iso = None
    if edges:
        us = [p[0] for e in edges for p in e]
        vs = [p[1] for e in edges for p in e]
        if us and vs:
            umin, umax, vmin, vmax = min(us), max(us), min(vs), max(vs)
            uw = max(umax - umin, 1e-6)
            vh = max(vmax - vmin, 1e-6)
            S_iso = max(min(S, 230.0 / uw, 190.0 / vh), 0.03)
            iso = {
                "edges": edges, "umin": umin, "umax": umax, "vmin": vmin, "vmax": vmax,
                "S": S_iso, "iw": uw * S_iso, "ih": vh * S_iso,
            }

    iso_x0 = x0 + max(tw, fw) + 58.0
    left_bottom = fy + fh + 26.0
    iso_cap = "轴测（参考）＋ XYZ 轴　Z 顶面 = 0.00"
    iso_bottom = 0.0
    iso_y = top_y
    if iso:
        block_h = iso["ih"] + 56.0
        iso_y = top_y + max(0.0, ((fy + fh) - top_y - block_h) / 2.0)
        iso_bottom = iso_y + block_h

    footer1 = "核对程序单后再加工，有疑问及时沟通；首件试切确认 S/F/刀补/孔深"
    footer2 = "俯视=顶面轮廓与孔位；前视虚线=孔/沉窝投影；红十=孔中心；mm"

    # 先量文字宽度再定画布（紧凑但保证文字/视图不被裁掉）
    _probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    footer_w = max(_probe.textlength(footer1, font=_font(9)),
                   _probe.textlength(footer2, font=_font(9)))
    iso_cap_w = _probe.textlength(iso_cap, font=_font(10)) if iso else 0.0
    if iso:
        right_edge = max(iso_x0 + iso["iw"], iso_x0 + iso_cap_w, iso_x0 + 64.0)
    else:
        right_edge = x0 + max(tw, fw) + 52.0
    Wc = int(round(max(380.0, right_edge + 16.0, footer_w + 28.0)))
    content_bottom = max(left_bottom, iso_bottom)
    Hc = int(round(max(280.0, content_bottom + 46.0)))
    W, H = Wc, Hc

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    # ---------------- 俯视（+Z 面，X-Y）：左上
    def TX(xp):
        return tx + (xp + L / 2.0) * S

    def TY(yp):
        return ty + (W_ / 2.0 - yp) * S

    pts = [(TX(px), TY(py)) for px, py in poly]
    d.line(pts + [pts[0]], fill=BK, width=2)
    for g in feats:
        k = g.get("kind")
        if k in ("hole", "cbore"):
            cx, cy = TX(g["x"]), TY(g["y"])
            r1 = max(1.0, g["d"] / 2.0 * S)
            d.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], outline=BK, width=2)
            if k == "cbore" and g.get("d2", 0) > 0:
                r2 = max(0.8, g["d2"] / 2.0 * S)
                d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=BK, width=1)
            d.line([(cx - 4, cy), (cx + 4, cy)], fill=(200, 60, 60), width=1)
            d.line([(cx, cy - 4), (cx, cy + 4)], fill=(200, 60, 60), width=1)
        elif k in ("slot", "pocket", "rect"):
            if k == "rect":
                x0r, x1r = sorted((g.get("x0", g["x"]), g.get("x1", g["x"])))
                y0r, y1r = sorted((g.get("y0", g["y"]), g.get("y1", g["y"])))
                d.rectangle([TX(x0r), TY(y1r), TX(x1r), TY(y0r)], outline=BK, width=2)
            else:
                w = max(2.0, g.get("w", 0.0) * S)
                l = max(w, g.get("l", g.get("w", 0.0)) * S)
                cx, cy = TX(g["x"]), TY(g["y"])
                rad = w / 2.0
                d.rounded_rectangle([cx - l / 2.0, cy - rad, cx + l / 2.0, cy + rad],
                                    radius=rad, outline=BK, width=2)
        elif k == "side":
            cx, cy = TX(g["x"]), TY(0.0 if g.get("face") in ("L", "R") else g.get("y", 0.0))
            rr = max(1.0, g.get("d", 0.0) / 2.0 * S)
            _dashed_circle(d, cx, cy, rr, fill=GY, width=1)
    # 轴与尺寸
    tcx, tcy = TX(0.0), TY(0.0)
    _arrow(d, (tcx, tcy), (tx + tw + 24, tcy), fill=DK, width=1, head=8)
    _arrow(d, (tcx, tcy), (tcx, ty - 20), fill=DK, width=1, head=8)
    d.text((tx + tw + 28, tcy - 9), "X", font=_font(14), fill=BK)
    d.text((tcx + 6, ty - 38), "Y", font=_font(14), fill=BK)
    for lab, yy in (("+%.1f" % (W_ / 2), ty), ("0.00", tcy), ("-%.1f" % (W_ / 2), ty + th)):
        d.line([(tx - 8, yy), (tx, yy)], fill=GY, width=1)
        d.text((tx - 11 - d.textlength(lab, font=_font(10)), yy - 6),
               lab, font=_font(10), fill=BK)
    for lab, xx in (("-%.1f" % (L / 2), tx), ("0.00", tcx), ("+%.1f" % (L / 2), tx + tw)):
        d.line([(xx, ty + th), (xx, ty + th + 6)], fill=GY, width=1)
        wl = d.textlength(lab, font=_font(10))
        d.text((xx - wl / 2.0, ty + th + 8), lab, font=_font(10), fill=BK)
    top_title = top_cap or ("俯视（+Z 顶面）X-Y　S=%.2fpx/mm" % S)
    d.text((12, 6), "俯视（+Z 顶面）X-Y　S=%.2fpx/mm" % S, font=_font(10), fill=GY)
    if top_cap:
        d.text((12, 20), top_cap, font=_font(9), fill=GY)

    # ---------------- 前视（X-Z，-Y 面看）：左下，与俯视同 X 比例、左右对齐
    d.rectangle([fx, fy, fx + fw, fy + fh], outline=BK, width=2)

    def FX(xp):
        return fx + (xp + L / 2.0) * S

    for g in feats:
        k = g.get("kind")
        if k in ("hole", "cbore", "pocket", "slot"):
            cx = FX(g["x"])
            if k in ("hole", "cbore"):
                r = max(0.8, g["d"] / 2.0 * S)
                if k == "cbore" and g.get("d2", 0) > 0:
                    r2 = max(0.6, g["d2"] / 2.0 * S)
                    zc = fy + fh * 0.5
                    for sgn in (-1, 1):
                        _dash(d, (cx + sgn * r, fy), (cx + sgn * r, zc), fill=GY, width=1, dash=4, gap=2)
                        _dash(d, (cx + sgn * r2, zc), (cx + sgn * r2, fy + fh), fill=GY, width=1, dash=4, gap=2)
                    _dash(d, (cx - r, zc), (cx + r, zc), fill=GY, width=1, dash=4, gap=2)
                else:
                    for sgn in (-1, 1):
                        _dash(d, (cx + sgn * r, fy), (cx + sgn * r, fy + fh), fill=GY, width=1, dash=4, gap=2)
                _dashdot(d, (cx, max(fy - 4, 22)), (cx, fy + fh + 4), fill=GY, width=1)
            else:
                half = max(1.0, g.get("l", g.get("w", 0.0)) / 2.0 * S)
                for sgn in (-1, 1):
                    _dash(d, (cx + sgn * half, fy), (cx + sgn * half, fy + fh), fill=GY, width=1, dash=4, gap=2)
                _dashdot(d, (cx, max(fy - 4, 22)), (cx, fy + fh + 4), fill=GY, width=1)
        elif k == "side" and abs(g.get("d", 0)) > 0:
            rr = max(1.0, g["d"] / 2.0 * S)
            zc_px = fy + min(max(g.get("z", 0.0) * S * SZ, 2), max(fh - 2, 2))
            _dashed_circle(d, FX(g["x"]), zc_px, rr, fill=GY, width=1)
    fcx, fcy = FX(0.0), fy + fh / 2.0
    _arrow(d, (fcx, fcy), (fx + fw + 14, fcy), fill=DK, width=1, head=8)
    _arrow(d, (fcx, fcy), (fcx, fy - 18), fill=DK, width=1, head=8)
    d.text((fx + fw + 18, fcy - 9), "X", font=_font(14), fill=BK)
    d.text((fcx + 7, fy - 34), "Z", font=_font(14), fill=BK)
    for lab, yy in (("0.00", fy), ("-%.1f" % T, fy + fh)):
        d.line([(fx - 8, yy), (fx, yy)], fill=GY, width=1)
        d.text((fx - 11 - d.textlength(lab, font=_font(10)), yy - 6),
               lab, font=_font(10), fill=BK)
    front_title = "前视（-Y 面）X-Z"
    if SZ > 1.02:
        front_title += "（厚度向放大 %.1f× 示意）" % SZ
    d.text((12, fy - 46), front_title, font=_font(10), fill=GY)
    if front_cap:
        d.text((12, fy - 32), front_cap, font=_font(9), fill=GY)

    # ---------------- 轴测（STEP HLR）+ XYZ 轴：右上（与正投影同比例，不单独放大）
    if iso:
        umin, vmin, vmax, S_iso = iso["umin"], iso["vmin"], iso["vmax"], iso["S"]

        def U(u, v):
            return (iso_x0 + (u - umin) * S_iso, iso_y + (vmax - v) * S_iso)

        for e in iso["edges"]:
            if len(e) >= 2:
                d.line([U(p[0], p[1]) for p in e], fill=BK, width=1, joint="curve")
        ax_x, ax_y, LA = iso_x0 + 12.0, iso_y + iso["ih"] + 26.0, 20.0
        for dv, nm in (((0.707, -0.408), "X"), ((0.707, 0.408), "Y"), ((0.0, 1.0), "Z")):
            ex, ey = ax_x + dv[0] * LA, ax_y - dv[1] * LA
            _arrow(d, (ax_x, ax_y), (ex, ey), fill=DK, width=2, head=7)
            d.text((ex + (4 if dv[0] > 0.3 else -3), ey - 8), nm, font=_font(11), fill=BK)
        d.text((iso_x0, iso_y + iso["ih"] + 44.0), iso_cap, font=_font(10), fill=GY)

    # ---------------- 底部核对提示（两行，紧凑画布也不会被裁）
    d.text((12, H - 30), footer1, font=_font(9), fill=(40, 40, 40))
    d.text((12, H - 16), footer2, font=_font(9), fill=(40, 40, 40))
    img.save(out_png)
    return (W, H)
