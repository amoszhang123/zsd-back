# -*- coding: utf-8 -*-
"""xlsx 版面预览 + 文字溢出检测（本机无 LibreOffice 时的替代手段）。

原理：按列宽/行高换算像素，逐格逐边绘制 border，按字号断行，比较
「行数 × 行距」与「格高」，超了就是溢出（Excel 里会被截断或压到相邻格）。

用法：python3 xlsx_preview.py <file.xlsx> [--out 目录] [--scale 2] [--quiet]
退出码：有溢出 → 1

注意：
  * 合并单元格的 border 必须逐格写，Excel 只画左上格的四边；预览器照此规则画。
  * 图片的 OneCellAnchor 若无 ext 会写成 0 尺寸，预览按 0 处理并告警。
"""
import os
import sys
import io

import openpyxl
from PIL import Image, ImageDraw, ImageFont
from openpyxl.utils import get_column_letter, range_boundaries

FONT_CANDIDATES = [
    os.environ.get("CNC_FONT", ""),
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]


def pick_font():
    for p in FONT_CANDIDATES:
        if p and os.path.exists(p):
            return p
    raise RuntimeError("找不到可用中文字体：请设置环境变量 CNC_FONT=/path/to/font.ttf")


FP = pick_font()
_cache = {}


def font(sz):
    px = max(7, int(round(sz * 96 / 72)))
    if px not in _cache:
        _cache[px] = ImageFont.truetype(FP, px)
    return _cache[px]


def colpx(w):
    return int(round((w if w else 8.43) * 7 + 5))


def rowpx(h):
    return int(round((h if h else 13.5) * 96 / 72))


def render(p, outdir, scale=2, quiet=False):
    wb = openpyxl.load_workbook(p)
    os.makedirs(outdir, exist_ok=True)
    over_all, imgs_bad = [], []
    for ws in wb:
        merges, span = {}, set()
        for m in ws.merged_cells.ranges:
            c1, r1, c2, r2 = range_boundaries(str(m))
            merges[(r1, c1)] = (c2, r2)
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    if (r, c) != (r1, c1):
                        span.add((r, c))

        maxr, maxc = ws.max_row, ws.max_column
        # 只有图片的 sheet（孔位图）max_row/max_column 是 1x1，预览会缩成缩略图；
        # 按 print_area 撑开到实际打印范围，才能检查图片是否被裁
        if ws.print_area:
            pa = ws.print_area
            pa = pa[0] if isinstance(pa, (list, tuple)) else pa
            c1, r1, c2, r2 = range_boundaries(str(pa).split("!")[-1])
            maxr, maxc = max(maxr, r2), max(maxc, c2)
        xs = [0]
        for c in range(1, maxc + 1):
            xs.append(xs[-1] + colpx(ws.column_dimensions[get_column_letter(c)].width))
        ys = [0]
        for r in range(1, maxr + 1):
            ys.append(ys[-1] + rowpx(ws.row_dimensions[r].height))
        W, H = xs[-1] + 2, ys[-1] + 2
        S = scale
        img = Image.new("RGB", (W * S, H * S), "white")
        d = ImageDraw.Draw(img)

        for r in range(1, maxr + 1):
            for c in range(1, maxc + 1):
                x0, y0 = xs[c - 1], ys[r - 1]
                if (r, c) in merges:
                    c2, r2 = merges[(r, c)]
                    x1, y1 = xs[c2], ys[r2]
                else:
                    x1, y1 = xs[c], ys[r]
                cell = ws.cell(row=r, column=c)

                # 底色：预览必须能看出"哪几行是人工工步"，否则版面检查等于白跑
                if cell.fill is not None and cell.fill.patternType == "solid":
                    _rgb = cell.fill.fgColor.rgb
                    if isinstance(_rgb, str) and len(_rgb) == 8:
                        d.rectangle([x0 * S, y0 * S, x1 * S, y1 * S],
                                    fill=(int(_rgb[2:4], 16), int(_rgb[4:6], 16),
                                          int(_rgb[6:8], 16)))

                for side, (ax0, ay0, ax1, ay1) in (
                        ("top", (x0, y0, x1, y0)), ("bottom", (x0, y1, x1, y1)),
                        ("left", (x0, y0, x0, y1)), ("right", (x1, y0, x1, y1))):
                    st = getattr(cell.border, side).style
                    if not st:
                        if (r, c) in span:
                            continue
                        col, wd = (190, 190, 190), 1
                    else:
                        col = (0, 0, 0) if st == "medium" else (110, 110, 110)
                        wd = 2 if st == "medium" else 1
                    d.line([ax0 * S, ay0 * S, ax1 * S, ay1 * S], fill=col, width=wd)
                if (r, c) in span:
                    continue

                v = cell.value
                if v is None or v == "":
                    continue
                sz = cell.font.sz or 9
                ft = font(sz)
                s = str(v)
                if isinstance(v, float):
                    fmt = cell.number_format or ""
                    s = ("%.2f" % v) if fmt.startswith("0.00") else ("%.1f" % v)
                cw, ch = (x1 - x0 - 6), (y1 - y0 - 3)

                lines, cur = [], ""
                for cx in s:
                    if cx == "\n":
                        lines.append(cur)
                        cur = ""
                        continue
                    t = cur + cx
                    if d.textlength(t, font=ft) <= cw:
                        cur = t
                    else:
                        lines.append(cur)
                        cur = cx
                lines.append(cur)

                lh = sz * 96 / 72 * 1.32
                need = len(lines) * lh
                over = need > ch + 2
                col = (200, 0, 0) if over else (0, 0, 0)
                ty = y0 * S + 2
                for one in lines:
                    if ty > y1 * S - 2:
                        break
                    _bold = bool(cell.font.bold)
                    _kw = dict(stroke_width=1, stroke_fill=col) if _bold else {}
                    if cell.alignment.horizontal == "center":
                        wp = d.textlength(one, font=ft)
                        d.text(((x0 + x1) * S / 2 - wp / 2, ty), one, font=ft,
                               fill=col, **_kw)
                    elif cell.alignment.horizontal == "right":
                        wp = d.textlength(one, font=ft)
                        d.text((x1 * S - 6 - wp, ty), one, font=ft, fill=col, **_kw)
                    else:
                        d.text((x0 * S + 3, ty), one, font=ft, fill=col, **_kw)
                    ty += lh * S
                if over:
                    over_all.append((ws.title, cell.coordinate, need, ch, s[:32]))
                    if not quiet:
                        print("溢出 %s!%s 需%.0fpx 有%.0fpx  «%s»"
                              % (ws.title, cell.coordinate, need, ch, s[:32]))

        # ---- 图片
        for im in getattr(ws, "_images", []):
            try:
                a = im.anchor
                c0, r0 = a._from.col, a._from.row
                xo = (a._from.colOff or 0) / 9525.0
                yo = (a._from.rowOff or 0) / 9525.0
                px, py = int(xs[c0] + xo), int(ys[r0] + yo)
                ext = getattr(a, "ext", None)
                if ext is None:
                    imgs_bad.append("%s 图片锚点无 ext（会显示 0 尺寸）" % ws.title)
                    continue
                Wp, Hp = int(ext.cx / 9525.0), int(ext.cy / 9525.0)
                if Wp <= 0 or Hp <= 0:
                    imgs_bad.append("%s 图片 ext 为 0" % ws.title)
                    continue
                ref = im.ref
                if isinstance(ref, str):
                    pic = Image.open(ref)
                else:
                    ref.seek(0)
                    pic = Image.open(io.BytesIO(ref.read()))
                img.paste(pic.convert("RGB").resize((Wp * S, Hp * S)), (px * S, py * S))
            except Exception as e:
                imgs_bad.append("%s 图片贴入失败: %s" % (ws.title, e))

        out = os.path.join(outdir, "%s.png" % ws.title)
        img.resize((W, H), Image.LANCZOS).save(out)
        if not quiet:
            print("== %s -> %s  %dx%d" % (ws.title, out, W, H))

    if imgs_bad:
        for m in imgs_bad:
            print("IMG !", m)
    return over_all, imgs_bad


def main():
    a = sys.argv[1:]
    if not a:
        print("用法：python3 xlsx_preview.py <file.xlsx> [--out 目录] [--scale 2] [--quiet]")
        sys.exit(1)
    p = a[0]
    outdir = a[a.index("--out") + 1] if "--out" in a else "/tmp/xlsx_preview"
    scale = int(a[a.index("--scale") + 1]) if "--scale" in a else 2
    over, bad = render(p, outdir, scale, quiet="--quiet" in a)
    if over or bad:
        print("合计溢出 %d 处，图片异常 %d 处" % (len(over), len(bad)))
    else:
        print("版面 OK：无溢出、图片正常")
    sys.exit(1 if (over or bad) else 0)


if __name__ == "__main__":
    main()
