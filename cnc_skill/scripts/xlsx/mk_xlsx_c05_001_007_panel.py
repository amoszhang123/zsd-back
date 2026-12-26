# -*- coding: utf-8 -*-
"""TMC6000SDT-76M-C05-001-007-A 滑块安装板 —— 24 件连板（4×6）程序加工单（A4 横向）

工步表、刀号、S/F、工时、刀排全部从 spec.jobs 反读；换刀链从出厂 NC 反读；
工时口径按用户 2026-12-14 定：只计程控切削，装夹/毛刺/首检/手工攻丝不计。

用法：python3 mk_xlsx_c05_001_007_panel.py [输出.xlsx]
"""
import os
import re
import sys
import math
import importlib.util
import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.worksheet.pagebreak import Break

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from spec import MANUAL_LABEL

_ms = importlib.util.spec_from_file_location(
    "c05_001_007_panelspec", os.path.join(HERE, "specs", "c05_001_007_panel.py"))
_m = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_m)
BOARD = _m.SPEC


def is_manual(key):
    return BOARD.manual_hit(key)


_DEF = ("/Users/amos.zhang/Downloads/程序/TMC6000SDT-76M-C05-001-007-A_滑块安装板_24连板_20261221/"
        "程序加工单_TMC6000SDT-76M-C05-001-007-A_滑块安装板_24连板_4x6.xlsx")
OUT = os.environ.get("XLSX_OUT") or (sys.argv[1] if len(sys.argv) > 1 else _DEF)
PNG = os.path.dirname(os.path.abspath(OUT)) + "/img_views.png"

FN = "微软雅黑"
TH = Side("thin", color="FF808080")
MD = Side("medium", color="FF404040")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
B_L = Border(left=MD, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
MAN = PatternFill("solid", fgColor="FFFCE4D6")

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False
for k, v in {"A": 8.0, "B": 22.0, "C": 8.8, "D": 9.2, "E": 6.5, "F": 6.0,
             "G": 6.0, "H": 9.5, "I": 6.5, "J": 8.5, "K": 7.2, "L": 5.5,
             "M": 5.0, "N": 42.5}.items():
    ws.column_dimensions[k].width = v


def put(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center",
        wrap=True, bd=B_ALL):
    cell = ws.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center", va="center"):
    if v is not None:
        put(r, c1, v, sz, b, fill, al, va)
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws.cell(r, c)
        cell.border = B_ALL
        if fill:
            cell.fill = fill


# ---------------------------------------------------------------- 表头
band(1, 1, 6, "程序加工单", 21, True, None, "center")
band(1, 7, 14,
     "① 本件为 24 件连板（4 列 × 6 行）：整板 442×486×9.5（毛坯厚 10，面铣去 0.5），"
     "单件 101.5×71×9.5 同向排 24 件；列距 113.5（筋 12）/ 行距 83（筋 12），边距 0（最外缘即板边）；"
     "一次装夹，1 支程序 O0010\n"
     "② 坐标系：G54 X/Y 分中（原点 = 板中心），Z 顶零（板顶面 Z0、底面 Z-9.5）；"
     "件原点 X −221/−107.5/6/119.5，Y −243/−160/−77/6/89/172；"
     "不用 G52、不用宏偏置，现场直接分中、对刀顶面\n"
     "③ Z 基准：顶面 Z0；通长槽深 1.5（Z-1.5）；Ø8 沉孔深 4.6（Z-4.6）；"
     "槽/外形切到 Z-9.30 留 0.20 底膜保持整板连接，拆件后去膜；通孔钻穿 Z-9.8（轻入底板 ≤0.3）\n"
     "④ 加粗＋淡橙底行 = 人工处理：M3×4/M4×4 攻丝（各 96 处）、侧面/端面 M4（7 处/件）拆件后手做；"
     "程序已裁段，只留 REN GONG 标记\n"
     "⑤ 每把刀封闭成一段：开始 G91 G28 Z0. → M06 Txx → G90 G00 G54 → S5000 M03 → "
     "G90 G00 G43 Z70. Hxx（H 与 T 同号）＋ M8；执行完 G0 Z50. → M05 → M09 → G80 → M00 无条件停。"
     "模板 S5000 只是起转，各刀工艺转速紧随其后覆盖生效\n"
     "⑥ 工序：FD63 面铣顶面 Z0 → D10-C 铣通长槽 12×1.5 → 倒角 D6 槽口 C0.2 → 中心钻点孔 14 处/件 → "
     "Φ2.5 钻 M3 底孔 4 → Φ3.3 钻 M4 底孔 4 → Φ4.5 钻通孔 6 → D8-J 铣 Ø8 沉孔 Z-4.6 → "
     "D10-C 粗外形留 0.2（3 层）→ D4-J 精外形至 Z-9.30（3 层）→ 人工：M3/M4 攻丝 + 侧面/端面 M4",
     7.2, False, None, "left")

put(2, 1, "材料", 9, True, GRAY, bd=B_L)
band(2, 2, 2, BOARD.material)
put(2, 3, "工件名称", 9, True, GRAY)
band(2, 4, 8, "TMC6000SDT-76M-C05-001-007-A  滑块安装板", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(2, c).border = B_ALL
put(2, 9, "编程员", 9, True, GRAY)
band(2, 10, 10, "—")
put(2, 11, "工件尺寸", 9, True, GRAY)
band(2, 12, 14, "442 X 486 X 9.5（24 件 4×6）")

put(3, 1, "加工数量", 9, True, GRAY, bd=B_L)
band(3, 2, 2, "24 件/板")
put(3, 3, "毛坯尺寸", 9, True, GRAY)
band(3, 4, 8, "442 X 486 X 10 铝板（单件 101.5×71×9.5）", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(3, c).border = B_ALL
put(3, 9, "工件层", 9, True, GRAY)
band(3, 10, 10, "1")
put(3, 11, "出单日期", 9, True, GRAY)
band(3, 12, 14, "2026-12-21")

put(4, 1, "工件设定", 9, True, GRAY, bd=B_L)
band(4, 2, 3, "G54 X/Y 分中，Z 顶零", 6.5)
put(4, 4, "装　夹", 9, True, GRAY)
band(4, 5, 9, "一次装夹：整板底面满贴高粘双面胶于可牺牲底板（板边=零件边，不夹钳口；"
     "24 件通孔会漏气，真空吸盘需封堵），槽/外形切到 Z-9.30 留 0.20 底膜", 6.5, False, None, "left")
for c in range(5, 10):
    ws.cell(4, c).border = B_ALL
put(4, 10, "排　版", 9, True, GRAY)
band(4, 11, 14, "24 件连板 4×6｜列距 113.5 / 行距 83 / 筋 12", 7.5, False)
for c in range(11, 15):
    ws.cell(4, c).border = B_ALL

# ---------------------------------------------------------------- 孔位表 / 首检
band(5, 1, 7, "① 孔位表（单件局部坐标 u,v，u 沿 101.5 长边 / v 沿 71；整板 = 局部 + 件原点）", 8, True, HEAD)
band(5, 9, 14, "② 首检清单（每批首件逐项打勾，OK 打 √）", 8, True, HEAD)
put(6, 1, "序", 8, True, HEAD)
put(6, 2, "孔 / 规格", 8, True, HEAD)
band(6, 3, 4, "位置（局部 u, v）", 8, True, HEAD)
band(6, 5, 7, "深 / 要求", 8, True, HEAD)

HOLES = [
    ("1", "4×M4 底孔 Φ3.3 贯穿", "(61,11) (61,60)\n(6,35.5) (55,35.5)",
     "贯穿 9.5；槽底 2 处穿 8 网壁；攻丝人工"),
    ("2", "4×M3 底孔 Φ2.5 贯穿", "(13.25,35.5) (38.25,35.5)\n(63.25,35.5) (88.25,35.5)",
     "贯穿 9.5（全部在槽底，穿 8 网壁）；攻丝人工"),
    ("3", "6×Φ4.5 贯穿 + Ø8 沉孔", "u 6/30.5/55；v 18.25/52.75",
     "Φ4.5 穿 9.5；Ø8 沉孔深 4.6（Z-4.6）；窄臂 4 处破外壁 0.25"),
    ("4", "通长槽 12(+0.1/0)×1.5", "u0~101.5，v29.5~41.5",
     "槽口两边 C0.2；槽底穿 8 网壁的 M3×4 / M4×2"),
    ("5", "侧面 4×M4↧8 / 端面 3×M4↧5", "u18.75 壁 v14.5/56.5；\nu81.5 壁 v0/71；\n端面 u101.5 v5.5/35.5/65.5",
     "人工·拆件后：Φ3.3↧10.1+Ø6×90°锪口（近端）/ Φ3.3↧7.1"),
    ("6", "外形 101.5×71（异形）", "窄臂 u0~44 v14.5~56.5\n宽段 u46~101.5 v0~71",
     "C2×4、R2×2；切至 Z-9.30 留 0.20 底膜"),
]
for i, (no, sp, pos, note) in enumerate(HOLES):
    r = 7 + i
    put(r, 1, no, 8)
    put(r, 2, sp, 7.5)
    band(r, 3, 4, pos, 7.0)
    band(r, 5, 7, note, 6.5, False, None, "left")
band(13, 1, 7, "整板坐标：件原点（左下角）= X −221/−107.5/6/119.5 × Y −243/−160/−77/6/89/172；"
     "孔位图见「孔位图」页（比例见页脚，A4 按 100% 打印勿缩放）", 6.5, False, None, "left")

QC = [
    "① 整板 442×486×9.5（毛坯 10 面铣 0.5）；24 件单件 101.5×71×9.5（异形 C2×4、R2×2）",
    "② 阵列：列原点 X −221/−107.5/6/119.5（列距 113.5），行原点 Y −243/−160/−77/6/89/172（行距 83），筋 12、边距 0",
    "③ 24×槽 12(+0.1/0)×1.5：局部 v29.5~41.5 全长，槽口两边 C0.2；槽内无毛刺、去膜干净",
    "④ 4×M4 Φ3.3 通孔 + 4×M3 Φ2.5 通孔（槽底穿 8 网壁）+ 6×Φ4.5 通孔/Ø8 沉孔深 4.6：位置见孔位表",
    "⑤ 外形精铣至 Z-9.30 留 0.2 底膜；窄臂 4 个 Ø8 沉孔破外壁 0.25（与外形自然形成，不许补焊打磨）",
    "⑥ 倒角：槽口两侧 C0.2（倒角刀）；C2×4、R2×2 由外形成形；未注棱边拆件后倒钝去毛刺",
    "⑦ M3 96 处 / M4 96 处人工手攻：通规全过、止规不过 2 牙；攻前吹净、抹攻丝油，螺纹清牙",
    "⑧ 拆件后单件厚 9.5±0.1、底面平；侧面 4×M4↧8 + 端面 3×M4↧5 二次装夹另做后通止规全过",
]
for i, t in enumerate(QC):
    band(6 + i, 9, 14, t, 7, False, None, "left")

# ---------------------------------------------------------------- 工步表（从 spec.jobs 反读）
put(14, 1, "程序名称", 8, True, HEAD, bd=B_L)
for c, h in zip(range(2, 15),
                ["刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
                 "余量（侧/底）", "装刀长", "夹持器名称", "避空长", "刀补", "时间", "备注"]):
    put(14, c, h, 8, True, HEAD)


def _zmin(op):
    """工步最深 Z 从 NC 正文反读（工单与程序同源，不另拍一个数）。"""
    zs = [float(x) for x in re.findall(r"\bZ(-?[\d.]+)", " ".join(op.lines))]
    return ("%.1f" % min(zs)) if zs else "—"


_KIND_BY_KEY = {
    "face": "面铣", "groove": "粗铣", "cham_groove": "倒角", "spot": "点孔",
    "drill_m3": "钻孔", "drill_m4": "钻孔", "drill45": "钻孔", "cbore": "粗铣",
    "rough_outline": "粗铣", "finish_outline": "精铣",
    "tap_m3": "攻丝", "tap_m4": "攻丝", "side_m4": "攻丝",
}


def _kind(op):
    return _KIND_BY_KEY.get(op.key, "—")


STEPS, STEP_KEY = [], []
for job in BOARD.jobs:
    for i, op in enumerate(job.ops):
        STEPS.append((
            job.prog if i == 0 else "",          # 程序名称只在首行写，下面合并
            op.cutter, str(op.tool), _kind(op), _zmin(op),
            str(op.s), str(op.f), op.stock or "—", "≥20", op.holder or "—",
            "—", "—", "%.1f" % op.time, op.note or "",
        ))
        STEP_KEY.append(op.key)
assert len(STEP_KEY) == len(STEPS)


def manual_row(st):
    """人工行六处联动：刀号/夹持器/时间/S/F/刀补全部改掉，工时剔除。"""
    return (st[0], st[1] + "（手工）", "手", st[3], st[4], "—", "—",
            "—", "—", "手用", "—", "—", "手", st[13])


grp = []
for i, st in enumerate(STEPS):
    r = 15 + i
    if st[0]:
        grp.append([r, r, st[0]])
    elif grp:
        grp[-1][1] = r
    mk = is_manual(STEP_KEY[i])
    if mk:
        st = manual_row(st)
    fill = MAN if mk else None
    put(r, 1, None, 8, bd=B_L)
    put(r, 2, st[1], 8.5, mk, fill, "left")
    for c, v in zip(range(3, 15), st[2:]):
        if mk and c == 14:
            v = "【人工】" + str(v)
        put(r, c, v, 8.5, mk, fill, "left" if c == 14 else "center")
for r0, r1, name in grp:
    if r1 > r0:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r1, end_column=1)
    for rr in range(r0, r1 + 1):
        ws.cell(rr, 1).border = B_L
    cell = ws.cell(r0, 1, name)
    cell.font = Font(name=FN, sz=11, bold=True)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = B_L

# ---------------------------------------------------------------- 汇总
_mach = sum(op.time for j in BOARD.jobs for op in j.ops if not is_manual(op.key))
_n_hand = sum(1 for k in STEP_KEY if is_manual(k))
_rs = 15 + len(STEPS)
_chain_txt = []
for job in BOARD.jobs:
    ch = ["T%d" % op.tool for op in job.ops if not is_manual(op.key)]
    _chain_txt.append("%s：%s" % (job.prog, "→".join(ch)))
band(_rs, 1, 10,
     "连板 O0010（4×6=24 件，G54 X/Y 分中 Z 顶零）：面铣顶面 Z0 → D10 铣通长槽 12×1.5 → "
     "倒角槽口 C0.2 → 中心钻点孔 14 处/件 → Φ2.5 钻 M3 底孔 4 → Φ3.3 钻 M4 底孔 4 → "
     "Φ4.5 钻通孔 6 → D8 铣 Ø8 沉孔 Z-4.6 → D10 粗外形留 0.2 → D4 精外形至 Z-9.30 → "
     "M3 攻丝 4（人工）→ M4 攻丝 4（人工）→ 侧面/端面 M4（人工，拆件后）",
     7.8, False, SUM, "right")
put(_rs, 11, "切削用时", 8.5, True, SUM)
band(_rs, 12, 14, "%.1f min／板（24 件；仅程控切削）\n装夹／毛刺／首检／手攻未计，现场按实际上浮" % _mach,
     7.5, True, SUM)


# ---------------------------------------------------------------- 备注
def _nc_chain(prog):
    """换刀链从刚生成的 NC 反读：人工段裁掉后不能出现幽灵刀号。"""
    p = os.path.join(os.path.dirname(OUT), prog + ".nc")
    if not os.path.exists(p):
        return "—", 0
    with open(p, encoding="ascii", errors="replace") as fh:
        ch = [a or b for a, b in
              re.findall(r"^T(\d+)\s*M6\b|^M0?6\s*T(\d+)", fh.read(), re.M)]
    return "→".join("T" + x for x in ch), len(ch)


chains = [(j.prog, _nc_chain(j.prog)) for j in BOARD.jobs]
NOTES = [
    ("① 毛坯/排版：442×486×10 铝板（6061）一件出 24 件；面铣去 0.5 至厚 9.5"
     "（面铣刀心 X 走到 ±222 越出板边 1mm，保证四角全见光；仿真 2026-12-21 修正原 ±195 漏四角）。"
     "单件 101.5×71×9.5，4 列 × 6 行同向（长边沿 X）。列距 113.5 = 101.5 + 12 筋，"
     "行距 83 = 71 + 12 筋；边距 0，最外列/最外行外缘即板边。件原点（左下角）="
     " X −221/−107.5/6/119.5 × Y −243/−160/−77/6/89/172（列×行 24 个组合）。", 46),
    ("② 装夹：一次装夹。本单定为【整面粘胶】：板底面满贴高粘双面胶于可牺牲工艺底板，"
     "不夹钳口（板边就是零件边，钳口会压到零件）；通孔钻到 Z-9.8 会轻入底板 ≤0.3，"
     "底板必须可牺牲；真空吸盘因 24 件通孔漏气需先封堵。槽/外形切到 Z-9.30 留 0.20 底膜，"
     "整板保持连接，拆件时从底面掰断/去膜。", 56),
    ("③ 坐标系与对刀：G54 X/Y 分中（原点 = 板中心），Z 顶零（板顶面 Z0、底面 Z-9.5）；"
     "程序直接写 G90 G54，无 G55/G52、无宏偏置，#5241 等一律不动。"
     "毛坯厚 10，首件先对板中心与顶面，打表板面 ≤0.05；面铣去 0.5 后 Z0 即成品顶面。", 40),
    ("④ 工序与余量：余量列 = 该步刀路实际留量（侧/底，mm，来自 spec Op.stock，与本程序同源）；"
     "粗外形侧 0.20/底 0.20；槽/沉孔直插无侧留量；精外形切到 Z-9.30 处留 0.20 底膜。", 34),
    ("⑤ 换刀链（从 NC 反读）：%s。" %
     "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains), 34),
    ("⑥ 工时口径：「切削用时」= 工步表时间列求和 %.1f min/板（24 件，约 %.2f min/件），只计程控切削；"
     "装夹（1 次粘胶）、拆件去膜、去毛刺、首检、手攻、侧面/端面水平孔均不计，现场按实际比例上浮覆盖；"
     "不要拿这个数当单件工时排产。" % (_mach, _mach / 24.0), 44),
    ("⑦ 槽加工：D10-C（T10）沿槽长两刀，刀心 Y = 槽中线 ±1.02 → 槽宽 12.04（图纸 12 +0.1/0，"
     "取中间值），深 Z-1.5；两端超出零件各 6 mm 切进筋（相邻件槽在此相接）。"
     "槽口两边 C0.2 用倒角刀 T18 沿 v=29.5 / 41.5 走刀、锥尖对零下 Z-0.20（90° 刀尖，一刀 C0.2）。", 46),
    ("⑧ Ø8 沉孔：先用 Φ4.5（T4）钻通，D8-J 平底刀（T9）直插到 Z-4.6（F120，中心空、端齿切削）；"
     "窄臂 4 处（v18.25/52.75）Ø8 按 STEP 破外壁 0.25，由外形铣自然形成，不许补焊或打磨。", 40),
    ("⑨ 外形：D10-C（T10）粗铣分 3 层（Z-3.1/-6.2/-9.3）留 0.20，路径分两段开链、让开 R2 内圆角"
     "（Ø10 进不去 R2）；D4-J（T5）精铣闭轮廓 3 层到 Z-9.30，R2 内圆角（42,12.5 / 42,58.5）"
     "与 C2×4 均由 D4 成形（中心轨迹过 R2 圆心）。", 40),
    ("⑩ 未含侧面/端面水平孔：侧面 4×M4-6H↧8 在 u=18.75（壁 v=14.5/56.5）与 u=81.5（壁 v=0/71），"
     "厚度中线 w=4.75，底孔 Φ3.3↧10.1 + Ø6×90° 锪口（近端）；端面 3×M4-6H↧5 在 u=101.5，"
     "v=5.5/35.5/65.5（间距 30），底孔 Φ3.3↧7.1。一次装夹顶面朝上三轴做不了水平孔，"
     "已列人工行 side_m4；拆件后单件二次装夹或台钻+手攻，需要专机程序/工装请确认后另出。", 56),
    ("⑪ 几何基准与核对：单件客户 STEP（OpenCASCADE 51550.64 mm3，包围盒 71×101.5×9.5）已按面全集核对："
     "26 平面 / 54 柱面 / 22 锥面 → 外形轮廓、槽 12×1.5 与两边 C0.2、7×M4（4 通 + 3 端面）、"
     "4×M3、6×(Φ4.5+Ø8×4.6)、4×侧面 M4 全部对上；整板 24×51550.64 = 1,237,215.36 mm3"
     "（无整板客户 STEP，按单件阵列）。图纸注：未注形状公差 GB1184-80、未注棱边倒钝去毛刺、"
     "螺纹清牙、本色氧化。", 56),
    ("⑫ 需确认（与 spec.conflicts 对应）：a) 侧面/端面 12 处 M4 本单不含（见⑩）；"
     "b) 窄臂 4 处 Ø8 破外壁 0.25 由外形自然形成；c) R2 由 D4 成形，D10 不进角；"
     "d) 毛坯厚 10 为按 2 面余量假设、底膜留 0.20；e) M3/M4 按默认口径全部人工手攻，"
     "若改机攻需另加刚性攻丝段并同步工单；f) 槽口 C0.2 只倒两侧长边，槽端面不倒（端面在筋里切净）。", 56),
]
for i, (t, h) in enumerate(NOTES):
    r = _rs + 1 + i
    band(r, 1, 14, t, 7.5, False, None, "left", "center")
    ws.row_dimensions[r].height = max(h * 0.60, -(-len(t) // 92) * 12.5 + 5)

# ---------------------------------------------------------------- 行高 / 打印
ws.row_dimensions[1].height = 138
for r in (5, 6):
    ws.row_dimensions[r].height = 20
for r in (2, 3):
    ws.row_dimensions[r].height = 30
ws.row_dimensions[4].height = 38
ws.row_dimensions[13].height = 24
ws.row_dimensions[14].height = 26
# 工步表行高按该行文字实际断行数算（与 xlsx_preview 同一口径），
# 否则长刀具名/备注会被 Excel 截断。
import xlsx_preview as _pv
from PIL import Image as _Img, ImageDraw as _IDraw
_dd = _IDraw.Draw(_Img.new("RGB", (1, 1)))
_ft = _pv.font(8.5)
_lh = 8.5 * 96 / 72 * 1.32


def _nlines(s, cw):
    lines, cur = [], ""
    for ch in str(s or ""):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        t = cur + ch
        if _dd.textlength(t, font=_ft) <= cw:
            cur = t
        else:
            lines.append(cur)
            cur = ch
    lines.append(cur)
    return len(lines)


from openpyxl.utils import get_column_letter as _gcl


def _merged_wpx(r, c):
    for m in ws.merged_cells.ranges:
        if m.min_row == r and m.min_col == c:
            return sum(_pv.colpx(ws.column_dimensions[_gcl(cc)].width)
                       for cc in range(m.min_col, m.max_col + 1)) - 6
    return _pv.colpx(ws.column_dimensions[_gcl(c)].width) - 6


def _autofit(r, cols):
    mx = 12.0
    for c in cols:
        cell = ws.cell(r, c)
        v = cell.value
        if v is None or v == "":
            continue
        sz = cell.font.sz or 9
        ft = _pv.font(sz)
        cw = _merged_wpx(r, c)
        nl = 0
        for seg in str(v).split("\n"):
            cur = ""
            nl += 1
            for ch in seg:
                if _dd.textlength(cur + ch, font=ft) <= cw or not cur:
                    cur += ch
                else:
                    nl += 1
                    cur = ch
        mx = max(mx, nl * sz * 96 / 72 * 1.32 + 4)
    ws.row_dimensions[r].height = round(mx * 72 / 96, 1)


for r in range(7, 13):
    _autofit(r, range(1, 8))
for r in range(_rs + 1, _rs + 1 + len(NOTES)):
    _autofit(r, range(1, 15))

for i, st in enumerate(STEPS):
    r = 15 + i
    btxt = st[1] + ("（手工）" if is_manual(STEP_KEY[i]) else "")
    nl = max(_nlines(btxt, _pv.colpx(22.0) - 6),      # B 刀具名称
             _nlines(st[9], _pv.colpx(8.5) - 6),      # J 夹持器
             _nlines(st[13], _pv.colpx(42.5) - 6), 1)  # N 备注
    ws.row_dimensions[r].height = max(14, (nl * _lh + 4) * 72 / 96)
ws.row_dimensions[_rs].height = 52
ws.print_area = "A1:N%d" % (_rs + len(NOTES))
ws.print_title_rows = "14:14"
ws.row_breaks.append(Break(id=_rs + 1))
ws.page_setup.orientation = "landscape"
ws.page_setup.paperSize = ws.PAPERSIZE_A4
ws.sheet_properties.pageSetUpPr.fitToPage = True
ws.page_setup.fitToWidth = 1
ws.page_setup.fitToHeight = 0
ws.page_margins.left = ws.page_margins.right = 0.3
ws.page_margins.top = ws.page_margins.bottom = 0.35

# ================================================================ 孔位图页
ws2 = wb.create_sheet("孔位图")
ws2.sheet_view.showGridLines = False
from openpyxl.drawing.image import Image as XImage
img = XImage(PNG)
ws2.add_image(img, "A1")
from PIL import Image as _PILImage
_iw, _ih = _PILImage.open(PNG).size
_colw = max(12.0, math.ceil((_iw / 8.0 - 5) / 7.0 * 10) / 10.0)
for col in "ABCDEFGH":
    ws2.column_dimensions[col].width = _colw
_rows = int(math.ceil(_ih / (26 * 96 / 72.0))) + 1
for r in range(1, _rows + 1):
    ws2.row_dimensions[r].height = 26
ws2.print_area = "A1:H%d" % _rows
ws2.page_setup.orientation = "landscape"
ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
ws2.sheet_properties.pageSetUpPr.fitToPage = True
ws2.page_setup.fitToWidth = 1
ws2.page_setup.fitToHeight = 1

# ================================================================ 刀具排布
ws3 = wb.create_sheet("刀具排布")
ws3.sheet_view.showGridLines = False
for k, v in {"A": 6.0, "B": 20.0, "C": 13.0, "D": 46.0, "E": 9.5, "F": 34.0}.items():
    ws3.column_dimensions[k].width = v


def p3(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center"):
    cell = ws3.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=True)
    if fill:
        cell.fill = fill
    cell.border = B_ALL


def b3(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center"):
    if v is not None:
        p3(r, c1, v, sz, b, fill, al)
    ws3.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        ws3.cell(r, c).border = B_ALL
        if fill:
            ws3.cell(r, c).fill = fill


b3(1, 1, 6, "本程序刀具排布表　（24 工位 / 从 spec 工序表反读）", 13, True)
b3(2, 1, 6, "工件 TMC6000SDT-76M-C05-001-007-A 滑块安装板（24 件连板 4×6）　程序 %s　★=本单使用" %
   "/".join(j.prog for j in BOARD.jobs), 8, False, None, "left")
for c, h in zip(range(1, 7), ["刀位", "本程序装刀", "规格", "对应工步", "本单状态", "备注"]):
    p3(3, c, h, 8.5, True, HEAD)

# 从工序表汇总每个刀位：刀名/规格/工步/夹持器；人工工步的刀位写「本单不装」
used = {}
for job in BOARD.jobs:
    for op in job.ops:
        u = used.setdefault(op.tool, {"name": op.cutter, "spec": "", "ops": [],
                                      "holder": op.holder, "manual": True})
        u["ops"].append(op.name)
        if not is_manual(op.key):
            u["manual"] = False
TOOLS = {}
for t in range(1, 25):
    if t in used:
        u = used[t]
        TOOLS[t] = (u["name"], u["spec"] or "见工步表", " / ".join(u["ops"]),
                    "本单不装" if u["manual"] else "★ 使用",
                    (u["holder"] or "—") + ("；人工" if u["manual"] else "；H 与 T 同号"))
    else:
        TOOLS[t] = ("（空/常备）", "—", "—", "不动", "本单不用")
for r, (pos, (nm, sp, use, st, note)) in zip(range(4, 28), TOOLS.items()):
    p3(r, 1, pos, 9, True)
    p3(r, 2, nm, 8.5, False, None, "left")
    p3(r, 3, sp, 8.5)
    p3(r, 4, use, 7.5, False, None, "left")
    p3(r, 5, st, 8.5, "★" in st)
    p3(r, 6, note, 7.5, False, None, "left")

T3 = [
    "① 刀排从 spec.jobs 反读，与程序换刀链一致；人工攻丝 T21/T22/T23 本单不装刀（手用丝锥 + 手钻/台钻）。",
    "② 换刀链（从 NC 反读）：%s。" %
    "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains),
    "③ T10 D10-C 两次使用（铣槽 + 粗外形），无需重装；T9 D8-J 沉孔直插（平底、端齿切削）；"
    "T5 D4-J 精外形（R2/C2 成形）；T18 倒角 D6 90° 按锥尖对零。",
    "④ 4×6 连板一次装夹：整板底面贴可牺牲底板；板边=零件边，不用虎钳夹钳口。"
    "槽/外形切到 Z-9.30 留 0.20 底膜，拆件后去膜、去毛刺、手攻 M3/M4。",
    "⑤ 侧面/端面 M4（7 处/件）不在本程序内；拆件后二次装夹或台钻手工。",
]
for i, t in enumerate(T3):
    r = 29 + i
    b3(r, 1, 6, t, 7.5, False, None, "left")
    ws3.row_dimensions[r].height = 42
ws3.row_dimensions[1].height = 30
ws3.row_dimensions[2].height = 26
ws3.row_dimensions[3].height = 24
for r in range(4, 28):
    ws3.row_dimensions[r].height = 28
ws3.print_area = "A1:F%d" % (28 + len(T3))
ws3.page_setup.orientation = "portrait"
ws3.page_setup.paperSize = ws3.PAPERSIZE_A4
ws3.sheet_properties.pageSetUpPr.fitToPage = True
ws3.page_setup.fitToWidth = 1
ws3.page_setup.fitToHeight = 0

# 交付前自检：工单人工行数必须与 spec 命中工步数一致
_n_mk = sum(1 for r in range(15, 15 + len(STEPS))
            if ws.cell(r, 14).value and "【人工】" in str(ws.cell(r, 14).value))
assert _n_mk == _n_hand, ("工单人工行 %d 与 spec 命中 %d 不一致 —— 有工步漏标"
                          % (_n_mk, _n_hand))
# 换刀链必须与工序表一致（程序若被手改，这里会当场拦下）
for prog, (chain, n) in chains:
    want = sum(1 for j in BOARD.jobs if j.prog == prog
               for op in j.ops if not is_manual(op.key))
    assert n == want, ("%s 换刀链 %d 段与工序表 %d 把刀不一致" % (prog, n, want))

os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)
print("工步 %d 行，人工 %d 行，切削用时 %.1f min" % (len(STEPS), _n_hand, _mach))
print("saved", OUT)
