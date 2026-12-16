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
            nc_blocks={"O0005.nc": 41, "O0010.nc": 327, "O0020.nc": 83, "O0030.nc": 83},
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

        # 任意螺纹规格人工攻丝（v0.3.9，2026-12-16 用户要求）：
        # M3/M6 等不在丝锥表里的螺纹也能写进 manual，程序只钻底孔、攻丝裁段留痕。
        from spec import Board, Hole, SideHole
        ab = Board(
            name="TEST_M3_M6", title="TEST", L=80.0, W=50.0, T=10.0, corner=0.0,
            holes=[Hole(20.0, 25.0, 1.25, thread=3.0),
                   Hole(50.0, 25.0, 2.5, thread=6.0)],
            side_holes=[SideHole("L", y=25.0, z=5.0, r=1.25, depth=15.0,
                                 thread_depth=10.0, thread=3.0)],
            blank=(90.0, 60.0, 12.0), offset_via="g52",
            manual=("tap_m3", "tap_m6", "side_tap"),
        )
        if ab.check():
            fails.append("M3/M6 人工攻丝 spec 自检报错：%s" % ab.check()[0])
        anc = mk_nc.gen(ab)
        aerrs, ahits = chk_nc.audit_manual(ab, anc, verbose=False)
        if aerrs:
            fails.append("M3/M6 人工攻丝终检失败：%s" % aerrs[0])
        if ahits != ["tap_m3", "tap_m6", "side_tap"]:
            fails.append("M3/M6 人工命中不对：%r" % (ahits,))
        _all_anc = "\n".join(anc.values())
        for _need in ("REN GONG: TAP_M3", "REN GONG: TAP_M6", "REN GONG: SIDE_TAP"):
            if _need not in _all_anc:
                fails.append("M3/M6 人工攻丝缺留痕 %s" % _need)
        if "G84" in _all_anc or "M29" in _all_anc:
            fails.append("M3/M6 人工攻丝程序里仍有 G84/M29（没裁干净）")
        am = os.path.join(d, "m3m6")
        os.makedirs(am, exist_ok=True)
        for k, v in anc.items():
            with open(os.path.join(am, k), "w", encoding="ascii") as fh:
                fh.write(v)
        _alim = chk_nc._lim(ab)
        for _fn in sorted(anc):
            _rr = chk_nc.check_file(os.path.join(am, _fn), _alim,
                                    want_prog=os.path.splitext(_fn)[0][1:])
            if _rr["err"]:
                fails.append("M3/M6 %s NC 检查不通过：%s" % (_fn, _rr["err"][0]))
        if chk_nc.audit_frame(ab, anc, verbose=False):
            fails.append("M3/M6 刀段框架/坐标系审计不通过")
        print("任意螺纹人工攻丝 M3/M6 底孔+裁段留痕 通过")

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
                        and codes[i + 2] == "S5000 M03"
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
        nops = sum(len(j.ops) for j in tb.jobs)
        if nops != 13 or len(tb.jobs) != 2:
            fails.append("复合件工序表结构变了：%d 支程序 / %d 工步" % (len(tb.jobs), nops))
        tnc = mk_nc.gen_table(tb)
        # 2026-12-16 用户按真实加工单重排 OP10 为 9 工步：
        # ①面铣 ②中心钻 ③Φ5.5钻 ④Φ10平刀插孔 ⑤Φ12粗铣孔/断差 ⑥Φ12精铣孔/断差
        # ⑦所有倒角 ⑧Φ12粗外形 ⑨Φ12精外形（外形放最后，T5/T6 粗/精刀各跨两段）
        _keys = [op.key for j in tb.jobs for op in j.ops]
        if "mill_step11" in _keys or "cham45" in _keys:
            fails.append("0E26604217 已删的错工序又回来了（mill_step11/cham45）")
        _want10 = ["face_a", "spot_a", "drill55", "cbore10", "mill12_rough",
                   "mill12_finish", "cham_a", "outline_rough", "outline_finish"]
        _got10 = [op.key for op in tb.jobs[0].ops]
        if _got10 != _want10:
            fails.append("0E26604217 OP10 工步顺序/内容不符：%s" % _got10)
        _o10 = tb.jobs[0].ops
        if _o10[4].tool != 5 or _o10[7].tool != 5:
            fails.append("OP10 粗铣孔(⑤)与粗铣外形(⑧)须共用 T5，工步分开")
        if _o10[5].tool != 6 or _o10[8].tool != 6:
            fails.append("OP10 精铣孔(⑥)与精铣外形(⑨)须共用 T6，工步分开")
        _nc10 = tnc["O0010.nc"]
        for _bad in ("G76", "G41 D14", "D27.5", "D20 KUO", "D14 ZUAN"):
            if _bad in _nc10:
                fails.append("0E26604217 OP10 还残留旧工艺 %s（应为 Φ12 铣刀粗+精）" % _bad)
        if "G1 Z-5.7 F80." not in _nc10 or "G41 D6" not in _nc10:
            fails.append("OP10 又缺 Φ10 平刀插孔或 D28 G41 D6 带补正精铣")
        if "G41 D5" not in _nc10 or "G1 Z-23.5 F300." not in _nc10 or "G1 Z-23.8 F300." not in _nc10:
            fails.append("OP10 又缺 Φ12 粗外形(D5=6.3 到 Z-23.5)或精外形(D6 到 Z-23.8，粘胶装夹)")
        if "G1 Z-13. F200." not in _nc10 or "G1 Y29.500 F400." not in _nc10:
            fails.append("OP10 又缺 13mm 断差 Z-13 精清")
        if "G41 D12" not in tnc["O0020.nc"] or "G1 Z-11.2 F250." not in tnc["O0020.nc"]:
            fails.append("0E26604217 OP20 U 形开口又没刀补或没贯通 Z-11.2")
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
        # 反例：把倒角改人工（T7 独用刀），程序必须整段裁掉并留痕，不许只加粗工单
        tb.manual = ("cham_a",)
        mnc = mk_nc.gen_table(tb)
        o10 = mnc["O0010.nc"]
        if "REN GONG: CHAM_A" not in o10 or "M06 T7" in o10:
            fails.append("复合件人工裁段没生效（留痕缺失或 T7 还在）")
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
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print()
    if fails:
        print("自检失败 %d 项：" % len(fails))
        for f in fails:
            print("  !", f)
        sys.exit(1)
    print("自检全部通过（%d 项基线）" % 15)


if __name__ == "__main__":
    main()
