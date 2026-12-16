# -*- coding: utf-8 -*-
"""0E26604217 滚轮轴承座 程序加工单（A4 横向）

与 006 手写工步表不同：本件走 mode="table"，工步表、刀号、S/F、工时、刀排
全部从 spec.jobs 反读生成 —— 工单与程序同源，不存在「两边各写一份」打架。
换刀链仍从出厂 NC 反读；工时口径按用户 2026-12-14 定，只计程控切削。

用法：python3 mk_xlsx_0e26604217.py [输出.xlsx]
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
    "oe266spec", os.path.join(HERE, "specs", "0e26604217.py"))
_m = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_m)
BOARD = _m.SPEC


def is_manual(key):
    return BOARD.manual_hit(key)


_DEF = ("/Users/amos.zhang/Downloads/程序/0E26604217_滚轮轴承座_20261215/"
        "程序加工单_0E26604217.xlsx")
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
for k, v in {"A": 8.0, "B": 14.0, "C": 7.2, "D": 8.0, "E": 6.5, "F": 6.0,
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
     "① 本件是复合支架（PTFE+Cabon），不是板类件：主体块 19 厚（46×49）+ 悬臂薄板 6 厚（带 U 形开口）"
     "+ 顶面 Φ39.5 圆凸台及 U 槽两侧护壁高 5 + 中央三级轴承孔；装夹 2 次（OP10 A 面朝上 / OP20 B 面朝上）\n"
     "② 坐标系：现场只对 G54（毛坯角），程序开头用宏 #5241=#5221+2.5 / #5242=#5222+2.5 / "
     "#5243=#5223 算出 G55（零件角）再 G90 G55；全程序无 G52（模态漏取消会带到下一段）。"
     "不要在机上手对 G55，更不要改 #52xx 偏置值\n"
     "③ Z 基准：OP10 Z0 = A 面（STEP Zs=-21.5），Φ28 深 8 / Φ20 到底 10 / Φ14 贯通 Z-24，"
     "Φ10 沉孔深 5.7 / Φ5.5 贯穿 19，13mm 断差 Z-13，外形粗 Z-23.5 / 精 Z-23.8（整面粘胶，留 0.2 连接）；"
     "OP20 翻面 Z0 = B 面（Zs=2.5），平面 Z-5、凸台/护壁顶 Z0、悬臂板底面 Z-11；Y 已按翻面换算，孔位表用主视图坐标\n"
     "④ 加粗＋淡橙底行 = 人工处理。本件无螺纹孔，「攻丝默认人工」规则未触发；"
     "未注倒 C0.5 与去毛刺是否改人工，需现场确认\n"
     "⑤ 每把刀封闭成一段：开始前 G91 G28 Z0. → M06 Txx → G90 G00 G55 → S5000 M03 → "
     "G90 G00 G43 Z70. Hxx（H 与 T 同号）＋ M8；执行完 G0 Z50. → M05 → M09 → G80 → M00 "
     "无条件停（2026-12-15 定：结束段用 M00、不再有可选停止）。模板 S5000 只是换刀后起转，"
     "各刀工艺转速紧随其后覆盖生效\n"
     "⑥ 【材料冲突报警】技术要求「表面黑色、无油污、保持洁净；表面电阻 10^6-10^9」，"
     "与刀段框架强制的 M8 切削液可能冲突；请确认干切/吹气还是允许水基切削液，"
     "确认前不要按有切削液的工况上机",
     7.2, False, None, "left")

put(2, 1, "材料", 9, True, GRAY, bd=B_L)
band(2, 2, 2, BOARD.material)
put(2, 3, "工件名称", 9, True, GRAY)
band(2, 4, 8, "0E26604217  滚轮轴承座", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(2, c).border = B_ALL
put(2, 9, "编程员", 9, True, GRAY)
band(2, 10, 10, "—")
put(2, 11, "工件尺寸", 9, True, GRAY)
band(2, 12, 14, "46 X 84.5 X 24")

put(3, 1, "加工数量", 9, True, GRAY, bd=B_L)
band(3, 2, 2, "1")
put(3, 3, "毛坯尺寸", 9, True, GRAY)
band(3, 4, 8, "50 X 88 X 26（见备注；PTFE 块料待确认）", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(3, c).border = B_ALL
put(3, 9, "工件层", 9, True, GRAY)
band(3, 10, 10, "1")
put(3, 11, "出单日期", 9, True, GRAY)
band(3, 12, 14, "2026-12-15")

put(4, 1, "工件设定", 9, True, GRAY, bd=B_L)
band(4, 2, 3, "只对 G54，宏算 G55", 6.5)
put(4, 4, "装　夹", 9, True, GRAY)
band(4, 5, 9, "【本单装夹】整面粘胶：OP10 毛坯满贴高粘双面胶带于可牺牲底板上，A 面朝上；"
     "OP20 绕 X 轴翻面 180°，A 面清洁除残胶后整面粘胶，B 面朝上；不夹虎钳，外形到 Z-23.8 留 0.2 连接",
     6.5, False, None, "left")
for c in range(5, 10):
    ws.cell(4, c).border = B_ALL
put(4, 10, "排　版", 9, True, GRAY)
band(4, 11, 14, "单件加工　一出 1（连板待确认）", 8.5, False)
for c in range(11, 15):
    ws.cell(4, c).border = B_ALL

# ---------------------------------------------------------------- 孔位表 / 首检
band(5, 1, 7, "① 孔位表　主视图坐标（X 自左端 / Y 自下端）", 8, True, HEAD)
band(5, 9, 14, "② 首检清单（每批首件逐项打勾，OK 打 √）", 8, True, HEAD)
put(6, 1, "序", 8, True, HEAD)
put(6, 2, "孔 / 规格", 8, True, HEAD)
band(6, 3, 4, "位置（X, Y）", 8, True, HEAD)
band(6, 5, 7, "深 / 要求", 8, True, HEAD)

HOLES = [
    ("1", "4×Φ10 沉孔 / Φ5.5 完全贯穿", "(5.5,5.5) (40.5,5.5)",
     "沉孔深 5.7；Φ5.5 贯穿主体板 19 厚"),
    ("2", "4×Φ10 沉孔 / Φ5.5 完全贯穿", "(5.5,43.5) (40.5,43.5)", "同上；孔距 X35 / Y38"),
    ("3", "Φ28 G7 +0.03/+0.01", "(23, 24.5)", "深 8，轴承配合孔，首检必测"),
    ("4", "Φ20 → Φ14 贯通", "(23, 24.5)", "Φ20 到深 10；Φ14 贯到 B 面"),
]
for i, (no, sp, pos, note) in enumerate(HOLES):
    r = 7 + i
    put(r, 1, no, 8)
    put(r, 2, sp, 7.5)
    band(r, 3, 4, pos, 7.0)
    band(r, 5, 7, note, 6.5, False, None, "left")
band(11, 1, 7, "孔位图见「孔位图」页（图幅约 1:3，A4 按 100% 打印勿缩放）；"
     "背面 Φ39.5 凸台与两侧立壁为虚线", 6.5, False, None, "left")

QC = [
    "① 外形 46 × 84.5 × 24；粗糙度 3.2 全部；四角 1×45°、未注倒 C0.5",
    "② Φ28 G7 +0.03/+0.01 深 8：通止规/内径表逐件测，孔壁无振纹",
    "③ Φ20 到深 10、Φ14 贯通；三级孔同轴，台阶面平、无接刀痕",
    "④ 4×Φ10 沉孔深 5.7，Φ5.5 完全贯穿；孔距 X35 / Y38、边距 5.5",
    "⑤ 顶面 Φ39.5 圆凸台及 U 槽两侧护壁高 5（Z0 到 Z-5）；悬臂板厚 6、底面 Z-11；U 形开口宽 15.5 R7.75 贯通",
    "⑥ 表面黑色、无油污、保持洁净；表面电阻 10^6-10^9 需实测",
    "⑦ 去除锐角和飞边；孔口、棱边 C0.5 无翻边、无毛刺",
    "⑧ 两次装夹翻面后打表 ≤0.05；A/B 面不许压伤、划伤",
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


def _kind(op):
    nm = op.name
    for k, lab in (("面铣", "面铣"), ("中心钻", "点孔"), ("点窝", "点孔"),
                   ("粗铣外形", "外形粗铣"), ("精铣外形", "外形精铣"),
                   ("U 形", "槽铣"), ("插孔", "插孔"), ("沉孔", "插孔"),
                   ("粗铣", "粗铣"), ("精铣", "精铣"),
                   ("贯穿", "钻孔"), ("贯通", "钻孔"), ("钻", "钻孔"),
                   ("倒角", "倒角"), ("铣平面", "面铣"),
                   ("轮廓", "轮廓铣"), ("铣", "轮廓铣")):
        if k in nm:
            return lab
    return "—"


STEPS, STEP_KEY = [], []
for job in BOARD.jobs:
    for i, op in enumerate(job.ops):
        STEPS.append((
            job.prog if i == 0 else "",          # 程序名称只在首行写，下面合并
            op.cutter, str(op.tool), _kind(op), _zmin(op),
            str(op.s), str(op.f), "—", "≥20", op.holder or "—",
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
     "OP10：A 面见光 → 中心钻点窝 → 4×Φ5.5 贯穿 → 4×Φ10 平刀插孔 → Φ12 粗铣 D28/D20/D14/13mm 断差 → "
     "Φ12 精铣（D28 G41 D6 补正）→ 所有孔口倒 C0.5 → Φ12 粗铣外形 → Φ12 精铣外形 ｜ OP20：B 面见光 → "
     "铣平面 Z-5 及凸台/护壁轮廓 → U 形开口 G41 分层贯通 → 孔口 C0.5"
     + ("".join("（人工）" for k in STEP_KEY if is_manual(k))),
     8, False, SUM, "right")
put(_rs, 11, "切削用时", 8.5, True, SUM)
band(_rs, 12, 14, "%.1f min／件（仅程控切削）\n装夹／毛刺／首检未计，现场按实际上浮" % _mach,
     8, True, SUM)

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
    ("① 毛坯 %s X %s X %s（单边 2.5，Z 上 1 下 1）待确认：PTFE+Cabon 是软质复合材料，"
     "毛坯形态（块料/棒料/压制坯）与装夹刚性会直接影响台阶和 U 形开口的走刀，先确认再开料。" %
     (BOARD.blank[0], BOARD.blank[1], BOARD.blank[2]), 40),
    ("② 装夹 2 次，本单定为【整面粘胶】：OP10 毛坯 B 面朝下，满贴高粘双面胶带于可牺牲工艺底板，"
     "A 面朝上；OP20 绕 X 轴翻面 180°，已加工 A 面异丙醇清洁除残胶后同样整面粘胶，B 面朝上。"
     "不夹虎钳（50×88 四面仅留 2，钳口会挡外形走刀）；不用真空吸盘（Φ14/Φ5.5 钻穿后漏气）。"
     "贴前 PTFE+Cabon 面须脱脂清洁、胶带满贴压实排气泡；每次翻面重新打表 ≤0.05。", 60),
    ("③ 几何基准是客户 0E26604217.STEP：面 69 / 边 171 / 顶点 110，包围盒 46×84.5×24，"
     "OpenCASCADE 复核体积 49067.95 mm3（自算 48955.25 因 8 条面朝向告警不采信），拓扑错误 0。"
     "图纸与 3D 冲突一律以 3D 为准，差异见下方报警项。", 40),
    ("④ 中央三级轴承孔：Φ28 G7 +0.03/+0.01 深 8 → Φ20 到底 10 → Φ14 贯通到 B 面。"
     "按真实流程 Φ12 粗刀（T5）粗铣、Φ12 精刀（T6）精铣：D28 用 G41 D6（D6=6.000）带补正，"
     "首件实测微调 D6，不要改 S/F 找尺寸；D20（刀心 R4.0）、D14（刀心 R1.0）同刀精修。", 40),
    ("⑤ 换刀链（从 NC 反读）：%s。" %
     "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains), 34),
    ("⑥ 工时口径：「切削用时」只计程控切削 %.1f min（工步表时间列求和），装夹（本件 2 次粘胶）、"
     "去毛刺、首检都没有工时定额依据，一律不计入总工时，由现场按实际耗时上浮覆盖；"
     "不要拿这个数当单件工时排产。" % _mach, 40),
    ("⑦ 坐标系与暂停：2 支程序全部 %s。现场只对 G54 毛坯角，程序写 "
     "#5241=#5221+2.5、#5242=#5222+2.5、#5243=#5223 自动算出 G55，再 G90 G55 —— "
     "不要在机上手对 G55，也不要改 #52xx 偏置值；全程序无 G52。每把刀开始前 "
     "G91 G28 Z0. → M06 Txx → G90 G00 %s → S5000 M03 → G90 G00 G43 Z70. Hxx ＋ M8；"
     "执行完 G0 Z50. → M05 → M09 → G80 → M00 无条件停收尾（出厂程序不再有 M01/可选停止）。"
     "模板 S5000 只是起转，各刀工艺转速紧随其后覆盖生效。" %
     (BOARD.coord, BOARD.coord), 60),
    ("⑧ 本件为复合支架，超出板类骨架，NC 由 spec 工序表驱动生成；OP10 按真实 9 步："
     "Φ12 粗/精铣外形（⑧⑨）、13mm 断差铣削（⑤⑥）、Φ10 平刀插孔（④）为工序级骨架，已按 STEP 核对；"
     "刀补号 D5=6.3（T5 粗外形留 0.3）/ D6=6.0（T6 精外形 + D28 G41）/ D10=5（OP20 凸台）/ D12=6（U 槽）；"
     "上机前须按客户 3D 复核走刀范围与干涉。", 60),
    ("⑨ 装夹与深度：本单定【整面粘胶】，外形粗到 Z-23.5 / 精到 Z-23.8（留 0.2 连接给 OP20 切净脱离）；"
     "底板须可牺牲——Φ14 钻到 Z-24.2 可轻切底板 ≤0.3，外形不碰底板；若换其他装夹须同步改 ⑧⑨ 深度并重出程序。"
     "1×45° 由外形轮廓一起铣出，倒角刀（T7）只倒未注 C0.5（Φ28 口 + 4×Φ10 口）。"
     "现场已确认有 Φ10 平刀：④ 按 Φ10 平刀插孔；Φ6 螺旋插补 Φ10（刀心 R2.0）仅作应急备选。", 60),
]
# 图纸 / 3D 冲突与工艺取舍：由 spec.conflicts 自动进工单，不另写一份
for i, t in enumerate(BOARD.conflicts):
    NOTES.append(("⑩-%d %s" % (i + 1, t), 40))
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
    nl = max(_nlines(st[9], _pv.colpx(8.5) - 6),      # J 夹持器
             _nlines(st[13], _pv.colpx(42.5) - 6), 1)  # N 备注
    ws.row_dimensions[r].height = max(14, (nl * _lh + 4) * 72 / 96)
ws.row_dimensions[_rs].height = 40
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
b3(2, 1, 6, "工件 0E26604217　程序 %s　★=本单使用" %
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
    "① 刀排从 spec.jobs 反读，与程序换刀链一致；装刀长、刀补（H=T）见工步表。"
    "改工步只改 spec，不要手改程序或工单。",
    "② 换刀链（从 NC 反读）：%s。" %
    "；".join("%s %s（%d 段）" % (p, c[0], c[1]) for p, c in chains),
    "③ T6 Φ12 精铣刀是本件关键刀（⑥ 精孔 + ⑨ 精外形共用，工步分开）："
    "D28 G7 +0.03/+0.01 用 G41 D6（D6=6.000），首件实测微调 D6，不要靠改 S/F 找尺寸；"
    "T5 粗刀（⑤ 粗孔/断差 + ⑧ 粗外形）D5=6.3 留 0.3。",
    "④ 整面粘胶装夹：OP10 贴毛坯 B 面、OP20 贴已加工 A 面（贴前除残胶）；Φ14/Φ5.5 钻穿处对应底板胶带层，底板须可牺牲。",
    "⑤ 本件无攻丝，「攻丝默认人工」规则未触发；若现场把未注倒 C0.5 / 去毛刺改人工，"
    "在 spec.manual 里写对应工步代号，程序裁段、工单六处联动、终检自动对齐。",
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
