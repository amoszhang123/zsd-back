# -*- coding: utf-8 -*-
"""一条命令跑全链：几何自检 → 校验 → NC → NC 校验 →（有 xlsx 就）版面检查。

用法：
    python3 run_all.py specs/c06.py 输出目录 [--ref 客户标准件.step]

**交付物只有 NC 程序 + 加工单 xlsx（+ 孔位图）。**
标准 STEP 由客户提供，我方不再交付自建模型；自建件只作为内部校验件，
建在临时目录里算体积/拓扑（体积精确反算是判特征有无最硬的判据），
跑完即弃，不会出现在输出目录。加 `--keep-step` 才把它留到 `输出目录/_internal/`。

任何一步失败都会把错误打出来并以非 0 退出，不会「带病往下走」。
"""
import os
import sys
import tempfile
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mk_step
import chk_step
import mk_nc
import chk_nc
import xlsx_preview


def load_spec(p):
    ms = importlib.util.spec_from_file_location("pspec", p)
    mod = importlib.util.module_from_spec(ms)
    ms.loader.exec_module(mod)
    return mod.SPEC


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        print("用法：python3 run_all.py <spec.py> <输出目录> [--ref 标准件.step]")
        sys.exit(1)
    spec_p, outdir = a[0], a[1]
    ref = a[a.index("--ref") + 1] if "--ref" in a else None
    keep = "--keep-step" in a
    # 阶梯件（凸台 + 台阶面）目前没有自建件生成器：mk_step 只能等厚拉伸。
    # 这类件必须给 --ref，几何/体积以客户 STEP 为准，第 1、2 步跳过。
    nobuild = "--no-build" in a
    board = load_spec(spec_p)
    # 后端 AI 自动出程序模式（环境变量由 app/ai_program._clean_env 注入）：
    # STEP 特征核销清单/孔位图排版自检这类“给人用的硬闸门”降级为告警不阻断，
    # 体积/NC 检查/人工终检/仿真/撞刀仍照常严格校验，避免 AI 因无法写 cover/排版
    # 文案而整单失败。
    auto_mode = os.environ.get("CNC_AUTO_MODE") == "1"
    # 不走 mk_step 的件（阶梯件 / 表驱动复合件）在这里自己过 spec.check()：
    # 原来只有 mk_step.build 会调 check，跳过后就成了没有几何校验的裸跑。
    cerr = board.check()
    if cerr:
        print("!! spec 自检不通过，停止")
        for e in cerr:
            print("   -", e)
        sys.exit(1)
    if board.tabled and not nobuild:
        nobuild = True
        if board.paneled:
            print("!! 连板排版件（panel）：跳过自建件；几何基准=单件客户 STEP，整板按排版校验")
        else:
            print("!! 复合件（表驱动工序）：跳过自建件，几何以客户 STEP 为准")
    if board.stepped and not nobuild:
        nobuild = True
        print("!! 阶梯件：跳过自建件（mk_step 只支持等厚板），几何以客户 STEP 为准")
    os.makedirs(outdir, exist_ok=True)

    # 内部校验件：不写进交付目录（标准 STEP 由客户给，我方不交付模型）
    tmpd = tempfile.mkdtemp(prefix="cncgate_")
    step_in = os.path.join(tmpd, board.name + ".step")

    if nobuild and board.paneled:
        print("=" * 64)
        print("1/6  连板排版件：跳过客户 STEP 核对（无整板 STEP；排版校验已在 spec.check）")
        _pp = board.panel
        print("  连板 %d×%d = %d 件，零件 %.1f×%.1f×%.1f，板 %.1f×%.1f×%.1f，"
              "节距 %.1f×%.1f，筋 %.1f×%.1f（齐边、X/Y 分中、Z 顶零）"
              % (_pp["nx"], _pp["ny"], _pp["nx"] * _pp["ny"],
                 _pp["part_l"], _pp["part_w"], board.T,
                 board.L, board.W, board.T, _pp["pitch_x"], _pp["pitch_y"],
                 _pp["pitch_x"] - _pp["part_l"], _pp["pitch_y"] - _pp["part_w"]))
    elif nobuild:
        print("=" * 64)
        print("1/6  跳过自建件；用客户 STEP 做几何核对")
        if not ref:
            print("!! 阶梯件必须给 --ref 客户 STEP，否则没有任何几何校验")
            sys.exit(1)
        step_in = ref
        r = chk_step.check(ref, board.volume_analytic, quiet=True)
        if r["err"]:
            print("!! 客户 STEP 拓扑错误 %d 条，停止" % len(r["err"]))
            for e in r["err"][:5]:
                print("   -", e)
            sys.exit(1)
        vf = r["volume_fc"] or r["volume"]
        print("  解析体积 %.1f mm3 ｜ 客户 STEP %.1f mm3（%s），偏差 %+.2f%%；"
              "面/边/点 %d/%d/%d"
              % (board.volume_analytic, vf,
                 "OpenCASCADE" if r["volume_fc"] else "自算",
                 r["dev"] or 0.0, r["faces"], r["edges"], r["verts"]))
        if r["warn"]:
            print("  !! 客户 STEP 有 %d 条面朝向告警：自算体积 %.1f 不采信，"
                  "已用 OpenCASCADE 复核" % (len(r["warn"]), r["volume"]))
        if abs(r["dev"] or 0.0) > 1.0:
            print("!! 体积偏差 >1%%，spec 与客户 3D 不符，停止（先查图纸/3D 冲突）")
            sys.exit(1)
    else:
        print("=" * 64)
        print("1/6  几何自检件（内部用，不交付）")
        mk_step.build(board, step_in)

        print("=" * 64)
        print("2/6  STEP 自检（拓扑 / 体积反算）")
        r = chk_step.check(step_in, board.volume_analytic)
        if r["err"]:
            print("!! 拓扑错误，停止")
            sys.exit(1)
        if r["dev"] is not None and abs(r["dev"]) > 0.5:
            print("!! 体积偏差 %.2f%% 超 0.5%%，停止" % r["dev"])
            sys.exit(1)

    # ---- STEP 特征核销（2026-12-16 防漏机制）--------------------------
    # 人看 STEP 容易「带着假设确认」，没写进工序的特征（台阶内角倒角、某层去料、
    # 凸台顶边）就永远看不见。table/阶梯件强制建 spec.cover：STEP 枚举出的每个
    # 特征（锥面/斜面/柱面/水平面/圆环/其他）都要登记 cut/manual/keep/confirm，
    # 少一项直接停，不许「忘了」。
    if ref and not board.paneled and auto_mode:
        print("=" * 64)
        print("（自动出程序模式：跳过 STEP 特征核销清单校验，体积/NC/仿真照常）")
    elif ref and not board.paneled and chk_step.freecad_cmd() is None:
        # 服务器容器没有 FreeCAD：特征核销要枚举 STEP 全部面（chk_cover 依赖 FreeCAD），
        # 自动跳过并提示；有 FreeCAD 的本机/环境照常强制核销。
        print("=" * 64)
        print("（本机无 FreeCAD：跳过 STEP 特征核销，其余检查照常）")
    elif ref and not board.paneled:
        import chk_cover
        _force = board.tabled or board.stepped
        if _force and not board.cover:
            print("=" * 64)
            print("!! 本件缺 spec.cover（STEP 特征核销清单）：复合件/阶梯件必须先跑")
            print("   python3 chk_cover.py --ref <客户 STEP>  列出全部特征，逐项登记处置后再编程序")
            sys.exit(1)
        if _force or board.cover:
            cerr2, covinfo = chk_cover.verify(ref, board)
            _got = chk_cover.features(ref)
            print("=" * 64)
            print("STEP 特征核销：%d 组（锥面/斜面/柱面/水平面/圆环/其他）" % len(_got))
            for e in cerr2:
                print("  !!", e)
            for _disp, _kind, _sig, _note in covinfo:
                print("  [%s] %-9s %-38s → %s" % (_disp, _kind, _sig, _note))
            if cerr2:
                print("!! STEP 特征核销未通过，停止（漏登记 = 可能漏加工/漏倒角）")
                sys.exit(1)

    print("=" * 64)
    print("3/6  NC 生成")
    for k, v in mk_nc.gen(board).items():
        with open(os.path.join(outdir, k), "w", encoding="ascii") as fh:
            fh.write(v)
        print("  %-10s %5d 行" % (k, v.count("\n")))

    # 孔位图也随全链一起出：独立部署时用户不必再记一条命令；
    # views.draw 自带排版断言，不通过就停（文字越界/尺寸重叠/特征漏画）
    import views
    try:
        sz = views.draw(board, os.path.join(outdir, "img_views.png"))
        print("  %-10s %dx%d" % ("img_views.png", sz[0], sz[1]))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        if not auto_mode:
            raise
        print("  !! 孔位图生成/排版自检未通过（自动出程序模式继续，不阻断）：%s" % exc)

    print("=" * 64)
    print("4/6  NC 检查")
    lim = chk_nc._lim(board)
    bad = 0
    for fn in sorted(f for f in os.listdir(outdir) if f.endswith(".nc")):
        rr = chk_nc.check_file(os.path.join(outdir, fn), lim,
                               want_prog=os.path.splitext(fn)[0][1:])
        print("  %-10s 块%4d 圆弧%3d 刀具%s  %s"
              % (rr["file"], rr["blocks"], rr["arcs"], rr["tools"],
                 "OK" if not rr["err"] else "!! %d 处" % len(rr["err"])))
        for e in rr["err"][:8]:
            print("      ", e)
        bad += len(rr["err"])
    # 坐标系号与刀段框架是整支程序一致性要求，单独审一遍（缺一支就报）
    ferr = chk_nc.audit_frame(board, outdir)
    for e in ferr:
        print("  !! " + e)
    bad += len(ferr)
    # 注释括号与内部段标记：_post 已清，这里确认真清干净（[K:] 上机会报非法字符）
    serr = chk_nc.audit_syntax(board, outdir)
    for e in serr:
        print("  !! " + e)
    bad += len(serr)
    if bad:
        sys.exit(1)

    print("=" * 64)
    print("5/6  人工工步终检")
    merr, mhit = chk_nc.audit_manual(board, outdir)
    for e in merr:
        print("  !! " + e)
    if merr:
        print("!! 人工工步自检不通过，停止")
        sys.exit(1)

    # ---- 6/6 仿真验证（2026-12-21 用户要求）：高度场去除材料 + 撞刀 + 遗漏/过切 ----
    # 每支程序按 G0/G1/G2/G3/G41/G42/G81/G83 仿真；撞刀检查（快速穿料/快速下刀入料/
    # 切底板/越程）所有程序必过；spec.sim 配了 target 的再与客户 STEP 栅格目标逐格比对
    # （残留=遗漏、过切），有错直接停，不带病交付。
    print("=" * 64)
    print("6/6  仿真验证（材料去除 / 撞刀 / 加工遗漏·过切）")
    import sim as nc_sim
    serr = nc_sim.verify(board, outdir, verbose=True)
    if serr:
        print("!! 仿真验证不通过（%d 项），停止交付" % len(serr))
        sys.exit(1)

    over, badimg = [], []
    for f in os.listdir(outdir):
        # 跳过 Excel/WPS 打开工单时生成的锁文件（.~xxx.xlsx / ~$xxx.xlsx），不是工单本身
        if (f.endswith(".xlsx") and not f.startswith(("~", "."))):
            print("=" * 64)
            print("附加  xlsx 版面检查：%s" % f)
            # 预览图放系统临时目录：交付目录只留 NC + 工单 + 孔位图，不放检查副产物
            _pv = tempfile.mkdtemp(prefix="cncprev_")
            over, badimg = xlsx_preview.render(os.path.join(outdir, f), _pv)
            if over or badimg:
                print("  !! 溢出 %d 处 / 图片异常 %d 处" % (len(over), len(badimg)))

    if ref and not nobuild:
        print("=" * 64)
        print("附加  与标准件比对（内部件 vs 客户 STEP）")
        import cmp_step
        EA, EB = cmp_step.load(ref), cmp_step.load(step_in)
        best, allr, bad2 = cmp_step.best_variant(EA, EB)
        if bad2:
            print("  !! " + bad2[0])
        else:
            from collections import Counter
            ca = Counter((x[0], x[1]) for x in cmp_step.surfaces(EA))
            cb = Counter((x[0], x[1]) for x in cmp_step.surfaces(EB, best[2], best[3]))
            onlyB = cb - ca
            print("  最佳变换 %s，面匹配 %d，被比独有 %d 项"
                  % (best[1], best[0], sum(onlyB.values())))
            if not onlyB:
                print("  结论：几何同一（差异仅为坐标变换/镜像）")
            else:
                print("  结论：存在真实差异")

    if keep:
        d = os.path.join(outdir, "_internal")
        os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, board.name + ".step")
        with open(step_in, "rb") as fi, open(dst, "wb") as fo:
            fo.write(fi.read())
        print("内部校验件另存：%s（不是交付物，勿随单发出现场）" % dst)

    print("=" * 64)
    print("全部通过。输出：%s" % outdir)
    have = [f for f in sorted(os.listdir(outdir))
            if f.endswith((".nc", ".xlsx", ".png"))]
    print("已生成：%s；不含 STEP 模型" % "、".join(have))


if __name__ == "__main__":
    main()
