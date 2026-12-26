#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CNC 工具链统一入口（可独立部署，不依赖 WorkBuddy 运行环境）。

用法：
    python3 cnc.py run specs/<件>.py <输出目录> [--ref 客户.step] [--keep-step] [--no-build]
    python3 cnc.py new <图号>
    python3 cnc.py step   specs/<件>.py <输出目录>
    python3 cnc.py nc     specs/<件>.py <输出目录>
    python3 cnc.py check-step <file.step> [--spec specs/<件>.py]
    python3 cnc.py check-nc   <输出目录> --spec specs/<件>.py
    python3 cnc.py views  specs/<件>.py <输出目录>
    python3 cnc.py preview <file.xlsx> [--out 目录]
    python3 cnc.py cmp <参考.step> <被比.step> [--dev --diag]
    python3 cnc.py selftest
    python3 cnc.py doctor

自我迭代：
    python3 cnc.py log "标题" --what 现象 --why 根因 --fix 固化 [--part 件号] [--kind 类别]
    python3 cnc.py lessons [--limit N] [--grep 关键词]
    python3 cnc.py bump [patch|minor|major] [--note 说明] [--skip-check]
    python3 cnc.py pack [--dest 目录]
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import zipfile

KIT = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(KIT)
SPECS = os.path.join(KIT, "specs")
PY = sys.executable

NAME = os.path.basename(ROOT)
VERSION_F = os.path.join(ROOT, "VERSION")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")
LESSONS = os.path.join(ROOT, "references", "lessons.md")

LESSONS_HEAD = """# 迭代日志（append-only）

每次交付后 `cnc log` 追加一条，**必须写根因**。只写现象等于没记，下次照样复现。
重复出现的坑合并进 `references/pitfalls.md`（提炼成规则）后，可删掉对应条目。
"""


def _run(script, args):
    """用当前解释器跑工具链里的脚本，透传退出码。"""
    p = subprocess.run([PY, os.path.join(KIT, script)] + list(args))
    return p.returncode


def version():
    try:
        return open(VERSION_F, encoding="utf-8").read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _read(p, default=""):
    try:
        return open(p, encoding="utf-8").read()
    except OSError:
        return default


def cmd_new(a):
    src = os.path.join(SPECS, "_template.py")
    dst = a.spec if a.spec.endswith(".py") else os.path.join(SPECS, a.spec + ".py")
    if os.path.exists(dst) and not a.force:
        print("已存在：%s（加 --force 覆盖）" % dst)
        return 1
    shutil.copyfile(src, dst)
    print("已创建：%s\n下一步：按图纸把 L/W/T、孔槽、毛坯填进去。" % dst)
    return 0


def cmd_run(a):
    args = [a.spec, a.outdir]
    if a.ref:
        args += ["--ref", a.ref]
    if a.keep_step:
        args.append("--keep-step")
    if a.no_build:
        args.append("--no-build")
    return _run("run_all.py", args)


def cmd_step(a):
    return _run("mk_step.py", [a.spec, a.outdir])


def cmd_nc(a):
    return _run("mk_nc.py", [a.spec, a.outdir])


def cmd_check_step(a):
    args = [a.step]
    if a.spec:
        args += ["--spec", a.spec]
    if a.quiet:
        args.append("--quiet")
    return _run("chk_step.py", args)


def cmd_check_nc(a):
    return _run("chk_nc.py", [a.outdir, "--spec", a.spec])


def cmd_views(a):
    return _run("views.py", [a.spec, a.outdir])


def cmd_cover(a):
    """STEP 特征核销：列出全部面特征并对照 spec.cover 核销（防漏倒角/漏去料）。"""
    args = []
    if getattr(a, "spec", None):
        args.append(a.spec)
    args += ["--ref", a.ref]
    return _run("chk_cover.py", args)


def cmd_preview(a):
    args = [a.xlsx]
    if a.out:
        args += ["--out", a.out]
    return _run("xlsx_preview.py", args)


def cmd_cmp(a):
    args = [a.ref, a.cand]
    if a.dev:
        args.append("--dev")
    if a.diag:
        args.append("--diag")
    return _run("cmp_step.py", args)


def cmd_selftest(a):
    return _run("selftest.py", [])


# ---------------------------------------------------------------- 自我迭代
def _lessons():
    """解析 lessons.md 成 [(标题行, 正文)]，按文件顺序。"""
    txt = _read(LESSONS)
    out = []
    for chunk in re.split(r"(?m)^## ", txt)[1:]:
        head, _, body = chunk.partition("\n")
        out.append((head.strip(), body.rstrip()))
    return out


def cmd_log(a):
    now = datetime.datetime.now()
    head = "%s %s · %s · %s" % (now.strftime("%Y-%m-%d %H:%M"),
                                a.part or "—", a.kind or "未分类", a.title)
    body = []
    if a.what:
        body.append("- 现象：%s" % a.what)
    if a.why:
        body.append("- 根因：%s" % a.why)
    if a.fix:
        body.append("- 固化：%s" % a.fix)
    if not a.why:
        body.append("- 根因：**未填** —— 只记现象下次仍会复现，请补 `--why`")

    os.makedirs(os.path.dirname(LESSONS), exist_ok=True)
    new = not os.path.exists(LESSONS)
    with open(LESSONS, "a", encoding="utf-8") as f:
        if new:
            f.write(LESSONS_HEAD)
        f.write("\n## %s\n%s\n" % (head, "\n".join(body)))

    print("已记录：%s" % head)
    if a.fix:
        print("固化点：%s" % a.fix)
    if not a.why:
        print("!! 缺根因。补上再继续，否则这条记录没有迭代价值。")
    if not a.fix:
        print("!! 缺固化动作。改库要加 selftest 断言，改规则要写进 references/。")
    n = len(_lessons())
    print("累计 %d 条。收尾：`cnc bump patch --note \"...\"` 升版并重打包。" % n)
    return 0


def cmd_lessons(a):
    ls = _lessons()
    if a.grep:
        ls = [x for x in ls if a.grep in x[0] or a.grep in x[1]]
    if not ls:
        print("（暂无记录。交付后出过问题就用 `cnc log` 记一条）")
        return 0
    show = ls[-a.limit:] if a.limit > 0 else ls
    for head, body in show:
        print("## " + head)
        if body:
            print(body)
        print()
    print("共 %d 条，显示 %d 条 ｜ 版本 v%s" % (len(ls), len(show), version()))
    return 0


def cmd_bump(a):
    cur = version()
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", cur)
    if not m:
        print("VERSION 内容不合法：%r（应为 X.Y.Z）" % cur)
        return 1
    x, y, z = (int(v) for v in m.groups())
    if a.part == "major":
        x, y, z = x + 1, 0, 0
    elif a.part == "minor":
        y, z = y + 1, 0
    else:
        z += 1
    new = "%d.%d.%d" % (x, y, z)

    if not a.skip_check:
        print("== 升版前跑 selftest（不通过就拒绝升版）")
        if _run("selftest.py", []) != 0:
            print("!! selftest 未通过，版本保持 v%s。先修库、补断言，再升版。" % cur)
            return 1

    with open(VERSION_F, "w", encoding="utf-8") as f:
        f.write(new + "\n")

    entry = "## v%s · %s\n\n- %s\n" % (
        new, datetime.date.today().isoformat(),
        a.note or "（未写说明）")
    old = _read(CHANGELOG, "# 变更记录\n")
    head, sep, rest = old.partition("\n## v")
    txt = (head.rstrip() + "\n\n" + entry + "\n## v" + rest) if sep \
        else (head.rstrip() + "\n\n" + entry)
    with open(CHANGELOG, "w", encoding="utf-8") as f:
        f.write(txt)

    print("v%s → v%s" % (cur, new))
    print("下一步：`cnc pack` 重打包，服务器上覆盖旧版。")
    return 0


def cmd_pack(a):
    dest = os.path.abspath(a.dest or os.path.join(ROOT, "dist"))
    os.makedirs(dest, exist_ok=True)
    zpath = os.path.join(dest, "%s-%s.zip" % (NAME, version()))
    skip = {os.path.abspath(os.path.join(ROOT, "dist"))}
    n = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs
                       if d != "__pycache__"
                       and os.path.abspath(os.path.join(root, d)) not in skip]
            for fn in sorted(files):
                if fn.endswith(".pyc") or fn in (".DS_Store",):
                    continue
                p = os.path.join(root, fn)
                z.write(p, os.path.join(NAME, os.path.relpath(p, ROOT)))
                n += 1
    kb = os.path.getsize(zpath) / 1024.0
    print("已打包 %d 个文件 → %s（%.0f KB）" % (n, zpath, kb))

    with zipfile.ZipFile(zpath) as z:
        names = set(z.namelist())
    need = ["SKILL.md", "install.sh", "bin/cnc", "scripts/cnc.py",
            "VERSION", "references/lessons.md"]
    miss = [x for x in need if "%s/%s" % (NAME, x) not in names]
    if miss:
        print("!! 包内缺：%s" % ", ".join(miss))
        return 1
    print("包内自检通过：%d 项，入口/版本/迭代日志齐全" % len(names))
    return 0


def cmd_doctor(a):
    print("版本        v%s（%s）" % (version(), NAME))
    print("Python      %s" % sys.version.split()[0])
    if sys.version_info < (3, 8):
        print("  !! 需要 Python 3.8+")
    for mod in ("openpyxl", "PIL"):
        try:
            m = __import__(mod)
            print("%-11s %s" % (mod, getattr(m, "__version__", "ok")))
        except Exception as e:
            print("%-11s 缺失（%s）" % (mod, e))
    try:
        import chk_step
        fc = chk_step.freecad_cmd()
        print("FreeCAD     %s" % (fc or "未安装（体积复核降级为自算，建议装）"))
    except Exception as e:
        print("FreeCAD     检查失败：%s" % e)
    try:
        import views
        print("中文字体    %s" % views.FP)
    except Exception as e:
        print("中文字体    不可用：%s" % e)
    print("spec 目录   %s（%d 个）" % (SPECS, len(
        [f for f in os.listdir(SPECS) if f.endswith(".py") and not f.startswith("_")])))

    ls = _lessons()
    print("迭代日志    %d 条%s" % (
        len(ls), ("  最近：" + ls[-1][0]) if ls else ""))

    # 双套拷贝最怕分叉：本机另有一份 ~/WorkBuddy/cnc_kit 时直接比文件
    kit2 = os.path.expanduser("~/WorkBuddy/cnc_kit")
    if os.path.isdir(kit2) and os.path.abspath(kit2) != ROOT:
        diff = []
        for fn in sorted(os.listdir(KIT)):
            if not fn.endswith(".py"):
                continue
            p1, p2 = os.path.join(KIT, fn), os.path.join(kit2, fn)
            if os.path.exists(p2):
                if open(p1, "rb").read() != open(p2, "rb").read():
                    diff.append(fn)
        print("与 cnc_kit  %s" % ("一致" if not diff else "分叉：" + ", ".join(diff)))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="cnc", description="板类铝件 CNC 编程工具链")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("new", help="从模板新建 spec")
    p.add_argument("spec", help="图号（写到 specs/<图号>.py）或完整路径")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("run", help="跑全链（几何→STEP→NC→检查→人工终检）")
    p.add_argument("spec")
    p.add_argument("outdir")
    p.add_argument("--ref", help="客户标准 STEP")
    p.add_argument("--keep-step", action="store_true", help="自建校验件留到 _internal/")
    p.add_argument("--no-build", action="store_true", help="不建自建件（阶梯件必须）")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("step", help="只生成自建校验 STEP")
    p.add_argument("spec")
    p.add_argument("outdir")
    p.set_defaults(fn=cmd_step)

    p = sub.add_parser("nc", help="只生成 NC")
    p.add_argument("spec")
    p.add_argument("outdir")
    p.set_defaults(fn=cmd_nc)

    p = sub.add_parser("check-step", help="STEP 自检")
    p.add_argument("step")
    p.add_argument("--spec")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(fn=cmd_check_step)

    p = sub.add_parser("check-nc", help="NC 自检")
    p.add_argument("outdir")
    p.add_argument("--spec", required=True)
    p.set_defaults(fn=cmd_check_nc)

    p = sub.add_parser("views", help="只出孔位图")
    p.add_argument("spec")
    p.add_argument("outdir")
    p.set_defaults(fn=cmd_views)

    p = sub.add_parser("cover", help="STEP 特征核销（列出全部特征，对照 spec.cover，防漏）")
    p.add_argument("spec", nargs="?")
    p.add_argument("--ref", required=True, help="客户标准件 STEP")
    p.set_defaults(fn=cmd_cover)

    p = sub.add_parser("preview", help="xlsx 版面预览/溢出检查")
    p.add_argument("xlsx")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_preview)

    p = sub.add_parser("cmp", help="两个 STEP 几何比对")
    p.add_argument("ref")
    p.add_argument("cand")
    p.add_argument("--dev", action="store_true")
    p.add_argument("--diag", action="store_true")
    p.set_defaults(fn=cmd_cmp)

    p = sub.add_parser("selftest", help="回归基线自检（改库后必跑）")
    p.set_defaults(fn=cmd_selftest)

    p = sub.add_parser("doctor", help="检查依赖/字体/FreeCAD/分叉")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("log", help="追加一条迭代记录（必须写根因）")
    p.add_argument("title", help="一句话标题，如「台阶面深度换算反了」")
    p.add_argument("--what", help="现象：什么表现/哪一步报的")
    p.add_argument("--why", help="根因：为什么会错（必填，否则这条没价值）")
    p.add_argument("--fix", help="固化：改了哪个文件/加了哪条断言/写了哪份规则")
    p.add_argument("--part", help="件号")
    p.add_argument("--kind", default="未分类",
                   help="类别：库缺陷 / spec数据 / 工艺 / 工单 / 视图 / 图纸冲突")
    p.set_defaults(fn=cmd_log)

    p = sub.add_parser("lessons", help="查看迭代日志")
    p.add_argument("--limit", type=int, default=10, help="显示末 N 条（0=全部）")
    p.add_argument("--grep", help="按关键词过滤")
    p.set_defaults(fn=cmd_lessons)

    p = sub.add_parser("bump", help="升版 + 写 CHANGELOG（先跑 selftest）")
    p.add_argument("part", nargs="?", default="patch",
                   choices=["patch", "minor", "major"])
    p.add_argument("--note", help="本次变更说明")
    p.add_argument("--skip-check", action="store_true",
                   help="跳过 selftest（仅改文案时用，改库禁止）")
    p.set_defaults(fn=cmd_bump)

    p = sub.add_parser("pack", help="打包成可分发的 zip")
    p.add_argument("--dest", help="输出目录（默认 <skill>/dist）")
    p.set_defaults(fn=cmd_pack)

    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
