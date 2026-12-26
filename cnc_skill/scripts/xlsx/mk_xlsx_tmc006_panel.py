# -*- coding: utf-8 -*-
"""TMC2400-A02-006-A-V2.0 惰轮固定板 —— 24 件连板（6×4）程序加工单（A4 横向）
工步表、刀号、S/F、工时、刀排全部从 spec.jobs 反读；换刀链从出厂 NC 反读；
工时口径按用户 2026-12-14 定：只计程控切削，装夹/毛刺/首检/手工攻丝不计。

用法：python3 mk_xlsx_tmc006_panel.py [输出.xlsx]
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
    "tmc006panelspec", os.path.join(HERE, "specs", "tmc2400_006_panel.py"))
_m = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_m)
BOARD = _m.SPEC


def is_manual(key):
    return BOARD.manual_hit(key)


_DEF = ("/Users/amos.zhang/Downloads/程序/TMC2400-A02-006-A-V2.0_惰轮固定板_24连板_20261216/"
        "程序加工单_TMC2400-A02-006-A-V2.0_24连板.xlsx")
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
for k, v in {"A": 8.0, "B": 22.0, "C": 7.2, "D": 8.0, "E": 6.5, "F": 6.0,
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
     "① 本件为 24 件连板（6 列 × 4 行）：整板 300×128×15，单件 40×23×15 同向排 24 件；"
     "列距 52（筋 12）/ 行距 35（筋 12），边距 0（最外缘即板边）；一次装夹，1 支程序 O0010\n"
     "② 坐标系：G54 X/Y 分中（原点 = 板中心，列中心 −130/−78/−26/26/78/130，行中心 ±17.5/±52.5），"
     "Z 顶零（板顶面 Z0、底面 Z-15）；不用 G52、不用宏偏置，现场直接分中、对刀顶面\n"
     "③ Z 基准：台阶面 Z-7（底板厚 8）；槽与外形切到 Z-14.80，留 0.20 底膜保持整板连接，拆件后去膜；"
     "M8 底孔 Φ6.8 钻穿 Z-15.5；倒角 C0.5（凸台顶边/孔口/台阶外沿）\n"
     "④ 加粗＋淡橙底行 = 人工处理：M8 攻丝 24 处拆件后手工攻；程序已裁段，只留 REN GONG 标记。"
     "标准单 24 连板无端面 M4 工序，端面 2×M4/件（共 48 处）需拆件后另做（见备注⑧）\n"
     "⑤ 每把刀封闭成一段：开始 G91 G28 Z0. → M06 Txx → G90 G00 G54 → S5000 M03 → "
     "G90 G00 G43 Z70. Hxx（H 与 T 同号）＋ M8；执行完 G0 Z50. → M05 → M09 → G80 → M00 无条件停。"
     "模板 S5000 只是起转，各刀工艺转速紧随其后覆盖生效\n"
     "⑥ 对照厂内标准单 11 个机加工步（FD63 / 中心钻 / ZT6.8 / D10-C / D4-C / D8-J / D4-J / 倒角D6 / D10-C / D8-J）："
     "ZT6.8 标准单刀号写 24 与面铣重号，本单改 T17；M8 钻深改 Z-15.5 落穿；倒角 Z 按 90° 刀尖对零",
     7.2, False, None, "left")

put(2, 1, "材料", 9, True, GRAY, bd=B_L)
band(2, 2, 2, BOARD.material)
put(2, 3, "工件名称", 9, True, GRAY)
band(2, 4, 8, "TMC2400-A02-006-A-V2.0  惰轮固定板", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(2, c).border = B_ALL
put(2, 9, "编程员", 9, True, GRAY)
band(2, 10, 10, "—")
put(2, 11, "工件尺寸", 9, True, GRAY)
band(2, 12, 14, "300 X 128 X 15（24 件 6×4）")

put(3, 1, "加工数量", 9, True, GRAY, bd=B_L)
band(3, 2, 2, "24 件/板")
put(3, 3, "毛坯尺寸", 9, True, GRAY)
band(3, 4, 8, "300 X 128 X 15 铝板（单件 40×23×15）", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(3, c).border = B_ALL
put(3, 9, "工件层", 9, True, GRAY)
band(3, 10, 10, "1")
put(3, 11, "出单日期", 9, True, GRAY)
band(3, 12, 14, "2026-12-16")

put(4, 1, "工件设定", 9, True, GRAY, bd=B_L)
band(4, 2, 3, "G54 X/Y 分中，Z 顶零", 6.5)
put(4, 4, "装　夹", 9, True, GRAY)
band(4, 5, 9, "一次装夹：整板底面满贴高粘双面胶于可牺牲底板（板边=零件边，不夹钳口；"
     "24 个 Φ6.8 通孔会漏气，真空吸盘需封堵），切到 Z-14.80 留 0.20 底膜", 6.5, False, None, "left")
for c in range(5, 10):
    ws.cell(4, c).border = B_ALL
put(4, 10, "排　版", 9, True, GRAY)
band(4, 11, 14, "24 件连板 6×4｜列距 52 / 行距 35 / 筋 12", 7.5, False)
for c in range(11, 15):
    ws.cell(4, c).border = B_ALL

# ---------------------------------------------------------------- 孔位表 / 首检
band(5, 1, 7, "① 孔位表（单件局部坐标，X 自零件左边 / Y 自下边；整板 = 局部 + 件原点）", 8, True, HEAD)
band(5, 9, 14, "② 首检清单（每批首件逐项打勾，OK 打 √）", 8, True, HEAD)
put(6, 1, "序", 8, True, HEAD)
put(6, 2, "孔 / 规格", 8, True, HEAD)
band(6, 3, 4, "位置（局部 X, Y）", 8, True, HEAD)
band(6, 5, 7, "深 / 要求", 8, True, HEAD)

HOLES = [
    ("1", "24×M8 底孔 Φ6.8 贯穿", "局部 (6, 11.5) × 24 件",
     "贯穿 15；整板 24 处，攻丝人工"),
    ("2", "48×腰形槽 4.5×17.5", "局部 (26, 6) / (26, 17)",
     "从 Z-7 贯穿到 Z-14.80，留 0.2 底膜"),
    ("3", "24×凸台 12×23 高 7", "局部 X0~12，Y0~23",
     "顶面 Z0，台阶面 Z-7（底板厚 8），四角 C3"),
    ("4", "外形 40×23 四角 C3", "列中心 Y 见下",
     "行中心 Y ±17.5/±52.5"),
]
for i, (no, sp, pos, note) in enumerate(HOLES):
    r = 7 + i
    put(r, 1, no, 8)
    put(r, 2, sp, 7.5)
    band(r, 3, 4, pos, 7.0)
    band(r, 5, 7, note, 6.5, False, None, "left")
band(11, 1, 7, "整板坐标：件原点 = (列中心 −20, 行中心 −11.5)；孔位图见「孔位图」页"
     "（S=2.70 px/mm，A4 按 100% 打印勿缩放）", 6.5, False, None, "left")

QC = [
    "① 整板 300×128×15；24 件单件 40×23×15（四角 C3），台阶面 Z-7，凸台 12×23×7",
    "② 阵列：列中心 −130/−78/−26/26/78/130，行中心 ±17.5/±52.5；列距 52、行距 35、筋 12，边距 0",
    "③ 24×Φ6.8 贯通（局部 6,11.5）；48×槽 4.5×17.5 中心 (26,6)/(26,17)，切到 Z-14.80 留 0.2 膜",
    "④ 外形 40×23 精铣到 Z-14.80 留 0.2 膜；拆件后底面去膜干净、无翻边、去毛刺",
    "⑤ 倒角 C0.5：凸台顶边、M8 孔口、台阶外沿；槽口毛刺人工修；不许有划痕与夹伤",
    "⑥ 24×M8-6H 人工手攻：通规全过、止规不过 2 牙；攻前底孔吹净、抹攻丝油",
    "⑦ 拆件后去膜，单件总高 15±0.1、底面平；端面 2×M4 另做后通止规全过",
    "⑧ 首件低速空跑确认 24 件不撞刀；每换刀后抽检台阶 Z-7 与槽宽 4.5±0.1",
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
    "face": "面铣", "spot": "点孔", "drill68": "钻孔",
    "rough_step_out": "粗铣", "rough_slot": "粗铣", "finish_step": "精铣",
    "finish_slot": "精铣", "finish_outline": "精铣", "chamfer": "倒角",
    "rough_floor": "粗铣", "finish_cut": "精铣", "tap_m8": "攻丝",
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
     "连板 O0010（6×4=24 件，G54 X/Y 分中 Z 顶零）：面铣顶面 Z0 → 中心钻点孔 24 → 钻 Φ6.8 贯穿 24 → "
     "D10 粗铣台阶面+外形通道（留0.2）→ D4 粗铣 48 槽 → D8 精铣台阶 Z-7+凸台 → D4 精铣 48 槽 → "
     "D8 精铣外形至 Z-14.01 → 倒角 C0.5 → D10 清底至 Z-14.60 → D8 精铣外形至 Z-14.80（留 0.2 膜）"
     " → M8 攻丝 24 处（人工，拆件后手攻）",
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
    ("① 毛坯/排版：300×128×15 铝板一件出 24 件；单件 40×23×15，6 列 × 4 行同向。"
     "列中心 X = −130/−78/−26/26/78/130（列距 52 = 40 + 12 筋），"
     "行中心 Y = −52.5/−17.5/17.5/52.5（行距 35 = 23 + 12 筋）；"
     "边距 0，最外列/最外行外缘即板边。件原点 = (列中心−20, 行中心−11.5)。", 46),
    ("② 装夹：一次装夹。本单定为【整面粘胶】：板底面满贴高粘双面胶于可牺牲工艺底板，"
     "不夹钳口（板边就是零件边，钳口会压到零件）；真空吸盘因 24 个 Φ6.8 通孔漏气需先封堵。"
     "标准单装夹栏为空（真空/压板未注明）——现场若用真空/压板请先确认不压零件、不漏气；"
     "槽与外形切到 Z-14.80 留 0.20 底膜，整板保持连接，拆件时从底面掰断/去膜。", 56),
    ("③ 坐标系与对刀：G54 X/Y 分中（原点 = 板中心），Z 顶零（板顶面 Z0、底面 Z-15）；"
     "程序直接写 G90 G54，无 G55/G52、无宏偏置。#5241 之类一律不动。"
     "首件先对板中心与顶面，打表板面 ≤0.05。", 40),
    ("④ 工序对照标准单 11 步：FD63 面铣 Z0 → 中心钻点孔 Z-2 → ZT6.8 钻 → D10-C 粗铣（最深 Z-14.01，"
     "留 0.2 侧/0.15 底）→ D4-C 粗槽（Z-14.80）→ D8-J 精台阶 Z-7 → D4-J 精槽（Z-14.80）→ "
     "D8-J 精外形 Z-14.01 → 倒角 D6（C0.5）→ D10-C 清底 Z-14.60 → D8-J 精外形 Z-14.80。"
     "另加 1 行人工 M8 攻丝（程序裁段留 REN GONG，工时不计）。"
     "余量列 = 该步刀路实际留量（侧/底，mm，来自 spec Op.stock，与本程序同源）。", 52),
    ("⑤ 换刀链（从 NC 反读）：%s。" %
     "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains), 34),
    ("⑥ 工时口径：「切削用时」= 工步表时间列求和 %.1f min/板（24 件，约 %.2f min/件），只计程控切削；"
     "装夹（1 次粘胶）、拆件去膜、去毛刺、首检、人工攻丝均不计，现场按实际比例上浮覆盖；"
     "不要拿这个数当单件工时排产。" % (_mach, _mach / 24.0), 44),
    ("⑦ 槽加工：D4-C（T4）沿槽中心线分层粗铣（-8.6/-10.2/-11.8/-13.4/-14.80），留 0.25 侧壁；"
     "D4-J（T5）按 0.5 宽刀心轨迹精修（端 R0.25 → 槽 R2.25，4.5×17.5），切至 Z-14.80 留 0.2 底膜。"
     "槽口倒角本单按人工修，槽内底膜拆件后去净。", 44),
    ("⑧ 端面 2×M4 未含在本程序：标准 24 连板单只有板面加工，无端面孔工序；一次装夹也无法加工侧面。"
     "拆件后每件 F/B 两端面各 M4-6H（Φ3.3↧8.1，攻 8.1），共 48 处：可选逐件立装用单件 OP30/O0040 程序，"
     "或台钻+手攻。请确认后我再出拆件后专用程序/工装。", 48),
    ("⑨ 倒角与标准单差异：倒角 D6（T18）按 90° 锥尖对零，凸台顶边与 M8 孔口 Z-0.5、台阶外沿 Z-7.5，"
     "切 C0.5；标准单 Z-8.20 应为该机床倒角刀对刀基准差 0.7（或刀具伸出定义不同），"
     "上机前请按实际刀具试切首件核对 C0.5；凸台顶边路径沿 12×23 C3 轮廓，M8 孔口圆 r−0.5=2.9。", 46),
    ("⑩ 首件/安全：全程序机械坐标在板内（X ±166 面铣超板边属正常）；D10 装刀长 ≥20、D8 ≥20、D4 ≥18、"
     "倒角刀 ≥10；首件建议单段或倍率 50% 空跑，确认 24 件阵位、台阶 Z-7、槽位 (26,6)/(26,17) 与底膜 0.20 均匀；"
     "拆件后单件按单件加工单首检项复检（40×23×15、台阶 Z-7、M8/M4 通止规）。", 46),
    ("⑪ 几何基准：单件客户 STEP（40×23×15，OpenCASCADE 7146.4 mm3）已由单件程序核过；"
     "整板为 24 件阵列排版件（300×128×15，24×7146.4 = 171513.6 mm3 成品体积），无整板客户 STEP。"
     "本单与标准单的 5 处差异已列在 spec.conflicts，交付时请现场逐条确认。", 46),
]
for i, (t, h) in enumerate(NOTES):
    r = _rs + 1 + i
    band(r, 1, 14, t, 7.5, False, None, "left", "center")
    ws.row_dimensions[r].height = max(h * 0.60, -(-len(t) // 92) * 12.5 + 5)

# ---------------------------------------------------------------- 行高 / 打印
ws.row_dimensions[1].height = 130
for r in (5, 6):
    ws.row_dimensions[r].height = 20
for r in (2, 3):
    ws.row_dimensions[r].height = 30
ws.row_dimensions[4].height = 38
for r in range(7, 14):
    ws.row_dimensions[r].height = 21
ws.row_dimensions[14].height = 26
# 工步表行高按该行文字实际断行数算（与 xlsx_preview 同一口径），
# 否则「BT40 弹簧夹头」两行、长备注三行会被 Excel 截断。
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


for i, st in enumerate(STEPS):
    r = 15 + i
    btxt = st[1] + ("（手工）" if is_manual(STEP_KEY[i]) else "")
    nl = max(_nlines(btxt, _pv.colpx(22.0) - 6),      # B 刀具名称
             _nlines(st[9], _pv.colpx(8.5) - 6),      # J 夹持器
             _nlines(st[13], _pv.colpx(42.5) - 6), 1)  # N 备注
    ws.row_dimensions[r].height = max(14, (nl * _lh + 4) * 72 / 96)
ws.row_dimensions[_rs].height = 48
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
ws2.page_setup.orientation = "portrait"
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
b3(2, 1, 6, "工件 TMC2400-A02-006-A-V2.0（24 件连板 6×4）　程序 %s　★=本单使用" %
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
                    u["holder"] + ("；人工" if u["manual"] else "；H 与 T 同号"))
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
    "① 刀排从 spec.jobs 反读，与程序换刀链一致；人工攻丝 T23 本单不装刀（手用 M8 丝锥）。",
    "② 换刀链（从 NC 反读）：%s。" %
    "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains),
    "③ T10 D10-C 粗铣台阶/通道与清底，装刀长 ≥20；T9 D8-J 三次使用（精台阶 Z-7 / 精外形 Z-14.01 / 精外形 Z-14.80），"
    "无需重装；T4/T5 为 D4 粗/精槽；T18 倒角 D6 90°，按锥尖对零。",
    "④ 24 件连板一次装夹：整板底面贴可牺牲底板（建议）；板边=零件边，不用虎钳夹钳口。"
    "槽与外形留 0.20 底膜，拆件后去膜、去毛刺、手攻 M8。",
    "⑤ 端面 2×M4 不在本程序内（标准单无此工序）；拆件后另做，见备注⑧。",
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
