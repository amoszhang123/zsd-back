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
        print("!! 复合件（表驱动工序）：跳过自建件，几何以客户 STEP 为准")
    if board.stepped and not nobuild:
        nobuild = True
        print("!! 阶梯件：跳过自建件（mk_step 只支持等厚板），几何以客户 STEP 为准")
    os.makedirs(outdir, exist_ok=True)

    # 内部校验件：不写进交付目录（标准 STEP 由客户给，我方不交付模型）
    tmpd = tempfile.mkdtemp(prefix="cncgate_")
    step_in = os.path.join(tmpd, board.name + ".step")

    if nobuild:
        print("=" * 64)
        print("1/5  跳过自建件；用客户 STEP 做几何核对")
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
        print("1/5  几何自检件（内部用，不交付）")
        mk_step.build(board, step_in)

        print("=" * 64)
        print("2/5  STEP 自检（拓扑 / 体积反算）")
        r = chk_step.check(step_in, board.volume_analytic)
        if r["err"]:
            print("!! 拓扑错误，停止")
            sys.exit(1)
        if r["dev"] is not None and abs(r["dev"]) > 0.5:
            print("!! 体积偏差 %.2f%% 超 0.5%%，停止" % r["dev"])
            sys.exit(1)

    print("=" * 64)
    print("3/5  NC 生成")
    for k, v in mk_nc.gen(board).items():
        with open(os.path.join(outdir, k), "w", encoding="ascii") as fh:
            fh.write(v)
        print("  %-10s %5d 行" % (k, v.count("\n")))

    # 孔位图也随全链一起出：独立部署时用户不必再记一条命令；
    # views.draw 自带排版断言，不通过就停（文字越界/尺寸重叠/特征漏画）
    import views
    sz = views.draw(board, os.path.join(outdir, "img_views.png"))
    print("  %-10s %dx%d" % ("img_views.png", sz[0], sz[1]))

    print("=" * 64)
    print("4/5  NC 检查")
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
    print("5/5  人工工步终检")
    merr, mhit = chk_nc.audit_manual(board, outdir)
    for e in merr:
        print("  !! " + e)
    if merr:
        print("!! 人工工步自检不通过，停止")
        sys.exit(1)

    over, badimg = [], []
    for f in os.listdir(outdir):
        if f.endswith(".xlsx") and not f.startswith("~"):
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
