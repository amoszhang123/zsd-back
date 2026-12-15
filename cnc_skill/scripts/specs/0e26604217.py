# -*- coding: utf-8 -*-
"""0E26604217 滚轮轴承座（PTFE+Cabon）— 表驱动工序 spec

图纸：/Users/amos.zhang/Downloads/0E26604217.pdf
3D  ：/Users/amos.zhang/Downloads/0E26604217.STEP（客户标准件，几何基准，不交付）

【反读结论：这个件不是板类铝件】
  面 69 / 边 171 / 顶点 110，拓扑错误 0，朝向告警 8（自算体积不采信）
  包围盒 X -23..23 / Y -24.5..60 / Z -21.5..2.5  →  46 x 84.5 x 24
  体积 49067.95 mm3（FreeCAD/OpenCASCADE 复核；自算 48955.25 不采信）
  结构：主体板 Y -24.5..24.5 / Z -21.5..-2.5（19 厚）
        + 悬臂立板 Y 23.5..60 / Z -8.5..2.5（11 厚，带 U 形开口）
        + 背面 Φ39.5 圆凸台与两侧立壁 Z -2.5..2.5
        + 中央三级轴承孔 Φ28 G7 → Φ20 → Φ14
  超出 mk_nc 板类骨架（面铣→台阶→沉窝→槽→钻→攻→倒角→落料→端面孔），
  故走 mode="table"，工序排布全在本文件 jobs 里，mk_nc.gen_table 只负责拼装，
  出厂规则（宏偏置 / 刀段框架 / 结束 M00 无 M01 / 人工裁段）一律复用 _post。

【坐标换算（全部由客户 STEP 反读，不猜）】
  客户 STEP 坐标 (Xs, Ys, Zs)
  主视图坐标（从 Zs=-21.5 的 A 面看）：Xp = Xs + 23, Yp = Ys + 24.5
    → Xp 0..46, Yp 0..84.5
  OP10：A 面（Zs=-21.5）朝上，绕 X 轴翻面 → X10 = Xp, Y10 = 84.5 - Yp,
        Z0 = A 面, Z10 = -(Zs + 21.5)，向下为负（最深 -24）
  OP20：B 面（Zs= 2.5）朝上 → X20 = Xp, Y20 = Yp,
        Z0 = B 面, Z20 = -(2.5 - Zs)，向下为负（最深 -24）

【深度链（F-F 剖视与客户 STEP 逐项对应）】
  A 面起：Φ28 G7 深 8 → Z-8（F14/F25 R14, Zs -21.5..-13.5）
          Φ20    深 10 → Z-10（F05/F54 R10, Zs -13.5..-11.5）
          Φ14  贯通 24 → Z-24（F17/F18 R7,  Zs -11..2.0）
  Φ10 沉孔深 5.7 → Z-5.7（F06/F10/F12/F39/F42/F45/F48 R5, Zs -21.5..-15.8）
  Φ5.5 完全贯穿 19 → Z-19（F07/F11/F13/F37/F40/F43/F46 R2.75, Zs -15.8..-2.5）
  B 面起：圆凸台阶面 Z-5（Zs=-2.5, F20/F22）
          上部立板台阶面 Z-11（Zs=-8.5, F67）
          U 形开口深 11（F30 R7.75 @ STEP(0,45), Zs -8.5..2.5）

【人工工步】本件无螺纹孔，"攻丝默认人工"规则未触发，manual=()。
  未注倒 C0.5 与去毛刺是否改人工，需现场确认（列在交付确认项）。
"""
from spec import Board, NCJob, Op

# ---------------------------------------------------------------- 装夹坐标常量
# 4 沉孔（主视图）：STEP (±17.5, ±19) → Xp 5.5/40.5, Yp 5.5/43.5
# OP10 翻面后 Y10 = 84.5 - Yp → 79 / 41
CB10 = [(5.5, 79.0), (40.5, 79.0), (5.5, 41.0), (40.5, 41.0)]
CENTER10 = (23.0, 60.0)     # 中央三级孔：STEP(0,0) → Xp23, Yp24.5 → Y10=60
CENTER20 = (23.0, 24.5)     # OP20 不翻 Y

SPEC = Board(
    name="0E26604217", title="滚轮轴承座",
    L=46.0, W=84.5, T=24.0,
    corner=1.0,                      # 四角 1 X 45°（F49~F52/F68/F69 45° 平面）
    blank=(50.0, 88.0, 26.0),       # 待确认：毛坯（PTFE+Cabon 块料/棒料见确认项）
    material="PTFE+Cabon",
    deburr=0.5,                      # 未注倒 C0.5
    coord="G55",                     # 与上一版口径一致：现场只对 G54，G55 由宏推导
    offset_via="macro",              # 全程序无 G52
    mode="table",
    volume_ref=49067.95,             # 客户 STEP 的 FreeCAD 复核体积（不是我方反算）
    manual=(),                       # 本件无螺纹孔，攻丝人工规则未触发

    # 图纸与客户 3D 的冲突/报警，加工单备注区要显式列出
    conflicts=[
        "图纸标 1:1.5 与 F-F 1:1 不一致，几何一律以客户 STEP 为准",
        "技术要求写「表面电阻 10^6-10^9」「表面黑色、无油污、保持洁净」，"
        "与最新标准刀段框架里强制的 M8 切削液可能冲突，需确认干切/吹气",
        "图纸「Φ28 G7 +0.03/+0.01」为轴承配合孔，程序按精镗 G76 排布，"
        "精镗或铰削由现场按刀具条件定",
        "Φ14 与 Φ5.5 均为贯通/完全贯穿，A 面朝下装夹的 B 面必须垫高避空",
        "本件为复合支架，超出板类骨架，轮廓刀路为工序级骨架，需按 3D 复核后上机",
    ],

    features=[
        # 孔位图用：kind / 坐标为主视图坐标 Xp,Yp / d=直径 / tag=标注
        dict(kind="circle", x=23.0, y=24.5, d=39.5, tag="Φ39.5 (BEI MIAN TU TAI)"),
        dict(kind="hole",   x=23.0, y=24.5, d=28.0, tag="Φ28 G7 +0.03/+0.01 SHEN 8"),
        dict(kind="hole",   x=23.0, y=24.5, d=20.0, tag="Φ20 SHEN 10"),
        dict(kind="hole",   x=23.0, y=24.5, d=14.0, tag="Φ14 GUAN CHUAN"),
        dict(kind="cbore",  x=5.5,  y=5.5,  d=10.0, d2=5.5,
             tag="Φ10 SHEN 5.7 / Φ5.5 WAN QUAN GUAN CHUAN"),
        dict(kind="cbore",  x=40.5, y=5.5,  d=10.0, d2=5.5, tag=""),
        dict(kind="cbore",  x=5.5,  y=43.5, d=10.0, d2=5.5, tag=""),
        dict(kind="cbore",  x=40.5, y=43.5, d=10.0, d2=5.5, tag=""),
        dict(kind="uslot",  x=23.0, y=69.5, r=7.75, y_top=84.5,
             tag="U XING KAI KOU KUAN 15.5 / R7.75"),
        dict(kind="rect",   x0=11.0, y0=41.6, x1=35.0, y1=72.5,
             tag="LIANG CE LI BI x=±12 / R12"),
    ],

    jobs=[
        # ================================================================ OP10
        NCJob(
            prog="O0010", title="OP10 A 面朝上（主视图面）",
            setup="平口钳 + 垫铁，A 面朝上；B 面（凸台面）垫高避空，"
                  "Φ14/Φ5.5 贯通不得啃到垫铁",
            z0="Z0 = A 面（Zs=-21.5）；向下为负，最深 Z-24（B 面）",
            tag_en="OP10 A FACE UP  /  FAN MIAN HOU Y QU FAN",
            z0_en="Z0 = A FACE (Zs=-21.5); Z-24 = B FACE",
            offset=(2.5, 2.5),       # 零件角相对 G54 毛坯角（与 006 口径一致）
            ops=[
                Op(key="face_a", tool=1, name="A 面见光", s=2500, f=400,
                   tag_en="D50 MIAN XI A MIAN JIAN GUANG",
                   cutter="Φ50 面铣刀", holder="BT40 面铣刀柄",
                   time=0.6, note="PTFE 软材料，大进给轻切；表面电阻要求，见冷却冲突报警",
                   lines=[
                       "G0 X-30. Y12.", "G0 Z3.", "G1 Z0. F400.",
                       "G1 X56. F400.", "G0 Z3.",
                       "G0 X-30. Y60.", "G1 Z0. F400.", "G1 X56. F400.",
                       "G0 Z3.",
                   ]),
                Op(key="spot_a", tool=2, name="中心钻点窝", s=3000, f=120,
                   tag_en="D6 ZHONG XIN ZUAN 5 CHU",
                   cutter="Φ6 中心钻", holder="BT40 钻夹头", time=0.4,
                   lines=[
                       "G0 X23. Y60.",
                       "G99 G81 Z-2. R2. F120.",
                       "X5.5 Y79.", "X40.5 Y79.", "X5.5 Y41.", "X40.5 Y41.",
                       "G80",
                   ]),
                Op(key="drill_bore28", tool=3, name="Φ28 G7 底孔扩 Φ27.5", s=2000, f=180,
                   tag_en="D27.5 KUO KONG Z-8 (Φ28 G7 DI KONG)",
                   cutter="Φ27.5 扩孔钻", holder="BT40 钻夹头", time=0.8,
                   note="留 0.25 单边给精镗；G7 公差 +0.01/+0.03",
                   lines=[
                       "G0 X23. Y60.", "G99 G83 Z-8. R2. Q3. F180.", "G80",
                   ]),
                Op(key="bore28_g7", tool=4, name="Φ28 G7 精镗", s=1200, f=80,
                   tag_en="Φ28 G7 JING TANG G76 Z-8",
                   cutter="Φ28 精镗刀", holder="BT40 精镗刀柄", time=1.0,
                   note="配合孔，首检必测；若现场改铰刀需换工步与刀具",
                   lines=[
                       "G0 X23. Y60.", "G99 G76 Z-8. R2. Q0.5 F80.", "G80",
                   ]),
                Op(key="drill20", tool=5, name="Φ20 台阶孔", s=2200, f=180,
                   tag_en="D20 KUO Z-10 (Zs -13.5..-11.5)",
                   cutter="Φ20 扩孔钻", holder="BT40 钻夹头", time=0.5,
                   lines=[
                       "G0 X23. Y60.", "G99 G83 Z-10. R2. Q2. F180.", "G80",
                   ]),
                Op(key="drill14", tool=6, name="Φ14 贯通", s=2500, f=200,
                   tag_en="D14 ZUAN TONG Z-24",
                   cutter="Φ14 钻头", holder="BT40 钻夹头", time=1.2,
                   note="贯到 B 面；B 面必须垫高避空，否则啃垫铁",
                   lines=[
                       "G0 X23. Y60.", "G99 G83 Z-24.2 R2. Q3. F200.", "G80",
                   ]),
                Op(key="cbore10", tool=7, name="4×Φ10 沉孔深 5.7", s=2000, f=150,
                   tag_en="D10 PING DI CHEN KONG 4 CHU Z-5.7",
                   cutter="Φ10 平底锪钻", holder="BT40 钻夹头", time=1.0,
                   lines=[
                       "G0 X5.5 Y79.", "G99 G81 Z-5.7 R2. F150.",
                       "X40.5 Y79.", "X5.5 Y41.", "X40.5 Y41.", "G80",
                   ]),
                Op(key="drill55", tool=8, name="4×Φ5.5 完全贯穿", s=3000, f=220,
                   tag_en="D5.5 ZUAN 4 CHU Z-19 (GUAN CHUAN 19)",
                   cutter="Φ5.5 钻头", holder="BT40 钻夹头", time=1.4,
                   note="从沉孔底 Z-5.7 贯到台阶面 Z-19；该区域 B 面无材料，直接出空",
                   lines=[
                       "G0 X5.5 Y79.", "G99 G83 Z-19.2 R2. Q3. F220.",
                       "X40.5 Y79.", "X5.5 Y41.", "X40.5 Y41.", "G80",
                   ]),
                Op(key="cham_a", tool=9, name="A 面孔口倒 C0.5", s=3000, f=200,
                   tag_en="DAO JIAO DAO C0.5 KONG KOU (DA XIN ZOU r-C ZHENG YUAN)",
                   cutter="Φ6 倒角刀 90°", holder="BT40 钻夹头", time=0.9,
                   note="刀心绕孔心走 (r-0.5) 整圆，刀缘在 Z-0.5 切孔口；不用 I0 J(r) 偏心整圆",
                   lines=[
                       # Φ28 孔口：刀心半径 14-0.5=13.5
                       "G0 X23. Y73.5", "G1 Z-0.5 F200.",
                       "G2 I0. J-13.5 F200.", "G0 Z3.",
                       # 4 个 Φ10 沉孔口：刀心半径 5-0.5=4.5
                       "G0 X5.5 Y83.5", "G1 Z-0.5 F200.",
                       "G2 I0. J-4.5 F200.", "G0 Z3.",
                       "G0 X40.5 Y83.5", "G1 Z-0.5 F200.",
                       "G2 I0. J-4.5 F200.", "G0 Z3.",
                       "G0 X5.5 Y45.5", "G1 Z-0.5 F200.",
                       "G2 I0. J-4.5 F200.", "G0 Z3.",
                       "G0 X40.5 Y45.5", "G1 Z-0.5 F200.",
                       "G2 I0. J-4.5 F200.", "G0 Z3.",
                   ]),
            ],
        ),
        # ================================================================ OP20
        NCJob(
            prog="O0020", title="OP20 B 面朝上（背面凸台 / U 形开口）",
            setup="绕 X 轴翻面 180°，平口钳 + 垫铁，B 面朝上；"
                  "已加工 A 面垫铜皮防压伤，Φ14/Φ5.5 孔位避空",
            z0="Z0 = B 面（Zs=2.5）；向下为负，圆凸台阶面 Z-5、立板台阶面 Z-11",
            tag_en="OP20 B FACE UP  /  FAN MIAN 180",
            z0_en="Z0 = B FACE (Zs=2.5); TAI JIE Z-5 / LI BAN Z-11",
            offset=(2.5, 2.5),
            ops=[
                Op(key="face_b", tool=1, name="B 面凸台顶见光", s=2500, f=400,
                   tag_en="D50 MIAN XI B MIAN TU TAI DING",
                   cutter="Φ50 面铣刀", holder="BT40 面铣刀柄", time=0.5,
                   note="只在 Z0 平面切削，低于 Z0 的台阶面切不到",
                   lines=[
                       "G0 X-30. Y12.", "G0 Z3.", "G1 Z0. F400.",
                       "G1 X56. F400.", "G0 Z3.",
                       "G0 X-30. Y60.", "G1 Z0. F400.", "G1 X56. F400.",
                       "G0 Z3.",
                   ]),
                Op(key="mill_step5", tool=10, name="铣台阶面 Z-5", s=3500, f=450,
                   tag_en="D12 XI TAI JIE MIAN Z-5 (Zs=-2.5)",
                   cutter="Φ12 平底铣刀", holder="BT40 弹簧夹头", time=2.4,
                   note="Φ39.5 圆凸台与两侧立壁以外的区域降到 Z-5；轮廓按 3D 复核",
                   lines=[
                       "G0 X-4. Y0.", "G0 Z3.", "G1 Z-5. F450.",
                       "G1 Y24.5 F450.", "G1 X0.", "G0 Z3.",
                       "G0 X50. Y0.", "G1 Z-5. F450.",
                       "G1 Y24.5 F450.", "G1 X46.", "G0 Z3.",
                       "G0 X0. Y48.", "G1 Z-5. F450.",
                       "G1 X11. F450.", "G0 Z3.",
                       "G0 X46. Y48.", "G1 Z-5. F450.",
                       "G1 X35. F450.", "G0 Z3.",
                   ]),
                Op(key="mill_boss39", tool=10, name="精铣 Φ39.5 圆凸台", s=3500, f=300,
                   tag_en="D12 JING XI Φ39.5 YUAN TU TAI G42",
                   cutter="Φ12 平底铣刀", holder="BT40 弹簧夹头", time=1.2,
                   note="中心 (23,24.5) R19.75；G42 刀补、整圆 G2 I0 J19.75",
                   lines=[
                       "G0 X23. Y4.75", "G1 Z-5. F300.",
                       "G42 D10 G1 X23. Y4.75 F300.",
                       "G2 I0. J19.75 F300.",
                       "G40 G1 X23. Y4.75",
                       "G0 Z3.",
                   ]),
                Op(key="mill_ribs", tool=11, name="两侧立壁 x=±12", s=4000, f=350,
                   tag_en="D8 XI LIANG CE LI BI x=11/35  R12 GUO DU",
                   cutter="Φ8 平底铣刀", holder="BT40 弹簧夹头", time=1.8,
                   note="STEP 平面 x=±12 (Y 17.1..48) → 主视图 x=11/35, Yp 41.6..72.5；"
                        "R12 过渡圆 @ (23,72.5)",
                   lines=[
                       "G0 X11. Y41.6", "G1 Z-5. F350.",
                       "G1 Y72.5 F350.", "G0 Z3.",
                       "G0 X35. Y41.6", "G1 Z-5. F350.",
                       "G1 Y72.5 F350.", "G0 Z3.",
                   ]),
                Op(key="mill_u", tool=12, name="U 形开口（深 11）", s=4000, f=350,
                   tag_en="D10 XI U XING KAI KOU KUAN 15.5 R7.75 Z-11",
                   cutter="Φ10 平底铣刀", holder="BT40 弹簧夹头", time=3.2,
                   note="中心 (23,69.5) R7.75，圆底向 -Y 凸到 61.75；"
                        "轮廓 (15.25,84.5)→(15.25,69.5)→G3 下半圆→(30.75,69.5)→(30.75,84.5)",
                   lines=[
                       # 分层：Z-3 / -6 / -9 / -11，每层走同一轮廓
                       "G0 X15.25 Y84.5",
                       "G1 Z-3. F350.",
                       "G1 Y69.5 F350.",
                       "G3 X30.75 Y69.5 I7.75 J0. F350.",
                       "G1 Y84.5 F350.", "G0 Z3.",
                       "G0 X15.25 Y84.5", "G1 Z-6. F350.",
                       "G1 Y69.5 F350.", "G3 X30.75 Y69.5 I7.75 J0. F350.",
                       "G1 Y84.5 F350.", "G0 Z3.",
                       "G0 X15.25 Y84.5", "G1 Z-9. F350.",
                       "G1 Y69.5 F350.", "G3 X30.75 Y69.5 I7.75 J0. F350.",
                       "G1 Y84.5 F350.", "G0 Z3.",
                       "G0 X15.25 Y84.5", "G1 Z-11. F350.",
                       "G1 Y69.5 F350.", "G3 X30.75 Y69.5 I7.75 J0. F350.",
                       "G1 Y84.5 F350.", "G0 Z3.",
                   ]),
                Op(key="mill_step11", tool=10, name="上部立板台阶面 Z-11", s=3500, f=450,
                   tag_en="D12 XI SHANG BU LI BAN TAI JIE Z-11 (Zs=-8.5)",
                   cutter="Φ12 平底铣刀", holder="BT40 弹簧夹头", time=2.0,
                   note="Yp 48..84.5 区域中 U 形开口与立壁以外降到 Z-11；轮廓按 3D 复核",
                   lines=[
                       "G0 X0. Y48.", "G1 Z-11. F450.",
                       "G1 X11. F450.", "G0 Z3.",
                       "G0 X46. Y48.", "G1 Z-11. F450.",
                       "G1 X35. F450.", "G0 Z3.",
                       "G0 X0. Y84.5", "G1 Z-11. F450.",
                       "G1 X15.25 F450.", "G0 Z3.",
                       "G0 X46. Y84.5", "G1 Z-11. F450.",
                       "G1 X30.75 F450.", "G0 Z3.",
                   ]),
                Op(key="cham45", tool=13, name="1×45° 倒角", s=3500, f=300,
                   tag_en="45° DAO JIAO DAO 1 X 45° (TU ZHI MING QUE)",
                   cutter="Φ10 45° 倒角刀", holder="BT40 弹簧夹头", time=0.8,
                   note="图纸主视图左上/右上角 1×45°；STEP F49~F52 45° 平面",
                   lines=[
                       "G0 X0. Y83.5", "G1 Z-1. F300.",
                       "G1 X1. Y84.5 F300.", "G0 Z3.",
                       "G0 X46. Y83.5", "G1 Z-1. F300.",
                       "G1 X45. Y84.5 F300.", "G0 Z3.",
                   ]),
                Op(key="cham_b", tool=9, name="B 面孔口倒 C0.5", s=3000, f=200,
                   tag_en="DAO JIAO DAO C0.5 B MIAN KONG KOU",
                   cutter="Φ6 倒角刀 90°", holder="BT40 钻夹头", time=0.6,
                   note="Φ14 孔口与未注倒 C0.5；刀心走 (r-0.5) 整圆",
                   lines=[
                       "G0 X23. Y31.0", "G1 Z-0.5 F200.",
                       "G2 I0. J-6.5 F200.", "G0 Z3.",
                   ]),
            ],
        ),
    ],
)
