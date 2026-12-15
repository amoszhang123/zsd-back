# -*- coding: utf-8 -*-
"""TMC6000SDT-76M-C05-001-014-A 前立板 程序加工单（A4 横向，2 页）

用法：python3 mk_xlsx_c05014.py [输出.xlsx]
"""
import os
import sys
import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter as GL
from openpyxl.worksheet.pagebreak import Break

_DEF = "/Users/amos.zhang/Downloads/程序/TMC6000SDT-76M-C05-001-014-A_前立板_20261213/程序加工单_TMC6000SDT-76M-C05-001-014-A.xlsx"
OUT = os.environ.get("XLSX_OUT") or (sys.argv[1] if len(sys.argv) > 1 else _DEF)
PNG = os.path.dirname(os.path.abspath(OUT)) + "/img_views.png"

# ---- 人工工步开关：从 spec 读，加工单据此加粗、标黄、加备注 ----
import importlib.util
KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if KIT not in sys.path:
    sys.path.insert(0, KIT)
_ms = importlib.util.spec_from_file_location("pspec", os.path.join(KIT, "specs/c05014.py"))
_mod = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(_mod)
BOARD = _mod.SPEC
if os.environ.get("MANUAL"):        # 临时预览用：MANUAL=tap_m5,edge_cham 覆盖 spec
    import dataclasses
    BOARD = dataclasses.replace(BOARD, manual=tuple(
        x.strip() for x in os.environ["MANUAL"].split(",") if x.strip()))
from spec import MANUAL_LABEL
MAN_HITS = BOARD.manual_entries()


def is_manual(k):
    if isinstance(k, tuple):
        return BOARD.manual_hit(k[0], k[1])
    return BOARD.manual_hit(k)


def mlabel(k):
    if isinstance(k, tuple):
        return "%s（%s 面）" % (MANUAL_LABEL.get(k[0], k[0]), k[1])
    return MANUAL_LABEL.get(k, k)


FN = "微软雅黑"
TH = Side("thin", color="FF808080")
MD = Side("medium", color="FF404040")
B_ALL = Border(left=TH, right=TH, top=TH, bottom=TH)
B_L = Border(left=MD, right=TH, top=TH, bottom=TH)
GRAY = PatternFill("solid", fgColor="FFF2F2F2")
HEAD = PatternFill("solid", fgColor="FFDCE6F1")
SUM = PatternFill("solid", fgColor="FFFFF2CC")
MAN = PatternFill("solid", fgColor="FFFCE4D6")      # 人工工步：淡橙底 + 加粗

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "程序加工单"
ws.sheet_view.showGridLines = False


def put(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center",
        wrap=True, bd=B_ALL, sz_color=None):
    cell = ws.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd
    return cell


def band(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center", va="center", bd=B_ALL):
    if v is not None:
        put(r, c1, v, sz, b, fill, al, va, bd)
    ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        cell = ws.cell(r, c)
        cell.border = B_ALL
        if fill:
            cell.fill = fill


W = {"A": 7.5, "B": 15.0, "C": 7.5, "D": 8.5, "E": 7.5, "F": 6.5, "G": 6.5,
     "H": 11.5, "I": 7.0, "J": 12.5, "K": 7.0, "L": 5.5, "M": 6.0, "N": 40.0}
for k, v in W.items():
    ws.column_dimensions[k].width = v

# ---------------------------------------------------------------- 表头
band(1, 1, 6, "程序加工单", 21, True, None, "center")
band(1, 7, 14,
     "① 请认真核对程序单，有疑必问；本件孔系跨 2 个方向（顶面 + 左/右端面），装夹 4 次（OP10／OP20／OP30／OP50）\n"
     "② G54 = 毛坯左下角，G52 偏 8/8 到零件角；Z0 = 成品顶面（OP20/30 为端面）；D10 设 5.2（粗留 0.2）/ D11 设 5.0（精）\n"
     "③ 侧面 M5 是「贯穿孔」：Φ4.2 从一端钻穿 59 全长，两端各攻 M5 ↧12（攻到 Φ35 孔壁）%s"
     % (("，本单两端改人工" if is_manual(("side_tap", "L")) else ""),
        )
     + ("\n④ 加粗+淡橙底行 = 人工处理工步：程序里已去掉该段（只留 REN GONG 标记），按备注手工完成"
        if MAN_HITS else ""),
     8, False, None, "left")

for c in range(1, 15):
    ws.cell(1, c).alignment = Alignment(horizontal="center" if c <= 6 else "left",
                                        vertical="center", wrap_text=True)

put(2, 1, "零件材质", 9, True, GRAY, bd=B_L)
band(2, 2, 2, "6061")
put(2, 3, "工件名称", 9, True, GRAY)
band(2, 4, 8, "TMC6000SDT-76M-C05-001-014-A  前立板", 8.5, False)
for c in range(4, 9):
    ws.cell(2, c).border = B_ALL
    ws.cell(2, 4).alignment = Alignment(horizontal="left", vertical="center")
put(2, 9, "编程员", 9, True, GRAY)
band(2, 10, 10, "—")
put(2, 11, "工件尺寸", 9, True, GRAY)
band(2, 12, 14, "59 X 143 X 10")

put(3, 1, "加工数量", 9, True, GRAY, bd=B_L)
band(3, 2, 2, "1")
put(3, 3, "毛坯尺寸", 9, True, GRAY)
band(3, 4, 8, "75 X 159 X 12（见备注①）")
for c in range(4, 9):
    ws.cell(3, c).border = B_ALL
    ws.cell(3, 4).alignment = Alignment(horizontal="left", vertical="center")
put(3, 9, "工件层", 9, True, GRAY)
band(3, 10, 10, "1")
put(3, 11, "出单日期", 9, True, GRAY)
band(3, 12, 14, "2026-12-13")

put(4, 1, "工件设定", 9, True, GRAY, bd=B_L)
band(4, 2, 3, "G54 坯角 + G52 偏 8/8", 6.5)
put(4, 4, "装　夹", 9, True, GRAY)
band(4, 5, 9, "OP10 平口钳+平行垫铁｜OP20/30 立装角铁靠平｜OP50 回平放", 7.5, False)
for c in range(5, 10):
    ws.cell(4, c).border = B_ALL
put(4, 10, "排　版", 9, True, GRAY)
band(4, 11, 14, "单件加工　一出 1", 8.5, False)
for c in range(11, 15):
    ws.cell(4, c).border = B_ALL

# ---------------------------------------------------------------- 孔位表（A5:G13）
band(5, 1, 7, "① 孔位表　X/Y 自零件左下角　Z0 = 成品顶面　（红字：与图纸/3D 有关键点）",
     8, True, HEAD)
band(5, 9, 14, "② 首检清单（每批首件逐项打勾，OK 打 √）", 8, True, HEAD)

# 孔位表表头
put(6, 1, "序", 8, True, HEAD)
put(6, 2, "孔 / 规格", 8, True, HEAD)
band(6, 3, 4, "位置（X, Y）", 8, True, HEAD)
band(6, 5, 7, "深 / 要求", 8, True, HEAD)

HOLES = [
    ("1", "Φ35 H7 +0.025/0", "29.5, 20.5", "贯穿 10；钻 Φ34.5 留 0.25 铰"),
    ("2", "4 × M5-6H", "17/42, 50.5/60.5", "贯穿 10；底孔 Φ4.2 通"),
    ("3", "2 × M4-6H", "29.5, 51 / 89", "贯穿 10；底孔 Φ3.3 通"),
    ("4", "4 × Φ3.4 通", "19.5/39.5, 116/131", "沉孔 Φ6 ↧3.40，先沉窝后钻"),
    ("5", "2 × M5-6H 侧面", "L/R 面 Y20.5, Z5", "Φ4.2 贯穿 59；两端各攻 M5 ↧12"),
]
for i, (no, spec, pos, note) in enumerate(HOLES):
    r = 7 + i
    put(r, 1, no, 8)
    put(r, 2, spec, 7.5, False, None, "center")
    band(r, 3, 4, pos, 7.5, False, None, "center")
    band(r, 5, 7, note, 6.5, False, None, "left")
put(12, 1, "", 8)

band(12, 1, 7, "孔位图见「孔位图」页（1:1 打印）；侧面孔看零件 Y（L/R 端面），孔心 Z5", 6.5, False, None, "left")

# 首检清单
QC = [
    "① 高 143±0.3　宽 59±0.2　厚 10±0.08　平面度 ≤0.1（GB1184 未注公差）",
    "② 凸台宽 30（X 14.5~44.5），顶到肩 65±0.15；肩到沉孔 12、两排沉孔距 15、横向 20",
    "③ R25 两圆心 (25,25)/(34,25)，底平段 X25~34 长 9；R2 阴角在 (12.5,80)/(46.5,80)",
    "④ Φ35 H7 通 (29.5,20.5)：通规全过、止规不过；铰后孔壁无接刀痕与毛刺",
    "⑤ 4×Φ3.4 通 + ⌴Φ6↧3.40：X 19.5/39.5、Y 116/131；沉孔深 3.40±0.1",
    "⑥ 4×M5-6H 通、2×M4-6H 通：通规全过，止规进 ≤2 牙；螺纹正、清牙",
    "⑦ 侧面 M5 贯穿 59：两端螺纹通规全过；Φ4.2 塞规能从一端通到另一端",
    "⑧ 棱边倒钝 C0.5、孔口无翻边；本色氧化；加工面无划痕擦伤",
]
for i, t in enumerate(QC):
    band(6 + i, 9, 14, t, 7, False, None, "left")

# ---------------------------------------------------------------- 工步表
band(14, 1, 1, "程序名称", 8, True, HEAD, bd=B_L)
for c, h in zip(range(2, 15),
                ["刀具名称", "刀号", "加工类型", "Z最深", "转速", "进给",
                 "余量（侧/底）", "装刀长", "夹持器名称", "避空长", "刀补", "时间", "备注"]):
    put(14, c, h, 8, True, HEAD)

STEPS = [
    # (工序, 刀名, 刀号, 类型, Z, S, F, 余量, 装刀长, 夹持器, 避空, 刀补, 时间, 备注)
    ("OP10", "面铣刀 D50", "24", "面铣 粗", "+0.5", "1800", "800", "0.50/0.00", "≥10", "—", "—", "—", "0.9",
     "2 刀 Y41.7/119.9 切 1.5"),
    ("", "面铣刀 D50", "24", "面铣 精", "0", "1800", "800", "0.00/0.00", "≥10", "—", "—", "—", "0.9",
     "同 2 刀，保厚 10"),
    ("", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "—", "—", "—", "0.8",
     "7 处（Φ35+4M5+2M4）"),
    ("", "ZT34.5", "19", "钻孔", "-10.5", "3000", "220", "—", "≥25", "—", "—", "—", "1.3",
     "Φ35 底孔 1 处 G83 Q3 留 0.25"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "150", "—", "≥10", "—", "—", "不用", "0.4",
     "Φ35 孔口 C0.5"),
    ("", "ZT4.2", "14", "钻孔", "-10.5", "3000", "220", "—", "≥18", "—", "—", "—", "0.9",
     "4×M5 底孔 Φ4.2 通"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "150", "—", "≥10", "—", "—", "不用", "0.3",
     "4 处孔口 C0.5"),
    ("", "M5 丝锥", "20", "攻丝", "-12", "400", "320", "—", "≥12", "—", "—", "—", "0.7",
     "M5-6H 通 4 处，手攻清牙" if is_manual("tap_m5")
     else "M5-6H 通 4 处 M29"),
    ("", "ZT3.3", "13", "钻孔", "-10.5", "3000", "220", "—", "≥18", "—", "—", "—", "0.5",
     "2×M4 底孔 Φ3.3 通"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "150", "—", "≥10", "—", "—", "不用", "0.2",
     "2 处孔口 C0.5"),
    ("", "M4 丝锥", "21", "攻丝", "-12", "400", "400", "—", "≥12", "—", "—", "—", "0.4",
     "M4-6H 通 2 处，手攻清牙" if is_manual("tap_m4")
     else "M4-6H 通 2 处 M29"),
    ("", "D6 平底铣刀", "6", "铣沉孔", "-3.4", "6500", "80", "—", "≥12", "—", "—", "不用", "1.1",
     "4×⌴Φ6↧3.4 中心下刀"),
    ("", "ZT3.4", "17", "钻孔", "-10.5", "3000", "220", "—", "≥18", "—", "—", "—", "0.6",
     "4×Φ3.4 通（沉窝已定位）"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "200", "—", "≥10", "—", "—", "不用", "0.4",
     "沉窝口 90° C0.5 4 处"),
    ("", "D10 平底铣刀", "10", "粗铣外形", "-10.6", "6500", "900", "0.20/0.00", "≥25", "—", "—", "D10", "3.2",
     "留 0.2，周长约 366"),
    ("", "D10 平底铣刀", "10", "精铣外形", "-10.5", "7500", "700", "0.00/0.00", "≥25", "—", "—", "D11", "2.6",
     "满深 G42 落料 含 R25 腰"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "200", "—", "≥10", "—", "—", "不用", "0.5",
     "外形顶边 C0.5 一圈"),
    ("OP20", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "角铁", "—", "—", "0.1",
     "L 面 Y20.5/Z5"),
    ("", "ZT4.2", "14", "钻孔", "-60.3", "3500", "200", "—", "≥78", "角铁", "≥40", "—", "1.2",
     "钻穿 59 全长（Z-60.26）"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "150", "—", "≥10", "角铁", "—", "不用", "0.1",
     "L 面孔口 C0.5"),
    ("", "M5 丝锥", "20", "攻丝", "-12", "400", "320", "—", "≥20", "角铁", "—", "—", "0.4",
     "M5 ↧12 到 Φ35 壁，立攻" if is_manual(("side_tap", "L"))
     else "M5 ↧12，攻到 Φ35 壁"),
    ("OP30", "D6 中心钻", "1", "点孔", "-2", "3000", "120", "—", "≥8", "角铁", "—", "—", "0.1",
     "R 面 Y20.5/Z5，同 OP20"),
    ("", "ZT4.2", "14", "钻孔", "-60.3", "3500", "200", "—", "≥78", "角铁", "≥40", "—", "1.2",
     "复钻贯穿（L 面已通，空行程）"),
    ("", "D8 倒角刀", "18", "倒角", "-0.5", "7500", "150", "—", "≥10", "角铁", "—", "不用", "0.1",
     "R 面孔口 C0.5"),
    ("", "M5 丝锥", "20", "攻丝", "-12", "400", "320", "—", "≥20", "角铁", "—", "—", "0.4",
     "M5 ↧12 到 Φ35 壁，立攻" if is_manual(("side_tap", "R"))
     else "M5 ↧12，攻到 Φ35 壁"),
    ("OP50", "Φ35 铰刀", "22", "铰孔", "-10.5", "300", "80", "0.00/0.00", "≥45", "—", "—", "不用", "0.6",
     "G85 铰 Φ35H7，须最后"),
]

grp = []           # (起始行, 结束行, 工序名)
# 每行对应的工步代号（与 MANUAL_LABEL 一致；端面写成 (代号, 面)）
STEP_KEY = [
    "face", "face", "spot", "drill_h7", "cham_h7", "drill_m5", "cham_m5", "tap_m5",
    "drill_m4", "cham_m4", "tap_m4", "seat", "seat_drill", "seat_cham",
    "mill_rough", "mill_finish", "edge_cham",
    ("side_spot", "L"), ("side_drill", "L"), ("side_cham", "L"), ("side_tap", "L"),
    ("side_spot", "R"), ("side_drill", "R"), ("side_cham", "R"), ("side_tap", "R"),
    "ream",
]
assert len(STEP_KEY) == len(STEPS), "STEPS 行数与 STEP_KEY 不一致（改工步表要同步改这张表）"

def manual_row(st):
    """人工工步的机加工参数必须一起改掉，否则工单会自相矛盾：
    刀库里没有这把刀（程序已裁段）、没有转速进给、不计机加工时。
    只保留刀名（标手工）、Z 深度（手工也要攻/铣到这一深度）与备注。"""
    nm, no, typ, z, s, f, ap, ln, hold, clr, comp, t, rem = st[1:]
    nm = ("手用 " + nm) if "丝锥" in nm else (nm + "（手工）")
    return (st[0], nm, "手", typ, z, "—", "—", "—", "—", "手用", "—", "—", "手", rem)


for i, st in enumerate(STEPS):
    r = 15 + i
    if st[0]:
        grp.append([r, r, st[0]])
    elif grp:
        grp[-1][1] = r
    mk = is_manual(STEP_KEY[i])          # 人工工步：整行加粗 + 淡橙底 + 备注标注
    fill = MAN if mk else None
    if mk:
        st = manual_row(st)
    put(r, 1, None, 8, bd=B_L)
    put(r, 2, st[1], 8.5, mk, fill, "left")
    for c, v in zip(range(3, 15), st[2:]):
        if mk and c == 14:
            v = "【人工】" + str(v)
        put(r, c, v, 8.5, mk, fill, "left" if c == 14 else "center")

# 工序名按段合并（一格写 OP10，竖排居中，比每行挤一个更好读）
for r0, r1, name in grp:
    if r1 > r0:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r1, end_column=1)
    for rr in range(r0, r1 + 1):
        ws.cell(rr, 1).border = B_L
    cell = ws.cell(r0, 1, name)
    cell.font = Font(name=FN, sz=11, bold=True)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = B_L

# 汇总行
# 汇总行：工时按工步表自动求和，人工行不计机时（否则总数虚高、现场按这个排产会等不到人）
_mach_min = sum(float(st[12]) for i, st in enumerate(STEPS) if not is_manual(STEP_KEY[i]))
_n_hand = sum(1 for i in range(len(STEPS)) if is_manual(STEP_KEY[i]))
# 只计切削。装夹／毛刺／首检没有定额依据，一律不进总工时（用户 2026-12-14 定：
# 现场按实际耗时比例上浮覆盖），不要在这里补任何「估时」常数
_tot = _mach_min
band(41, 1, 10,
     "OP10：面铣粗/精 → 中心钻 7 → Φ34.5 → C0.5 → Φ4.2×4 → C0.5 → M5×4%s → Φ3.3×2 → C0.5 → M4×2%s → "
     "⌴Φ6×4 → Φ3.4×4 → C0.5 → 粗/精铣外形 → 顶边 C0.5 ｜ OP20/30：M5 贯穿孔攻丝%s ｜ OP50：铰 Φ35H7"
     % ("（人工）" if is_manual("tap_m5") else "",
        "（人工）" if is_manual("tap_m4") else "",
        "（人工）" if is_manual(("side_tap", "L")) else ""), 8, False, SUM, "right")
put(41, 11, "切削用时", 8.5, True, SUM)
band(41, 12, 14, "%.1f min／件（仅程控切削）\n装夹／毛刺／首检／手工攻丝未计，现场按实际上浮%s"
     % (_tot, "；人工 %d 段已剔出" % _n_hand if _n_hand else ""),
     8, True, SUM)

# ---------------------------------------------------------------- 备注
# 换刀链直接从刚生成的 NC 里读，保证工单与程序一字不差（人工段已被裁掉，不会出现幽灵刀号）
def _nc_chain(prog):
    import re
    f = os.path.join(os.path.dirname(OUT), prog + ".nc")
    if not os.path.isfile(f):
        return "", 0
    txt = open(f, encoding="ascii", errors="ignore").read()
    seq = [a or b for a, b in
           re.findall(r"^T(\d+)\s*M6\b|^M0?6\s*T(\d+)", txt, re.M)] \
        or re.findall(r"^T(\d+)\b", txt, re.M)
    return "→".join("T" + x for x in seq), len(seq)


_chain_op10, _n_op10 = _nc_chain("O0010")
_chain_side, _ = _nc_chain("O0020")
_n_t18 = _chain_op10.split("→").count("T18")
_tap_manual = any(is_manual(k) for k in ("tap_m5", "tap_m4")) or \
    is_manual(("side_tap", "L")) or is_manual(("side_tap", "R"))

NOTES = [
    ("① 毛坯 75×159×12：单边 8（D10 刀心在轮廓外 5，落料后外框仍余 3 可压板）。来料 12 厚精板双面已铣，"
     "只铣顶面 2 到 10；底面直接贴台当 Z 基准，不要翻面。若来料只有 10.5 厚，改为只铣 0.5 并全检厚度。", 34),
    ("② 装夹 4 次：OP10 平口钳 + 平行垫铁（大面朝上）；"
     "OP20 立装、L 面朝上、角铁靠平；OP30 翻面立装、R 面朝上（与 OP20 是两次独立装夹，"
     "各自重新分中打表 ≤0.05）；OP50 散件平放、夹 59 两侧。立装时 G54 = 该端面左下角、Z0 = 端面，"
     "孔位「X = 零件 Y、Y = 零件 Z」。", 46),
    ("③ 侧面 M5 是「贯穿孔」，不是盲孔：图纸标「2 x M5-6H / Φ4.20 完全贯穿」，3D 侧壁圆柱一直做到 "
     "X±29.09（端面减 C0.4 孔口），两端都有孔口 —— 所以是「一条 Φ4.2 通孔贯穿 59 + 两端各攻 M5 ↧12」。"
     "攻到 Φ35 孔壁（12 深）即可，不要试图攻穿 59，没有那么长的 M5 丝锥。"
     + ("本单两端攻丝已改「人工」，用手用丝锥（加长柄）从两端各攻 12 深，攻前先用 Φ4.2 塞规确认通孔贯通。"
        if is_manual(("side_tap", "L")) else ""), 46),
    ("④ Φ4.2 钻 59 深：装刀长 ≥78、避空 ≥40，S3500 / F200 / Q3 抬屑。中段穿 Φ35 腔 35 长是空行程，"
     "不要提速 —— 提速后重新入切削容易崩刃。L 面钻穿后 R 面已有孔，OP30 的钻孔段是空行程，"
     "可人工跳段（直接到倒角刀），不影响尺寸。", 46),
    ("⑤ 铰 Φ35：G85 S300 / F80，钻 Φ34.5 留 0.25，铰刀装刀长 ≥45。铰刀只进不退、退出时主轴不停。"
     "OP50 是散件重新装夹，位置由 Φ34.5 底孔定、不由钳口定，但 Z 必须重新对刀。"
     "铰后通规全过、止规不过；孔大立即换刀，不要复铰。", 46),
    ("⑥ 换刀：OP10 共 %s（%d 段）；OP20/30 各 %s；OP50 为 T22。"
     "T18 本单用 %d 次不重装；T10 粗精拆补正 D10/D11，不拆刀。%s"
     % (_chain_op10, _n_op10, _chain_side, _n_t18,
        "攻丝已改人工，T20／T21 两位本单不装刀。" if _tap_manual else ""), 34),
    ("⑦ 凸台根部 R2 阴角（圆心 X12.5/Y80 与 X46.5/Y80）：D10 刀缘包络只能到 R2.07，程序按两直边"
     "延长交点（X44.5/Y78、X14.5/Y78）走直角。若要 R2 严格到位，需加 D3 清角一刀（本单未做，请确认）。", 34),
    ("⑧ 图纸与客户 3D 已交叉核对：轮廓 16 段（C1 四角、R25 两腰、R2 两阴角）逐段对上，35 个唯一曲面全中，"
     "顶点落面最大偏差 0.0001 mm；校验件体积 51567 mm³ —— 按 2.70 算 139.2 g、按 2.80 算 144.4 g，"
     "图纸标重 0.143 kg 落在中间。本单只交程序与加工单，模型一律以客户 STEP 为准。", 46),
    ("⑨ 倒钝按注 2「锐边及孔口倒角 C0.2-0.5」，本单机器走 C0.5，螺纹孔口 D8 退刀 0.5 已含。"
     "注 3 所有尺寸为最后尺寸 + 本色氧化；注 4 表面不可划伤 —— 氧化前不许有油污、指纹与划痕。", 34),
]
if MAN_HITS:
    _lst = "、".join(mlabel(k) for k in MAN_HITS)
    NOTES.append(("⑩ 人工处理 %d 项（加工单里加粗+淡橙底行）：%s。"
                  "程序内这些段已整段去除，只留 (=== REN GONG: ... ===) 标记，便于点检核对；"
                  "手工完成后按右侧首检逐项自检，勿当机加工序漏做。" % (len(MAN_HITS), _lst),
                  40 if len(_lst) < 60 else 52))
# 工时口径：把「哪些是算的、哪些是估的」写在单子上，别让估时被当成定额用
NOTES.append(("%s 工时口径：单上「切削用时」只计程控切削 %.1f min（工步表时间列求和，按刀路长／进给／"
              "换刀估的，非 CAM 仿真）。装夹（本件 4 次）、去毛刺、首检、手工攻丝都没有工时定额依据，"
              "故一律不计入总工时，由现场按实际耗时上浮覆盖；不要拿这个数当单件工时排产。"
              % ("⑪" if MAN_HITS else "⑩", _mach_min), 46))

for i, (t, h) in enumerate(NOTES):
    r = 42 + i
    band(r, 1, 14, t, 7.5, False, None, "left", "center")
    ws.row_dimensions[r].height = h

# ---------------------------------------------------------------- 行高
ws.row_dimensions[1].height = 46
for r in (2, 3, 5, 6):
    ws.row_dimensions[r].height = 20
ws.row_dimensions[4].height = 26
for r in range(7, 14):
    ws.row_dimensions[r].height = 21
ws.row_dimensions[14].height = 26
for r in range(15, 41):
    ws.row_dimensions[r].height = 14
ws.row_dimensions[40].height = 20      # OP50 单行，11pt 工序名要 19px
ws.row_dimensions[41].height = 46

# ---------------------------------------------------------------- 打印
ws.print_area = "A1:N50"
ws.print_title_rows = "14:14"
ws.row_breaks.append(Break(id=42))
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
for col in "ABCDEFGH":
    ws2.column_dimensions[col].width = 10.5
for r in range(1, 33):
    ws2.row_dimensions[r].height = 26
ws2.print_area = "A1:H33"  # A4 纵向，595x823px 图约 1:1
ws2.page_setup.orientation = "portrait"
ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
ws2.sheet_properties.pageSetUpPr.fitToPage = True
ws2.page_setup.fitToWidth = 1
ws2.page_setup.fitToHeight = 1

# ================================================================ 刀具排布
ws3 = wb.create_sheet("刀具排布")
ws3.sheet_view.showGridLines = False
for k, v in {"A": 6.0, "B": 16.0, "C": 12.5, "D": 27.0, "E": 9.5, "F": 34.0}.items():
    ws3.column_dimensions[k].width = v


def p3(r, c, v, sz=8.5, b=False, fill=None, al="center", va="center", bd=B_ALL):
    cell = ws3.cell(r, c, v)
    cell.font = Font(name=FN, sz=sz, bold=b)
    cell.alignment = Alignment(horizontal=al, vertical=va, wrap_text=True)
    if fill:
        cell.fill = fill
    if bd:
        cell.border = bd


def b3(r, c1, c2, v=None, sz=8.5, b=False, fill=None, al="center"):
    if v is not None:
        p3(r, c1, v, sz, b, fill, al)
    ws3.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
    for c in range(c1 + 1, c2 + 1):
        ws3.cell(r, c).border = B_ALL
        if fill:
            ws3.cell(r, c).fill = fill


b3(1, 1, 6, "本程序刀具排布表　（24 工位 / 可按程序临时调整）", 13, True)
_progs = [x for x in ("O0005", "O0010", "O0020", "O0030", "O0050")
          if not ((x == "O0005" and BOARD.manual_hit("face_back"))
                  or (x == "O0050" and BOARD.manual_hit("ream")))]
b3(2, 1, 6, ("工件 TMC6000SDT-76M-C05-001-014-A　程序 %s　"
             "★=本单使用　绿色=本单临时装入") % "/".join(_progs), 8, False, None, "left")
for c, h in zip(range(1, 7), ["刀位", "本程序装刀", "规格", "对应工步", "本单状态", "备注"]):
    p3(3, c, h, 8.5, True, HEAD)

TOOLS = {
    1: ("D6 中心钻", "Φ6 90°", "顶面 7 处 + 侧面 2 处点窝", "★ 使用", "原位，不动"),
    2: ("D3 开粗", "Φ3", "—", "常备", "不动"),
    3: ("D3 精光", "Φ3", "—", "常备", "不动"),
    4: ("D4 开粗", "Φ4", "—", "常备", "不动"),
    5: ("D4 精光", "Φ4", "—", "常备", "本单不用"),
    6: ("D6 平底铣刀", "Φ6 平底", "4 × ⌴Φ6↧3.40 沉孔", "★ 使用", "原位；中心下刀"),
    7: ("D6 精光", "Φ6", "—", "常备", "同上"),
    8: ("D8 开粗", "Φ8", "—", "常备", "本单不用"),
    9: ("D8 精光", "Φ8", "—", "常备", "本单不用"),
    10: ("D10 平底铣刀", "Φ10 平底", "粗/精铣外形 + 落料", "★ 使用", "D10=5.2 粗、D11=5.0 精"),
    11: ("D10 精光", "Φ10 平底", "—", "常备", "本单不用"),
    12: ("ZT2.5", "Φ2.5", "—", "常备", "不动"),
    13: ("ZT3.3", "Φ3.3", "2 × M4 底孔", "★ 使用", "原位就有，不用另装"),
    14: ("ZT4.2", "Φ4.2", "4×M5 底孔（顶面）+ 2 个侧面贯穿孔", "★ 使用", "原位；钻深 59 需装刀 ≥78"),
    15: ("ZT5.0", "Φ5.0", "—", "常备", "本单不用"),
    16: ("（空）", "—", "—", "空位", "保持空"),
    17: ("ZT3.4", "Φ3.4", "4 × Φ3.4 通孔", "临时调入", "空位装入，下机清空"),
    18: ("D8 倒角刀", "Φ8 90°", "孔口 / 沉窝口 / 外形顶边 C0.5", "★ 使用", "原位，不动；刀心编程"),
    19: ("ZT34.5", "Φ34.5", "1 × Φ35 底孔（留 0.25 铰）", "临时调入", "空位装入，下机清空"),
    20: ("M5 丝锥", "M5 P0.8", "M5-6H 共 6 处（顶面 4 + 端面 2）",
         "本单不装" if _tap_manual else "临时调入",
         "攻丝改人工，机用丝锥不入刀库" if _tap_manual else "空位装入，下机清空"),
    21: ("M4 丝锥", "M4 P0.7", "M4-6H 2 处",
         "本单不装" if is_manual("tap_m4") else "临时调入",
         "攻丝改人工，机用丝锥不入刀库" if is_manual("tap_m4") else "空位装入，下机清空"),
    22: ("Φ35 铰刀", "Φ35 H7", "1 × Φ35 H7 铰孔（OP50）", "临时调入", "空位装入，下机清空"),
    23: ("（空）", "—", "—", "空位", "保持空"),
    24: ("大飞刀", "Φ50 面铣", "面铣（O0005 / OP10）", "★ 使用", "原位，不动"),
    25: ("分中棒", "—", "装夹分中 X/Y", "常用", "不参与切削"),
}
for r, (pos, (nm, spec, use, st, note)) in zip(range(4, 29), TOOLS.items()):
    p3(r, 1, pos, 9, True)
    p3(r, 2, nm, 8.5, False, None, "left")
    p3(r, 3, spec, 8.5)
    p3(r, 4, use, 7.5, False, None, "left")
    fill = PatternFill("solid", fgColor="FFE2EFDA") if "临时" in st else None
    p3(r, 5, st, 8.5, "★" in st, fill)
    p3(r, 6, note, 7.5, False, None, "left")

# OP10 内 T18 的实际用途（用途列表与次数必须同源，否则「用 5 次」后面列了 6 处用途）
_T18_LABEL = {"cham_h7": "Φ35 口", "cham_m5": "4×M5 口", "cham_m4": "2×M4 口",
              "seat_cham": "沉窝口", "edge_cham": "外形顶边"}
_i_op20 = next(i for i, st in enumerate(STEPS) if st[0] == "OP20")
_t18_use = [_T18_LABEL[k if isinstance(k, str) else k[0]]
            for st, k in zip(STEPS[:_i_op20], STEP_KEY[:_i_op20])
            if st[2] == "18" and not is_manual(k)
            and (k if isinstance(k, str) else k[0]) in _T18_LABEL]

# 本单实际要动的空位（人工攻丝后 20／21 不再装刀，说明文字自动跟着变）
_vac = ["%d 位装 %s" % (pos, nm)
        for pos, (nm, sp, use, st, nt) in TOOLS.items() if "临时" in st]

T3 = [
    "① 本单动 %d 个空位：%s。"
    "1／6／10／13／14／18／24 七把原位不动；下机把这些临时工位清空即复原。"
    % (len(_vac), "、".join(_vac)),
    "② 换刀链（OP10，照程序原文）：%s。"
    "T18 用 %d 次（%s），全程不重装。" % (_chain_op10, _n_t18, "、".join(_t18_use)),
    "③ 14 位 ZT4.2 一把刀吃两种孔：顶面 4 个 M5 底孔 Z-10.5（通 10），端面 2 个贯穿孔 Z-60.3。"
    "端面孔装刀长 ≥78、避空 ≥40（钻到 Φ35 腔时刀杆要够得着）—— 伸出短了刀柄会撞角铁。",
    "④ 19 位 ZT34.5 与 22 位 Φ35 铰刀必须同轴：铰刀只切 0.25，钻偏 0.15 以上铰不回来。"
    "钻完 Φ34.5 先用 Φ34.5 塞规抽检孔位，偏了先修钻头再铰。",
    "⑤ 22 位铰刀 S300 / F80，只进不退。G85 退出时主轴不停，铰刀不许反转让刀屑划伤孔壁。"
    "铰后 Φ35 通规全过、止规不过；孔大不停机复铰（会越铰越大），直接换刀。",
    "⑥ %s顶面 4 个 M5 攻到 Z-12（板厚 10 出 2）；端面 2 个 M5 各攻到 ↧12（= Φ35 孔壁处）—— "
    "两端各一个螺纹口，中间是 Φ4.2 通孔，不要试图攻穿 59。" %
    ("攻丝已改「人工」，T20／T21 不入刀库：用手用丝锥+铰杠，攻前底孔吹净、抹攻丝油，攻后逐孔过通规。"
     if _tap_manual else "端面 2 个 M5 与顶面 4 个 M5 共用 20 位丝锥，共 6 个孔。"),
    "⑦ 17 位 ZT3.4 钻的 4 个孔不另点窝：Φ6 沉窝已开出 3.4 深平底坑，钻头从坑底中心下钻自带导向。"
    "若发现钻偏，先检查 T6 沉窝是否偏心，不要靠修钻头解决。",
]

for i, t in enumerate(T3):
    r = 30 + i
    b3(r, 1, 6, t, 7.5, False, None, "left")
    ws3.row_dimensions[r].height = 44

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

# 最后一道自检：加工单上标出来的人工行，必须与 spec 命中的工步一一对上
_n_mk = sum(1 for r in range(15, 15 + len(STEPS))
            if ws.cell(r, 14).value and "【人工】" in str(ws.cell(r, 14).value))
_n_exp = sum(1 for k in STEP_KEY if is_manual(k))
assert _n_mk == _n_exp, ("加工单人工行数 %d 与 spec 命中 %d 不一致 —— 有工步漏标"
                         % (_n_mk, _n_exp))
_gap = [k for k in MAN_HITS if k not in
        [x if isinstance(x, str) else x[0] for x in STEP_KEY]]
print("人工工步 %d 项，加工单已加粗标注 %d 行%s"
      % (len(MAN_HITS), _n_mk,
         ("；表外工步（见备注⑩）：" + "、".join(mlabel(k) for k in _gap)) if _gap else ""))

wb.save(OUT)
print("saved", OUT)
