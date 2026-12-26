# -*- coding: utf-8 -*-
"""回归自检：用 specs/c06.py 跑全链，断言关键数字不变。

改完库先跑这个。任何一项不符就是改坏了，不要往下用。
    python3 selftest.py
"""
import os
import sys
import shutil
import tempfile
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mk_step
import chk_step
import mk_nc
import chk_nc

# C06 基线（2026-12-13 首次固化的实测值）
BASE = dict(faces=62, edges=152, verts=100,
            bbox=(0.0, 73.0, 0.0, 50.0, 0.0, 10.0),
            volume=30441.1, vol_tol=2.0,
            # 2026-12-15 每把刀加「开始 5 行 + 结束 5 行」框架：34/271/55/55 → 42/335/87/87
            # 2026-12-15 用户定去掉 M01（每把刀 -1 块）：→ 41/327/83/83
            # 2026-12-24 编程专家评审：每把刀只留一个工艺 S（删重复 S5000 行）→ 40/319/79/79
            nc_blocks={"O0005.nc": 40, "O0010.nc": 319, "O0020.nc": 79, "O0030.nc": 79},
            nc_tools={"O0010.nc": [24, 10, 16, 5, 18, 10, 10, 18],
                      "O0020.nc": [1, 14, 18, 20]})
REF = os.environ.get("CNC_REF_STEP") or \
    "/Users/amos.zhang/Downloads/加工件-铝件A/TMC6000SDT-76M-C06-001-A 气缸固定板.step"


def load_spec(p):
    ms = importlib.util.spec_from_file_location("pspec", p)
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    return mod.SPEC


def main():
    fails = []
    d = tempfile.mkdtemp(prefix="kit_selftest_")
    try:
        board = load_spec(os.path.join(HERE, "specs", "c06.py"))
        st = mk_step.build(board, os.path.join(d, board.name + ".step"), verbose=False)
        for k in ("faces", "edges", "verts"):
            if st[k] != BASE[k]:
                fails.append("STEP %s = %d，基线 %d" % (k, st[k], BASE[k]))
        print("STEP 结构  faces %d edges %d verts %d" % (st["faces"], st["edges"], st["verts"]))

        r = chk_step.check(os.path.join(d, board.name + ".step"),
                           board.volume_analytic, quiet=True)
        bb = tuple(round(x, 3) for x in
                   (r["bbox"][0], r["bbox"][3], r["bbox"][1], r["bbox"][4],
                    r["bbox"][2], r["bbox"][5]))
        print("包围盒     %s" % (bb,))
        if bb != BASE["bbox"]:
            fails.append("包围盒 %s，基线 %s" % (bb, BASE["bbox"]))
        print("体积       %.1f mm3（解析 %.1f，偏差 %+.2f%%）"
              % (r["volume"], r["expect"], r["dev"]))
        if abs(r["volume"] - BASE["volume"]) > BASE["vol_tol"]:
            fails.append("体积 %.1f 偏离基线 %.1f 超过 %.1f"
                         % (r["volume"], BASE["volume"], BASE["vol_tol"]))
        print("拓扑/朝向  错误 %d / 告警 %d" % (len(r["err"]), len(r["warn"])))
        if r["err"] or r["warn"]:
            fails.append("拓扑错误 %d / 朝向告警 %d" % (len(r["err"]), len(r["warn"])))

        nc = mk_nc.gen(board)
        for k, v in nc.items():
            with open(os.path.join(d, k), "w", encoding="ascii") as fh:
                fh.write(v)
        lim = chk_nc._lim(board)
        for fn in sorted(nc):
            rr = chk_nc.check_file(os.path.join(d, fn), lim,
                                   want_prog=os.path.splitext(fn)[0][1:])
            print("NC %-10s 块%4d 刀具%s  %s"
                  % (fn, rr["blocks"], rr["tools"], "OK" if not rr["err"] else "!!"))
            if rr["err"]:
                fails.append("%s 检查不通过 %d 处" % (fn, len(rr["err"])))
            if fn in BASE["nc_blocks"] and rr["blocks"] != BASE["nc_blocks"][fn]:
                fails.append("%s 块数 %d，基线 %d" % (fn, rr["blocks"], BASE["nc_blocks"][fn]))
            if fn in BASE["nc_tools"] and rr["tools"] != BASE["nc_tools"][fn]:
                fails.append("%s 刀具序列 %s，基线 %s"
                             % (fn, rr["tools"], BASE["nc_tools"][fn]))

        # 人工工步开关：裁段 / 留痕 / 终检（第 11 项基线）
        import dataclasses
        if board.manual_entries():
            fails.append("基线 spec 不应带 manual")
        bm = dataclasses.replace(board, manual=("side_tap",))
        fm = mk_nc.gen(bm)
        em, hm = chk_nc.audit_manual(bm, fm, verbose=False)
        if hm != ["side_tap"]:
            fails.append("人工命中错误：%r" % (hm,))
        if em:
            fails.append("人工工步终检误报：%s" % em[0])
        if not any("REN GONG: SIDE_TAP" in v for v in fm.values()):
            fails.append("人工段在程序里没有留痕")
        if any("M29" in v for v in fm.values()):
            fails.append("人工攻丝段没裁干净，程序里还有 M29")
        # 反向：程序里出现留痕但 spec 没申报，必须被抓到
        if not chk_nc.audit_manual(board, fm, verbose=False)[0]:
            fails.append("终检没抓到未申报的人工留痕")
        print("人工工步   裁段/留痕/终检 通过")

        # 阶梯件台阶深度回归（2026-12-14 对标准加工单抓到 1mm 硬错）：
        # spec.step_z=8 是底板厚（距底面），顶面 Z0 以下的台阶面深度必须是 T-step_z=7。
        sb = load_spec(os.path.join(HERE, "specs", "tmc2400_006.py"))
        if abs(sb.step_drop - 7.0) > 1e-9:
            fails.append("step_drop = %s，应为 7.0" % sb.step_drop)
        s10 = mk_nc.gen_step(sb)["O0010.nc"]
        if "(--- TAI JIE MIAN Z-7. ---)" not in s10:      # n() 把 -7.0 写成 -7.
            fails.append("台阶面精铣没有走到 Z-7.（标准单 Z-7.00）")
        if "(--- TAI JIE MIAN Z-8. ---)" in s10:
            fails.append("台阶面又铣到 Z-8.0，step_z 语义被改回去了")
        if "REN GONG: TAP_M8" not in s10:
            fails.append("惰轮板 M8 攻丝未裁成人工")
        errs006, _ = chk_nc.audit_manual(sb, mk_nc.gen_step(sb), verbose=False)
        if errs006:
            fails.append("惰轮板人工终检不通过：" + errs006[0])
        print("阶梯件     台阶面 Z-7 / M8 攻丝人工 通过")

        # 程序框架回归（2026-12-14 坐标系，2026-12-15 刀段框架）：
        # 每把刀封闭成「开始 5 行 → 切削 → 结束 5 行」，结束段用 M00、无 M01。
        import re as _re0
        if chk_nc.audit_frame(board, nc, verbose=False):
            fails.append("C06 坐标系/M01 终检误报：%s"
                         % chk_nc.audit_frame(board, nc, verbose=False)[0])
        for fn, v in nc.items():
            if "G90 G54" not in v:
                fails.append("%s 缺 G90 G54（spec.coord 默认 G54）" % fn)
            codes = [l.strip() for l in v.split("\n")
                     if l.strip() and not l.strip().startswith(("(", "%"))]
            frames = [i for i, c in enumerate(codes)
                      if _re0.match(r"^M0?6\s*T\d+|^T\d+\s*M6", c)]
            m01s = [i for i, c in enumerate(codes) if c.startswith("M01")]
            if m01s:
                fails.append("%s 还有 %d 条 M01（结束段用 M00，M01 已取消）"
                             % (fn, len(m01s)))
            tail5 = ["G0 Z50.", "M05", "M09", "G80", "M00"]
            tails = [i for i in range(0, len(codes) - 4)
                     if codes[i:i + 5] == tail5]
            if len(tails) != len(frames):
                fails.append("%s 换刀 %d 把但「结束 5 行」只有 %d 段"
                             % (fn, len(frames), len(tails)))
            for i in frames:
                if not (codes[i - 1] == "G91 G28 Z0."
                        and codes[i + 1] == "G90 G00 G54"
                        and _re0.match(r"^S\d+ M03$", codes[i + 2])
                        and codes[i + 3].startswith("G90 G00 G43 Z70. H")):
                    fails.append("%s：%s 的「开始前 5 行」模板不全" % (fn, codes[i]))
        # 反例：程序里塞回一条 M01 → 终检必须抓到
        badm = dict(nc)
        badm["O0010.nc"] = badm["O0010.nc"].replace(
            "M06 T24\n", "M06 T24\nM01 (BAD)\n", 1)
        if not chk_nc.audit_frame(board, badm, verbose=False):
            fails.append("程序里塞回 M01，坐标系终检没抓到")
        # 反例：某把刀的结束段少一行 M00 → 终检必须抓到
        badt = dict(nc)
        badt["O0010.nc"] = badt["O0010.nc"].replace(
            "G0 Z50.\nM05\nM09\nG80\nM00\n", "G0 Z50.\nM05\nM09\nG80\n", 1)
        if not chk_nc.audit_frame(board, badt, verbose=False):
            fails.append("结束段少一行 M00，坐标系终检没抓到")
        # 反例：spec 改成 G56 但程序还是 G54 → 必须被抓（防"改了 spec 没生效"）
        if not chk_nc.audit_frame(dataclasses.replace(board, coord="G56"),
                                 nc, verbose=False):
            fails.append("坐标系号改 spec 但程序没跟上，终检没抓到")
        # 惰轮板：G55 + macro 模式由 #5241=#5221+2.5 从 G54 推导，程序内无 G52、无 M01。
        # 注释里的 G54 是「现场对刀的基准号」，合法保留，所以只查非注释代码行。
        import re as _re
        nc6 = mk_nc.gen_step(sb)
        for fn, v in nc6.items():
            codes6 = [l.strip() for l in v.split("\n")
                      if l.strip() and not l.strip().startswith(("(", "%"))]
            if "G90 G55" not in codes6:
                fails.append("%s 缺 G90 G55（spec.coord）" % fn)
            if any(_re.search(r"\bG54\b", c) for c in codes6):
                fails.append("%s 指令里还有 G54，整支没换成 G55" % fn)
            if any(c.startswith("G52") for c in codes6):
                fails.append("%s macro 模式里混进 G52（应全走 #524x 宏）" % fn)
            if not all(("#5241=#5221" in v, "#5242=#5222" in v, "#5243=#5223" in v)):
                fails.append("%s 缺 #524x=#522x 宏推导（G54 对好了也用不上）" % fn)
        if "#5241=#5221+2.5" not in nc6["O0010.nc"]:
            fails.append("正面工序没把 2.5 偏移写成宏推导")
        if chk_nc.audit_frame(sb, nc6, verbose=False):
            fails.append("惰轮板坐标系/刀段框架终检不通过")
        # 反例：macro 模式程序里塞一行 G52 → 终检必须抓到
        bad6 = dict(nc6)
        bad6["O0010.nc"] = bad6["O0010.nc"].replace(
            "G90 G55", "G52 X2.5 Y2.5\nG90 G55", 1)
        if not chk_nc.audit_frame(sb, bad6, verbose=False):
            fails.append("macro 模式混进 G52，坐标系终检没抓到")
        # 反向覆盖：同一件切到 g52 模式，应出 G52 而不是 #5241，且审计通过
        bg = dataclasses.replace(sb, offset_via="g52")
        ncg = mk_nc.gen_step(bg)
        if "#5241" in " ".join(ncg.values()):
            fails.append("offset_via='g52' 却还在写 #5241 宏")
        if not any("G52 X2.5 Y2.5" in v for v in ncg.values()):
            fails.append("offset_via='g52' 没有出 G52 X2.5 Y2.5")
        if chk_nc.audit_frame(bg, ncg, verbose=False):
            fails.append("g52 模式坐标系终检不通过：%s"
                         % chk_nc.audit_frame(bg, ncg, verbose=False)[0])
        print("程序框架   坐标 %s / 刀段框架(结束 M00、无 M01) / macro+g52 / 反例可抓 通过" % sb.coord)

        # 程序语法（2026-12-14）：出厂不许留 [K:] 段标记，不许注释嵌套括号。
        # [K:] 是工具链内部记号，FANUC 里 [ ] 是宏运算符号；注释嵌套会被第一个 ')'
        # 提前闭合、余下字符报警。两条都是肉眼几乎发现不了的，必须断言。
        for tag, files in (("C06", nc), ("006", nc6)):
            if chk_nc.audit_syntax(None, files, verbose=False):
                fails.append("%s 语法审计误报：%s"
                             % (tag, chk_nc.audit_syntax(None, files, verbose=False)[0]))
            for fn, v in files.items():
                if "[K:" in v or "[" in v.replace("%", ""):
                    fails.append("%s %s 还留着方括号" % (tag, fn))
                for ln in v.split("\n"):
                    if ln.count("(") != ln.count(")") and ln.strip():
                        fails.append("%s %s 括号不配对：%s" % (tag, fn, ln.strip()[:40]))
        # 反例：带 [K:] 与嵌套括号的片段必须被审计抓到，否则审计等于没写
        bad_nc = {"O9999.nc": "G90 G54\n(=== T1 A (B) C ===) [K:face]\nM30\n%\n"}
        if len(chk_nc.audit_syntax(None, bad_nc, verbose=False)) < 2:
            fails.append("语法审计抓不到 [K:] 与注释嵌套（反例未命中）")
        print("程序语法   方括号 0 残留 / 注释单层括号 / 反例可抓 通过")

        # 孔位图排版自检（文字出界 / 尺寸文字重叠 / 特征漏画）
        import views
        try:
            sz = views.draw(board, os.path.join(d, "img_views.png"))
            print("孔位图     %dx%d 排版自检通过" % sz)
        except SystemExit:
            fails.append("孔位图排版自检不通过（见上方输出）")

        if os.path.exists(REF):
            import cmp_step
            from collections import Counter
            EA = cmp_step.load(REF)
            EB = cmp_step.load(os.path.join(d, board.name + ".step"))
            best, _, bad = cmp_step.best_variant(EA, EB)
            if bad:
                fails.append("比对失败：" + bad[0])
            else:
                ca = Counter((x[0], x[1]) for x in cmp_step.surfaces(EA))
                cb = Counter((x[0], x[1]) for x in cmp_step.surfaces(EB, best[2], best[3]))
                extra = sum((cb - ca).values())
                print("与标准件  %s，被比独有面 %d 项" % (best[1], extra))
                if extra:
                    fails.append("与标准件存在 %d 项真实差异" % extra)
        else:
            print("与标准件  跳过（未找到 %s）" % REF)

        # ---- 14. 表驱动复合件通道（0E26604217，2026-12-15 新增）
        # 复合件不走板类骨架，出厂规则却必须和老件完全一致：宏偏置、刀段框架、
        # 结束 M00 无 M01、[K:] 清除、人工裁段、三项审计、孔位图排版。
        import re
        tb = load_spec(os.path.join(HERE, "specs", "0e26604217.py"))
        if not tb.tabled:
            fails.append("0E26604217 不是 mode='table'，表驱动通道没接上")
        if tb.check():
            fails.append("复合件 spec.check() 报错：%s" % tb.check()[0])
        if abs(tb.volume_analytic - 49067.95) > 0.01:
            fails.append("复合件 volume_ref 变了（客户 STEP 可能被换）")
        # ---- STEP 特征核销（2026-12-16 防漏）：全特征登记 + cover 指向工步存在 + 反例
        if not tb.cover:
            fails.append("0E26604217 缺 spec.cover（STEP 特征核销清单）")
        else:
            _keepc = list(tb.cover)
            tb.cover = _keepc + [("cone", "C0.50 r1.00-1.50 z9.00..9.50", "cut", "no_such_op")]
            if not any("不在 jobs" in e for e in tb.check()):
                fails.append("cover 指向不存在工步，spec.check 没抓")
            tb.cover = _keepc
        import chk_cover
        _covstep = os.environ.get("CNC_0E26604217_STEP") or \
            os.path.expanduser("~/Downloads/0E26604217.STEP")
        if os.path.exists(_covstep):
            _ce, _ci = chk_cover.verify(_covstep, tb)
            if _ce:
                fails.append("0E26604217 STEP 特征核销失败：%s" % _ce[0])
            _bf = [c for c in tb.cover if c[2] == "cut" and c[3] == "cham_b"
                   and ("z2.00..2.50" in c[1] or "tilt0.71" in c[1])]
            if len(_bf) < 5:
                fails.append("B 面凸台/护壁/R3 顶边 C0.5 未全部核销为 cut→cham_b（异形凸台漏倒角）")
            if _ci:
                fails.append("0E26604217 还有未处理的 confirm 特征：%s" % _ci[:1])
            # 反例：删掉台阶内角 cone 登记，必须报「特征未核销」
            _keepc = list(tb.cover)
            tb.cover = [c for c in _keepc
                        if not (c[0] == "cone" and "z-11.50..-11.00" in c[1])]
            _ce2, _ = chk_cover.verify(_covstep, tb)
            tb.cover = _keepc
            if not any("未核销" in e and "z-11.50..-11.00" in e for e in _ce2):
                fails.append("chk_cover 抓不到漏登记的 Φ20→Φ14 台阶内角（反例失效）")
            print("STEP 特征核销  全特征登记 / 反例可抓 / confirm 已列 通过")
        else:
            print("STEP 特征核销  跳过（未找到 %s）" % _covstep)
        nops = sum(len(j.ops) for j in tb.jobs)
        if nops != 15 or len(tb.jobs) != 2:
            fails.append("复合件工序表结构变了（应 2 支程序 / 15 工步）：%d 支程序 / %d 工步"
                         % (len(tb.jobs), nops))
        tnc = mk_nc.gen_table(tb)
        # 2026-12-21 新口径（师傅 6 条：坐标只翻 X / 9 把刀 / 开粗 0.6 层 F5000 / 精修单层满深 /
        # 清角 D4 手术式 / 顺序服务刚性）
        _want10 = ["face_a", "spot_a", "drill55", "mill10_rough", "mill10_finish",
                   "cbore10_rough", "cbore10_finish", "cham_a", "outline_rough", "outline_finish"]
        _want20 = ["face_b", "mill10_rough_b", "mill_u_finish", "mill_z5_corner", "cham_b"]
        _got10 = [op.key for op in tb.jobs[0].ops]
        _got20 = [op.key for op in tb.jobs[1].ops]
        if _got10 != _want10:
            fails.append("0E26604217 OP10 工步顺序/内容不符：%s" % _got10)
        if _got20 != _want20:
            fails.append("0E26604217 OP20 工步顺序/内容不符：%s" % _got20)
        _tools = sorted(set(op.tool for j in tb.jobs for op in j.ops))
        if _tools != [1, 5, 6, 7, 10, 11, 17, 18, 24]:
            fails.append("0E26604217 刀具不是 9 把集中刀号：%s" % _tools)
        _o10, _o20 = tb.jobs[0].ops, tb.jobs[1].ops
        if _o10[3].tool != 10 or _o10[8].tool != 10 or _o20[1].tool != 10:
            fails.append("T10 D10 粗刀应共用：④ 粗孔/断差/外形上段、⑨ 外形下段、② B 面 U 槽+平面")
        if _o10[4].tool != 11 or _o10[9].tool != 11 or _o20[2].tool != 11:
            fails.append("T11 D10 精刀应共用：⑤ 精孔/断差、⑩ 精外形、③ U 槽精")
        if _o10[7].tool != 18 or _o20[4].tool != 18:
            fails.append("倒角应为 T18（cham_a/cham_b 共用）")
        _nc10 = tnc["O0010.nc"]
        _nc20 = tnc["O0020.nc"]
        # ---- OP10 断言 ----
        for pat in ("G0 X23. Y-12.", "G1 Y96. F500.", "G99 G81 Z-0.8 R2. F120.",
                    "G0 X5.5 Y5.5\nG99 G81", "G99 G83 Z-22. R2. Q2. F150."):
            if pat not in _nc10:
                fails.append("OP10 面铣/中心钻/Φ5.5 钻缺行：%s" % pat)
        if "G0 X23. Y24.5\nG99" in _nc10:
            fails.append("OP10 中心钻不该点 Φ28 中央孔")
        for pat in ("G1 Z0.4 F600.", "G3 I-4.90 J0. Z-0.2 F1500.", "G3 I-8.90 J0. Z-0.2 F1500.",
                    "G1 Z-9.9 F600.", "G3 I-1.90 J0. Z-10.5 F1500.", "G3 I-1.90 J0. Z-24.1 F1500."):
            if pat not in _nc10:
                fails.append("OP10 D10 粗螺旋缺行：%s" % pat)
        for pat in ("G1 Z-0.6 F800.", "G1 Z-12.9 F800.", "G1 X47.0 Y54.0 F5000.",
                    "G1 X-1.0 Y60.1 F5000."):
            if pat not in _nc10:
                fails.append("OP10 断差 0.6/层 F5000 zigzag 缺行：%s" % pat)
        if _nc10.count("G41 D10 G1 X1. Y0. F5000.") != 40:
            fails.append("OP10 外形粗应 0.6/层共 40 层（上段 22 + 下段 18），实 %d"
                         % _nc10.count("G41 D10 G1 X1. Y0. F5000."))
        for pat in ("G1 Z-12.9 F1500.", "G1 Z-13.5 F1500.", "G1 Z-23.7 F1500."):
            if pat not in _nc10:
                fails.append("OP10 外形粗深度层缺行：%s" % pat)
        for pat in ("G3 G41 D11 X23.0 Y10.5 I0. J-8. F300.", "G3 I0. J14. F600.",
                    "G3 X23.15 Y10.5 I0. J14. F600.", "G1 G40 X23.0 Y24.5 F500.",
                    "G1 Z-10. F300.", "G3 I-5. J0. F600.", "G3 X27.998 Y24.65 I-5. J0. F600.",
                    "G1 Z-24.2 F300.", "G3 I-2. J0. F600.", "G3 X24.994 Y24.65 I-2. J0. F600."):
            if pat not in _nc10:
                fails.append("OP10 D10 精孔（满深/弧切入/0.15 重叠）缺行：%s" % pat)
        for pat in ("G1 Z-13. F300.", "G1 X47.0 Y54.0 F800.", "G41 D11 G1 X0. Y48. F800.",
                    "G1 X45. Y49. F800.", "G1 X52. Y42. F800.", "G40 G1 X54. Y40. F800."):
            if pat not in _nc10:
                fails.append("OP10 断差精/边界 G41 缺行：%s" % pat)
        for pat in ("G1 Z0.4 F600.", "G3 I-1.90 J0. Z-0.2 F1500.", "G3 I-1.90 J0. Z-5.6 F1500.",
                    "G1 Z-5.7 F150.", "G3 X7.494 Y5.65 I-2. J0. F600."):
            if pat not in _nc10:
                fails.append("OP10 沉孔 D6 粗/精缺行：%s" % pat)
        for pat in ("G1 X23. Y38.5 F200.", "G2 I0. J-14. F200.", "G1 X23. Y31.5 F200.",
                    "G2 I0. J-7. F200.", "G1 Z-10.5 F200."):
            if pat not in _nc10:
                fails.append("OP10 倒角 C0.5 缺行：%s" % pat)
        if "G0 X23. Y73.5" in _nc10 or "G0 X23. Y38.5\nG0 Z2." in _nc10:
            fails.append("OP10 倒角下刀点不在孔中心空处")
        if _nc10.count("G41 D11 G1 X1. Y0. F800.") != 2 \
                or "G1 Z-13.0 F1500." not in _nc10 or "G1 Z-23.8 F1500." not in _nc10 \
                or _nc10.count("G1 X0.85 Y0. F800.") != 2 or "G40 G1 X-4. Y-11.5 F800." not in _nc10:
            fails.append("OP10 精外形不是 Z-13 / Z-23.8 两深度带 + 0.15 重叠（G41 D11）")
        if "G0 X-8. Y0." in _nc10 or "G40 G1 X10. Y96." in _nc10:
            fails.append("OP10 外形仍残留旧起刀/G40 路径（会切内角或 C1）")
        # ---- OP20 断言（镜像 x=-Xp，只翻 X 不翻 Y）----
        for pat in ("G0 X-23 Y-12.", "G42 D10 G1 X-15.25 Y84.5 F5000.",
                    "G2 X-30.75 Y69.5 I-7.75 J0. F5000.", "G1 Z-11.2 F1500.",
                    "G42 D11 G1 X-15.25 Y84.5 F1000.", "G1 Z-11.3 F300.",
                    "G1 Z-0.6 F1000.", "G1 Z-4.9 F1000."):
            if pat not in _nc20:
                fails.append("OP20 镜像/开粗缺行：%s" % pat)
        if _nc20.count("G42 D10 G1 X-15.25 Y84.5 F5000.") != 19:
            fails.append("OP20 U 槽粗应 0.6/层 19 层，实 %d"
                         % _nc20.count("G42 D10 G1 X-15.25 Y84.5 F5000."))
        if _nc20.count("G1 Z-0.6 F1000.") != 1 or "Y85.5" in _nc20:
            fails.append("OP20 平面粗应为两圈等距线连续 9 层（旧矩形框残留？）")
        for pat in ("G0 X-37.1 Y46.6", "G2 X-37.407 Y40.928 I-0.9 J0. F600.",
                    "G3 X-40.04 Y38.177", "G0 X-8.9 Y46.6", "G0 X-23 Y2.75"):
            if pat not in _nc20:
                fails.append("OP20 D4 R3 局部清根/岛壁单圈缺行：%s" % pat)
        if "G0 X-23 Y24.5" not in _nc20 or "G1 X-23 Y31.5 F200." not in _nc20:
            fails.append("OP20 cham_b 镜像坐标缺行（Φ14 口）")
        if "G41" in _nc20 or "M06 T8" in _nc20 or "M06 T12" in _nc20:
            fails.append("OP20 还残留旧工艺（G41 / T8 Φ3 / T12）")
        if "X15.25" in _nc20 or "X30.75" in _nc20 or "X23." in _nc20.replace("X-23.", ""):
            fails.append("OP20 还有未镜像的正 X 坐标")
        if sorted(tnc) != ["O0010.nc", "O0020.nc"]:
            fails.append("复合件程序号不对：%s" % sorted(tnc))
        tail5 = ["G0 Z50.", "M05", "M09", "G80", "M00"]
        for fn, v in tnc.items():
            codes = [l.strip() for l in v.split("\n")
                     if l.strip() and not l.strip().startswith(("(", "%"))]
            frames = [c for c in codes
                      if re.match(r"^M0?6\s*T\d+|^T\d+\s*M6", c)]
            tails = [i for i in range(len(codes) - 4)
                     if codes[i:i + 5] == tail5]
            if len(frames) != len(tails):
                fails.append("%s 换刀 %d 把但结束 5 行只有 %d 段"
                             % (fn, len(frames), len(tails)))
            if any(c.startswith("M01") for c in codes):
                fails.append("%s 又出现 M01" % fn)
            if "[K:" in v or "[" in v.replace("%", ""):
                fails.append("%s 还留着方括号/[K:] 段标记" % fn)
            if "G52" in v or "#5241=#5221+2.5" not in v:
                fails.append("%s 宏偏置口径不对（G52 或 #5241 缺失）" % fn)
        for fn, audit in (("坐标系/刀段框架", chk_nc.audit_frame(tb, tnc, verbose=False)),
                          ("语法", chk_nc.audit_syntax(tb, tnc, verbose=False)),
                          ("人工终检", chk_nc.audit_manual(tb, tnc, verbose=False)[0])):
            if audit:
                fails.append("复合件 %s 审计失败：%s" % (fn, audit[0]))
        # 反例：把倒角 cham_a 改人工（T18 仅 OP10 cham_a 用），程序必须整段裁掉并留痕
        tb.manual = ("cham_a",)
        mnc = mk_nc.gen_table(tb)
        o10 = mnc["O0010.nc"]
        if "REN GONG: CHAM_A" not in o10 or "M06 T18" in o10:
            fails.append("复合件人工裁段没生效（留痕缺失或 O0010 的 T18 还在）")
        if chk_nc.audit_frame(tb, mnc, verbose=False):
            fails.append("复合件人工裁段后刀段框架不自洽")
        me, mh = chk_nc.audit_manual(tb, mnc, verbose=False)
        if me or mh != ["cham_a"]:
            fails.append("复合件人工终检不对：err=%s hit=%s" % (me, mh))
        tb.manual = ()
        # 孔位图（复合件走 draw_table，自带文字越界/尺寸重叠断言）
        import views
        try:
            sz = views.draw(tb, os.path.join(d, "img_views_table.png"))
            if sz[0] < 900:
                fails.append("复合件孔位图尺寸异常 %s" % (sz,))
        except SystemExit:
            fails.append("复合件孔位图排版自检不通过")
        print("复合件通道 工序表 %d 行 / 宏偏置 / 刀段框架 M00 无 M01 / "
              "人工裁段反例 / 三项审计 / 孔位图 通过" % nops)

        # ---- 第 15 项：连板通道（mode="panel"）。
        # 口径：direct 坐标系（直接 G90 G54，无宏/G52）、6×4 齐边排版、通孔穿板、
        # 人工攻丝裁段、孔位图过审；反例（节距不足 / macro 偏置）必须被 spec.check 拒。
        pb = load_spec(os.path.join(HERE, "specs", "tmc2400_006_panel.py"))
        perr = pb.check()
        if perr:
            fails.append("连板 spec 自检不过：%s" % perr)
        pnc = mk_nc.gen(pb)
        if sorted(pnc) != ["O0010.nc"]:
            fails.append("连板程序号不对：%s" % sorted(pnc))
        pn = pnc["O0010.nc"]
        for pat in ("G90 G54", "G98 G83 X-144. Y-52.5 Z-17.5 R2. Q4. F200.",
                    "G1 Z-7.5 F300.", "(=== REN GONG: TAP_M8"):
            if pat not in pn:
                fails.append("连板 NC 缺关键行：%s" % pat)
        if "#5241" in pn or "G52" in pn or "M01" in pn:
            fails.append("连板 NC 不该出现宏偏置 / G52 / M01")
        pfn = os.path.join(d, "O0010.nc")
        with open(pfn, "w", encoding="ascii") as fh:
            fh.write(pn)
        rr = chk_nc.check_file(pfn, chk_nc._lim(pb), want_prog="0010")
        if rr["err"]:
            fails.append("连板 NC 检查不通过 %d 处：%s" % (len(rr["err"]), rr["err"][0]))
        for tag, audit in (("坐标系/刀段框架", chk_nc.audit_frame(pb, pnc, verbose=False)),
                           ("语法", chk_nc.audit_syntax(pb, pnc, verbose=False)),
                           ("人工终检", chk_nc.audit_manual(pb, pnc, verbose=False)[0])):
            if audit:
                fails.append("连板 %s 审计失败：%s" % (tag, audit[0]))
        if chk_nc.audit_manual(pb, pnc, verbose=False)[1] != ["tap_m8"]:
            fails.append("连板人工终检命中不对")
        import dataclasses as _dc
        if not _dc.replace(pb, panel=dict(pb.panel, pitch_x=50.0)).check():
            fails.append("连板反例：节距 50（筋 10，不齐边）不该通过 spec.check")
        if not _dc.replace(pb, offset_via="macro").check():
            fails.append("连板反例：macro 偏置不该通过 spec.check")
        try:
            szp = views.draw(pb, os.path.join(d, "img_views_panel.png"))
            if szp[0] < 1100:
                fails.append("连板孔位图尺寸异常 %s" % (szp,))
        except SystemExit:
            fails.append("连板孔位图排版自检不通过")
        print("连板通道 直接 G54 / 6×4 齐边 / G83 穿板 / 台阶 Z-7 / "
              "人工攻丝留痕 / 两项反例 / 孔位图 通过")

        # ---- 第 16 项：连板 + panel_view 通用孔位图（4×6 滑块安装板，14 锥/柱/槽全特征）。
        # 口径：4 列×6 行齐边 442×486；槽两刀 12.04；Ø8 沉孔直插 Z-4.6；三处人工裁段；
        # 孔位图改走 board.panel_view 分支；Op.stock 由 spec 校验。
        p2 = load_spec(os.path.join(HERE, "specs", "c05_001_007_panel.py"))
        if p2.check():
            fails.append("滑块板 spec 自检不过：%s" % p2.check())
        if abs(p2.L - 442) > 1e-6 or abs(p2.W - 486) > 1e-6:
            fails.append("滑块板 4×6 排版尺寸不对：%sx%s" % (p2.L, p2.W))
        n2 = mk_nc.gen(p2)
        if sorted(n2) != ["O0010.nc"]:
            fails.append("滑块板程序号不对：%s" % sorted(n2))
        t2 = n2["O0010.nc"]
        for pat in ("G90 G54", "G98 G83 X-160 Y-232 Z-10.9 R2. Q3 F200.",
                    "G1 Z-4.6 F120.", "G1 Z-9.3 F300.", "G1 Z-9.3 F250.",
                    "G1 X-113.5 F1800.", "(=== REN GONG: TAP_M3",
                    "(=== REN GONG: SIDE_M4"):
            if pat not in t2:
                fails.append("滑块板 NC 缺关键行：%s" % pat)
        if "#5241" in t2 or "G52" in t2 or "M01" in t2:
            fails.append("滑块板 NC 不该出现宏偏置 / G52 / M01")
        if "G1 X-182.2 Y-241 F2200." not in t2:
            fails.append("滑块板粗外形偏置起点/进给不对")
        if chk_nc.audit_frame(p2, n2, verbose=False) or \
                chk_nc.audit_syntax(p2, n2, verbose=False):
            fails.append("滑块板 坐标系/语法审计失败")
        me2, mh2 = chk_nc.audit_manual(p2, n2, verbose=False)
        if me2 or sorted(mh2) != ["side_m4", "tap_m3", "tap_m4"]:
            fails.append("滑块板人工终检不对：err=%s hit=%s" % (me2, mh2))
        if not _dc.replace(p2, panel=dict(p2.panel, pitch_y=80.0)).check():
            fails.append("滑块板反例：行节距 80（筋 9，不齐边）不该通过 spec.check")
        try:
            szq = views.draw(p2, os.path.join(d, "img_views_panel2.png"))
            if szq[0] < 1500:
                fails.append("滑块板 panel_view 孔位图尺寸异常 %s" % (szq,))
        except SystemExit:
            fails.append("滑块板 panel_view 孔位图排版自检不通过")
        print("滑块板 4×6 连板 / panel_view 孔位图 / 槽宽 12.04 / 沉孔直插 / "
              "三处人工裁段 通过")

        # ---- 第 17 项：仿真验证（2026-12-21 新增）撞刀 + 遗漏/过切 + 故障注入
        import sim as _sim
        _p0 = load_spec(os.path.join(HERE, "specs", "0e26604217.py"))
        _n0 = mk_nc.gen(_p0)
        _e0 = _sim.verify(_p0, _n0, verbose=False)
        if _e0:
            fails.append("0E26604217 仿真验证未通过：%s" % _e0[:2])
        _p3 = load_spec(os.path.join(HERE, "specs", "c05_001_007_panel.py"))
        _e3 = _sim.verify(_p3, mk_nc.gen(_p3), verbose=False)
        if _e3:
            fails.append("滑块板 4×6 连板仿真验证未通过：%s" % _e3[:2])
        # 故障注入 1：删掉 O0020 的 T5 D4 清角段 → 应报加工遗漏（残留）
        # 仅在 0E 客户 STEP 还在本机时可比对（否则 sim.verify 只做撞刀，跳过遗漏比对）
        if os.path.exists(os.path.expanduser("~/Downloads/0E26604217.STEP")):
            _t = _n0["O0020.nc"]
            _i0 = _t.index("(=== T5 D4 QING JIAO")
            _i1 = _t.index("(=== T18")
            _bad = dict(_n0)
            _bad["O0020.nc"] = _t[:_i0] + _t[_i1:]
            _eb = _sim.verify(_p0, _bad, verbose=False)
            if not any(("遗漏" in x) or ("残留" in x) for x in _eb):
                fails.append("仿真未抓到故障注入（删 D4 清角/精平段应报遗漏/残留）")
        else:
            print("  （0E26604217.STEP 不在本机：跳过 0E 遗漏比对故障注入；滑块板对照照常）")
        # 故障注入 2：合成 NC 快速下刀入料 → 应报撞刀
        _sx = _sim.Sim(0.5)
        _sx.set_stock(0.0, 0.0, 20.0, 20.0, -10.0, 0.0)
        _sx.z_floor = -10.5
        _tool = {1: _sim._make_tool(1, "Φ6 平底立铣刀 Φ6")}
        _sim.run_nc(_sx, "O0010\nG90 G54\nM06 T1\nG0 X10. Y10.\nG0 Z-3.\nM30", _tool, {})
        if not any("快速下刀入料" in c["kind"] for c in _sx.collisions):
            fails.append("仿真未抓到故障注入（G0 Z-3 快速下刀入料）")
        print("仿真验证 材料去除/撞刀/遗漏比对 / 两种故障注入可抓 通过")

        # ---- 第 18 项：prt 14 件二版（真空吸盘标准工艺编译）回归 ----
        # 口径：direct G54；D 刀号/参数；不切穿留膜；02 多体/03 多块；05 拆 4 程序。
        _p14 = load_spec(os.path.join(HERE, "specs", "prt16", "p14.py"))
        _n14 = mk_nc.gen(_p14)
        if _p14.offset_via != "direct" or _p14.coord != "G54":
            fails.append("prt 二版应为吸盘 G54 direct 分中")
        if _p14.check():
            fails.append("prt14 spec 自检不过：%s" % _p14.check()[:1])
        _t14 = _n14["O0010.nc"]
        if "#5241" in _t14 or "G52" in _t14 or "M01" in _t14:
            fails.append("prt 二版 NC 不应有宏偏置 / G52 / M01")
        if "G41 D8 G1" not in _t14 or "G41 D7 G1" not in _t14 or "Z-9.8" not in _t14:
            fails.append("prt14 外形 G41 D=刀号 / Z-9.8 留膜缺失")
        if [o.tool for o in _p14.jobs[0].ops] != [8, 7, 18]:
            fails.append("prt14 刀具链应为 D8-C/D6-J/倒角：%s" % [o.tool for o in _p14.jobs[0].ops])
        _p03 = load_spec(os.path.join(HERE, "specs", "prt16", "p03.py"))
        _n03 = mk_nc.gen(_p03)
        _t03 = _n03["O0010.nc"]
        if _p03.L != 557 or _p03.W != 63 or len(_p03.jobs[0].ops) != 7:
            fails.append("prt03 长条 8 块尺寸/工步不对：%.0fx%.0f ops%d"
                         % (_p03.L, _p03.W, len(_p03.jobs[0].ops)))
        for pat in ("G41 D11 G1", "G41 D9 G1", "Z-25.5", "Z-16.9", "Z-22.7", "Z-22.75"):
            if pat not in _t03:
                fails.append("prt03 长条清料/精修/入吸盘钻缺行：%s" % pat)
        if _p03.sim.get("floor_allow", 0) < 1.5:
            fails.append("prt03 fixture 模式缺 floor_allow（仿真会误报钻入吸盘）")
        if _sim.verify(_p03, _n03, verbose=False):
            fails.append("prt03 长条多块仿真未通过：%s" % _sim.verify(_p03, _n03, verbose=False)[:1])
        _p02 = load_spec(os.path.join(HERE, "specs", "prt16", "p02.py"))
        if _p02.L != 178 or _p02.W != 125 or len(_p02.jobs[0].ops) < 9:
            fails.append("prt02 多体板尺寸/工步不对：%.0fx%.0f ops%d"
                         % (_p02.L, _p02.W, len(_p02.jobs[0].ops)))
        _t02 = mk_nc.gen(_p02)["O0010.nc"]
        if "Z-9.00" not in _t02 or "Z-9.8" not in _t02 or "G41 D10 G1" not in _t02:
            fails.append("prt02 多体版通孔留 1mm 底膜 / 外形 D10 刀补缺失")
        _p05 = load_spec(os.path.join(HERE, "specs", "prt16", "p05.py"))
        _n05 = mk_nc.gen(_p05)
        if sorted(_n05) != ["O0010.nc", "O0020.nc", "O0030.nc", "O0040.nc"]:
            fails.append("prt05 未按标准拆 4 支程序：%s" % sorted(_n05))
        if not any("Z-32.50" in v for v in _n05.values()):
            fails.append("prt05 钻孔程序未按标准钻至 -32.5（入吸盘 2.5）")
        print("prt 14 件二版 吸盘 direct / D 刀号刀补 / 留膜 / 02 多体 / 03 长条多块 / 05 四程序 通过")

        # ---- 第 19 项：清洗摆臂2（304 拉丝块 29×18×14，3 装夹 table+direct，人工攻丝，通用孔位图水平孔）----
        _pa = load_spec(os.path.join(HERE, "specs", "arm2.py"))
        if _pa.check():
            fails.append("清洗摆臂2 spec 自检不过：%s" % _pa.check()[:2])
        if _pa.mode != "table" or _pa.offset_via != "direct" or _pa.coord != "G54":
            fails.append("清洗摆臂2 应为 table + direct G54 三装夹")
        _na = mk_nc.gen(_pa)
        if sorted(_na) != ["O0010.nc", "O0020.nc", "O0030.nc"]:
            fails.append("清洗摆臂2 应 3 支程序：%s" % sorted(_na))
        _t10, _t20, _t30 = _na["O0010.nc"], _na["O0020.nc"], _na["O0030.nc"]
        for pat in ("G99 G81 Z-2 R2. F100.", "G99 G83 Z-14.4 R2. Q1 F80.", "G2 I0. J-1.25",
                    "(=== REN GONG: TAP_M3"):
            if pat not in _t10:
                fails.append("清洗摆臂2 O0010 缺行：%s" % pat)
        for pat in ("G99 G83 Z-14.37 R2. Q2 F60.", "G2 I0. J-3.95", "(=== REN GONG: TAP_RC"):
            if pat not in _t20:
                fails.append("清洗摆臂2 O0020 缺行：%s" % pat)
        for pat in ("G99 G83 Z-12.4 R2. Q1.5 F60.", "G2 I0. J-2.1", "(=== REN GONG: TAP_M5"):
            if pat not in _t30:
                fails.append("清洗摆臂2 O0030 缺行：%s" % pat)
        if "#5241" in _t10 + _t20 + _t30 or "G52" in _t10 + _t20 + _t30 \
                or "M01" in _t10 + _t20 + _t30:
            fails.append("清洗摆臂2 NC 不应有宏 / G52 / M01")
        _ea = _sim.verify(_pa, _na, verbose=False)
        if _ea:
            fails.append("清洗摆臂2 仿真撞刀未通过：%s" % _ea[:2])
        try:
            import views as _views
            _sz = _views.draw(_pa, os.path.join(d, "img_arm2.png"))
            if _sz != (940, 690):
                fails.append("清洗摆臂2 通用孔位图尺寸异常：%s" % (_sz,))
        except SystemExit:
            fails.append("清洗摆臂2 通用孔位图排版自检不通过")
        print("清洗摆臂2 3 装夹 / direct / 孔口 C0.5 / 人工攻丝 3 项 / 仿真撞刀 / 通用孔位图(rect+side) 通过")

        # ---- 第 20 项：TMC1200-09M-A12-A 气缸固定板1（6061 50×182×10，真空吸盘 OP10 + 端面立装 OP20/30）----
        # 口径：STEP 特征核销 7 组；4×Φ10 沉孔（粗末圈整圆 / 精孔中心下刀）+ Φ5.5 改 D4精光螺旋铣 Z-9.90 留 0.10 底膜
        # （翻面倒角破膜贯穿；不用中心钻/Φ5.5 钻头）；
        # 外形刀心轨迹预偏置 R4.1/R4.0（无 G41/G40）留 0.2 膜含 8 处 C1 折线；
        # D3 缺口内角清根；端面 M5 底孔刀尖 Z-13.66（圆柱段 12.4 + 118° 钻尖）；人工攻丝 2 支；
        # 仿真：O0010 目标比对 0/0、O0020 只撞刀、O0030 翻面链式（flip_y=0, flip_z=182）比对 0/0。
        _pq = load_spec(os.path.join(HERE, "specs", "tmc1200_a12.py"))
        if _pq.check():
            fails.append("气缸固定板1 spec 自检不过：%s" % _pq.check()[:2])
        if _pq.mode != "table" or _pq.offset_via != "direct" or sorted(_pq.manual) != ["tap_m5_my", "tap_m5_py"]:
            fails.append("气缸固定板1 应为 table+direct+人工 M5 攻丝")
        if [o.tool for o in _pq.jobs[0].ops] != [11, 5, 6, 7, 8, 9, 3, 18]:
            fails.append("气缸固定板1 OP10 刀序不对：%s" % [o.tool for o in _pq.jobs[0].ops])
        _nq = mk_nc.gen(_pq)
        if sorted(_nq) != ["O0010.nc", "O0020.nc", "O0030.nc"]:
            fails.append("气缸固定板1 应 3 支程序：%s" % sorted(_nq))
        _tq = _nq["O0010.nc"]
        for pat in ("G0 X-17.500 Y11.000", "G3 I-0.750 J0. Z-9.90 F500.",
                    "G3 I-0.750 J0. F500.",
                    "G3 I-1.950 J0. Z-5.65 F1200.", "G3 I-1.950 J0. F1200.",
                    "G0 X-18.250 Y11.000", "G3 I-2.000 J0. F800.",
                    "G0 X-41.100 Y-80.000", "G2 X-27.899 Y82.899 I4.100 J0.000",
                    "G0 X-41.000 Y-80.000", "G2 X-27.828 Y82.828 I4.000 J0.000",
                    "G1 Z-9.80 F300.", "G1 Z-9.80 F200.", "G2 I0. J-5 F2000.",
                    "(=== T3 D3 CORNER CLEAR Z-9.80 ===)"):
            if pat not in _tq:
                fails.append("气缸固定板1 OP10 缺行：%s" % pat)
        if _tq.count("G3 I-0.750 J0. Z-9.90 F500.") != 4:
            fails.append("气缸固定板1 应 4 孔螺旋铣到 Z-9.90 留 0.10 底膜（%d）" % _tq.count("G3 I-0.750 J0. Z-9.90 F500."))
        if "G83" in _tq or "(=== T17" in _tq or "(=== T1 " in _tq:
            fails.append("气缸固定板1 Φ5.5 应 D4 螺旋铣（不得再有中心钻/ZT5.5 钻头/钻孔循环）")
        if "G0 X-16.250 Y11.000" in _tq:
            fails.append("气缸固定板1 沉孔精修仍在壁边插铣（应在孔中心下刀）")
        if "G41" in _tq or "G40 G1" in _tq:
            fails.append("气缸固定板1 外形应刀心轨迹直出（不得再有 G41/G40）")
        if _tq.count("G0 X-41.100 Y-80.000") != 16:
            fails.append("气缸固定板1 外形粗铣应 16 层刀心轨迹（%d）" % _tq.count("G0 X-41.100 Y-80.000"))
        if "S5000 M03" in _tq or len([l for l in _tq.split("\n")
                                      if l.startswith("S") and l.endswith(" M03")]) != 8:
            fails.append("气缸固定板1 每把刀应只有 1 个工艺 S（不得先 S5000 再覆盖）")
        if not (_tq.index("(=== T5") < _tq.index("G3 I-0.750 J0. Z-9.90")
                < _tq.index("(=== T6")):
            fails.append("气缸固定板1 应为 D4 螺旋铣 Φ5.5（留 0.10 膜）→ D6 沉孔")
        for _f in ("O0020.nc", "O0030.nc"):
            for pat in ("G99 G83 Z-13.66 R2. Q3.0 F200.", "G2 I0. J-2.1 F2000.",
                        "(=== REN GONG: TAP_M5_"):
                if pat not in _nq[_f]:
                    fails.append("气缸固定板1 %s 缺行：%s" % (_f, pat))
        for _f in ("O0010.nc", "O0020.nc", "O0030.nc"):
            if "#5241" in _nq[_f] or "G52" in _nq[_f] or "M01" in _nq[_f] or "[K:" in _nq[_f]:
                fails.append("气缸固定板1 %s 不应有宏/G52/M01/段标记" % _f)
        if chk_nc.audit_frame(_pq, _nq, verbose=False) or \
                chk_nc.audit_syntax(_pq, _nq, verbose=False):
            fails.append("气缸固定板1 坐标系/语法审计失败")
        _meq, _mhq = chk_nc.audit_manual(_pq, _nq, verbose=False)
        if _meq or sorted(_mhq) != ["tap_m5_my", "tap_m5_py"]:
            fails.append("气缸固定板1 人工终检不对：err=%s hit=%s" % (_meq, _mhq))
        _eq = _sim.verify(_pq, _nq, verbose=False)
        if _eq:
            fails.append("气缸固定板1 仿真验证未通过：%s" % _eq[:2])
        # 故障注入：端面 M5 底孔钻浅（Z-13.66 → Z-9.0）→ 翻面链式比对必须报残留/漏钻
        _badq = dict(_nq)
        _badq["O0030.nc"] = _nq["O0030.nc"].replace("G83 Z-13.66", "G83 Z-9.0")
        if not any("漏" in x for x in _sim.verify(_pq, _badq, verbose=False)):
            fails.append("气缸固定板1 仿真未抓到故障注入（OP30 M5 底孔钻浅应报遗漏）")
        _badq2 = dict(_nq)
        _badq2["O0020.nc"] = _nq["O0020.nc"].replace("G83 Z-13.66", "G83 Z-9.0")
        if not any("漏" in x for x in _sim.verify(_pq, _badq2, verbose=False)):
            fails.append("气缸固定板1 仿真未抓到故障注入（OP20 钻浅经 OP30 链式比对应报遗漏）")
        # 故障注入：Φ5.5 螺旋铣深度改浅（Z-9.90 → Z-8.50，底膜 1.5mm）→ 必须报残留
        _badq3 = dict(_nq)
        _badq3["O0010.nc"] = _nq["O0010.nc"].replace("G3 I-0.750 J0. Z-9.90 F500.",
                                                    "G3 I-0.750 J0. Z-8.50 F500.")
        if not any("漏" in x for x in _sim.verify(_pq, _badq3, verbose=False)):
            fails.append("气缸固定板1 仿真未抓到故障注入（Φ5.5 螺旋铣浅 1.4mm 应报遗漏）")
        print("气缸固定板1 真空吸盘+端面立装 / Φ5.5 改 D4精光螺旋铣留0.10膜（无中心钻/钻头）/ 沉孔粗末圈整圆·精孔中心下刀 / "
              "外形刀心轨迹 R4.1·R4.0（无 G41）/ 内角 R1.5 / 单 S / M5 Z-13.66 / 人工攻丝 / 仿真 0/0 + 3 注入 通过")

        # ---- 第 21 项：TMC2400-09M-A01-002-003-B 脚杯座2（SUS303 215×65×12，吸盘 OP10 + 翻面 OP20）----
        # 口径：9 组 STEP 核销；3×(Φ6.6+Φ11↓6.8)、4×M8-Φ6.8、M16-Φ14+C1；全孔/外形留 0.30 底膜翻滚面去膜；
        # 外形刀心轨迹 R5.2/R5.0 四角 C2 无 G41/G40；手攻 M8×4/M16×1；仿真 OP20 翻面链式与 STEP 0/0/0。
        _pf = load_spec(os.path.join(HERE, "specs", "foot2.py"))
        if _pf.check():
            fails.append("脚杯座2 spec 自检不过：%s" % _pf.check()[:2])
        if _pf.mode != "table" or _pf.offset_via != "direct" or _pf.coord != "G54":
            fails.append("脚杯座2 应为 table+direct+G54")
        if sorted(_pf.manual) != ["tap_m16", "tap_m8"]:
            fails.append("脚杯座2 人工工步应为 tap_m8/tap_m16")
        if [o.tool for o in _pf.jobs[0].ops] != [24, 1, 7, 8, 9, 10, 11, 18]:
            fails.append("脚杯座2 OP10 刀序不对：%s" % [o.tool for o in _pf.jobs[0].ops])
        if [o.tool for o in _pf.jobs[1].ops] != [24, 18, 21, 22]:
            fails.append("脚杯座2 OP20 刀序不对：%s" % [o.tool for o in _pf.jobs[1].ops])
        if len(_pf.cover) != 9:
            fails.append("脚杯座2 STEP 核销应 9 组：%d" % len(_pf.cover))
        _nf = mk_nc.gen(_pf)
        if sorted(_nf) != ["O0010.nc", "O0020.nc"]:
            fails.append("脚杯座2 应 2 支程序：%s" % sorted(_nf))
        _tf0, _tf1 = _nf["O0010.nc"], _nf["O0020.nc"]
        for pat in ("G1 Z0. F250.", "G99 G81 Z-2.00 R2. F100.",
                    "G3 I-0.300 J0. Z-12.70 F180.", "G3 I-0.400 J0. Z-12.70 F180.",
                    "G3 I-1.400 J0. Z-6.70 F300.", "G3 I-2.900 J0. Z-12.60 F280.",
                    "G3 I-1.500 J0. F300.", "G3 I-3.000 J0. F300.",
                    "G1 Z-3.17 F250.", "G1 Z-6.35 F250.",
                    "G2 X-111.177 Y34.177 I5.200 J0.000",
                    "G2 X-111.036 Y34.036 I5.000 J0.000",
                    "G2 I0. J-5.500 F150.", "G2 I0. J-7.000 F150.",
                    "G1 Z-1.00 F120."):
            if pat not in _tf0:
                fails.append("脚杯座2 O0010 缺行：%s" % pat)
        for pat in ("G1 Z0. F250.", "G2 I0. J-3.300 F150.", "G2 I0. J-3.400 F150.",
                    "G2 I0. J-7.000 F150.", "(=== REN GONG: TAP_M8", "(=== REN GONG: TAP_M16"):
            if pat not in _tf1:
                fails.append("脚杯座2 O0020 缺行：%s" % pat)
        if "G41" in _tf0 + _tf1 or "G40 G1" in _tf0 + _tf1:
            fails.append("脚杯座2 外形应刀心轨迹直出（不得有 G41/G40）")
        if "G83" in _tf0 + _tf1 or "G81" in _tf1:
            fails.append("脚杯座2 不得用 G83/G81 钻孔循环（仅 T1 中心钻 G81 点孔）")
        if _tf0.count("G3 I-0.400 J0. Z-12.70 F180.") != 4 or _tf0.count("G3 I-0.300 J0. Z-12.70 F180.") != 3:
            fails.append("脚杯座2 Φ6.8×4 / Φ6.6×3 螺旋铣深度/数量不对")
        for _txt in (_tf0, _tf1):
            if "S5000 M03" in _txt or "#5241" in _txt or "G52" in _txt or "M01" in _txt or "[K:" in _txt:
                fails.append("脚杯座2 NC 不应有 S5000/宏/G52/M01/段标记")
        if len([l for l in _tf0.split("\n") if l.startswith("S") and l.endswith(" M03")]) != 8 or \
                len([l for l in _tf1.split("\n") if l.startswith("S") and l.endswith(" M03")]) != 2:
            fails.append("脚杯座2 每把刀应只输出 1 个工艺 S")
        if chk_nc.audit_frame(_pf, _nf, verbose=False) or chk_nc.audit_syntax(_pf, _nf, verbose=False):
            fails.append("脚杯座2 坐标系/语法审计失败")
        _mef, _mhf = chk_nc.audit_manual(_pf, _nf, verbose=False)
        if _mef or sorted(_mhf) != ["tap_m16", "tap_m8"]:
            fails.append("脚杯座2 人工终检不对：err=%s hit=%s" % (_mef, _mhf))
        _ef = _sim.verify(_pf, _nf, verbose=False)
        if _ef:
            fails.append("脚杯座2 仿真验证未通过：%s" % _ef[:2])
        # 故障注入：T7 Φ6.8 螺旋铣全部压浅到 Z-9.50（应留 2.5mm 残料）→ 翻面后与 STEP 比对应报残留
        import re as _re_s
        _a = _tf0.index("(=== T7"); _b = _tf0.index("(=== T8", _a)
        _blk = _re_s.sub(r"(G3 I-0\.400 J0\. Z)-[\d.]+", r"\1-9.50", _tf0[_a:_b])
        _badf = dict(_nf)
        _badf["O0010.nc"] = _tf0[:_a] + _blk + _tf0[_b:]
        if not any("漏" in x for x in _sim.verify(_pf, _badf, verbose=False)):
            fails.append("脚杯座2 仿真未抓到故障注入（Φ6.8 螺旋铣压浅到 Z-9.50 应报遗漏）")
        print("脚杯座2 吸盘+翻面 / 0.30 底膜 / Φ6.6·Φ6.8·Φ11·Φ14 螺旋铣 / 外形刀心 R5.2·R5.0 四角C2 / "
              "两面倒角 C0.5·C1 / 人工 M8·M16 / 仿真 0/0/0 + 故障注入 通过")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print()
    if fails:
        print("自检失败 %d 项：" % len(fails))
        for f in fails:
            print("  !", f)
        sys.exit(1)
    print("自检全部通过（%d 项基线）" % 21)


if __name__ == "__main__":
    main()
