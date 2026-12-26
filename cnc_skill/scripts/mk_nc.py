# -*- coding: utf-8 -*-
"""spec -> FANUC 0i 三轴 NC（4 支：反面见光 / 正面全特征 / 两端面孔）。

工艺骨架固定（同类板件通用），尺寸与孔位全部来自 spec：
  OP05  反面见光（毛坯比成品厚 2*stk 时才有）
  OP10  面铣 -> 沉窝 -> 钻贯穿孔 -> 铣槽 -> 沉窝口倒角 -> 粗外形 -> 精外形落料 -> 外形倒角
  OP20  第一端面孔：点孔 -> 钻底孔 -> 孔口倒角 -> 刚攻
  OP30  第二端面孔：同上

约定：坐标系号取 spec.coord（默认 G54）= 毛坯左下角，零件角由宏/G52 定位；
Z0 = 成品顶面（OP10）/ 端面（OP20/30）。
每把刀封闭成一段：_post 统一套「开始 5 行 → 切削 → 结束 5 行」，结束段以
M00 无条件停收尾（2026-12-15 用户定：结束段用 M00，去掉 M01）。
注释一律用拼音，避免系统不认中文。
"""
import math
import re
import tools

# 刚性攻丝螺距表（粗牙）。F = S * P，S 固定 400。
# 原来 op_end() 把 F 写死 320，只对 M5 P0.8 成立；M4 会多走 14%，攻丝会乱牙。
PITCH = {4.0: 0.7, 5.0: 0.8, 6.0: 1.0, 8.0: 1.25, 10.0: 1.5, 16.0: 2.0}


def tap_feed(thread, s=400):
    return int(round(s * PITCH.get(float(thread), 0.8)))


def n(v, d=3):
    s = ("%." + str(d) + "f") % v
    if "." in s:
        s = s.rstrip("0")
        if s.endswith("."):
            s = s[:-1] + "."
    return s if s.endswith(".") else s


def _ascii(s):
    """程序正文必须纯 ASCII（FANUC 有些系统不认中文）。中文注释请在 spec 里写拼音。"""
    out = "".join(ch if ord(ch) < 128 else " " for ch in s)
    while "  " in out:
        out = out.replace("  ", " ")
    return out


def _mkapp(L_):
    def A(s):
        L_.append(_ascii(s))
    return A


def _skip_mark(key):
    """人工工步在程序里的留痕行。审计（chk_nc.audit_manual）靠它核对，别手改。

    文案压到 60 字符内：0i 屏宽 40 字符，原来 100 字符的写法在机床上一句换两行、
    现场看着乱，也容易被参数里的「注释最大字符数」截掉半句。
    """
    return "(=== REN GONG: %s GONG XU SHOU GONG, CHENG XU SHAN ===)" % key.upper()


# 段头里的 [K:xxx] 是工步代号：改人工时整段（到下一个 [K: 或程序尾）会被裁掉，
# 只留一行 REN GONG 留痕。给段头加标记，比在每个 if 里插 return 改动小得多。
_K_RE = None


def _strip_manual(code, board, face=None):
    """把设为人工的工步段整段裁掉，替换成一行 REN GONG 注释。

    段 = 带 [K:key] 的注释行起，到下一个 [K: 行或程序尾固定指令（M9/G28/M30/%）止。
    """
    global _K_RE
    import re
    if _K_RE is None:
        _K_RE = re.compile(r"\[K:([a-z0-9_]+)\]")
    tail = ("M9", "G91 G28", "G28 X0", "G28 Y0", "M30", "G52 X0", "%")
    lines = code.split("\n")
    out = []
    i = 0
    while i < len(lines):
        m = _K_RE.search(lines[i])
        if m and board.manual_hit(m.group(1), face):
            key = m.group(1)
            j = i + 1
            while j < len(lines) and not _K_RE.search(lines[j]) \
                    and not lines[j].strip().startswith(tail):
                j += 1
            # 先抬刀再留痕：被裁段的末行原来是 G0 Z50.，一起裁掉后必须补回来，
            # 否则下一段 G43 之前刀还停在工件里
            _last = [q for q in out if q.strip()]
            if not _last or _last[-1].strip() != "G0 Z50.":
                out.append("G0 Z50.")
            out.append(_skip_mark(key))
            while j < len(lines) and not lines[j].strip():
                j += 1
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)



def _wp(code):
    """G54 -> 5221、G55 -> 5241、G56 -> 5261…（工件坐标系偏置系统变量，每号 +20）。"""
    return 5221 + 20 * (int((code or "G54").strip().upper()[1:]) - 54)


def _origin(A, board, dx, dy, what):
    """坐标系头部：G54 = 现场对刀的装夹基准角，零件角 = G54 + (dx, dy)。

    what = 基准说明（毛坯左下角 / 端面左下角），写进注释给操机看。
    macro 模式（默认）：写目标号的偏置，程序内不出现 G52；
    g52 模式：老写法 G90 G5x + G52，尾部要 G52 X0 Y0 取消（见 _tail_offset）。
    """
    coord = (board.coord or "G54").strip().upper()
    mode = (getattr(board, "offset_via", "macro") or "macro").strip().lower()
    if mode == "direct":
        # 连板/分中件：G54 原点就是 X/Y 分中 + Z 顶零，无偏移、无宏、无 G52
        A("(%s X0 Y0 = X/Y FEN ZHONG, Z DING LING -- G54 ZHI JIE)" % coord)
        A("G90 %s" % coord)
        return
    b = _wp(coord)
    # 0 就写 0（别写成 0./0.），现场一眼能看出这一步有没有偏移
    px = n(dx, 2) if abs(dx) > 1e-9 else "0"
    py = n(dy, 2) if abs(dy) > 1e-9 else "0"
    if mode == "macro":
        A("(G54 X0 Y0 = %s  --  XIAN CHANG ZHI DUI G54)" % what)
        if abs(dx) > 1e-9 or abs(dy) > 1e-9:
            A("(%s = G54 + %s/%s,  CHENG XU ZI DONG JI SUAN,  BU YAO SHOU DUI %s)"
              % (coord, px, py, coord))
        else:
            A("(%s = G54 TONG YUAN DIAN,  CHENG XU FU ZHI,  BU YAO SHOU DUI %s)"
              % (coord, coord))
        A("#%d=#5221%s" % (b, ("+" + px) if abs(dx) > 1e-9 else ""))
        A("#%d=#5222%s" % (b + 1, ("+" + py) if abs(dy) > 1e-9 else ""))
        A("#%d=#5223" % (b + 2))
        A("G90 %s" % coord)
    else:
        A("(%s X0 Y0 = %s;  G52 X%s Y%s = LING JIAN ZUO XIA JIAO)"
          % (coord, what, px, py))
        A("G90 %s" % coord)
        if abs(dx) > 1e-9 or abs(dy) > 1e-9:
            A("G52 X%s Y%s" % (px, py))


def _tail_offset(A, board):
    """g52 模式才要取消局部偏置；macro 模式没 G52，什么都不出。"""
    mode = (getattr(board, "offset_via", "macro") or "macro").strip().lower()
    if mode == "g52":
        A("G52 X0. Y0.")


# 每把刀的封闭框架（2026-12-15 用户定，以后都按这个来）。
# 开始 5 行：回参考点 → 换刀 → 绝对坐标 → 主轴起转 → 刀长补偿到安全高度。
# 结束 5 行：抬刀 → 停主轴 → 停冷却 → 取消固定循环 → 程序停。
# 收尾就是 M00 无条件停，出厂程序不再有 M01（2026-12-15 用户定，去掉 M01）。
_FRAME_TAIL = ("G0 Z50.", "M05", "M09", "G80", "M00")
# 程序尾固定段：最后一把刀的结束段必须插在它们之前
_TAIL_FIXED = ("M9", "M09", "G91 G28", "G28 X0", "G28 Y0", "M30", "G52 X0", "%")
_TOOL_RE = re.compile(r"^T(\d+)\s*M6\b")
# 换刀行两种写法都认（老件源码是 Txx M6，出厂改成 M06 Txx）
_TOOL_ANY_RE = re.compile(r"^(?:T(\d+)\s*M6\b|M0?6\s*T(\d+)\b)")


def _tool_frame(code, board):
    """把每个「Txx M6 / Sxxx M3 / G43 Hxx Z50. M8」三行头换成封闭刀段框架。

    在 _post 里统一做（不在 40 个换刀点逐个改），且必须在 _strip_manual 之后：
    人工段裁掉后换刀链才准，结束段/开头段才不会落进被裁段里。
    """
    lines = code.split("\n")
    idx = [i for i, ln in enumerate(lines) if _TOOL_RE.match(ln.strip())]
    if not idx:
        return code
    coord = (board.coord or "G54").strip().upper()
    tail_start = len(lines)
    for i in range(idx[-1] + 1, len(lines)):
        if lines[i].strip().startswith(_TAIL_FIXED):
            tail_start = i
            break

    out = list(lines[:idx[0]])            # 程序头（含坐标系宏、首个段头注释）
    pending = []                         # 下一段的段头注释/空行
    for k, start in enumerate(idx):
        end = idx[k + 1] if k + 1 < len(idx) else tail_start
        body = list(lines[start:end])
        t = int(_TOOL_RE.match(lines[start].strip()).group(1))
        if pending:
            out.extend(pending)
            pending = []
        # 原三行：换刀 / 工艺转速 / G43 到 Z50 开冷却
        s_real, drop = None, 0
        for b in body[:3]:
            s = b.strip()
            if _TOOL_RE.match(s):
                drop += 1
            else:
                ms = re.match(r"^S(\d+)\s*M0?3\b", s)
                if ms:
                    s_real = int(ms.group(1))
                    drop += 1
                elif "G43" in s and "Z50." in s:
                    drop += 1
                else:
                    break
        body = body[drop:]
        # body 末尾挂着下一段的段头注释/空行 → 留到下一刀开头；
        # REN GONG 留痕是上一刀人工段的标记，不许搬走。
        while body and (not body[-1].strip() or
                        (body[-1].lstrip().startswith("(") and
                         "REN GONG" not in body[-1])):
            pending.insert(0, body.pop())

        out.append("G91 G28 Z0.")
        out.append("M06 T%d" % t)
        out.append("G90 G00 %s" % coord)
        # 每把刀只出一个工艺 S（专家 2026-12-24：不要先 S5000 再覆盖 —— 程序单
        # 只写工艺转速，程序里出现两条 S 会被判"程序单与程序不一致"，主轴也会先
        # 起转到 5000 再落回。无 s_real 时才用 5000 兜底。）
        out.append("S%d M03" % (s_real if s_real is not None else 5000))
        out.append("G90 G00 G43 Z70. H%d" % t)
        out.append("M8")
        out.extend(body)
        while out and not out[-1].strip():
            out.pop()
        # 原刀段末行多半已经是 G0 Z50.，别再重复写一行
        out.extend(_FRAME_TAIL[1:] if out and out[-1].strip() == "G0 Z50."
                   else _FRAME_TAIL)
    if pending:
        out.extend(pending)
    out.extend(lines[tail_start:])
    return "\n".join(out)


def _post(code, board):
    """程序出厂的统一后处理（必须放在 _strip_manual 之后）。

    四件事都是"全程序一致性 / 上机合法性"要求，散在各个 op 里改必然漏：
      ① 坐标系号：源码按 G54 写，按 spec.coord 换号（G55 = 另一夹具/另一台机）。
         注释里的 G54 一起换，否则现场看注释和程序对不上。
      ② 删掉行尾的 [K:xxx] 段标记：那是 _strip_manual 定位工步段用的内部记号，
         不是 FANUC 语法，留在成品里机床会当非法字符。
      ③ 注释压平成单层括号：FANUC 的圆括号注释不嵌套，外层遇到第一个 ')' 就闭合，
         后面的内容变成非法代码（如 (A (B) C) → 注释只到「(A (B)」，余下「C)」报警）。
      ④ 刀段框架：每把刀开始前 5 行（G91 G28 Z0. / M06 Txx / G90 G00 G5x /
         S<工艺转速> M03 / G90 G00 G43 Z70. Hxx + M8），执行完 5 行（G0 Z50. /
         M05 / M09 / G80 / M00）。结束段用 M00 无条件停，出厂程序不出 M01。
    """
    import re
    coord = (board.coord or "G54").strip().upper()
    if coord and coord != "G54":
        # macro 模式下注释里的 G54 是「现场对刀的基准号」，换成 G55 就变成
        # "G55 = G54 + 2.5" 说明反了 —— 整行保留；g52 模式下注释里的 G54
        # 是「本程序实际用的坐标系号」，必须跟着换，否则注释和程序对不上。
        macro = (getattr(board, "offset_via", "macro") or "macro").strip().lower() == "macro"
        lines = []
        for ln in code.split("\n"):
            if ln.lstrip().startswith("("):
                if not macro:
                    ln = re.sub(r"\bG54\b(?!\.)", coord, ln)
            else:
                ln = re.sub(r"\bG54\b(?!\.)", coord, ln)
            lines.append(ln)
        code = "\n".join(lines)

    # ② 段标记删除（连前面的空格一起删，否则行尾留两个空格）
    if "[K:" in code:
        code = re.sub(r"[ \t]*\[K:[a-z0-9_]+\]", "", code)

    # ③ 注释压平：只处理带括号的行（段头注释、指令后的行内注释）
    fixed = []
    for ln in code.split("\n"):
        s = ln.rstrip()
        i, j = s.find("("), s.rfind(")")
        if i >= 0 and j > i:
            inner = s[i + 1:j]
            if "(" in inner or ")" in inner:
                inner = inner.replace("(", "").replace(")", "")
                while "  " in inner:
                    inner = inner.replace("  ", " ")
                s = s[:i] + "(" + inner.strip() + ")" + s[j + 1:]
        fixed.append(s)
    code = "\n".join(fixed)

    # ④ 每把刀的封闭框架（必须在 _strip_manual 之后，人工裁段才已生效）
    code = _tool_frame(code, board)
    return code


def _stk(board):
    """单边余量；无毛坯按 2.5 估算。"""
    b = board.blank or (board.L + 5, board.W + 5, board.T + 2)
    return ((b[0] - board.L) / 2.0, (b[1] - board.W) / 2.0, (b[2] - board.T) / 2.0)


def _face_mill(L_, A, board, z_final=0.0, pull=0.0, key="face"):
    """面铣两刀往返，X 覆盖毛坯全长，Y 分 2 行。"""
    b = board.blank or (board.L + 5, board.W + 5, board.T + 2)
    x0 = -round((b[0] - board.L) / 2.0 + 11.5, 1)
    x1 = round(b[0] + 6.0, 1)
    ys = (round(b[1] * 0.25, 1), round(b[1] * 0.75, 1))
    A("(=== T%d  MIAN XI D50  CU XI Z%s  JING XI Z%s ===)  [K:%s]" % (tools.FACE, n(pull, 1), n(z_final, 1), key))
    A("T%d M6" % tools.FACE)
    A("S1800 M3")
    A("G43 H%d Z50. M8" % tools.FACE)
    for zz, tag in ((pull, "CU XI"), (z_final, "JING XI")):
        if abs(pull - z_final) < 1e-9 and tag == "JING XI":
            continue
        A("(--- %s Z%s ---)" % (tag, n(zz, 1)))
        for i, yy in enumerate(ys):
            A("G0 X%s Y%s" % (n(x1 if i % 2 == 0 else x0), n(yy)))
            A("G0 Z5.")
            A("G1 Z%s F300." % n(zz))
            A("G1 X%s F800." % n(x0 if i % 2 == 0 else x1))
            A("G0 Z5.")
        A("G0 Z50.")


def op05(board):
    """反面见光：只去掉毛坯单边余量的一半，做基准。"""
    stk = _stk(board)[2]
    if stk <= 0.05:
        return None
    if board.manual_hit("face_back"):
        return None          # 反面见光改人工：整支 O0005 不出，由加工单交代
    L_ = []
    A = _mkapp(L_)
    A("%")
    A("O0005 (%s  FAN MIAN JIAN GUANG / OP05)" % board.name)
    A("(MAO PI %s X %s X %s   %s)" % (n(board.blank[0], 1), n(board.blank[1], 1),
                                     n(board.blank[2], 1), board.material))
    A("(PING KOU JIA,  QU %s,  Z0 = CHENG PIN MIAN)" % n(stk, 1))
    A("(Z0 = CHENG PIN MIAN)")
    A("")
    A("G17 G21 G40 G49 G80 G90")
    A("G91 G28 Z0.")
    _origin(A, board, 0.0, 0.0, "MAO PI ZUO XIA JIAO")
    A("")
    _face_mill(L_, A, board, z_final=0.0, pull=round(stk / 2.0, 1) or stk, key="face_back")
    A("")
    A("M9")
    A("G91 G28 Z0.")
    A("G28 X0. Y0.")
    A("M30")
    A("%")
    return "\n".join(L_) + "\n"



def op10(board, prog="O0010"):
    L, W, T, C = board.L, board.W, board.T, board.corner
    stk = _stk(board)
    z_thru = -(T + board.flange)
    dia = board.deburr

    cb = board.pockets
    sl = board.slots
    sl_w = sl[0].width if sl else 0.0
    cb_w = cb[0].width if cb else 0.0

    cb_orbit = None                  # 无等径平底刀时的圆沉窝插补参数 (刀径, 轨迹半径)
    tb_cb = None
    if cb:
        try:
            tb_cb = tools.flat(cb_w, fine=False)
        except KeyError:
            # 沉窝直径不在平底刀表（如 Φ11）：全部是圆沉窝时改用不大于孔径的最大平底刀
            # 圈铣（G3 整圆插补）；刀心半径 = 沉窝半径 - 刀半径。非圆沉窝不支持。
            if all(p.half <= 1e-9 for p in cb):
                cands = sorted(d for d in tools.FLAT if d < cb_w - 1e-6)
                if cands:
                    d_cut = cands[-1]
                    cb_orbit = (d_cut, cb[0].r - d_cut / 2.0)
                    tb_cb = tools.flat(d_cut, fine=False)
            if tb_cb is None:
                raise
    cb_tool_d = cb_orbit[0] if cb_orbit else cb_w
    # half=0 的槽其实是圆孔（沉孔底下的通孔），用钻头钻，不能按长槽铣
    sl_mill = [x for x in sl if x.half > 1e-9]
    sl_w = sl_mill[0].width if sl_mill else 0.0
    tb_sl = tools.flat(sl_w - 1.5, fine=True) if sl_mill else None
    d_sl = sl_w - 1.5
    off = (sl_w - d_sl) / 2.0                     # 槽刀心相对轮廓的让量
    tb_drill = tools.drill(sl[0].width) if sl else None   # 圆槽也要钻，不能按 sl_mill 取

    L_ = []
    A = _mkapp(L_)
    R_ = []                      # 铰孔段：必须排在侧面 M5 之后，单独出程序
    A2 = _mkapp(R_)
    A("%")
    A("%s (%s  ZHENG MIAN / OP10)" % (prog, board.name))
    A("(PLATE %s X %s X %s   %s   QTY %d)"
      % (n(L, 1), n(W, 1), n(T, 1), board.material, 1))
    A("(MAO PI %s X %s X %s,  PING KOU + DIAN TIE)"
      % (n(board.blank[0], 1), n(board.blank[1], 1), n(board.blank[2], 1)))
    A("(Z0 = CHENG PIN DING MIAN;  DI MIAN Z%s)" % n(-T, 1))
    A("(ZONG HOU %s = MAO PI %s - 2 X %s)" % (n(T, 1), n(board.blank[2], 1), n(stk[2], 1)))
    A("")
    A("G17 G21 G40 G49 G80 G90")
    A("G91 G28 Z0.")
    _origin(A, board, stk[0], stk[1], "MAO PI ZUO XIA JIAO")
    A("")

    # ---------------- 面铣（粗留 0.5 再精到 0）
    _face_mill(L_, A, board, z_final=0.0, pull=round(min(0.5, stk[2] / 2.0), 1) or 0.5)

    # ---------------- 顶面圆孔：点孔 -> 钻通 -> 孔口倒角 -> 攻丝
    if board.holes:
        z_dr = -(T + board.flange)

        # 按（半径, 螺纹）分组：不同直径不能共用一把刀、也不能共用一个 Z。
        # C05-002 是 12xΦ5.50 光孔 + 5xΦ4.20 攻丝底孔，混批会让 Φ4.20 被 Φ5.50 一起钻掉。
        grp = {}
        for h in board.holes:
            grp.setdefault((round(h.drill_dia, 3), round(h.thread, 2), round(h.ream, 3)),
                           []).append(h)
        order = sorted(grp.items(), key=lambda kv: (kv[0][1] > 0, -kv[0][0]))

        # 中心钻一把刀把全部孔口点完（含不同直径），不按组重复装刀
        A("")
        A("(=== T%d  ZHONG XIN ZUAN  DING MIAN KONG KOU  %d CHU ===)  [K:spot]"
          % (tools.SPOT, len(board.holes)))
        A("T%d M6" % tools.SPOT)
        A("S3000 M3")
        A("G43 H%d Z50. M8" % tools.SPOT)
        for h in board.holes:
            A("G0 X%s Y%s" % (n(h.cx), n(h.cy)))
            A("G0 Z3.")
            A("G1 Z-2. F120.")
            A("G0 Z3.")
        A("G0 Z50.")

        for (d0, _thr0, _rm0), hs in order:
            tb_hd = tools.drill(d0)
            # G83 的 Z 是「钻尖到达位置」：通孔要钻到刀尖低于板底，圆柱段才真正破口。
            # 118° 钻头尖长 = r / tan(59°) ≈ 0.601*r；旧写法 Z=-(T+flange) 只把圆柱底
            # 放在板底，钻尖还在板内（Φ14 差 4.2mm）→ 留下锥形余料。
            _tip = (d0 / 2.0) / math.tan(math.radians(59.0))
            A("")
            # 钻孔段代号按「有无铰/螺纹」分流，人工时可以只放掉某一类
            if hs[0].ream > 0:
                _dk = "drill_h7"
            elif hs[0].thread > 0:
                _dk = "drill_m%d" % int(round(hs[0].thread))
            else:
                _dk = "drill_plain"
            A("(=== T%d  ZT%g  ZUAN D%g TONG  %d CHU  (DING MIAN) ===)  [K:%s]"
              % (tb_hd, d0, d0, len(hs), _dk))
            A("T%d M6" % tb_hd)
            A("S3000 M3")
            A("G43 H%d Z50. M8" % tb_hd)
            A("G0 X%s Y%s" % (n(hs[0].cx), n(hs[0].cy)))
            A("G99 G83 Z%s R2. Q3. F220." % n(z_dr - _tip))
            for h in hs[1:]:
                A("X%s Y%s" % (n(h.cx), n(h.cy)))
            A("G80")
            A("G0 Z50.")

            if hs[0].ream > 0:
                re_d = round(hs[0].dia, 2)
                tb_re = tools.reamer(re_d)
                A("")
                A("(=== D%g H7 LIU %s GONG JIAO:  JIAN O0050.nc  (BI XU ZAI CE MIAN KONG ZHI HOU) ===)  [K:ream]"
                  % (re_d, n((re_d - d0) / 2.0, 2)))
                A2("")
                A2("(=== T%d  JIAO DAO D%g  H7  %d CHU  (DI KONG %s -> %s) ===)  [K:ream]"
                   % (tb_re, re_d, len(hs), n(d0, 2), n(re_d, 2)))
                A2("(JIAO KONG: DI ZHUAN SU, JIN GEI JIN CHU, G85 GANG XING JIAO)")
                A2("(XIAN KUAI: SHUN XU BI XU SHI OP10 -> OP20/30/40 -> BEN XU;")
                A2(" CE MIAN M5 ZUAN CHUAN D%g KONG BI DE MAO CI,  ZAI CI JU ZHONG QIE DIAO)" % re_d)
                A2("T%d M6" % tb_re)
                A2("S300 M3")
                A2("G43 H%d Z50. M8" % tb_re)
                A2("G0 X%s Y%s" % (n(hs[0].cx), n(hs[0].cy)))
                A2("G99 G85 Z%s R3. F80." % n(z_dr))
                for h in hs[1:]:
                    A2("X%s Y%s" % (n(h.cx), n(h.cy)))
                A2("G80")
                A2("G0 Z50.")
                A2("(JIAO HOU: D%g TONG GUI QUAN CHANG GUO, ZHI GUI JIN BU GUO 2 YA)" % re_d)

            _chams = [(getattr(h, "cham", 0.0) or dia) for h in hs]
            if dia > 0 or any(c > 0 for c in _chams):
                A("")
                _ck = ("cham_h7" if hs[0].ream > 0 else
                       "cham_m%d" % int(round(hs[0].thread)) if hs[0].thread > 0
                       else "cham_plain")
                A("(=== T%d  D8 DAO JIAO DAO  KONG KOU C%s  (Z%s) ===)  [K:%s]"
                  % (tools.CHAMFER, n(max(_chams), 1), n(-max(_chams), 2), _ck))
                A("T%d M6" % tools.CHAMFER)
                A("S7500 M3")
                A("G43 H%d Z50. M8" % tools.CHAMFER)
                for h, dch in zip(hs, _chams):
                    # 刀心必须绕孔心走 (r - C) 的圆：刀缘在 Z-C 处正好切到孔口。
                    # 老写法「起点=孔心 + I0 J(r)」走的是偏心整圆，会切歪孔口（2026-12-14 修）。
                    # dch：该孔口倒角（Hole.cham 单独指定，否则用统一 dia）
                    rc = h.r - dch
                    A("G0 X%s Y%s" % (n(h.cx - rc), n(h.cy)))
                    A("G0 Z3.")
                    A("G1 Z%s F150." % n(-dch, 2))
                    A("G3 X%s Y%s I%s J0. F400." % (n(h.cx - rc), n(h.cy), n(rc)))
                    A("G0 Z3.")
                A("G0 Z50.")

            thr = hs[0].thread
            if thr > 0:
                tb_tp = tools.tap(thr)
                p = PITCH.get(float(thr), 0.8)                # 粗牙螺距
                f_ = tap_feed(thr)
                A("")
                A("(=== T%d  M%g X %s  GANG XING GONG SI  TONG  (M29) ===)  [K:tap_m%d]"
                  % (tb_tp, thr, n(p, 1), int(round(thr))))
                A("T%d M6" % tb_tp)
                A("S400 M3")
                A("G43 H%d Z50. M8" % tb_tp)
                A("M29 S400")
                A("G0 X%s Y%s" % (n(hs[0].cx), n(hs[0].cy)))
                A("G99 G84 Z%s R3. F%d." % (n(-(T + 2.0)), f_))
                for h in hs[1:]:
                    A("X%s Y%s" % (n(h.cx), n(h.cy)))
                A("G80")
                A("G0 Z50.")

    # ---------------- 沉窝
    if cb:
        depth = cb[0].depth
        z1 = -round(depth * 0.53, 1)
        A("")
        A("(=== T%d  D%g PING DI XI DAO  XI %d X CHEN WO %s X %s  S%s ===)  [K:seat]"
          % (tb_cb, cb_tool_d, len(cb), n(cb[0].length, 1), n(cb_w, 1), n(depth, 2)))
        A("(DAO XIN ZOU ZHONG XIN XIAN,  FEN 2 DAO: %s / %s)" % (n(z1, 1), n(-depth, 2)))
        A("T%d M6" % tb_cb)
        A("S6500 M3")
        A("G43 H%d Z50. M8" % tb_cb)
        for p in cb:
            A("(--- CHEN WO X%s Y%s ---)" % (n(p.cx), n(p.cy)))
            if p.half <= 1e-9 and cb_orbit:
                # 圆沉窝但没有等径平底刀（如 Φ11 用 D10 圈铣）：刀心走半径 rc 整圆插补
                dc, rc = cb_orbit
                A("(YUAN CHEN KONG D%g: D%g XI DAO QUAN XI, DAO XIN BAN JING %s)" % (cb_w, dc, n(rc, 2)))
                A("G0 X%s Y%s" % (n(p.cx + rc), n(p.cy)))
                A("G0 Z3.")
                A("G1 Z%s F80." % n(z1, 1))
                A("G3 X%s Y%s I%s J0. F400." % (n(p.cx + rc), n(p.cy), n(-rc)))
                A("G1 Z%s F80." % n(-depth, 2))
                A("G3 X%s Y%s I%s J0. F350." % (n(p.cx + rc), n(p.cy), n(-rc)))
                A("G0 Z5.")
            elif p.half <= 1e-9:
                # 圆沉孔：刀径 = 孔径，中心分两刀下到底
                A("(YUAN CHEN KONG D%g, DAO JING = KONG JING, ZHONG XIN XIA DAO)" % cb_w)
                A("G0 X%s Y%s" % (n(p.cx), n(p.cy)))
                A("G0 Z3.")
                A("G1 Z%s F80." % n(z1, 1))
                A("G0 Z3.")
                A("G1 Z%s F80." % n(-depth, 2))
                A("G0 Z5.")
            else:
                A("G0 X%s Y%s" % (n(p.cx - p.half), n(p.cy)))
                A("G0 Z3.")
                A("G1 Z%s F80." % n(z1, 1))
                A("G1 X%s F400." % n(p.cx + p.half))
                A("G0 Z3.")
                A("G0 X%s Y%s" % (n(p.cx - p.half), n(p.cy)))
                A("G0 Z%s" % n(z1 + 0.4, 1))
                A("G1 Z%s F80." % n(-depth, 2))
                A("G1 X%s F350." % n(p.cx + p.half))
                A("G1 X%s F600." % n(p.cx - p.half))
                A("G0 Z5.")
        A("G0 Z50.")

    # ---------------- 钻贯穿孔（槽两端圆心）
    if sl:
        pt = []
        for s in sl:
            if s.half <= 1e-9:
                pt.append((s.cx, s.cy))
            else:
                pt.append((s.cx - s.half, s.cy))
                pt.append((s.cx + s.half, s.cy))
        A("")
        A("(=== T%d  ZUAN D%g  TONG  %d CHU  (YUAN KONG: YI DIAN) ===)  [K:seat_drill]"
          % (tb_drill, sl[0].width, len(pt)))
        A("T%d M6" % tb_drill)
        A("S3000 M3")
        A("G43 H%d Z50. M8" % tb_drill)
        A("G0 X%s Y%s" % (n(pt[0][0]), n(pt[0][1])))
        # 钻头尖长（118°）：圆形槽/长槽端点的钻孔深度同样要含钻尖
        _stip = max((s.r for s in sl), default=0.0) / math.tan(math.radians(59.0))
        A("G99 G83 Z%s R2. Q3. F220." % n(z_thru - _stip))
        for px, py in pt[1:]:
            A("X%s Y%s" % (n(px), n(py)))
        A("G80")
        A("G0 Z50.")

    # ---------------- 铣槽（框形走刀，G3 两端半圆）
    if sl_mill:
        A("")
        A("(=== T%d  D%g PING DI XI DAO  XI %d X CAO %s X %s TONG ===)  [K:slot]"
          % (tb_sl, d_sl, len(sl_mill), n(sl_mill[0].length, 1), n(sl_w, 1)))
        A("(DAO XIN BAN JING %s:  X = CX +- %s,  Y = CY +- %s)"
          % (n(off, 2), n(sl_mill[0].half, 2), n(off, 2)))
        A("T%d M6" % tb_sl)
        A("S8000 M3")
        A("G43 H%d Z50. M8" % tb_sl)
        for s in sl_mill:
            A("(--- CAO X%s Y%s ---)" % (n(s.cx), n(s.cy)))
            A("G0 X%s Y%s" % (n(s.cx - s.half), n(s.cy)))
            A("G0 Z3.")
            A("G1 Z%s F120." % n(z_thru))
            A("G1 X%s Y%s F400." % (n(s.cx - s.half), n(s.cy - off)))
            A("G1 X%s Y%s F500." % (n(s.cx + s.half), n(s.cy - off)))
            A("G3 X%s Y%s I0. J%s F500." % (n(s.cx + s.half), n(s.cy + off), n(off)))
            A("G1 X%s Y%s F500." % (n(s.cx - s.half), n(s.cy + off)))
            A("G3 X%s Y%s I0. J%s F500." % (n(s.cx - s.half), n(s.cy - off), n(-off)))
            A("G1 X%s Y%s F400." % (n(s.cx - s.half), n(s.cy)))
            A("G0 Z5.")
        A("G0 Z50.")

    # ---------------- 沉窝口倒角（刀心沿轮廓，Z-deburr 处有效半径=deburr）
    if cb and dia > 0:
        A("")
        A("(=== T%d  D8 DAO JIAO DAO 90DU  CHEN WO KOU C%s ===)  [K:seat_cham]" % (tools.CHAMFER, n(dia, 1)))
        A("(Z%s = ZHUI REN YOU XIAO BAN JING %s,  DAO XIN ZOU LUN KUO)" % (n(-dia, 1), n(dia, 1)))
        A("T%d M6" % tools.CHAMFER)
        A("S7500 M3")
        A("G43 H%d Z50. M8" % tools.CHAMFER)
        for p in cb:
            A("(--- CHEN WO KOU X%s Y%s ---)" % (n(p.cx), n(p.cy)))
            A("G0 X%s Y%s" % (n(p.cx - p.half), n(p.cy - p.r)))
            A("G0 Z3.")
            A("G1 Z%s F200." % n(-dia, 2))
            A("G1 X%s F500." % n(p.cx + p.half))
            A("G3 X%s Y%s I0. J%s F500." % (n(p.cx + p.half), n(p.cy + p.r), n(p.r)))
            A("G1 X%s F500." % n(p.cx - p.half))
            A("G3 X%s Y%s I0. J%s F500." % (n(p.cx - p.half), n(p.cy - p.r), n(-p.r)))
            A("G1 X%s Y%s F400." % (n(p.cx - p.half), n(p.cy)))
            A("G0 Z5.")
        A("G0 Z50.")

    # ---------------- 外形
    # 轮廓统一走 geom.outer_loop：矩形/四角 C 倒角时返回 8 段直线（与原硬编码等价），
    # 给了 board.profile 时返回异形轮廓（直线 + 圆弧）。圆弧用 G2/G3 + I/J（圆心相对起点）。
    from geom import outer_loop
    osegs = outer_loop(L, W, C, board.profile)

    # R2 一类的阴角圆角：外轮廓凹弧半径 < 刀半径时，G42 无法偏置（FANUC 会报刀补过切），
    # 实走会切出刀半径大小的圆角。改成走两条边的延长交点（直角），G42 在 90° 直角处的
    # 刀缘包络恰好是 R(√2·r刀 − r刀) = R2.07（r刀=5），与图纸 R2 只差 0.07，可接受。
    if board.profile:
        out2 = []
        n_ = len(osegs)
        small = []
        for i, g in enumerate(osegs):
            if g[0] == 'A' and g[2] <= 2.5:
                pg, ng = osegs[i - 1], osegs[(i + 1) % n_]
                c = None
                if pg[0] == 'L' and ng[0] == 'L':
                    (ax_, ay_), (bx_, by_) = pg[1], pg[2]
                    (cx_, cy_), (dx_, dy_) = ng[1], ng[2]
                    if abs(ay_ - by_) < 1e-9 and abs(cx_ - dx_) < 1e-9:
                        c = (cx_, ay_)                     # 前段水平 + 后段竖直
                    elif abs(ax_ - bx_) < 1e-9 and abs(cy_ - dy_) < 1e-9:
                        c = (ax_, cy_)                     # 前段竖直 + 后段水平
                if c:
                    small.append((g[2], c))
                    out2.append(('L', g[3], c))
                    out2.append(('L', c, g[4]))
                    continue
            out2.append(g)
        osegs = out2
    else:
        small = []

    sx, sy = (osegs[0][1] if osegs[0][0] == 'L' else osegs[0][3])

    def _cut(feed):
        for g in osegs:
            if g[0] == 'L':
                A("G1 X%s Y%s" % (n(g[2][0]), n(g[2][1])))
            else:
                _, CC, RR, aa, bb, ccw = g
                A("%s X%s Y%s I%s J%s" % ("G3" if ccw else "G2",
                                          n(bb[0]), n(bb[1]), n(CC[0] - aa[0]), n(CC[1] - aa[1])))

    if small:
        A("")
        for rr, cp in small:
            A("(ZHU YI: R%g YIN JIAO AN ZHI JIAO ZOU,  D10 DAO YUAN BAO LUO = R%g)"
              % (rr, round(5.0 * (1.41421356 - 1.0), 2)))
            A("(JIAO DIAN X%s Y%s;  RUO XU YAN GE R%g,  YONG D3 QING JIAO)" % (n(cp[0]), n(cp[1]), rr))

    tb_c, tb_f = tools.flat(10, False), tools.flat(10, True)
    off_c, off_f = 5.0 + 0.2, 5.0                 # D10 粗 5.2 / 精 5.0

    A("")
    A("(=== T%d  CU XI WAI XING  LIU 0.2  (DAO BU D%d = %s) ===)  [K:mill_rough]"
      % (tb_c, tb_c, n(off_c, 1)))
    A("T%d M6" % tb_c)
    A("S6500 M3")
    A("G43 H%d Z50. M8" % tb_c)
    nlayer = 3
    for k in range(1, nlayer + 1):
        zz = (z_thru if k == nlayer else -round(T * 0.36 * k, 1))
        A("(--- CENG Z%s ---)" % n(zz))
        A("G0 X%s Y%s" % (n(sx - 20.0), n(sy)))
        A("G0 Z5.")
        A("G1 Z%s F400." % n(zz))
        A("G1 G42 D%d X%s Y%s F700." % (tb_c, n(sx), n(sy)))
        _cut(700.)
        A("G1 G40 X%s Y%s" % (n(sx - 20.0), n(sy - 20.0)))
        A("G0 Z5.")
    A("G0 Z50.")

    t_chg = tb_c if board.same_tool else tb_f
    A("")
    A("(=== %s  JING XI WAI XING %s X %s  C%s  (DAO BU D%d = %s) ===)  [K:mill_finish]"
      % ("T%d TONG DAO" % t_chg if board.same_tool else "T%d HUAN DAO" % t_chg,
         n(L, 1), n(W, 1), n(C, 1), tb_f, n(off_f, 1)))
    A("T%d M6" % t_chg)
    A("S8000 M3")
    A("G43 H%d Z50. M8" % t_chg)
    A("G0 X%s Y%s" % (n(sx - 20.0), n(sy)))
    A("G0 Z5.")
    A("G1 Z%s F400." % n(z_thru))
    A("G1 G42 D%d X%s Y%s F500." % (tb_f, n(sx), n(sy)))
    _cut(500.)
    A("G1 G40 X%s Y%s" % (n(sx - 20.0), n(sy - 20.0)))
    A("G0 Z5.")
    A("G0 Z50.")

    if dia > 0:
        A("")
        A("(=== T%d  D8 DAO JIAO DAO  WAI XING DING BIAN C%s ===)  [K:edge_cham]" % (tools.CHAMFER, n(dia, 1)))
        A("T%d M6" % tools.CHAMFER)
        A("S7500 M3")
        A("G43 H%d Z50. M8" % tools.CHAMFER)
        A("G0 X%s Y%s" % (n(sx - 12.0), n(sy)))
        A("G0 Z5.")
        A("G1 Z%s F300." % n(-dia, 2))
        A("G1 X%s Y%s F700." % (n(sx), n(sy)))
        _cut(700.)
        A("G1 X%s Y%s" % (n(sx - 12.0), n(sy - 3.0)))
        A("G0 Z5.")
        A("G0 Z50.")

    A("")
    _tail_offset(A, board)
    A("M9")
    A("G91 G28 Z0.")
    A("G28 X0. Y0.")
    A("M30")
    A("%")
    return "\n".join(L_) + "\n", "\n".join(R_)



def op_end(board, face, prog, tag, note):
    """侧面孔：立装，G54 原点 = 该端面左下角，Z0 = 端面。
    孔位一律用 X = 面上的第一坐标，Y = 零件 Z 坐标。
      L/R 面：端面 W x T，第一坐标是零件 Y
      F/B 面：端面 L x T，第一坐标是零件 X
    """
    hs = [h for h in board.side_holes if h.face == face]
    if not hs:
        return None
    r = hs[0].r
    depth = hs[0].depth
    tap_d = hs[0].thread_depth
    fw = board.W if face in ("L", "R") else board.L
    tb_spot, tb_dr = tools.SPOT, tools.drill(round(2 * r, 2))
    tr = hs[0].thread or 5.0          # 螺纹规格（spec 未标按 M5，兼容旧件）
    tb_tap = tools.tap(tr)

    L_ = []
    A = _mkapp(L_)
    A("%")
    A("%s (%s  %s  FACE %s  %d X M%g-6H)" % (prog, board.name, tag, face, len(hs), tr))
    A("(LI ZHUANG: DUAN MIAN %s X %s CHAO SHANG,  GAO %s,  JIAO TIE KAO PING)"
      % (n(fw, 1), n(board.T, 1),
         n(board.L if face in ("L", "R") else board.W, 1)))
    A("(KONG WEI: %s)   %s"
      % ("  /  ".join("X%s. Y%s." % (n(h.y), n(h.z)) for h in hs), note))
    A("(DI KONG D%g: YUAN ZHU SHEN %s + ZUAN JIAN %s = ZONG %s)"
      % (2 * r, n(depth, 2), n(hs[0].axis_len - depth, 2), n(hs[0].axis_len, 2)))
    A("(Z0 = DUAN MIAN)")
    A("")
    A("G17 G21 G40 G49 G80 G90")
    A("G91 G28 Z0.")
    _origin(A, board, 0.0, 0.0, "DUAN MIAN %s X %s ZUO XIA JIAO"
            % (n(fw, 1), n(board.T, 1)))
    A("")

    A("(=== T%d  ZHONG XIN ZUAN  D6  Z-2.0 ===)  [K:side_spot]" % tb_spot)
    A("T%d M6" % tb_spot)
    A("S3000 M3")
    A("G43 H%d Z50. M8" % tb_spot)
    for h in hs:
        A("G0 X%s Y%s" % (n(h.y), n(h.z)))
        A("G0 Z3.")
        A("G1 Z-2.0 F120.")
        A("G0 Z3.")
    A("G0 Z50.")

    A("")
    A("(=== T%d  ZT%g  ZUAN D%g  ZONG SHEN %s  ===)  [K:side_drill]" % (tb_dr, 2 * r, 2 * r, n(hs[0].axis_len, 1)))
    A("T%d M6" % tb_dr)
    A("S3500 M3")
    A("G43 H%d Z50. M8" % tb_dr)
    A("G0 X%s Y%s" % (n(hs[0].y), n(hs[0].z)))
    # G83 的 Z 是「钻尖到达位置」，所以下钻 axis_len（圆柱段 + 钻尖），不是 depth
    A("G99 G83 Z%s R2. Q3. F200." % n(-hs[0].axis_len))
    for h in hs[1:]:
        A("X%s Y%s" % (n(h.y), n(h.z)))
    A("G80")
    A("G0 Z50.")

    if board.deburr > 0:
        A("")
        A("(=== T%d  KONG KOU DAO JIAO  C%s  (Z%s) ===)  [K:side_cham]"
          % (tools.CHAMFER, n(board.deburr, 1), n(-board.deburr, 2)))
        A("T%d M6" % tools.CHAMFER)
        A("S7500 M3")
        A("G43 H%d Z50. M8" % tools.CHAMFER)
        rc = r - board.deburr
        for h in hs:
            A("G0 X%s Y%s" % (n(h.y - rc), n(h.z)))
            A("G0 Z3.")
            A("G1 Z%s F150." % n(-board.deburr, 2))
            A("G3 X%s Y%s I%s J0. F400." % (n(h.y - rc), n(h.z), n(rc)))
            A("G0 Z3.")
        A("G0 Z50.")

    A("")
    A("(=== T%d  M%g X %.1f  GANG XING GONG SI  SHEN %s  (M29) ===)  [K:side_tap]"
      % (tb_tap, tr, PITCH.get(float(tr), 0.8), n(tap_d, 1)))
    A("T%d M6" % tb_tap)
    A("S400 M3")
    A("G43 H%d Z50. M8" % tb_tap)
    A("M29 S400")
    A("G0 X%s Y%s" % (n(hs[0].y), n(hs[0].z)))
    A("G99 G84 Z%s R3. F%d." % (n(-tap_d), tap_feed(tr)))
    for h in hs[1:]:
        A("X%s Y%s" % (n(h.y), n(h.z)))
    A("G80")
    A("G0 Z50.")
    A("")
    A("M9")
    A("G91 G28 Z0.")
    A("G28 X0. Y0.")
    A("M30")
    A("%")
    return "\n".join(L_) + "\n"



def gen(board):
    if board.tabled:                       # 复合件：工序排布全在 spec.jobs 里
        return gen_table(board)
    if board.stepped:                      # 阶梯件走独立骨架，别改等厚板的分支
        return gen_step(board)             # gen_step 内部已过 _post，别重复后处理
    tools.configure(board)                 # 按本单配置刀库（表外规格自动临时分配刀位）
    out = {}
    o5 = op05(board)
    if o5:
        out["O0005.nc"] = o5
    o10, ream = op10(board)
    o10 = _strip_manual(o10, board)
    ream = _strip_manual(ream, board)      # 铰孔段在 A2 里，同样要裁
    out["O0010.nc"] = o10
    faces = [f for f in ("L", "R", "F", "B") if any(h.face == f for h in board.side_holes)]
    idx = 0
    for f in faces:
        prog = "O%04d" % (20 + 10 * idx)
        tag = "OP%d" % (20 + 10 * idx)
        note = "(DI 1 DUAN)" if idx == 0 else "(DI 2 DUAN, FAN ZHUAN 180)"
        code = op_end(board, f, prog, tag, note)
        if code:
            code = _strip_manual(code, board, face=f)
        if code:
            out[prog + ".nc"] = code
        idx += 1

    # 铰孔单独成程序，排在所有侧面孔之后（穿壁毛刺要靠铰刀切掉）
    if ream.strip() and "G85" in ream:        # 铰孔改人工时整段被裁，不留空程序
        head = []
        Ah = _mkapp(head)
        Ah("%")
        Ah("O0050 (%s  JIAO D%g H7  /  BI XU ZUI HOU ZUO)" % (board.name, board.holes[0].dia
                                                          if board.holes else 0))
        Ah("(PING FANG: LING JIAN YI LUO LIAO,  G54 X0 Y0 = LING JIAN ZUO XIA JIAO)")
        Ah("(Z0 = CHENG PIN DING MIAN;  KONG WEI YONG LING JIAN ZUO BIAO)")
        Ah("G17 G21 G40 G49 G80 G90")
        Ah("G91 G28 Z0.")
        Ah("G90 G54")
        out["O0050.nc"] = "\n".join(head) + "\n" + ream + "\nM9\nG91 G28 Z0.\nG28 X0. Y0.\nM30\n%\n"
    return {k: _post(v, board) for k, v in out.items()}


# ======================================================================
# 表驱动工序（复合件，2026-12-15 新增）
#
# 关键：这里只把 spec.jobs 拼成「源码形态」的 NC —— 和 op10 完全相同的
#   (=== ... ===)  [K:key]  段头 / Txx M6 / Sxxx M3 / G43 Hxx Z50. M8 三行头
#   / 正文 / G0 Z50. 段尾 / 程序尾 M9 G28 M30 %
# 然后照样过 _strip_manual → _post。于是人工裁段、坐标系换号、段标记清除、
# 注释压平、刀段框架（结束 M00、无 M01、宏偏置）全部自动生效，不需要为新件
# 单独复制一套出厂规则。新增复合件只写 spec，不改这里。
# ======================================================================
def gen_table(board):
    out = {}
    for job in board.jobs:
        L_ = []
        A = _mkapp(L_)
        A("%")
        A("%s (%s  %s)" % (job.prog, board.name, job.tag_en or job.title))
        A("(LING JIAN %s X %s X %s   %s)"
          % (n(board.L, 1), n(board.W, 1), n(board.T, 1), board.material))
        if board.blank:
            A("(MAO PI %s X %s X %s)"
              % (n(board.blank[0], 1), n(board.blank[1], 1), n(board.blank[2], 1)))
        A("(ZHUANG JIA: %s)" % (job.tag_en or job.title))
        if job.z0_en:
            A("(Z0: %s)" % job.z0_en)
        A("")
        A("G17 G21 G40 G49 G80 G90")
        A("G91 G28 Z0.")
        _origin(A, board, job.offset[0], job.offset[1],
                "MAO PI ZUO XIA JIAO / " + (job.tag_en or ""))
        A("")
        for op in job.ops:
            A("")
            A("(=== T%d  %s ===)  [K:%s]"
              % (op.tool, op.tag_en or op.key, op.key))
            A("T%d M6" % op.tool)
            A("S%d M3" % op.s)
            A("G43 H%d Z50. M8" % op.tool)
            for ln in op.lines:
                A(ln)
            A("G0 Z50.")
        A("")
        A("M9")
        _tail_offset(A, board)
        A("G91 G28 Z0.")
        A("G28 X0. Y0.")
        A("M30")
        A("%")
        code = "\n".join(L_) + "\n"
        code = _strip_manual(code, board)
        out[job.prog + ".nc"] = _post(code, board)
    return out


def main():
    import sys
    import os
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    if len(sys.argv) < 3:
        print("用法：python3 mk_nc.py <spec文件> <输出目录>")
        sys.exit(1)
    ms = importlib.util.spec_from_file_location("pspec", sys.argv[1])
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    outdir = sys.argv[2]
    os.makedirs(outdir, exist_ok=True)
    for k, v in gen(mod.SPEC).items():
        with open(os.path.join(outdir, k), "w", encoding="ascii") as fh:
            fh.write(v)
        print("%-10s %5d 行" % (k, v.count("\n")))




# ======================================================================
# 阶梯件（凸台 + 台阶面）：TMC2400-A02-006 惰轮固定板
#
# 与等厚板 op10 的区别（分开写，别把两套逻辑揉在一起改坏老件）：
#   * 顶面只有凸台区到 T，其余降到 step_z
#   * 外形分两级：Z > step_z 走凸台轮廓，Z < step_z 走底板轮廓
#   * 槽从台阶面下刀（不是从顶面）
#   * 台阶区要"粗往复 + 沿凸台轮廓环切"，因为凸台四角有 C，方向往复会啃到凸台
# ======================================================================
def _shift_loop(segs, dx, dy):
    out = []
    for g in segs:
        if g[0] == 'L':
            out.append(('L', (g[1][0] + dx, g[1][1] + dy), (g[2][0] + dx, g[2][1] + dy)))
        else:
            _, CC, RR, aa, bb, ccw = g
            out.append(('A', (CC[0] + dx, CC[1] + dy), RR,
                        (aa[0] + dx, aa[1] + dy), (bb[0] + dx, bb[1] + dy), ccw))
    return out


def _emit_loop(A, segs, feed):
    """沿闭合轮廓走一圈（起点已在轮廓上）。"""
    for g in segs:
        if g[0] == 'L':
            A("G1 X%s Y%s F%d." % (n(g[2][0]), n(g[2][1]), feed))
        else:
            _, CC, RR, aa, bb, ccw = g
            A("%s X%s Y%s I%s J%s F%d." % ("G3" if ccw else "G2", n(bb[0]), n(bb[1]),
                                           n(CC[0] - aa[0]), n(CC[1] - aa[1]), feed))


def op10_step(board, prog="O0010"):
    """阶梯件 OP10：面铣 → 台阶粗/精 → 凸台外形 → 槽 → M8 钻攻 → 凸台顶边倒角。"""
    import math
    from geom import outer_loop, stadium
    L, W, T, C = board.L, board.W, board.T, board.corner
    # step_z = 台阶面距底面高度（底板厚 8）；顶面 Z0 = 凸台顶，往下深度是 T-step_z = 7。
    # 历史 bug：这里直接拿 board.step_z 当顶面深度，台阶面铣到 Z-8，比标准单/客户 3D 深 1mm。
    SZ = board.step_drop
    x0, y0, x1, y1 = board.boss
    stk = _stk(board)
    z_thru = -(T + board.flange)
    dia = board.deburr

    base = outer_loop(L, W, C)                       # 底板轮廓（落料用）
    bossol = _shift_loop(outer_loop(x1 - x0, y1 - y0, board.boss_corner), x0, y0)

    L_ = []
    A = _mkapp(L_)
    A("%")
    A("%s (%s  DING MIAN / OP10  JIE TI JIAN)" % (prog, board.name))
    A("(PLATE %s X %s X %s  JIE TI: DI BAN HOU %s,  TAI JIE MIAN Z-%s,  TU TAI X%s~%s GAO %s)"
      % (n(L, 1), n(W, 1), n(T, 1), n(board.step_z, 1), n(SZ, 1),
         n(x0, 1), n(x1, 1), n(T, 1)))
    A("(MAO PI %s X %s X %s,  502 NIAN DI BAN)"
      % (n(board.blank[0], 1), n(board.blank[1], 1), n(board.blank[2], 1)))
    A("(Z0 = CHENG PIN DING MIAN (TU TAI MIAN);  TAI JIE MIAN Z%s;  DI MIAN Z%s)"
      % (n(-SZ, 1), n(-T, 1)))
    A("")
    A("G17 G21 G40 G49 G80 G90")
    A("G91 G28 Z0.")
    _origin(A, board, stk[0], stk[1], "MAO PI ZUO XIA JIAO")
    A("")

    # ---------------- 面铣到 Z0（凸台顶面）
    # 不走 _face_mill：那个函数的 X 余量按大件写死（-11.5/+6），小件会跑出毛坯十几毫米空走
    bk = board.blank or (L + 5, W + 5, T + 2)
    fx0, fx1 = -stk[0] - 3.0, L + stk[0] + 3.0        # 刀心范围（D50 半径 25 足够覆盖）
    fy = (round(-stk[1] + bk[1] * 0.25, 1), round(-stk[1] + bk[1] * 0.75, 1))
    pull = round(min(0.5, stk[2] / 2.0), 1) or 0.5
    A("(=== T%d  MIAN XI D50  CU XI Z%s  JING XI Z0. ===)  [K:face]" % (tools.FACE, n(pull, 1)))
    A("T%d M6" % tools.FACE)
    A("S1800 M3")
    A("G43 H%d Z50. M8" % tools.FACE)
    for zz, tag in ((pull, "CU XI"), (0.0, "JING XI")):
        A("(--- %s Z%s ---)" % (tag, n(zz, 1)))
        for i, yy in enumerate(fy):
            A("G0 X%s Y%s" % (n(fx1 if i % 2 == 0 else fx0), n(yy)))
            A("G0 Z5.")
            A("G1 Z%s F300." % n(zz))
            A("G1 X%s F800." % (n(fx0 if i % 2 == 0 else fx1)))
            A("G0 Z5.")
    A("G0 Z50.")

    tb_c, tb_f = tools.flat(10, False), tools.flat(10, True)
    xr = n(L + stk[0])                  # 刀心到毛坯右边（不是空气中）
    yrows = [5.0, 11.5, 18.0]           # 行距 6.5，刀半径 5 覆盖 0..23
    x_safe = x1 + 5.0                   # 往复起点，距凸台边 5（不啃凸台）

    # ---------------- 台阶粗铣（留 0.2）
    A("")
    A("(=== T%d  CU XI TAI JIE  LIU 0.2  Z0~Z%s ===)  [K:mill_rough]" % (tb_c, n(-SZ, 1)))
    A("(WANG FU X%s~%s,  Y%s/%s/%s;  TU TAI JIAO QU YOU C,  KAO LUN KUO HUAN QIE)"
      % (n(x_safe, 1), xr, n(yrows[0], 1), n(yrows[1], 1), n(yrows[2], 1)))
    A("T%d M6" % tb_c)
    A("S6500 M3")
    A("G43 H%d Z50. M8" % tb_c)
    for zz in (-2.4, -4.8, -6.8):
        A("(--- CENG Z%s ---)" % n(zz))
        for i, yy in enumerate(yrows):
            A("G0 X%s Y%s" % (xr if i % 2 == 0 else n(x_safe), n(yy)))
            A("G0 Z5.")
            A("G1 Z%s F400." % n(zz))
            A("G1 X%s F900." % (n(x_safe) if i % 2 == 0 else xr))
            A("G0 Z5.")
        A("G0 X%s Y%s" % (xr, n(1.5)))       # 角区补刀（Y0~3 的远端，距凸台远）
        A("G0 Z5.")
        A("G1 Z%s F400." % n(zz))
        A("G1 X%s F900." % n(26.0))
        A("G0 Z5.")
    # 沿凸台轮廓环切（偏 5.8 = 刀半径 5 + 0.8 余量）
    n_b = len(bossol)
    bx, by = (bossol[0][1] if bossol[0][0] == 'L' else bossol[0][3])
    for zz in (-2.4, -4.8, -6.8):
        A("(--- LUN KUO HUAN QIE Z%s ---)" % n(zz))
        A("G0 X%s Y%s" % (n(bx - 16.0), n(by)))
        A("G0 Z5.")
        A("G1 Z%s F400." % n(zz))
        A("G1 G42 D%d X%s Y%s F700." % (tb_c, n(bx), n(by)))
        _emit_loop(A, bossol, 700)
        A("G1 G40 X%s Y%s" % (n(bx - 16.0), n(by - 16.0)))
        A("G0 Z5.")
    A("G0 Z50.")

    # ---------------- 台阶面精铣 + 凸台外形精铣（同一把刀）
    t_chg = tb_c if board.same_tool else tb_f
    A("")
    A("(=== T%d  JING XI TAI JIE MIAN + TU TAI WAI XING  Z%s  (TONG DAO, D%d) ===)  [K:mill_finish]"
      % (t_chg, n(-SZ, 1), tb_f))
    A("(TAI JIE MIAN:  WANG FU X%s~%s;  TU TAI BIAN:  G42 D%d = 5.0)"
      % (n(x_safe, 1), xr, tb_f))
    A("T%d M6" % t_chg)
    A("S8000 M3")
    A("G43 H%d Z50. M8" % t_chg)
    for zz in (-SZ * 0.5, -SZ):                 # 分层落，大切深一刀插铣端刃受不了
        A("(--- TAI JIE MIAN Z%s ---)" % n(zz))
        for i, yy in enumerate(yrows):
            A("G0 X%s Y%s" % (xr if i % 2 == 0 else n(x_safe), n(yy)))
            A("G0 Z5.")
            A("G1 Z%s F300." % n(zz))
            A("G1 X%s F800." % (n(x_safe) if i % 2 == 0 else xr))
            A("G0 Z5.")
        A("G0 X%s Y%s" % (xr, n(1.5)))
        A("G0 Z5.")
        A("G1 Z%s F300." % n(zz))
        A("G1 X%s F800." % n(26.0))
        A("G0 Z5.")
    A("(--- TU TAI WAI XING  G42 D%d ---)" % tb_f)
    A("G0 X%s Y%s" % (n(bx - 16.0), n(by)))
    A("G0 Z5.")
    A("G1 Z%s F400." % n(-SZ - 0.5))
    A("G1 G42 D%d X%s Y%s F500." % (tb_f, n(bx), n(by)))
    _emit_loop(A, bossol, 500)
    A("G1 G40 X%s Y%s" % (n(bx - 16.0), n(by - 16.0)))
    A("G0 Z5.")
    A("G0 Z50.")

    # ---------------- 槽：预钻引孔 -> D4 分层铣轮廓
    sl = [s for s in board.slots if s.half > 1e-9]
    if sl:
        d_sl = sl[0].width - 0.5                 # 4.5 -> Φ4
        tb_sl = tools.flat(d_sl, fine=True)
        tb_pd = tools.drill(round(sl[0].width - 0.3, 1))   # 4.2 引孔
        A("")
        A("(=== T%d  ZT%g  YU ZUAN YIN KONG  %d CHU  (CAO LIANG DUAN) ===)  [K:seat_drill]"
          % (tb_pd, sl[0].width - 0.3, 2 * len(sl)))
        A("T%d M6" % tb_pd)
        A("S3000 M3")
        A("G43 H%d Z50. M8" % tb_pd)
        for s in sl:
            for xx in (s.cx - s.half, s.cx + s.half):
                A("G0 X%s Y%s" % (n(xx), n(s.cy)))
                A("G0 Z3.")
                A("G99 G83 Z%s R%s Q2.5 F180." % (n(z_thru), n(-SZ + 2.0)))
        A("G80")
        A("G0 Z50.")

        A("")
        A("(=== T%d  D%g XI DAO  XI %d TIAO CAO %s X %s  Z%s~Z%s ===)  [K:slot]"
          % (tb_sl, d_sl, len(sl), n(sl[0].length, 1), n(sl[0].width, 1),
             n(-SZ, 1), n(-T, 1)))
        off_s = round((sl[0].width - (sl[0].width - 0.5)) / 2.0, 2)   # 刀心让量 0.25
        A("(DAO XIN ZOU KUANG XING Y = CY +- %s;  DAO YUAN = %s + %s = CAO BAN KUAN %s)"
          % (n(off_s, 2), n(off_s, 2), n(d_sl / 2.0, 2), n(sl[0].r, 2)))
        A("T%d M6" % tb_sl)
        A("S8000 M3")
        A("G43 H%d Z50. M8" % tb_sl)
        for s in sl:
            for zz in (-SZ - 2.8, -SZ - 5.6, z_thru):
                A("(--- CAO X%s Y%s  Z%s ---)" % (n(s.cx), n(s.cy), n(zz)))
                A("G0 X%s Y%s" % (n(s.cx - s.half), n(s.cy)))
                A("G0 Z%s" % n(-SZ + 1.0))
                A("G1 Z%s F120." % n(zz))
                A("G1 X%s Y%s F400." % (n(s.cx - s.half), n(s.cy - off_s)))
                A("G1 X%s Y%s F500." % (n(s.cx + s.half), n(s.cy - off_s)))
                A("G3 X%s Y%s I0. J%s F500." % (n(s.cx + s.half), n(s.cy + off_s), n(off_s)))
                A("G1 X%s Y%s F500." % (n(s.cx - s.half), n(s.cy + off_s)))
                A("G3 X%s Y%s I0. J%s F500." % (n(s.cx - s.half), n(s.cy - off_s), n(-off_s)))
                A("G1 X%s Y%s F400." % (n(s.cx - s.half), n(s.cy)))
                A("G0 Z5.")
        A("G0 Z50.")

    # ---------------- M8 主孔：点窝 -> 钻通 -> 攻丝
    for h in board.holes:
        tb_dr = tools.drill(h.drill_dia)
        A("")
        A("(=== T%d  ZHONG XIN ZUAN  M8 KONG KOU ===)  [K:spot]" % tools.SPOT)
        A("T%d M6" % tools.SPOT)
        A("S3000 M3")
        A("G43 H%d Z50. M8" % tools.SPOT)
        A("G0 X%s Y%s" % (n(h.cx), n(h.cy)))
        A("G0 Z3.")
        A("G1 Z-2. F120.")
        A("G0 Z50.")
        A("")
        A("(=== T%d  ZT%g  ZUAN D%g TONG  %s ===)  [K:drill_plain]"
          % (tb_dr, h.drill_dia, h.drill_dia, n(T, 1)))
        A("T%d M6" % tb_dr)
        A("S3000 M3")
        A("G43 H%d Z50. M8" % tb_dr)
        A("G0 X%s Y%s" % (n(h.cx), n(h.cy)))
        A("G0 Z3.")
        A("G99 G83 Z%s R2. Q3. F200." % n(z_thru))
        A("G80")
        A("G0 Z50.")
        if dia > 0:
            A("")
            A("(=== T%d  D8 DAO JIAO DAO  M8 KOU C%s ===)  [K:cham_plain]"
              % (tools.CHAMFER, n(dia, 1)))
            A("T%d M6" % tools.CHAMFER)
            A("S7500 M3")
            A("G43 H%d Z50. M8" % tools.CHAMFER)
            rc = h.r - dia                       # 刀心圆半径：刀缘刚好切到孔口
            A("G0 X%s Y%s" % (n(h.cx - rc), n(h.cy)))
            A("G0 Z3.")
            A("G1 Z%s F150." % n(-dia, 2))
            A("G3 X%s Y%s I%s J0. F400." % (n(h.cx - rc), n(h.cy), n(rc)))
            A("G0 Z3.")
            A("G0 Z50.")
        if h.thread > 0:
            tb_tp = tools.tap(h.thread)
            p = PITCH.get(float(h.thread), 0.7)
            f_ = tap_feed(h.thread)
            A("")
            A("(=== T%d  M%g X %s  GANG XING GONG SI  TONG  (M29) ===)  [K:tap_m%d]"
              % (tb_tp, h.thread, n(p, 2), int(round(h.thread))))
            A("T%d M6" % tb_tp)
            A("S400 M3")
            A("G43 H%d Z50. M8" % tb_tp)
            A("M29 S400")
            A("G0 X%s Y%s" % (n(h.cx), n(h.cy)))
            A("G99 G84 Z%s R3. F%d." % (n(-(T + 2.0)), f_))
            A("G80")
            A("G0 Z50.")

    # ---------------- 凸台顶边倒角
    if dia > 0:
        A("")
        A("(=== T%d  D8 DAO JIAO DAO  TU TAI DING BIAN C%s ===)  [K:edge_cham]"
          % (tools.CHAMFER, n(dia, 1)))
        A("T%d M6" % tools.CHAMFER)
        A("S7500 M3")
        A("G43 H%d Z50. M8" % tools.CHAMFER)
        A("G0 X%s Y%s" % (n(bx - 12.0), n(by)))
        A("G0 Z5.")
        A("G1 Z%s F300." % n(-dia, 2))
        A("G1 X%s Y%s F700." % (n(bx), n(by)))
        _emit_loop(A, bossol, 700)
        A("G1 X%s Y%s" % (n(bx - 12.0), n(by - 3.0)))
        A("G0 Z5.")
        A("G0 Z50.")

    A("")
    A("(BIAN XING SUO LIAO ZAI OP20:  FAN MIAN XI DI + WAI XING LUO LIAO)")
    _tail_offset(A, board)
    A("M9")
    A("G91 G28 Z0.")
    A("G28 X0. Y0.")
    A("M30")
    A("%")
    return "\n".join(L_) + "\n"


def op20_step(board, prog="O0020"):
    """阶梯件 OP20：翻面铣底面到 Z0（总高 T），再铣底板外形落料。"""
    import math
    from geom import outer_loop
    L, W, T, C = board.L, board.W, board.T, board.corner
    stk = _stk(board)
    z_thru = -(T + board.flange)
    dia = board.deburr
    base = outer_loop(L, W, C)
    sx, sy = (base[0][1] if base[0][0] == 'L' else base[0][3])

    L_ = []
    A = _mkapp(L_)
    A("%")
    A("%s (%s  DI MIAN / OP20  FAN MIAN)" % (prog, board.name))
    # 翻面后 Z0 = 成品底面，零件在 Z 负方向：台阶面 Z-step_z，原凸台顶 Z-T
    A("(FAN MIAN HOU Z0 = CHENG PIN DI MIAN,  Z-%s = TAI JIE MIAN,  Z-%s = TU TAI DING)"
      % (n(board.step_z, 1), n(T, 1)))
    A("(ZHUANG JIA: NIAN JIE / RUAN ZHUA,  XI DI HOU LING JIAN YU MAO PI FEN LI)")
    A("")
    A("G17 G21 G40 G49 G80 G90")
    A("G91 G28 Z0.")
    _origin(A, board, stk[0], stk[1], "MAO PI ZUO XIA JIAO (FAN MIAN HOU)")
    A("")
    A("(=== T%d  MIAN XI D50  XI DI DAO Z0  ZONG HOU %s ===)  [K:face_back]"
      % (tools.FACE, n(T, 1)))
    A("T%d M6" % tools.FACE)
    A("S1800 M3")
    A("G43 H%d Z50. M8" % tools.FACE)
    bx0, bx1 = -stk[0] - 3.0, L + stk[0] + 3.0
    for yy in (round(-stk[1] + board.blank[1] * 0.25, 1),
               round(-stk[1] + board.blank[1] * 0.75, 1)):
        for zz in (round(min(stk[2], 1.0) / 2.0, 1), 0.0):   # 粗一半 -> 精到 Z0（总高）
            A("G0 X%s Y%s" % (n(bx1), n(yy)))
            A("G0 Z5.")
            A("G1 Z%s F300." % n(zz))
            A("G1 X%s F800." % n(bx0))
            A("G0 Z5.")
    A("G0 Z50.")

    tb_c, tb_f = tools.flat(10, False), tools.flat(10, True)
    A("")
    A("(=== T%d  CU XI DI BAN WAI XING  LUO LIAO  Z0~Z%s ===)  [K:mill_rough]"
      % (tb_c, n(z_thru)))
    A("T%d M6" % tb_c)
    A("S6500 M3")
    A("G43 H%d Z50. M8" % tb_c)
    for zz in (-2.4, -4.8, z_thru):
        A("(--- CENG Z%s ---)" % n(zz))
        A("G0 X%s Y%s" % (n(sx - 20.0), n(sy)))
        A("G0 Z5.")
        A("G1 Z%s F400." % n(zz))
        A("G1 G42 D%d X%s Y%s F700." % (tb_c, n(sx), n(sy)))
        _emit_loop(A, base, 700)
        A("G1 G40 X%s Y%s" % (n(sx - 20.0), n(sy - 20.0)))
        A("G0 Z5.")
    A("G0 Z50.")

    t_chg = tb_c if board.same_tool else tb_f
    A("")
    A("(=== T%d  JING XI DI BAN WAI XING %s X %s  C%s  LUO LIAO ===)  [K:mill_finish]"
      % (tb_f, n(L, 1), n(W, 1), n(C, 1)))
    A("T%d M6" % t_chg)
    A("S8000 M3")
    A("G43 H%d Z50. M8" % t_chg)
    A("G0 X%s Y%s" % (n(sx - 20.0), n(sy)))
    A("G0 Z5.")
    A("G1 Z%s F400." % n(z_thru))
    A("G1 G42 D%d X%s Y%s F500." % (tb_f, n(sx), n(sy)))
    _emit_loop(A, base, 500)
    A("G1 G40 X%s Y%s" % (n(sx - 20.0), n(sy - 20.0)))
    A("G0 Z5.")
    A("G0 Z50.")

    if dia > 0:
        A("")
        A("(=== T%d  D8 DAO JIAO DAO  DI BAN DING BIAN C%s ===)  [K:edge_cham]"
          % (tools.CHAMFER, n(dia, 1)))
        A("T%d M6" % tools.CHAMFER)
        A("S7500 M3")
        A("G43 H%d Z50. M8" % tools.CHAMFER)
        A("G0 X%s Y%s" % (n(sx - 12.0), n(sy)))
        A("G0 Z5.")
        A("G1 Z%s F300." % n(-dia, 2))
        A("G1 X%s Y%s F700." % (n(sx), n(sy)))
        _emit_loop(A, base, 700)
        A("G1 X%s Y%s" % (n(sx - 12.0), n(sy - 3.0)))
        A("G0 Z5.")
        A("G0 Z50.")

    A("")
    _tail_offset(A, board)
    A("M9")
    A("G91 G28 Z0.")
    A("G28 X0. Y0.")
    A("M30")
    A("%")
    return "\n".join(L_) + "\n"


def gen_step(board):
    """阶梯件的程序清单：OP10 顶面 / OP20 底面落料 / OP30、OP40 两端面 M4。"""
    tools.configure(board)                 # 按本单配置刀库（表外规格自动临时分配刀位）
    out = {}
    o10 = _strip_manual(op10_step(board), board)
    out["O0010.nc"] = o10
    o20 = _strip_manual(op20_step(board), board)
    out["O0020.nc"] = o20
    faces = [f for f in ("L", "R", "F", "B") if any(h.face == f for h in board.side_holes)]
    idx = 0
    for f in faces:
        prog = "O%04d" % (30 + 10 * idx)
        tag = "OP%d" % (30 + 10 * idx)
        note = "(F MIAN, Y0 CHAO SHANG)" if f == "F" else "(B MIAN, Y%s CHAO SHANG)" % n(board.W, 1)
        code = op_end(board, f, prog, tag, note)
        if code:
            code = _strip_manual(code, board, face=f)
        if code:
            out[prog + ".nc"] = code
        idx += 1
    return {k: _post(v, board) for k, v in out.items()}


if __name__ == "__main__":
    main()
