# -*- coding: utf-8 -*-
"""NC 检查：圆弧闭合、刀补闭合、换刀与 H 号一致、坐标越界、转速进给、程序号与文件名。

用法：python3 chk_nc.py <目录> [--spec specs/c06.py]
"""
import os
import re
import sys
import math


def _lim(board):
    if board is None:
        return (-32.0, 112.0), (-32.0, 82.0), (-16.0, 60.0)
    b = board.blank or (board.L + 5, board.W + 5, board.T + 2)
    m = 20.0
    zlo = -(board.T + 4)
    if getattr(board, "paneled", False):
        # 连板件 X/Y 分中：坐标以板中心为 0，范围 ±L/2、±W/2
        return ((-board.L / 2 - m, board.L / 2 + m),
                (-board.W / 2 - m, board.W / 2 + m), (zlo, 80.0))
    if getattr(board, "tabled", False):
        # 表驱动复合件：翻面后坐标可负（x=-Xp）、清边/环线刀心可伸出毛坯外，按最大尺寸对称放行
        big = max(b[0], b[1], board.L, board.W) + m + 15.0
        return ((-big, big), (-big, big), (zlo, 80.0))
    # 端面孔/通孔的钻尖会深于板厚：下限按 spec 里最深的孔放，不要一刀切 -T-4
    if board.side_holes:
        zlo = min(zlo, -max(h.axis_len for h in board.side_holes) - 2.0)
    # 顶面贯穿孔 G83 的 Z 是钻尖位置：再预留 118° 钻尖长度 + flange（约 0.601*r）
    _tip = 0.0
    for h in getattr(board, "holes", []) or []:
        _tip = max(_tip, h.r / math.tan(math.radians(59.0)))
    for sl in getattr(board, "slots", []) or []:
        _tip = max(_tip, sl.r / math.tan(math.radians(59.0)))
    if _tip > 0:
        zlo = min(zlo, -(board.T + float(getattr(board, "flange", 0.5)) + _tip + 1.0))
    # 刀段开头 G90 G00 G43 Z70. Hxx 是安全高度，上限要容得下它
    return ((-m - 15.0, b[0] + m), (-m - 15.0, b[1] + m), (zlo, 80.0))


def num(blk, w):
    m = re.search(w + r"(-?[\d.]+)", blk)
    return float(m.group(1)) if m else None


def check_file(path, lim, want_prog=None):
    txt = open(path, encoding="ascii", errors="ignore").read()
    lines = [l.strip() for l in txt.split("\n")]
    x = y = z = 0.0
    comp = None
    err = []
    narc = nblk = 0
    tools = []
    cur_t = None
    h_ok = False
    d_seen = set()
    s_seen = set()

    for ln, raw in enumerate(lines, 1):
        if not raw or raw.startswith("(") or raw.startswith("%"):
            continue
        nblk += 1
        b = re.sub(r"\([^)]*\)", "", raw).strip()

        # 出厂换刀行是 M06 Txx（源码是 Txx M6，_post 统一改写）；两种都认
        mt = re.search(r"T(\d+)\s*M6\b|\bM0?6\s*T(\d+)\b", b)
        if mt:
            cur_t = int(mt.group(1) or mt.group(2))
            tools.append(cur_t)
            h_ok = False
            if not (1 <= cur_t <= 24):
                err.append("行%d 刀号 T%d 超出 1..24" % (ln, cur_t))
        if re.search(r"\bG43\b", b):
            h = num(b, "H")
            if h is None:
                err.append("行%d G43 缺 H" % ln)
            elif cur_t is not None and int(h) != cur_t:
                err.append("行%d G43 H%d 与当前刀 T%d 不一致" % (ln, int(h), cur_t))
            else:
                h_ok = True
        if b.startswith("S"):
            v = num(b, "S")
            if v is not None:
                s_seen.add(v)
                if not (100 <= v <= 20000):
                    err.append("行%d 转速 S%g 不在 100..20000" % (ln, v))
        if re.search(r"\bG4[12]\b", b):
            comp = "G42" if "G42" in b else "G41"
            d = num(b, "D")
            if d is None:
                err.append("行%d %s 缺 D" % (ln, comp))
            else:
                d_seen.add(int(d))
        if re.search(r"\bG40\b", b):
            comp = None
        if re.search(r"\bG[23]\b", b):
            narc += 1
            i, j = num(b, "I"), num(b, "J")
            if i is None or j is None:
                err.append("行%d 圆弧缺 I/J: %s" % (ln, b))
            else:
                sx = num(b, "X")
                sy = num(b, "Y")
                sx = x if sx is None else sx
                sy = y if sy is None else sy
                r1 = math.hypot(i, j)
                r2 = math.hypot(sx - (x + i), sy - (y + j))
                if abs(r1 - r2) > 0.002:
                    err.append("行%d 圆弧半径不闭合 R%.3f vs %.3f" % (ln, r1, r2))
                if abs(i) < 1e-9 and abs(j) < 1e-9:
                    err.append("行%d 圆弧 I/J 全零" % ln)
        nx, ny, nz = num(b, "X"), num(b, "Y"), num(b, "Z")
        if nx is not None:
            x = nx
        if ny is not None:
            y = ny
        if nz is not None:
            z = nz
        if nz is not None and not (lim[2][0] <= z <= lim[2][1]):
            err.append("行%d Z 越界 %.2f" % (ln, z))
        if (nx is not None or ny is not None) and \
                not (lim[0][0] <= x <= lim[0][1] and lim[1][0] <= y <= lim[1][1]):
            err.append("行%d XY 越界 X%.2f Y%.2f" % (ln, x, y))
        mf = re.search(r"\bF([\d.]+)", b)
        if mf and ("G1" in b or "G2" in b or "G3" in b):
            fv = float(mf.group(1))
            if not (20 <= fv <= 5000):
                err.append("行%d 进给 F%g 不在 20..5000" % (ln, fv))

    if comp:
        err.append("程序结束仍有 %s 未取消" % comp)
    body = "\n".join(lines)
    if "M30" not in body:
        err.append("缺 M30")
    mo = re.search(r"O(\d{4})", body)
    if mo:
        pid = mo.group(1)
        if want_prog and pid != want_prog:
            err.append("程序号 O%s 与文件名 %s 不一致" % (pid, want_prog))
    else:
        err.append("缺程序号 O")
    return dict(file=os.path.basename(path), blocks=nblk, arcs=narc,
                tools=tools, err=err, s=sorted(s_seen), d=sorted(d_seen))


_MK_RE = re.compile(r"\(=== REN GONG: ([A-Z0-9_]+)")

# 有「唯一性」的指令：该工步被裁掉后，这些指令就不该再出现（用来抓裁不干净）
_UNIQUE = {
    "ream":      (r"\bG85\b", "G85 铰孔"),
    "face":      (r"\bS1800\b", "面铣 S1800"),
}
_UNIQUE_IN = {"face": "O0010.nc", "ream": None}     # None = 所有文件


def audit_manual(board, src, verbose=True):
    """人工工步终检（交付前必跑）：改人工的步骤必须真消失、留痕、标全。

    src 可以是输出目录，也可以是 {文件名: 内容}（selftest 用）。
    返回 (错误列表, 实际人工工步代号列表)。有错误就该停下，不许交付。
    """
    from spec import MANUAL_LABEL, MANUAL_DEPS
    if isinstance(src, dict):
        files = dict(src)
    else:
        files = {}
        for fn in sorted(os.listdir(src)):
            if fn.endswith(".nc"):
                with open(os.path.join(src, fn), encoding="ascii", errors="replace") as fh:
                    files[fn] = fh.read()

    errs = []
    hits = board.manual_entries()
    if board.manual and not hits:
        errs.append("spec.manual = %r，但没有任何有效工步命中（代号写错了？）" % (board.manual,))

    marks = {}
    for fn, body in files.items():
        for m in _MK_RE.finditer(body):
            marks.setdefault(m.group(1).lower(), []).append(fn)

    # 整支程序都不出（反面见光 / 铰孔）时，没有留痕是正常的：文件本身不存在
    _FILE_OF = {"face_back": "O0005.nc", "ream": "O0050.nc"}
    tips = []

    # ① 该人工的：程序里必须有留痕（没留痕 = 没裁掉，程序照做了一遍）
    for k in hits:
        if k in marks:
            continue
        f = _FILE_OF.get(k)
        if f and f not in files:
            continue                      # 整支程序没生成 = 已经改人工
        errs.append("[%s] 标为人工，但程序里找不到 REN GONG 留痕 —— 该段可能仍在执行"
                    % MANUAL_LABEL.get(k, k))

    # ② 不该裁的：程序里出现留痕但 spec 没写（防误裁，那是软件 bug）
    for k in marks:
        if k not in hits:
            errs.append("[%s] 程序里被裁成人工（见 %s），但 spec.manual 没写这一项"
                        % (MANUAL_LABEL.get(k, k), "/".join(marks[k])))

    # ③ 唯一指令：裁了就必须彻底没有
    for k, (pat, human) in _UNIQUE.items():
        if k not in hits:
            continue
        tgt = _UNIQUE_IN.get(k)
        scope = [tgt] if tgt else list(files)
        for fn in scope:
            if fn in files and re.search(pat, files[fn]):
                errs.append("[%s] 已改人工，但 %s 里仍有 %s —— 没裁干净"
                            % (MANUAL_LABEL.get(k, k), fn, human))

    # ④ 上下游都人工：只是提示（机钻+手攻 是常规做法，不拦），但必须交代顺序
    for k, ups in MANUAL_DEPS.items():
        if k not in hits:
            continue
        for u in ups:
            if u in hits:
                tips.append("%s → %s 两道都人工，注意人工顺序（先 %s，再 %s）"
                            % (MANUAL_LABEL.get(u, u), MANUAL_LABEL.get(k, k),
                               MANUAL_LABEL.get(u, u), MANUAL_LABEL.get(k, k)))

    if verbose:
        if hits:
            print("  人工工步 %d 项：" % len(hits))
            for k in hits:
                print("    - %-12s %s（程序 %s）"
                      % (k, MANUAL_LABEL.get(k, "?"), "/".join(marks.get(k, ["—"]))))
        else:
            print("  本件全部机加工（spec.manual 为空）")
        for t in tips:
            print("  提示：" + t)
    return errs, hits


def audit_frame(board, src, verbose=True):
    """坐标系号 + 刀段框架的终检（交付前必跑）。

    这两条是"整支程序一致性"要求，靠眼看容易漏：改了 spec.coord 却有一支程序
    仍是老号，或者某把刀没套开始/结束 5 行模板，上机就是撞机/模态残留。
    2026-12-15 用户定：结束段用 M00，去掉 M01；出厂程序不许再出现 M01。
    返回错误列表；有错误不许交付。
    """
    if isinstance(src, dict):
        files = dict(src)
    else:
        files = {}
        for fn in sorted(os.listdir(src)):
            if fn.endswith(".nc"):
                with open(os.path.join(src, fn), encoding="ascii", errors="replace") as fh:
                    files[fn] = fh.read()

    coord = (board.coord or "G54").strip().upper()
    errs = []
    for fn, body in sorted(files.items()):
        lines = [l.strip() for l in body.split("\n")]
        codes = [l for l in lines
                 if l and not l.startswith("(") and not l.startswith("%")]
        used = set()
        for c in codes:
            used.update(re.findall(r"\bG5[4-9]\b(?!\.)", c))
        # 零件角怎么定位：macro = #52xx 从 G54 推导（无 G52）；g52 = 局部偏置（无偏置写入）
        mode = (getattr(board, "offset_via", "macro") or "macro").strip().lower()
        b = 5221 + 20 * (int(coord[1:]) - 54)
        if mode == "macro":
            if any("G52" in c for c in codes):
                errs.append("%s 还有 G52（offset_via='macro' 应全走 #%d 宏，"
                            "G52 是模态、漏取消会带到下一段）" % (fn, b))
            need = "#%d=#5221" % b
            if not any(c.startswith(need) for c in codes):
                errs.append("%s 缺 %s（零件角没从 G54 推导，G54 对好了也用不上）"
                            % (fn, need))
            try:
                i_w = next(i for i, c in enumerate(codes)
                           if c.replace(" ", "").startswith("#%d=" % b))
                i_g = next(i for i, c in enumerate(codes)
                           if c.replace(" ", "") == "G90" + coord)
                if i_w > i_g:
                    errs.append("%s：%s 写在 G90 %s 之后，第一段定位已按旧偏置走"
                                % (fn, need, coord))
            except StopIteration:
                errs.append("%s 缺 G90 %s 或 #%d 赋值行" % (fn, coord, b))
        else:
            if any(re.match(r"^#5[23]\d\d\s*=", c) for c in codes):
                errs.append("%s 有 #52xx 偏置写入（offset_via='g52' 不该写偏置，"
                            "会覆盖机上手工值）" % fn)
            # G52 是模态：设了非零局部偏置的程序必须在尾部显式取消，否则会带到
            # 下一支程序/下一件。偏移为 0 的程序（OP05 反面见光、端面工序）本就
            # 不该出现 G52，不能一律要求「每支都有 G52 X…」（2026-12-14 修误报）。
            flat = [c.replace(" ", "") for c in codes]
            cancel = [i for i, c in enumerate(flat)
                      if re.match(r"^G52X0\.?Y0\.?$", c)]
            setting = [i for i, c in enumerate(flat)
                       if c.startswith("G52X") and not re.match(r"^G52X0\.?Y0\.?$", c)]
            if setting and (not cancel or max(cancel) < max(setting)):
                errs.append("%s 设了 G52 局部偏置却在尾部没有 G52 X0. Y0. 取消"
                            "（模态会带到下一支程序/下一件）" % fn)
        if coord not in used:
            errs.append("%s 缺 %s（spec.coord）" % (fn, coord))
        other = sorted(used - {coord})
        if other:
            errs.append("%s 里还有 %s，与 spec.coord=%s 不一致（改号没改全）"
                        % (fn, "/".join(other), coord))
        # 刀段框架（2026-12-15 用户定）：每把刀封闭成「开始 5 行 → 切削 → 结束 5 行」。
        # 结束段以 M00 无条件停收尾，出厂程序不许再有 M01（用户 12-15 明确去掉）。
        frames = [i for i, c in enumerate(codes)
                  if re.match(r"^M0?6\s*T\d+\b|^T\d+\s*M6\b", c)]
        m01s = [i for i, c in enumerate(codes) if c.startswith("M01")]
        if m01s:
            errs.append("%s 还有 %d 条 M01（结束段用 M00，M01 已取消，"
                        "不许再出可选停止）" % (fn, len(m01s)))
        tail5 = ["G0 Z50.", "M05", "M09", "G80", "M00"]
        tails = [i for i in range(0, len(codes) - 4)
                 if codes[i:i + 5] == tail5]
        if len(tails) != len(frames):
            errs.append("%s：换刀 %d 把但「结束 5 行」只有 %d 段"
                        "（每把刀都要以 G0 Z50./M05/M09/G80/M00 收尾）"
                        % (fn, len(frames), len(tails)))
        for i in frames:
            seg = codes[max(0, i - 1):i + 4]
            if not (len(seg) == 5 and seg[0] == "G91 G28 Z0."
                    and seg[2] == "G90 G00 " + coord
                    and re.match(r"^S\d+ M03$", seg[3])
                    and seg[4].startswith("G90 G00 G43 Z70. H")):
                errs.append("%s：%s 的「开始前 5 行」模板不全"
                            % (fn, codes[i]))

    if verbose:
        n = sum(1 for f in files)
        print("  坐标系 %s / 刀段框架(结束 M00、无 M01) %s（%d 支程序）"
              % (coord, "通过" if not errs else "!! %d 处" % len(errs), n))
        for e in errs[:8]:
            print("    - " + e)
    return errs


def audit_syntax(board, src, verbose=True):
    """成品程序的 FANUC 语法审计（注释括号 / 内部标记残留）。

    _post() 负责清理，这里负责"确认真的清干净了"，因为这两类错误肉眼极难发现：
      ① 方括号：[K:xxx] 是工具链内部段标记，[ ] 在 FANUC 里是宏运算符号，
         留在程序里机床会当非法字符（或误当表达式）。
      ② 注释嵌套：FANUC 的 () 注释不嵌套，外层遇到第一个 ')' 就闭合，
         如 (A (B) C) 实际只注到「(A (B)」，余下「 C)」是非法代码。
    返回错误列表；有错不许交付。
    """
    if isinstance(src, dict):
        files = dict(src)
    else:
        files = {}
        for fn in sorted(os.listdir(src)):
            if fn.endswith(".nc"):
                with open(os.path.join(src, fn), encoding="ascii",
                          errors="replace") as fh:
                    files[fn] = fh.read()

    errs = []
    for fn, body in sorted(files.items()):
        for no, ln in enumerate(body.split("\n"), 1):
            t = ln.strip()
            if not t:
                continue
            head = t[:52]
            if "[" in t or "]" in t:
                errs.append("%s 第%d行 方括号残留（内部段标记，非 FANUC 语法）：%s"
                            % (fn, no, head))
                # 不 continue：同一行可能既有段标记又注释嵌套，两类都要报
            depth, bad = 0, False
            for ch in t:
                if ch == "(":
                    if depth:
                        errs.append("%s 第%d行 注释嵌套（遇第一个 ) 就闭合）：%s"
                                    % (fn, no, head))
                        bad = True
                        break
                    depth = 1
                elif ch == ")":
                    if not depth:
                        errs.append("%s 第%d行 多余的 ')'：%s" % (fn, no, head))
                        bad = True
                        break
                    depth = 0
            if not bad and depth:
                errs.append("%s 第%d行 注释没有闭合：%s" % (fn, no, head))

    if verbose:
        print("  语法审计 注释括号/段标记（%d 支程序）%s"
              % (len(files), "  通过" if not errs else "  !! %d 处" % len(errs)))
        for e in errs[:8]:
            print("    - " + e)
    return errs


def main():
    a = sys.argv[1:]
    if not a:
        print("用法：python3 chk_nc.py <目录> [--spec specs/c06.py]")
        sys.exit(1)
    d = a[0]
    board = None
    if "--spec" in a:
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        ms = importlib.util.spec_from_file_location("pspec", a[a.index("--spec") + 1])
        mod = importlib.util.module_from_spec(ms)
        ms.loader.exec_module(mod)
        board = mod.SPEC
    lim = _lim(board)
    bad = 0
    for fn in sorted(f for f in os.listdir(d) if f.endswith(".nc")):
        r = check_file(os.path.join(d, fn), lim,
                       want_prog=os.path.splitext(fn)[0][1:])
        print("%-10s 块%4d 圆弧%3d 刀具%s  %s"
              % (r["file"], r["blocks"], r["arcs"], r["tools"],
                 "OK" if not r["err"] else "!! %d 处" % len(r["err"])))
        for e in r["err"][:12]:
            print("     ", e)
        bad += len(r["err"])
    if board is not None:
        ferr = audit_frame(board, d)
        for e in ferr:
            print("  !! " + e)
        bad += len(ferr)
    serr = audit_syntax(board, d)
    for e in serr:
        print("  !! " + e)
    bad += len(serr)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
