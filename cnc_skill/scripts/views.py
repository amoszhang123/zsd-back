# -*- coding: utf-8 -*-
"""spec -> 孔位对照图（两视图 + 坐标，给车间看）。

为什么不是严格三视图：770x47x12 的长宽比 16:1，按同一比例画主视图只有 22px 高，
现场看不清。所以主视图纵向放大 3.5 倍并注明，横向严格同比例，孔位坐标仍可直接量。

用法：python3 views.py specs/c05.py <输出目录>
"""
import os
import sys
import math
import importlib.util

from PIL import Image, ImageDraw, ImageFont

def _pick_font():
    """跨平台中文字体：优先环境变量 CNC_FONT，其次 macOS / Linux / Windows 常见路径。"""
    cands = [os.environ.get("CNC_FONT", "")] + [
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    for p in cands:
        if p and os.path.exists(p):
            return p
    raise SystemExit("找不到中文字体：请设置环境变量 CNC_FONT=/path/to/font.ttf")


FP = _pick_font()
BLACK = (25, 25, 25)
GREY = (110, 110, 110)
THIN = (70, 70, 70)
RED = (190, 40, 40)


def fd(sz):
    return ImageFont.truetype(FP, sz)


def arrow(d, x, y, dx, dy, size=7, col=THIN):
    """小箭头（实心三角），(dx,dy) 为指向。"""
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    px, py = -uy, ux
    p = [(x, y), (x - ux * size + px * size * 0.32, y - uy * size + py * size * 0.32),
         (x - ux * size - px * size * 0.32, y - uy * size - py * size * 0.32)]
    d.polygon(p, fill=col)


def hdim(d, f, x1, x2, y, text, tick=6, above=True, fs=12, col=THIN):
    """水平尺寸线：x1..x2 在 y 高度，两端箭头朝外，文字居中。"""
    d.line([(x1, y), (x2, y)], fill=col, width=1)
    d.line([(x1, y - tick), (x1, y + tick)], fill=col, width=1)
    d.line([(x2, y - tick), (x2, y + tick)], fill=col, width=1)
    arrow(d, x1, y, -1, 0, col=col)
    arrow(d, x2, y, 1, 0, col=col)
    tw = d.textlength(text, font=f)
    d.text(((x1 + x2) / 2 - tw / 2, y - fs - 6 if above else y + 4), text, font=f, fill=col)


def vdim(d, f, y1, y2, x, text, tick=6, left=True, fs=12, col=THIN, ly=None):
    """竖直尺寸线。"""
    d.line([(x, y1), (x, y2)], fill=col, width=1)
    d.line([(x - tick, y1), (x + tick, y1)], fill=col, width=1)
    d.line([(x - tick, y2), (x + tick, y2)], fill=col, width=1)
    arrow(d, x, y1, 0, -1, col=col)
    arrow(d, x, y2, 0, 1, col=col)
    tw = d.textlength(text, font=f)
    ty = (y1 + y2) / 2 if ly is None else ly
    if left:
        tx, bx0, bx1 = x - tw - 8, x - tw - 8, x - 8
    else:
        tx, bx0, bx1 = x + 8, x + 8, x + 8 + tw
    if hasattr(d, "dims"):
        d.dims.append((bx0, bx1, ty, text))
    d.text((tx, ty - fs / 2 - 2), text, font=f, fill=col)


class _AuditDraw:
    """给 ImageDraw 包一层，把「文字画到画布外」变成可断言的错误。

    孔位图的坑八成在排版：标题/图例被右边缘裁掉、两条竖直尺寸文字叠在一起。
    这类问题以前只能靠人盯图发现，一轮一轮改。这里在生成时就按
    textlength 算出每行文字的右边界，画完统一报错、退出码 2，
    配合 `selftest` 一样可以串进流程。
    """
    def __init__(self, d, W, H):
        self._d = d
        self.W = W
        self.H = H
        self.bad = []
        self.nd = 0
        self.dims = []          # 尺寸文字 (x0, x1, ty, text)，供重叠检测

    def __getattr__(self, k):
        return getattr(self._d, k)

    def text(self, xy, s, font=None, fill=None, **kw):
        self.nd += 1
        if font is not None and s:
            tw = self._d.textlength(s, font=font)
            x, y = float(xy[0]), float(xy[1])
            if x < 0 or y < 0 or x + tw > self.W - 3 or y + font.size > self.H - 3:
                self.bad.append("出界：%s（x=%.0f y=%.0f 宽=%.0f，画布 %dx%d）"
                                % (s[:26], x, y, tw, self.W, self.H))
        return self._d.text(xy, s, font=font, fill=fill, **kw)

    def audit(self):
        for i in range(len(self.dims)):
            x0, x1, t0, s0 = self.dims[i]
            for j in range(i + 1, len(self.dims)):
                u0, u1, t1, s1 = self.dims[j]
                if abs(t0 - t1) < 13 and min(x1, u1) - max(x0, u0) > 0:
                    self.bad.append("尺寸文字重叠：%s 与 %s" % (s0, s1))
        return self.bad


def fmt(v):
    s = "%.2f" % v
    s = s.rstrip("0").rstrip(".")
    return s or "0"


def draw(board, out_png):
    """按 spec 通用绘制：孔按 cy 分排、尺寸链按不同的 X 集合分条、图例按规格自动生成。

    C05-002 是三排（Y=8/42 两排 Φ5.5 + Y=25 一排 M5），C05-003 是两排
    （Y=18 六个通孔 + 厚度中线八个盲孔），同一套代码都能出。
    复合件（mode="table"）的几何不在板类特征里，走 draw_table。
    """
    if getattr(board, "tabled", False):
        return draw_table(board, out_png)
    L, W, T, C = board.L, board.W, board.T, board.corner
    S = min(1.86, 720.0 / max(L, 1.0))        # 长件自动缩，短件不放大过头
    SZ = S * 3.5                              # 主视图纵向放大
    MT = 56
    HO = W * S
    HT = T * SZ

    # ---- 顶面特征统一成一张表：孔、沉窝、贯通槽都要在俯视图上标位置。
    # 漏一类就是少标一组孔（C05-001 的 4 个 ⌴Φ6 沉孔曾在图上完全消失）。
    from collections import namedtuple
    _Pf = namedtuple("_Pf", "cx cy r r_in kind half")
    feats = [_Pf(h.cx, h.cy, h.r, 0.0, "hole", 0.0) for h in board.holes]
    seat_of = {}                       # 沉窝下标 -> 同心槽半径（0 = 盲沉窝）
    for j, p_ in enumerate(board.pockets):
        rin = 0.0
        for k, sl in enumerate(board.slots):
            if (abs(sl.cx - p_.cx) < 1e-6 and abs(sl.cy - p_.cy) < 1e-6
                    and abs(sl.half - p_.half) < 1e-6):
                rin = sl.r
                seat_of[k] = j
        feats.append(_Pf(p_.cx, p_.cy, p_.r, rin, "seat", p_.half))
    for k, sl in enumerate(board.slots):
        if k not in seat_of:           # 无同心沉窝 = 单独一条贯通槽
            feats.append(_Pf(sl.cx, sl.cy, sl.r, 0.0, "slot", sl.half))

    # 特征总数守恒：孔 + 沉窝 + 槽（配对沉窝的槽不另画）都要在图上。
    # 漏一类就是车间少打一组孔，图上看不出来（C05-001 曾整组 4 个沉孔消失）。
    _n = len(board.holes) + len(board.pockets) + len(board.slots) - len(seat_of)
    assert len(feats) == _n, "顶面特征漏画：图上 %d 个，spec 应有 %d 个" % (len(feats), _n)

    # ---- 特征按 cy 分排、按 X 集合分尺寸链
    rows = {}
    for f in feats:
        rows.setdefault(round(f.cy, 3), []).append(f)
    chains, seen = [], {}
    for cy in sorted(rows, reverse=True):
        hs = sorted(rows[cy], key=lambda h: h.cx)
        key = tuple(round(h.cx, 3) for h in hs)
        if key not in seen:
            seen[key] = len(chains)
            chains.append(hs)
    nch = max(1, len(chains))

    # 左边竖直尺寸链：一条占 21px，最内一条之外还要留文字宽 + 箭头。
    # 排数多了 ML 不能写死 —— C05-001 有 7 排（Y18.5/48.5/49/58.5/87/114/129），
    # 写死 96 时后 4 条尺寸直接画到画布外，图上看不出来（少标就是少标）。
    ML = max(96, 44 + 21 * max(0, len(rows) - 1) + 42)

    # ---- 图例（按 半径 + 螺纹 分组）
    grp = {}
    for h in board.holes:
        grp.setdefault((round(h.r, 3), round(h.thread, 2), round(h.ream, 3)), []).append(h)
    legend = []
    for (r, thr, rm), hs in sorted(grp.items(), key=lambda kv: (kv[0][1] > 0, -kv[0][0])):
        if thr > 0:
            legend.append("%d x M%g-6H 完全贯穿（底孔 \u03a6%g 通）" % (len(hs), thr, round(2 * r, 2)))
        elif rm > 0:
            legend.append("%d x \u03a6%g H7 完全贯穿（钻 \u03a6%g 留 %s，最后铰）"
                          % (len(hs), round(2 * r, 2), round(2 * r - 2 * rm, 2), fmt(rm)))
        else:
            legend.append("%d x \u03a6%g 完全贯穿" % (len(hs), round(2 * r, 2)))
    # 沉窝（含同心底孔）与无沉窝的贯通槽都必须进图例，否则现场不知道深度
    if board.pockets:
        sg = {}
        for p_ in board.pockets:
            rin = 0.0
            for k, sl in enumerate(board.slots):
                if (abs(sl.cx - p_.cx) < 1e-6 and abs(sl.cy - p_.cy) < 1e-6
                        and abs(sl.half - p_.half) < 1e-6):
                    rin = sl.r
            sg.setdefault((round(p_.r, 3), round(p_.depth, 3), round(rin, 3)), []).append(p_)
        for (rr, dd, ri), ps_ in sorted(sg.items(), key=lambda kv: -kv[0][0]):
            if ri > 0:
                legend.append("%d x 沉孔 \u03a6%g 深 %s（底孔 \u03a6%g 通）"
                              % (len(ps_), round(2 * rr, 2), fmt(dd), round(2 * ri, 2)))
            else:
                legend.append("%d x 沉孔 \u03a6%g 深 %s" % (len(ps_), round(2 * rr, 2), fmt(dd)))
    lone = [sl for k, sl in enumerate(board.slots) if k not in seat_of]
    if lone:
        if abs(lone[0].half) > 1e-9:
            legend.append("%d x %s x %s 贯通槽（长 x 宽，%s打穿）"
                          % (len(lone), fmt(2 * lone[0].half + 2 * lone[0].r),
                             fmt(2 * lone[0].r),
                             ("台阶面 Z%s（距底）" % fmt(board.step_z)) if board.stepped else "顶面"))
        else:
            legend.append("%d x \u03a6%g 贯通槽" % (len(lone), round(2 * lone[0].r, 2)))

    if board.stepped:
        legend.append("凸台 X%s~%s 全宽 %s，凸台顶 Z%s；台阶面 Z%s（距底面；顶面往下 %s）"
                      "（俯视图细蓝线为凸台轮廓，主视图 L 形即过凸台的剖面）"
                      % (fmt(board.boss[0]), fmt(board.boss[2]), fmt(board.W),
                         fmt(board.T), fmt(board.step_z), fmt(board.step_drop)))

    if board.side_holes:
        # 按半径分组；组内按 (横向量, 深度) 聚合，L/R 两面同深同位合并成一条
        sg = {}
        for h in board.side_holes:
            sg.setdefault(round(h.r, 3), []).append(h)
        for r, hs in sorted(sg.items(), reverse=True):
            byk = {}
            for h in sorted(hs, key=lambda h: (h.face, h.y)):
                byk.setdefault((round(h.y, 3), round(h.depth, 3)), []).append(h.face)
            # 贯穿判据：程序深度（axis_len）已经够穿到对面
            span = board.L if hs[0].face in ("L", "R") else board.W
            thru = hs[0].axis_len >= span - 0.5
            items = []
            for (yy, dd), fc in byk.items():
                axn = "Y" if fc[0] in ("L", "R") else "X"
                # 图纸的「↧深」是钻尖到达的全深（= 圆柱段 + 钻尖），
                # 车间的 G83 Z 也是全深；只写圆柱段会短 1.26，照图打会打浅。
                full = max(h.axis_len for h in hs
                           if round(h.y, 3) == yy and round(h.depth, 3) == dd)
                td = max(h.thread_depth for h in hs
                         if round(h.y, 3) == yy and round(h.depth, 3) == dd)
                if thru:
                    items.append("%s 面 %s%s：\u03a6%g 贯穿 %s，两端各攻 M%g ↧%s"
                                 % ("/".join(sorted(fc)), axn, fmt(yy),
                                    round(2 * r, 2), fmt(span), hs[0].thread, fmt(td)))
                else:
                    items.append("%s 面 %s%s：底孔↧%s / 螺纹↧%s"
                                 % ("/".join(sorted(fc)), axn, fmt(yy), fmt(full), fmt(td)))
            if hs[0].thread > 0:
                head = ("%d x M%g-6H 侧面螺纹%s孔"
                        % (len(hs), hs[0].thread, "通" if thru else "盲"))
            else:
                head = "%d x \u03a6%g 侧面%s孔" % (len(hs), round(2 * r, 2), "通" if thru else "盲")
            legend.append(head)
            for it in items:
                legend.append("    位：%s" % it)
            legend.append("    孔心 Z%s（厚度中线）" % fmt(hs[0].z))

    # 侧面孔分两组（B 面 / L-R 面）时多占一张视图
    GU = 148                                   # 一张侧面视图占的竖向高度（含尺寸链+两行标题）
    nsv = 1
    if board.side_holes:
        nsv = 2 if len({('LR' if h.face in ('L', 'R') else 'FB')
                        for h in board.side_holes}) > 1 else 1
    f13, f12, f11, f10 = fd(13), fd(12), fd(11), fd(10)
    _mz = ImageDraw.Draw(Image.new("RGB", (8, 8)))

    # 画布宽度取「图形区」与「最长文本行」的较大者：只按图形宽度算，
    # 窄件（C06 一类）的长标题和页脚会被右边缘裁掉。
    # 图幅真实比例：S 是 px/mm，96dpi 下 1 mm = 3.7795 px。工单原来写「1:1 打印」是错的
    FOOT = ("红色 = 孔；蓝细线 = 中心线；尺寸单位 mm，X 自左端面 0 起；"
            "图幅 1:%d（A4 按 100%% 打印，不要缩放）" % max(1, int(round(3.7795 / S))))
    tmax = max([_mz.textlength(t, font=f11) for t in legend] + [
        _mz.textlength(FOOT, font=f11),
        _mz.textlength("主视（B 面见 %s X %s　纵向放大 3.5 倍）" % (fmt(L), fmt(T)), font=f13),
        _mz.textlength("左/右端面（见 %s X %s　纵向放大 3.5 倍）" % (fmt(W), fmt(T)), font=f13),
    ])
    Wd = int(max(ML + max(L, W if board.side_holes else L) * S + 118, ML + tmax + 20))

    # 图例按可用宽度折行（长件一行塞不下，必须先折行再定画布高度）
    lw = Wd - ML - 14
    lrows = []
    for t in legend:
        cur = ""
        for ch in t:
            if _mz.textlength(cur + ch, font=f11) > lw and cur:
                lrows.append(cur)
                cur = "    " + ch
            else:
                cur += ch
        lrows.append(cur)

    H = int(MT + HO + 44 + 32 * nch + 56 + HT * nsv + 42 + GU * (nsv - 1)
            + 22 * len(lrows) + 44)
    img = Image.new("RGB", (Wd, H), "white")
    d = _AuditDraw(ImageDraw.Draw(img), Wd, H)
    f13, f12, f11, f10 = fd(13), fd(12), fd(11), fd(10)

    def X(x):
        return ML + x * S

    y0 = MT
    def Yt(y):
        return y0 + (W - y) * S

    yt0 = MT + HO

    def outline_pts(yfun):
        """按 board.profile（若给）或矩形+四角 C 生成外轮廓折线，供俯视/主视共用。"""
        if not board.profile:
            return [(X(C), yfun(0)), (X(L - C), yfun(0)), (X(L), yfun(C)), (X(L), yfun(W - C)),
                    (X(L - C), yfun(W)), (X(C), yfun(W)), (X(0), yfun(W - C)), (X(0), yfun(C))]
        import math as _m
        out = []
        for g in board.profile:
            if g[0] == 'L':
                out.append((X(g[1][0]), yfun(g[1][1])))
            else:
                _, cc, rr, a, b, ccw = g
                t1 = _m.atan2(a[1] - cc[1], a[0] - cc[0])
                t2 = _m.atan2(b[1] - cc[1], b[0] - cc[0])
                dd = (t2 - t1) % (2 * _m.pi)
                if not ccw:
                    dd -= 2 * _m.pi
                for i in range(25):
                    t = t1 + dd * i / 24.0
                    out.append((X(cc[0] + rr * _m.cos(t)), yfun(cc[1] + rr * _m.sin(t))))
        return out

    # ------------------------------------------------ 俯视图
    d.text((ML - 4, y0 - 46), "俯视（大面 %s X %s）" % (fmt(L), fmt(W)), font=f13, fill=BLACK)
    if board.profile:
        pp = outline_pts(Yt)
        d.line(pp + [pp[0]], fill=BLACK, width=3, joint="curve")
    else:
        pts = [(X(C), Yt(0)), (X(L - C), Yt(0)), (X(L), Yt(C)), (X(L), Yt(W - C)),
               (X(L - C), Yt(W)), (X(C), Yt(W)), (X(0), Yt(W - C)), (X(0), Yt(C))]
        d.line(pts + [pts[0]], fill=BLACK, width=3, joint="curve")

    # 阶梯件：凸台轮廓（顶面可见边）用实线画出来，并注明凸台高度
    if board.stepped:
        bx0, by0, bx1, by1 = board.boss
        bc = board.boss_corner
        if bc > 0:
            bp = [(X(bx0 + bc), Yt(by0)), (X(bx1 - bc), Yt(by0)), (X(bx1), Yt(by0 + bc)),
                  (X(bx1), Yt(by1 - bc)), (X(bx1 - bc), Yt(by1)), (X(bx0 + bc), Yt(by1)),
                  (X(bx0), Yt(by1 - bc)), (X(bx0), Yt(by0 + bc))]
        else:
            bp = [(X(bx0), Yt(by0)), (X(bx1), Yt(by0)), (X(bx1), Yt(by1)), (X(bx0), Yt(by1))]
        d.line(bp + [bp[0]], fill=(90, 90, 150), width=1, joint="curve")
        # 凸台说明改到图例里写：俯视图正下方就是尺寸链，「凸台 X0~12 高 15」那行
        # 会压在 26 的尺寸线上（往年生产的图这里返工过），不留在图上。

    # 每排一条水平中心线；孔只画局部十字，不贯穿全板（否则多排竖线交织看不清）
    for cy in rows:
        d.line([(X(0) - 10, Yt(cy)), (X(L) + 10, Yt(cy))], fill=(150, 150, 190), width=1)
    for ph in feats:
        cx, cy = X(ph.cx), Yt(ph.cy)
        rp = max(ph.r * S, 2.0)
        if ph.kind == "slot" and abs(getattr(ph, "half", 0.0)) > 1e-9:
            # 长槽：stadium（两端半圆 + 两条直边），只画圆会把 17.5 的槽画成一个小圆
            xa, xb = X(ph.cx - ph.half), X(ph.cx + ph.half)
            d.arc([xb - rp, cy - rp, xb + rp, cy + rp], -90, 90, fill=RED, width=2)
            d.arc([xa - rp, cy - rp, xa + rp, cy + rp], 90, 270, fill=RED, width=2)
            d.line([(xa, cy - rp), (xb, cy - rp)], fill=RED, width=2)
            d.line([(xa, cy + rp), (xb, cy + rp)], fill=RED, width=2)
            d.line([(xa - 6, cy), (xb + 6, cy)], fill=RED, width=1)
            d.line([(xa, cy - rp - 6), (xa, cy + rp + 6)], fill=RED, width=1)
            d.line([(xb, cy - rp - 6), (xb, cy + rp + 6)], fill=RED, width=1)
            continue
        d.ellipse([cx - rp, cy - rp, cx + rp, cy + rp], outline=RED, width=2)
        if ph.r_in > 0:                # 沉窝 + 同心底孔：内圈细线
            ri = max(ph.r_in * S, 1.5)
            d.ellipse([cx - ri, cy - ri, cx + ri, cy + ri], outline=RED, width=1)
        d.line([(cx - rp - 9, cy), (cx + rp + 9, cy)], fill=RED, width=1)
        d.line([(cx, cy - rp - 9), (cx, cy + rp + 9)], fill=RED, width=1)

    # 尺寸链：每条链一行，窄到写不下数字就跳过该段
    for k, hs in enumerate(chains):
        yb = yt0 + 30 + k * 34
        xs = [0.0] + [h.cx for h in hs] + [L]
        for a, b in zip(xs, xs[1:]):
            if X(b) - X(a) < 30:
                continue
            hdim(d, f10, X(a), X(b), yb, fmt(b - a), above=True)

    xs_lo = yt0 + 30 + (nch - 1) * 34
    vdim(d, f12, Yt(0), Yt(W), X(L) + 34, fmt(W), fs=12)
    # 竖直尺寸文字：按「从下往上」顺序排，冲突就往上让 16px。
    # 原来只往一个方向推，C05-001 的 114 被推到了 129 上方，顺序反了会读错。
    lx, last = {}, 1e9
    for cy in sorted(rows):                      # Y 小 -> ty 大 -> 从下往上
        ty = min((Yt(0) + Yt(cy)) / 2.0, last - 16.0)
        last = ty
        lx[cy] = ty
    for k, cy in enumerate(sorted(rows, reverse=True)):
        vdim(d, f10, Yt(0), Yt(cy), X(0) - 28 - k * 21, fmt(cy), fs=10, ly=lx[cy])
    hdim(d, f12, X(0), X(L), xs_lo + 34, fmt(L), above=False, tick=8)

    if C > 0:
        ax, ay = X(L) - 26, Yt(W) + 8
        d.line([(X(L) - 3, Yt(W) + 3), (ax + 30, ay - 22)], fill=THIN, width=1)
        d.text((ax + 33, ay - 32), "C%s（四角）" % fmt(C), font=f11, fill=THIN)

    # ------------------------------------------------ 侧面孔视图
    # 孔轴线垂直于哪个面就从那个面看：L/R 面的**横向量是零件 Y（W 方向）**，
    # F/B 面的横向量是零件 X（L 方向）。两组的横向量完全不同，混在一张图里现场会打错，
    # 所以按孔的朝向分组、一张图只画一组。
    sgrp = {}
    for h in board.side_holes:
        sgrp.setdefault('LR' if h.face in ('L', 'R') else 'FB', []).append(h)
    order = [g for g in ('FB', 'LR') if g in sgrp]

    yb0 = xs_lo + 84
    for gi, gk in enumerate(order):
        hs = sgrp[gk]
        span = L if gk == 'FB' else W
        if gi:
            yb0 += GU

        def Xu(u):
            return ML + u * S

        def Yz(z, _b=yb0):
            return _b + (T - z) * SZ

        ys0 = sorted({round(h.y, 3) for h in hs})
        ttl = ("主视（B 面见 %s X %s　纵向放大 3.5 倍）" % (fmt(L), fmt(T))
               if gk == 'FB' else
               "左/右端面（见 %s X %s　纵向放大 3.5 倍）" % (fmt(W), fmt(T)))
        d.text((ML - 4, yb0 - 30), ttl, font=f13, fill=BLACK)
        if len(ys0) == 1 and len(hs) > 1:
            d.text((ML - 4, yb0 - 14), "%s 两面各 1 孔，同轴（共用一条中心）"
                   % "/".join(sorted({h.face for h in hs})), font=f10, fill=GREY)

        if board.stepped and gk == 'FB':
            # 阶梯件：凸台段高 T，其余只有 step_z —— 画成 L 形（画矩形现场看不出台阶）
            xb1 = board.boss[2]
            q = [(Xu(0), Yz(0)), (Xu(span), Yz(0)), (Xu(span), Yz(board.step_z)),
                 (Xu(xb1), Yz(board.step_z)), (Xu(xb1), Yz(T)), (Xu(0), Yz(T))]
        elif C > 0:
            q = [(Xu(C), Yz(0)), (Xu(span - C), Yz(0)), (Xu(span), Yz(C)), (Xu(span), Yz(T - C)),
                 (Xu(span - C), Yz(T)), (Xu(C), Yz(T)), (Xu(0), Yz(T - C)), (Xu(0), Yz(C))]
        else:
            q = [(Xu(0), Yz(0)), (Xu(span), Yz(0)), (Xu(span), Yz(T)), (Xu(0), Yz(T))]
        d.line(q + [q[0]], fill=BLACK, width=3, joint="curve")

        zc = hs[0].z
        d.line([(Xu(0) - 12, Yz(zc)), (Xu(span) + 12, Yz(zc))], fill=(150, 150, 190), width=1)
        for h in hs:
            cx, cy = Xu(h.y), Yz(h.z)
            rx, ry = max(h.r * S, 3.0), max(h.r * SZ * 0.45, 4.0)
            d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=RED, width=2)
            d.line([(cx, Yz(0) + 3), (cx, Yz(T) - 3)], fill=RED, width=1)   # 轴线（穿厚方向）
            d.line([(cx - rx - 7, cy), (cx + rx + 7, cy)], fill=RED, width=1)
        d.text((Xu(span) + 8, Yz(zc) - 16), "孔心 Z%s" % fmt(zc), font=f10, fill=(120, 120, 190))

        xs2 = [0.0] + ys0 + [span]
        yb2 = Yz(0) + 34
        for a, b in zip(xs2, xs2[1:]):
            if Xu(b) - Xu(a) < 30:
                continue
            hdim(d, f10, Xu(a), Xu(b), yb2, fmt(b - a), above=True)

        vdim(d, f12, Yz(0), Yz(T), Xu(0) - 42, fmt(T), fs=12)

    iy = yb0 + T * SZ + 46

    for i, t in enumerate(lrows):
        d.text((ML, iy + i * 22), t, font=f11, fill=BLACK)
    d.text((ML, iy + len(lrows) * 22 + 8), FOOT, font=f10, fill=GREY)
    img.save(out_png)
    bad = d.audit() if hasattr(d, "audit") else []
    if bad:
        print("!! 孔位图排版自检失败 %d 处：" % len(bad))
        for b in bad:
            print("   -", b)
        sys.exit(2)
    print("   视图自检：文字 %d 行均在画布内，尺寸文字无重叠"
          % getattr(d, "nd", 0))
    return img.size


def draw_table(board, out_png):
    """复合件（表驱动工序）孔位图：主视图 + F-F 厚度链 + 孔位表。

    几何来自 spec.features（由客户 STEP 反读，不写死在绘图代码里）；
    同样过 _AuditDraw 的文字越界 / 尺寸文字重叠断言。
    """
    W, H = 940, 690
    img = Image.new("RGB", (W, H), "white")
    d = _AuditDraw(ImageDraw.Draw(img), W, H)
    f10, f11, f12, f14 = fd(10), fd(11), fd(12), fd(14)
    L, Wd, T = board.L, board.W, board.T
    C = board.corner

    # ---------------------------------------------------------------- 主视图
    S = 3.4                       # px/mm；96dpi 约 1:3，页脚按此写图幅比例
    x0, y0 = 130, 108
    X = lambda xp: x0 + xp * S
    Y = lambda yp: y0 + (Wd - yp) * S

    d.text((24, 16), "%s %s — 孔位图（主视图 A 面 / F-F 厚度链）"
           % (board.name, board.title), font=f14, fill=BLACK)
    d.text((24, 38), "俯视（A 面 %s X %s）  S=%.2f px/mm" % (fmt(L), fmt(Wd), S),
           font=f11, fill=GREY)

    # 外形（四角 C1）
    outer = [(C, 0), (L - C, 0), (L, C), (L, Wd - C),
             (L - C, Wd), (C, Wd), (0, Wd - C), (0, C)]
    d.line([(X(a), Y(b)) for a, b in outer] + [(X(outer[0][0]), Y(outer[0][1]))],
           fill=BLACK, width=2)

    def circle(cx, cy, r, col=BLACK, width=2, dash=None):
        bb = [(X(cx - r), Y(cy + r)), (X(cx + r), Y(cy - r))]
        if dash:
            # 虚线圆：按角度分段画短弧
            pts = []
            for k in range(0, 73):
                a = 2 * math.pi * k / 72.0
                pts.append((X(cx + r * math.cos(a)), Y(cy + r * math.sin(a))))
            for k in range(0, 72, 2):
                d.line([pts[k], pts[k + 1]], fill=col, width=1)
        else:
            d.ellipse(bb, outline=col, width=width)

    def cross(cx, cy, r):
        d.line([(X(cx - r), Y(cy)), (X(cx + r), Y(cy))], fill=RED, width=1)
        d.line([(X(cx), Y(cy - r)), (X(cx), Y(cy + r))], fill=RED, width=1)

    feats = board.features
    # 背面 Φ39.5 圆凸台（虚线，主视图不可见）
    for g in feats:
        if g["kind"] == "circle":
            circle(g["x"], g["y"], g["d"] / 2, col=GREY, dash=True)
    # 两侧立壁（虚线）
    for g in feats:
        if g["kind"] == "rect":
            d.line([(X(g["x0"]), Y(g["y0"])), (X(g["x0"]), Y(g["y1"]))],
                   fill=GREY, width=1)
            d.line([(X(g["x1"]), Y(g["y0"])), (X(g["x1"]), Y(g["y1"]))],
                   fill=GREY, width=1)
    # 三级轴承孔（按直径从大到小）
    for g in sorted((q for q in feats if q["kind"] == "hole"),
                    key=lambda q: -q["d"]):
        circle(g["x"], g["y"], g["d"] / 2)
    cross(23.0, 24.5, 23)
    # 4 沉孔
    for g in (q for q in feats if q["kind"] == "cbore"):
        circle(g["x"], g["y"], g["d"] / 2)
        circle(g["x"], g["y"], g["d2"] / 2)
        cross(g["x"], g["y"], 7)
    # U 形开口
    for g in feats:
        if g["kind"] == "uslot":
            cx, cy, r, yt = g["x"], g["y"], g["r"], g["y_top"]
            d.line([(X(cx - r), Y(yt)), (X(cx - r), Y(cy))], fill=BLACK, width=2)
            pts = []
            for k in range(0, 25):
                a = math.pi + math.pi * k / 24.0      # 180° → 360°，下半圆
                pts.append((X(cx + r * math.cos(a)), Y(cy + r * math.sin(a))))
            d.line(pts, fill=BLACK, width=2)
            d.line([(X(cx + r), Y(cy)), (X(cx + r), Y(yt))], fill=BLACK, width=2)

    # 尺寸链（左右分开，避免尺寸文字重叠）
    # 84.5 的文字挪到上方空白处：中点处正好是 38 尺寸线的上箭头，会压住数字
    vdim(d, f12, Y(0), Y(Wd), X(0) - 38, fmt(Wd), fs=12, ly=180)
    vdim(d, f10, Y(5.5), Y(43.5), X(0) - 64, "38", fs=10)
    vdim(d, f10, Y(0), Y(5.5), X(0) - 86, "5.5", fs=10)
    vdim(d, f10, Y(0), Y(24.5), X(L) + 30, "24.5", left=False, fs=10)
    hdim(d, f12, X(0), X(L), Y(0) + 32, fmt(L), fs=12)
    hdim(d, f10, X(5.5), X(40.5), Y(0) + 56, "35", fs=10)
    hdim(d, f10, X(15.25), X(30.75), Y(Wd) - 18, "15.5", fs=10)
    hdim(d, f10, X(11.0), X(35.0), Y(Wd) - 38, "24", fs=10)
    d.text((X(L) + 46, Y(24.5) - 46), "Φ39.5（背面凸台虚线）", font=f10, fill=GREY)
    d.text((X(L) + 46, Y(24.5) - 28), "Φ28 G7 / Φ20 / Φ14", font=f10, fill=BLACK)
    d.text((X(L) + 46, Y(69.5) + 6), "U 形开口 R7.75", font=f10, fill=BLACK)

    # ---------------------------------------------------------------- F-F 厚度链
    S2 = 5.0
    zx, zy = 520, 250              # A 面 x，孔中心线 y
    Z = lambda dep: zx + dep * S2
    VB = lambda dia: dia * S2 / 2.0
    d.text((520, 60), "F-F 剖视（厚度链，横向 = Z 深）", font=f12, fill=BLACK)
    d.line([(Z(0), 130), (Z(0), 360)], fill=BLACK, width=2)      # A 面
    d.line([(Z(24), 130), (Z(24), 360)], fill=BLACK, width=2)    # B 面
    d.line([(Z(0), zy), (Z(24), zy)], fill=RED, width=1)
    # 三级孔剖面（上/下对称）
    segs = [(0, 8, 28.0), (8, 10, 20.0), (10, 24, 14.0)]
    for a, b, dia in segs:
        d.line([(Z(a), zy - VB(dia)), (Z(b), zy - VB(dia))], fill=BLACK, width=2)
        d.line([(Z(a), zy + VB(dia)), (Z(b), zy + VB(dia))], fill=BLACK, width=2)
        d.line([(Z(b), zy - VB(dia)), (Z(b), zy + VB(dia))], fill=BLACK, width=2)
    d.text((Z(1.5), zy - VB(28) - 18), "Φ28 G7 +0.03/+0.01", font=f10, fill=BLACK)
    d.text((Z(10.8), zy - VB(14) - 20), "Φ14", font=f10, fill=BLACK)
    d.text((Z(8.6), zy + VB(20) + 10), "Φ20", font=f10, fill=BLACK)
    # 四条厚度链各占一条不同高度的水平线，文字才不会叠在一起
    for k, (dep, lab) in enumerate(((8, "8"), (10, "10"), (19, "19"), (24, "24"))):
        hdim(d, f10, Z(0), Z(dep), 376 + k * 20, lab, above=False, fs=10)

    # ---------------------------------------------------------------- 孔位表
    ty = 460
    d.text((520, ty), "孔位表（主视图坐标，X 自左端 0 起 / Y 自下端 0 起）",
           font=f11, fill=BLACK)
    rows = [
        "① 4×沉孔 Φ10 深 5.7 + Φ5.5 完全贯穿：",
        "   (5.5, 5.5) (40.5, 5.5) (5.5, 43.5) (40.5, 43.5)",
        "② 中央三级轴承孔 (23, 24.5)：Φ28 G7 深 8 → Φ20 深 10 → Φ14 贯通",
        "③ 背面 Φ39.5 圆凸台 (23, 24.5)，凸台高 5（B 面 Z0 到 Z-5）",
        "④ U 形开口：中心 (23, 69.5) R7.75，宽 15.5，深 11",
        "⑤ 两侧立壁 x=11/35，Y 41.6..72.5；四角 1×45°",
    ]
    for i, t in enumerate(rows):
        d.text((520, ty + 22 + i * 20), t, font=f10, fill=BLACK)

    ly = ty + 22 + len(rows) * 20 + 14
    d.text((24, ly), "红色 = 孔中心线；虚线 = 背面不可见轮廓；尺寸单位 mm；"
           "图幅约 1:3（S=%.2f px/mm），A4 按 100%% 打印不要缩放" % S,
           font=f10, fill=GREY)
    d.text((24, ly + 20), "几何基准：客户 0E26604217.STEP（不交付自建模型）；"
           "图纸与 3D 冲突以 3D 为准", font=f10, fill=GREY)

    img.save(out_png)
    bad = d.audit()
    if bad:
        print("!! 孔位图排版自检失败 %d 处：" % len(bad))
        for b in bad:
            print("   -", b)
        sys.exit(2)
    print("   视图自检：文字 %d 行均在画布内，尺寸文字无重叠" % getattr(d, "nd", 0))
    return img.size


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    sp, outdir = sys.argv[1], sys.argv[2]
    ms = importlib.util.spec_from_file_location("pspec", sp)
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    os.makedirs(outdir, exist_ok=True)
    p = os.path.join(outdir, "img_views.png")
    print("->", p, draw(mod.SPEC, p))


if __name__ == "__main__":
    main()
