# -*- coding: utf-8 -*-
"""TMC2400-A02-006-A-V2.0 惰轮固定板 程序加工单（A4 横向，2 页）

用法：python3 mk_xlsx_tmc006.py [输出.xlsx]

阶梯件：底板 8 厚 + 凸台 12 宽到 15。工时口径按用户 2026-12-14 定：
「切削用时」= 工步表时间列求和，装夹/毛刺/首检一律不计。
"""
import os
import re
import sys
import math
import importlib.util
import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.worksheet.pagebreak import Break

# 人工工步开关从 spec 反读：不许在工单里另写一份「攻丝人工」，否则会跟程序打架
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from spec import MANUAL_LABEL
_ms = importlib.util.spec_from_file_location("tmc006spec", os.path.join(HERE, "specs", "tmc2400_006.py"))
_m = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_m)
BOARD = _m.SPEC


def is_manual(key):
    return BOARD.manual_hit(key)


_DEF = "/Users/amos.zhang/Downloads/程序/TMC2400-A02-006-A-V2.0_惰轮固定板_20261214/程序加工单_TMC2400-A02-006-A-V2.0.xlsx"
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
MAN = PatternFill("solid", fgColor="FFFCE4D6")   # 人工行：淡橙底 + 加粗

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False

for k, v in {"A": 7.2, "B": 14.0, "C": 7.2, "D": 8.0, "E": 6.5, "F": 6.0,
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
     "① 本件是阶梯件：底板 8 厚、X0~12 的凸台到 15，孔系跨 3 个方向（顶面 + 前后端面），"
     "装夹 4 次（OP10／OP20／OP30／OP40）\n"
     "② 坐标系：现场只对 G54（毛坯左下角），程序开头用宏 #5241=#5221+2.5 / #5242=#5222+2.5 / "
     "#5243=#5223 算出 G55（零件角），再 G90 G55；端面工序无偏置，程序写 #5241=#5221 同原点复制。"
     "全程序不用 G52（模态，漏取消会带到下一段）。"
     "Z0 = 凸台顶面；OP20 翻面后 Z0 = 成品底面、Z-8 = 台阶面；OP30/40 立装，G55 = 该端面左下角、Z0 = 端面\n"
     "③ 侧面 2×M4 从前后两端面各钻一个，深 8.1 就顶到 Φ6.8 主孔壁 —— 图纸标 Φ3.3 ↧12.10，"
     "那是「钻到主孔中心过去 0.6」的写法，钻穿主孔壁即止，不要真钻 12.10（会伤对面壁）\n"
     "④ M8 图纸标 ↧18 / 底孔 ↧20，件总高只有 15，实为通孔，按通孔攻丝\n"
     "⑤ 加粗＋淡橙底行 = 人工处理（顶面 M8、两端 M4 攻丝）：程序已裁段，只留 REN GONG 标记\n"
     "⑥ 每把刀封闭成一段：开始前 G91 G28 Z0. → M06 Txx → G90 G00 G55 → S5000 M03 → "
     "G90 G00 G43 Z70. Hxx（H 与 T 同号）＋ M8；执行完 G0 Z50. → M05 → M09 → G80 → M00 "
     "无条件停（2026-12-15 定：结束段用 M00、不再有可选停止；操机确认后按循环启动）。"
     "模板 S5000 只是换刀后起转，各刀工艺转速紧随其后覆盖生效。"
     "四道工序共用 G55；每次装夹只在 G54 对毛坯角，G55 由程序宏自动算出，"
     "不要在机上手对 G55，更不要改程序里的号（#52xx 是机身偏置，写错会撞机）",
     7.2, False, None, "left")

put(2, 1, "材料", 9, True, GRAY, bd=B_L)
band(2, 2, 2, "6061")
put(2, 3, "工件名称", 9, True, GRAY)
band(2, 4, 8, "TMC2400-A02-006-A-V2.0  惰轮固定板", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(2, c).border = B_ALL
put(2, 9, "编程员", 9, True, GRAY)
band(2, 10, 10, "—")
put(2, 11, "工件尺寸", 9, True, GRAY)
band(2, 12, 14, "40 X 23 X 15（底板 8）")

put(3, 1, "加工数量", 9, True, GRAY, bd=B_L)
band(3, 2, 2, "1")
put(3, 3, "毛坯尺寸", 9, True, GRAY)
band(3, 4, 8, "45 X 28 X 16（见备注①）", 8.5, False, None, "left")
for c in range(4, 9):
    ws.cell(3, c).border = B_ALL
put(3, 9, "工件层", 9, True, GRAY)
band(3, 10, 10, "1")
put(3, 11, "出单日期", 9, True, GRAY)
band(3, 12, 14, "2026-12-14")

put(4, 1, "工件设定", 9, True, GRAY, bd=B_L)
band(4, 2, 3, "G54 对刀，宏算 G55", 6.5)
put(4, 4, "装　夹", 9, True, GRAY)
band(4, 5, 9, "OP10 502 粘底板（底板 M8 位需钻 Φ10 避空）｜OP20 翻面｜OP30/40 立装角铁靠平",
     6.5, False, None, "left")
for c in range(5, 10):
    ws.cell(4, c).border = B_ALL
put(4, 10, "排　版", 9, True, GRAY)
band(4, 11, 14, "单件加工　一出 1", 8.5, False)
for c in range(11, 15):
    ws.cell(4, c).border = B_ALL

# ---------------------------------------------------------------- 孔位表 / 首检
band(5, 1, 7, "① 孔位表　X/Y 自零件左下角　Z0 = 凸台顶面", 8, True, HEAD)
band(5, 9, 14, "② 首检清单（每批首件逐项打勾，OK 打 √）", 8, True, HEAD)

put(6, 1, "序", 8, True, HEAD)
put(6, 2, "孔 / 规格", 8, True, HEAD)
band(6, 3, 4, "位置（X, Y）", 8, True, HEAD)
band(6, 5, 7, "深 / 要求", 8, True, HEAD)

HOLES = [
    ("1", "Φ6.8 通 / M8-6H", "6, 11.5", "贯穿 15（凸台内）；M8 通（人工攻丝）"),
    ("2", "2 × 槽 4.5×17.5", "26, 6 / 26, 17", "台阶面 Z-7 打穿到底面 Z-15"),
    ("3", "2 × Φ3.3 / M4-6H", "F 面 X6 Z8 ／ B 面 X6 Z8", "深 8.1 到主孔壁；M4 攻 8.1（人工）"),
]
for i, (no, sp, pos, note) in enumerate(HOLES):
    r = 7 + i
    put(r, 1, no, 8)
    put(r, 2, sp, 7.5, False, None, "center")
    band(r, 3, 4, pos, 7.0, False, None, "center")
    band(r, 5, 7, note, 6.5, False, None, "left")
put(10, 1, "", 8)
band(11, 1, 7, "孔位图见「孔位图」页（图幅 1:2，A4 按 100% 打印勿缩放）；M4 看端面：横向 = 零件 X，竖向 = 零件 Z",
     6.5, False, None, "left")

QC = [
    "① 总高 15±0.1　外形 40±0.1 × 23±0.1　底板厚 8±0.1（台阶面 Z-7）　平面度 ≤0.1",
    "② 凸台 X0~12±0.1、高 15；台阶面 Z-7±0.1（距底面 8），与凸台侧壁交线直、无接刀台阶",
    "③ 四角 C3、凸台四角 C3；两个 R 位不许留圆角（凸台根是直角）",
    "④ Φ6.8 通孔 (6,11.5)：M8 通规全过、止规不过 2 牙；孔口 C0.5 无翻边",
    "⑤ 2 槽 4.5±0.1 × 17.5±0.1，中心 (26,6)/(26,17)，台阶面到 0 全通、无残留筋",
    "⑥ 2×M4-6H：通规全过、止规 ≤2 牙；Φ3.3 塞规从端面进 8 不碰主孔壁毛刺",
    "⑦ 棱边倒钝 C0.5；螺纹口、槽口无毛刺",
    "⑧ 本色阳极；加工面、凸台侧面不许有划痕与夹伤（注 4）",
]
for i, t in enumerate(QC):
    band(6 + i, 9, 14, t, 7, False, None, "left")

# ---------------------------------------------------------------- 工步表
put(14, 1, "程序名称", 8, True, HEAD, bd=B_L)
for c, h in zip(range(2, 15),
                ["刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
                 "余量（侧/底）", "装刀长", "夹持器名称", "避空长", "刀补", "时间", "备注"]):
    put(14, c, h, 8, True, HEAD)

STEPS = [
    # (工序, 刀名, 刀号, 类型, Z, S, F, 余量, 装刀长, 夹持器, 避空, 刀补, 时间, 备注)
    ("OP10", "面铣刀 D50", "24", "面铣 粗", "+0.2", "1800", "800", "0.20/0.00", "≥10", "—", "—", "—", "0.2",
     "X-5.5~45.5，Y 两行"),
    ("", "面铣刀 D50", "24", "面铣 精", "0", "1800", "800", "0.00/0.00", "≥10", "—", "—", "—", "0.2",
     "同 2 刀，保凸台面"),
    ("", "D10 平底铣刀", "10", "粗铣台阶", "-6.8", "6500", "900", "0.20/0.20", "≥20", "—", "—", "D10", "2.6",
     "往复 X17~42.5 + 沿凸台轮廓环切"),
    ("", "D10 平底铣刀", "10", "精铣台阶", "-7.0", "8000", "800", "0.00/0.00", "≥20", "—", "—", "D11", "1.8",
     "台阶面 Z-7（距底面 8），凸台侧壁 X12"),
    ("", "ZT4.2", "14", "钻孔", "-15.5", "3000", "180", "—", "≥20", "—", "—", "—", "0.5",
     "2 槽×两端引孔 4 处"),
    ("", "D4 平底铣刀", "5", "铣槽", "-15.5", "8000", "500", "—", "≥20", "—", "—", "不用", "2.2",
     "4.5×17.5 三层，刀心 ±0.25 框形"),
    ("", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "—", "—", "—", "0.2",
     "M8 1 处"),
    ("", "ZT6.8", "17", "钻孔", "-15.5", "3000", "200", "—", "≥25", "—", "—", "—", "0.5",
     "Φ6.8 贯穿 15"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "400", "—", "≥10", "—", "—", "不用", "0.2",
     "M8 孔口 C0.5"),
    ("", "M8 丝锥", "23", "攻丝", "-17", "400", "500", "—", "≥20", "—", "—", "—", "0.6",
     "M8-6H 通；人工手攻"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "700", "—", "≥10", "—", "—", "不用", "0.6",
     "凸台顶边 C0.5 一圈"),
    ("OP20", "面铣刀 D50", "24", "面铣 精", "0", "1800", "800", "0.20/0.00", "≥10", "—", "—", "—", "0.4",
     "Z+0.2 → Z0 各一遍，Y4.5/18.5 两行，保总高 15"),
    ("", "D10 平底铣刀", "10", "粗铣外形", "-15.5", "6500", "700", "0.20/0.00", "≥20", "—", "—", "D10", "2.0",
     "底板 40×23 C3 落料"),
    ("", "D10 平底铣刀", "10", "精铣外形", "-15.5", "8000", "500", "0.00/0.00", "≥20", "—", "—", "D11", "1.6",
     "铣穿，零件与毛坯分离"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "700", "—", "≥10", "—", "—", "不用", "0.5",
     "底板顶边 C0.5"),
    ("OP30", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "角铁", "—", "—", "0.1",
     "F 面 X6 Z8"),
    ("", "ZT3.3", "13", "钻孔", "-9.09", "3500", "200", "—", "≥15", "角铁", "—", "—", "0.2",
     "Φ3.3 深 8.1 到主孔壁"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "400", "—", "≥10", "角铁", "—", "不用", "0.1",
     "孔口 C0.5"),
    ("", "M4 丝锥", "21", "攻丝", "-8.1", "400", "280", "—", "≥12", "角铁", "—", "—", "0.2",
     "M4-6H 深 8.1；人工手攻"),
    ("OP40", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "角铁", "—", "—", "0.1",
     "B 面 X6 Z8，同 OP30"),
    ("", "ZT3.3", "13", "钻孔", "-9.09", "3500", "200", "—", "≥15", "角铁", "—", "—", "0.2",
     "Φ3.3 深 8.1，对面已钻通"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "400", "—", "≥10", "角铁", "—", "不用", "0.1",
     "孔口 C0.5"),
    ("", "M4 丝锥", "21", "攻丝", "-8.1", "400", "280", "—", "≥12", "角铁", "—", "—", "0.2",
     "M4-6H 深 8.1；人工手攻"),
]

# 每行对应的工步代号（与 spec.MANUAL_LABEL / NC 段头 [K:...] 一致）
STEP_KEY = [
    "face", "face", "mill_rough", "mill_finish", "seat_drill", "slot",
    "spot", "drill_plain", "cham_plain", "tap_m8", "edge_cham",
    "face_back", "mill_rough", "mill_finish", "edge_cham",
    "side_spot", "side_drill", "side_cham", "side_tap",
    "side_spot", "side_drill", "side_cham", "side_tap",
]
assert len(STEP_KEY) == len(STEPS)


def manual_row(st):
    """人工行的机加工参数必须一起改掉：程序已裁段，刀库里没有这把刀，也没有 S/F/机时。
    只保留刀名（标手用）与深度（手工也要攻到这里），时间列写「手」并从切削用时中剔除。"""
    nm = "手用 " + st[1] if "丝锥" in st[1] else st[1] + "（手工）"
    return (st[0], nm, "手", st[3], st[4], "—", "—", "—", "—", "手用", "—", "—", "手", st[13])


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
_mach = sum(float(s[12]) for s, k in zip(STEPS, STEP_KEY) if not is_manual(k))
_n_hand = sum(1 for k in STEP_KEY if is_manual(k))
_rs = 15 + len(STEPS)
band(_rs, 1, 10,
     "OP10：面铣 → 粗/精铣台阶 + 凸台外形 → 4×引孔 → 2 槽 → 点窝 → Φ6.8 通 → C0.5 → M8 攻丝（人工）→ 凸台顶边 C0.5"
     " ｜ OP20：翻面铣底 → 底板外形落料 → 顶边 C0.5 ｜ OP30/40：Φ3.3↧8.1 → C0.5 → M4 攻丝（人工）",
     8, False, SUM, "right")
put(_rs, 11, "切削用时", 8.5, True, SUM)
band(_rs, 12, 14, "%.1f min／件（仅程控切削）\n装夹／毛刺／首检未计，现场按实际上浮" % _mach,
     8, True, SUM)

# ---------------------------------------------------------------- 备注
def _nc_chain(prog):
    """换刀链从刚生成的 NC 反读：人工段裁掉后不能出现幽灵刀号（T23/T21）。"""
    p = os.path.join(os.path.dirname(OUT), prog + ".nc")
    if not os.path.exists(p):
        return "—", 0
    with open(p, encoding="ascii", errors="replace") as fh:
        # 出厂换刀行是 M06 Txx（源码 Txx M6 由 _post 改写），两种都认
        ch = [a or b for a, b in
              re.findall(r"^T(\d+)\s*M6\b|^M0?6\s*T(\d+)", fh.read(), re.M)]
    return "→".join("T" + x for x in ch), len(ch)


_chain10, _n10 = _nc_chain("O0010")
_chain20, _n20 = _nc_chain("O0020")
_chain30, _n30 = _nc_chain("O0030")
_chain40, _n40 = _nc_chain("O0040")

NOTES = [
    ("① 毛坯 45×28×16（单边 2.5，Z 上 1 下 0）：502 胶粘在底板上加工，不夹钳口 —— "
     "外形要铣穿落料，夹钳口会铣到钳口且零件无支撑。铣穿后零件仍粘在底板上，OP20 做完再取。"
     "底板在 M8 孔位（零件 X6/Y11.5）必须先钻 Φ10 通孔或铣 Φ10×3 沉窝做丝锥避空："
     "M8 手攻也要到 Z-17，比零件底面 Z-15 深 2，没有避空会顶底板、断丝锥。", 46),
    ("② 装夹 4 次：OP10 粘底板、凸台朝上；OP20 翻面、底面朝上，粘台阶区 12×23（切向力小，铝轻切可承受），"
     "铣穿后零件与毛坯分离但仍粘住；OP30 立装、F 面（Y0）朝上、角铁靠平；OP40 翻 180°、B 面朝上。"
     "每次翻转重新分中打表 ≤0.05。", 46),
    ("③ 尺寸口径以客户 3D 为准，图纸标注与 3D 有三处不一致（已按 3D 编，不要照图纸改）："
     "M8 图纸 ↧18 / 底孔 ↧20，件高只有 15 → 通孔；M4 底孔图纸 ↧12.10，3D 实测两侧各 8.1；"
     "M4 螺纹图纸 ↧10，受主孔限制有效只有 8.1。三处都不影响功能（M4 是顶紧惰轮轴的紧定螺钉）。", 46),
    ("④ 槽 4.5×17.5 从台阶面 Z-7 下刀，不是从凸台顶面：先用 ZT4.2 在两端半圆中心各钻一个引孔"
     "（共 4 个，钻穿到 -15.5），D4 铣刀再从引孔下刀分三层（-9.8 / -12.6 / -15.5）框形走刀，"
     "刀心走 CY±0.25，刀缘正好 4.5 宽。不要用 G41 直接扎 —— Φ4 在 4.5 槽里下刀会崩刃。", 46),
    ("⑤ 台阶粗铣是「往复 + 沿凸台轮廓环切」两段：往复只走 X17~42.5（离凸台边 5，不啃凸台），"
     "X12~17 的窄带由 G42 沿凸台轮廓环切完成（含两个 C3 斜角）。直接往复到 X12 会把凸台四角啃掉 —— "
     "凸台角上是 45° 斜面，圆刀在尖角处会切入材料。", 46),
    ("⑥ 换刀链（从 NC 反读）：OP10 %s（%d 段，T10 粗精同刀换补正 D10/D11，T18 用 2 次不重装）；"
     "OP20 %s；OP30 %s；OP40 %s。攻丝改人工后 T23／T21 不在链上。" %
     (_chain10, _n10, _chain20, _chain30, _chain40), 34),
    ("⑦ 2×M4 是前后两端面各一个、同轴：各钻 8.1 就进 Φ6.8 主孔腔，钻头锥尖再进 1mm 也在空腔里，"
     "不会伤对面壁。但不要按图纸 12.10 钻 —— 那样钻头会穿过空腔顶到对面壁 0.6，把对面 M4 孔口顶坏。"
     "OP40 钻的时候对面已经通了，钻头会在 Y8.1 处空转，属正常。", 46),
    ("⑧ 倒钝按注 2「锐边及孔口倒角 C0.2-0.5」，本单机器走 C0.5：M8 孔口、2×M4 孔口、凸台顶边、"
     "底板顶边。槽口是贯通的，两侧孔口同样要过一遍倒角刀（本单手工修）。", 34),
    ("⑨ 注 3 所有尺寸为最后尺寸 + 本色氧化；注 4 表面不可划伤 —— 氧化前不许有油污、指纹、夹伤。"
     "凸台侧面是外观面，铣完不要用手摸。", 34),
    ("⑩ 几何已与客户 3D 逐项核对：30 面 / 84 边 / 56 顶点全部对上，包围盒 40×23×15；"
     "OpenCASCADE 实测体积 7146.4 mm3，本单解析 7142.6（+0.05%），净重 19.3 g 与图纸 0.02 kg 一致。"
     "阶梯面对、2 槽中心 (26,6)/(26,17)、M8 与 2×M4 位置、C3 为 3×45° 直倒角（不是 R3 圆角）全部吻合。"
     "台阶面距凸台顶面向下 7（标准加工单写 Z-7.00）；早先误按「距底面 8」当顶面深度铣到 Z-8，"
     "已从 spec→NC 换算处修正，工步表与程序同步。", 46),
    ("⑪ 工时口径：「切削用时」只计程控切削 %.1f min（工步表时间列求和，按刀路长／进给／换刀估的，"
     "非 CAM 仿真）；%d 行人工攻丝已剔出，不计机时。装夹（本件 4 次）、去毛刺、首检都没有工时定额依据，"
     "故一律不计入总工时，由现场按实际耗时上浮覆盖；不要拿这个数当单件工时排产。" % (_mach, _n_hand), 46),
    ("⑫ 人工处理 %d 行（加粗＋淡橙底）：OP10 顶面 M8 攻丝 1 处；OP30／OP40 端面 M4 各 1 处。"
     "程序里对应段已整段裁掉，只留 REN GONG 标记；底孔与孔口倒角仍机加工。"
     "手攻前把底孔吹净、抹攻丝油，攻后逐孔过通止规；M8 手攻同样到 Z-17，底板避空见备注①。" % _n_hand, 34),
    ("⑬ 坐标系与暂停（2026-12-14 定，2026-12-15 刀段框架更新）：4 支程序全部 G55（原 G54）。"
     "现场只分中对 G54 毛坯左下角，程序开头写 #5241=#5221+2.5、#5242=#5222+2.5、#5243=#5223 "
     "由 G54 自动算出 G55 零件角，再 G90 G55 —— 不要在机上手对 G55，也不要改 #52xx 偏置值；"
     "OP30/40 立装无偏置，程序写 #5241=#5221 同原点复制。全程序无 G52（模态怕漏取消）。"
     "每把刀封闭成一段：开始前 G91 G28 Z0. → M06 Txx → G90 G00 G55 → S5000 M03 → "
     "G90 G00 G43 Z70. Hxx（H 与 T 同号）＋ M8 开冷却；执行完 G0 Z50. → M05 → M09 → G80 → M00 "
     "无条件停收尾（2026-12-15 定：结束段用 M00，出厂程序不再有可选停止；"
     "操机确认这把刀的加工后按循环启动）。"
     "模板 S5000 只是换刀后起转，各刀工艺转速紧随其后覆盖生效，攻丝仍按 S400 配 F=S×P。"
     "刀补 H 号与 T 号一致（T10 用 H10，粗精靠 D10/D11 换补正）。", 60),
]
for i, (t, h) in enumerate(NOTES):
    r = _rs + 1 + i
    band(r, 1, 14, t, 7.5, False, None, "left", "center")
    # 行高按实际字数算（A~N 合并宽约 92 个 7.5pt 汉字），h 只作最小高度
    ws.row_dimensions[r].height = max(h * 0.60, -(-len(t) // 92) * 12.5 + 5)

# ---------------------------------------------------------------- 行高 / 打印
ws.row_dimensions[1].height = 118   # 表头②⑥补刀段框架说明后字数增加（92→100→118）
for r in (5, 6):
    ws.row_dimensions[r].height = 20
for r in (2, 3):
    ws.row_dimensions[r].height = 30
ws.row_dimensions[4].height = 26
for r in range(7, 14):
    ws.row_dimensions[r].height = 21
ws.row_dimensions[14].height = 26
for r in range(15, _rs):
    ws.row_dimensions[r].height = 14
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
# 孔位图宽度按图实际像素算：8 列每列宽 = (px/8 - 5)/7 字符，
# 否则 print_area A1:Hx 会把图右侧裁掉（宽图尤其明显）
from PIL import Image as _PILImage
_iw, _ih = _PILImage.open(PNG).size
_colw = max(12.0, math.ceil((_iw / 8.0 - 5) / 7.0 * 10) / 10.0)
for col in "ABCDEFGH":
    ws2.column_dimensions[col].width = _colw
# 行高 26pt ≈ 34.7px，按图片实际高度算打印区，避免图下方拖出半页空白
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
for k, v in {"A": 6.0, "B": 16.0, "C": 12.5, "D": 30.0, "E": 9.5, "F": 34.0}.items():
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


b3(1, 1, 6, "本程序刀具排布表　（24 工位 / 可按程序临时调整）", 13, True)
b3(2, 1, 6, "工件 TMC2400-A02-006-A-V2.0　程序 O0010/O0020/O0030/O0040　★=本单使用　绿色=本单临时装入",
   8, False, None, "left")
for c, h in zip(range(1, 7), ["刀位", "本程序装刀", "规格", "对应工步", "本单状态", "备注"]):
    p3(3, c, h, 8.5, True, HEAD)

TOOLS = {
    1: ("D6 中心钻", "Φ6 90°", "M8 孔口 + 2×M4 孔口点窝", "★ 使用", "原位，不动"),
    2: ("D3 开粗", "Φ3", "—", "常备", "不动"),
    3: ("D3 精光", "Φ3", "—", "常备", "不动"),
    4: ("D4 开粗", "Φ4", "—", "常备", "不动"),
    5: ("D4 精光", "Φ4 平底", "2 条 4.5×17.5 槽", "★ 使用", "原位；刀心 ±0.25 框形"),
    6: ("D6 平底铣刀", "Φ6 平底", "—", "常备", "本单不用"),
    7: ("D6 精光", "Φ6", "—", "常备", "本单不用"),
    8: ("D8 开粗", "Φ8", "—", "常备", "本单不用"),
    9: ("D8 精光", "Φ8", "—", "常备", "本单不用"),
    10: ("D10 平底铣刀", "Φ10 平底", "台阶 / 凸台外形 / 底板落料", "★ 使用", "D10=5.2 粗、D11=5.0 精"),
    11: ("D10 精光", "Φ10 平底", "—", "常备", "本单同 T10 换补正，不装"),
    12: ("ZT2.5", "Φ2.5", "—", "常备", "不动"),
    13: ("ZT3.3", "Φ3.3", "2×M4 底孔（端面）", "★ 使用", "原位就有"),
    14: ("ZT4.2", "Φ4.2", "2 槽引孔 4 处", "★ 使用", "原位"),
    15: ("ZT5.0", "Φ5.0", "—", "常备", "本单不用"),
    16: ("（空）", "—", "—", "空位", "保持空"),
    17: ("ZT6.8", "Φ6.8", "M8 底孔 1 处（贯穿 15）", "临时调入", "空位装入，装刀 ≥25"),
    18: ("D8 倒角刀", "Φ8 90°", "M8/M4 孔口 + 凸台/底板顶边 C0.5", "★ 使用", "原位，刀心编程"),
    19: ("ZT34.5", "Φ34.5", "—", "常备", "本单不用"),
    20: ("M5 丝锥", "M5 P0.8", "—", "常备", "本单不用"),
    21: ("M4 丝锥", "M4 P0.7", "2×M4-6H（端面，人工手攻）", "本单不装", "攻丝人工，手用丝锥；机刀不入刀库"),
    22: ("Φ35 铰刀", "Φ35 H7", "—", "常备", "本单不用"),
    23: ("M8 丝锥", "M8 P1.25", "M8-6H 通孔（人工手攻）", "本单不装", "攻丝人工，机用丝锥不入刀库"),
    24: ("大飞刀", "Φ50 面铣", "OP10 / OP20 面铣", "★ 使用", "原位，不动"),
    25: ("分中棒", "—", "装夹分中 X/Y", "常用", "不参与切削"),
}
for r, (pos, (nm, sp, use, st, note)) in zip(range(4, 29), TOOLS.items()):
    p3(r, 1, pos, 9, True)
    p3(r, 2, nm, 8.5, False, None, "left")
    p3(r, 3, sp, 8.5)
    p3(r, 4, use, 7.5, False, None, "left")
    fill = PatternFill("solid", fgColor="FFE2EFDA") if "临时" in st else None
    p3(r, 5, st, 8.5, "★" in st, fill)
    p3(r, 6, note, 7.5, False, None, "left")

T3 = [
    "① 本单只动 1 个空位：17 位装 Φ6.8。23 位 M8、21 位 M4 丝锥因攻丝改人工都不装刀；"
    "1／5／10／13／14／18／24 原位不动，下机把 17 位清空即复原。",
    "② 换刀链（从 NC 反读）OP10：%s。T10 粗精同刀换补正（D10/D11），T18 用 2 次（M8 孔口、凸台顶边）不重装；"
    "攻丝人工后 T23／T21 不在链上。" % _chain10,
    "③ 14 位 ZT4.2 只做槽的引孔（4 个，钻穿到底），不参与槽的成形；槽由 5 位 D4 铣。"
    "引孔位置就是槽两端半圆中心（19.5/32.5, Y6/Y17），偏了槽就铣歪。",
    "④ 10 位 D10 是本件的关键刀：台阶、凸台外形、底板落料全靠它。装刀长 ≥20（凸台高 15 + 台阶 8 两次下刀）。",
    "⑤ 17 位 ZT6.8 钻 15.5 深通孔，装刀长 ≥25；若用短钻头，刀柄会撞凸台顶面。",
    "⑥ M8 已改人工手攻（23 位机用丝锥不装）：手用 M8 丝锥+铰杠，攻到 Z-17 通孔；攻前 Φ6.8 底孔吹净、抹攻丝油，"
    "攻后通规全过。底板 Φ10 避空见备注①，否则丝锥顶底板。",
    "⑦ 13 位 ZT3.3 在 OP30/OP40 从端面钻 8.1 就进主孔腔，钻头锥尖再走 1mm 也在空腔 —— "
    "听到声音变空属正常，不是钻穿零件。",
]
for i, t in enumerate(T3):
    r = 30 + i
    b3(r, 1, 6, t, 7.5, False, None, "left")
    ws3.row_dimensions[r].height = 42

ws3.row_dimensions[1].height = 30
ws3.row_dimensions[2].height = 26
ws3.row_dimensions[3].height = 24
for r in range(4, 29):
    ws3.row_dimensions[r].height = 22
ws3.print_area = "A1:F36"
ws3.page_setup.orientation = "portrait"
ws3.page_setup.paperSize = ws3.PAPERSIZE_A4
ws3.sheet_properties.pageSetUpPr.fitToPage = True
ws3.page_setup.fitToWidth = 1
ws3.page_setup.fitToHeight = 0

# 交付前自检：工单上标人工的行数必须与 spec 命中的工步数一致（端面两侧各算一行）
_n_mk = sum(1 for r in range(15, 15 + len(STEPS))
            if ws.cell(r, 14).value and "【人工】" in str(ws.cell(r, 14).value))
assert _n_mk == _n_hand, ("工单人工行 %d 与 spec 命中 %d 不一致 —— 有工步漏标"
                          % (_n_mk, _n_hand))

os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)
print("工步 %d 行，人工 %d 行，切削用时 %.1f min" % (len(STEPS), _n_hand, _mach))
print("saved", OUT)
