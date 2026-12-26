# -*- coding: utf-8 -*-
"""零件规格（spec）：几何全部用数据描述，生成器只读这里，不含任何尺寸硬编码。

单位 mm。坐标系：原点在零件左下角，X 向右、Y 向上、Z 向上，顶面 Z=T。
（客户 SolidWorks 件常把原点放左上角、Y 向下，属于镜像/平移，比对脚本会自动判定。）
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# ======================================================================
# 人工工步开关（2026-12-14 用户要求）
#
# 实际生产里某些工步会改人工（手工攻丝、手工铰、手工去毛刺、没有大刀时人工钻…）。
# 在 spec 里写 `manual=("tap_m5", "edge_cham")`，则：
#   1. 程序里去掉该段执行代码，只留一行 `(=== REN GONG ... ===)` 注释（便于点检、也能 grep）
#   2. 加工单对应行字体加粗 + 淡黄底，备注加「【人工】」
#   3. 备注区自动生成「人工处理清单」
#   4. `chk_nc.audit_manual()` 逐条复核：该段确实没执行、没漏标、上下游不打架
#
# 匹配规则（`Board.manual_hit`）：
#   "tap_m5"     精确命中 M5 攻丝
#   "tap"        前缀命中 tap_m5 / tap_m4（以 `tap_` 开头）
#   "side_tap"   命中所有端面攻丝；"side_R_tap" 只命中 R 面
#   "spot"/"drill"/"chamfer" 这类动作名同时命中顶面与端面同类段
#   "*"          全部工步人工（等于不出程序）
# ======================================================================

# 工步代号 -> 加工单上的中文名（xlsx 生成器与 audit 共用，避免两边写不一样）
MANUAL_LABEL = {
    "face_back":  "反面见光（OP05）",
    "face":       "面铣（粗+精）",
    "spot":       "中心钻点窝",
    "drill_h7":   "H7 大孔底钻",
    "ream":       "铰孔（H7）",
    "cham_h7":    "H7 大孔口倒角",
    "drill_m5":   "M5 底孔（顶面）",
    "cham_m5":    "M5 孔口倒角",
    "tap_m5":     "M5 攻丝（顶面）",
    "drill_m8":   "M8 底孔（顶面）",
    "cham_m8":    "M8 孔口倒角",
    "tap_m8":     "M8 攻丝（顶面）",
    "drill_m4":   "M4 底孔",
    "cham_m4":    "M4 孔口倒角",
    "tap_m4":     "M4 攻丝",
    "drill_plain": "光孔钻孔",
    "cham_plain": "光孔口倒角",
    "drill_m16": "M16 底孔（顶面）",
    "cham_m16": "M16 孔口倒角",
    "tap_m16": "M16 攻丝（顶面）",
    "seat":       "沉窝铣",
    "seat_drill": "沉窝底孔钻",
    "slot":       "槽铣",
    "seat_cham":  "沉窝口倒角",
    "mill_rough": "外形粗铣",
    "mill_finish": "外形精铣",
    "edge_cham":  "外形顶边倒钝",
    "side_spot":  "端面点窝",
    "side_drill": "端面钻孔",
    "side_cham":  "端面孔口倒角",
    "side_tap":   "端面攻丝",
}

# 上下游依赖：值里的段被改人工时，键这段若仍在程序里就报错（钻没了却还在攻丝）
MANUAL_DEPS = {
    "tap_m5":     ("drill_m5",),
    "tap_m4":     ("drill_m4",),
    "tap_m8":     ("drill_m8",),
    "tap_m16":    ("drill_m16",),
    "cham_m16":   ("drill_m16",),
    "side_tap":   ("side_drill",),
    "ream":       ("drill_h7",),
    "seat_drill": ("seat",),
    "cham_m5":    ("drill_m5",),
    "cham_m4":    ("drill_m4",),
    "side_cham":  ("side_drill",),
    "cham_h7":    ("drill_h7",),
    "edge_cham":  ("mill_finish",),
    "cham_plain": ("drill_plain",),
    "slot":       ("seat_drill",),
}


# ======================================================================
# 表驱动工序通道（2026-12-15 新增，用于超出板类骨架的复合件）
#
# 现有 mk_nc 的 op10/op20/op_end 是「板类工艺骨架」硬编码，覆盖不了带悬臂立板、
# U 形开口、三级轴承孔、需翻面装夹的复合件。硬套模板只会出废程序，所以另开一条
# 数据通道：工序排布（哪支程序、哪把刀、哪些 NC 行、多少工时）全部写进 spec 的
# jobs 里，mk_nc.gen_table 只负责把它拼成「源码形态」的 NC，随后照样过
# _strip_manual（人工裁段）与 _post（坐标系/段标记/注释压平/刀段框架）——
# 最新标准（结束段 M00、无 M01、宏偏置）一条不落地复用，不许绕过去。
# ======================================================================

@dataclass
class Op:
    """一把刀的一个工步（= 一个刀段）。

    lines 是 NC 正文，按「源码形态」写：坐标系一律 G54、Z0 为本工序顶面，
    行内不要写换刀/转速/G43/结束段——那些由 _tool_frame 统一补。
    段头 [K:key] 由 gen_table 按 key 自动生成，不要手写进 lines。
    """
    key: str                       # 工步代号；manual 匹配、加工单联动、终检留痕都靠它
    tool: int                      # 刀号 1..24，同时用作 H 号
    name: str                      # 加工单上的中文工步名
    s: int                         # 工艺转速（模板 S5000 后覆盖生效）
    f: int                         # 进给
    lines: List[str]               # NC 正文
    time: float = 0.0              # 程控切削用时 min（无依据的时间不许填）
    cutter: str = ""               # 刀具/刃具描述（加工单刀排）
    holder: str = ""               # 夹持器
    note: str = ""                 # 工步备注
    stock: str = ""                # 余量（侧/底）如 "0.20/0.15"；加工单余量列，空则 "—"
    tag_en: str = ""               # 段头注释（NC 必须纯 ASCII，中文写不进程序）


@dataclass
class NCJob:
    """一支程序（一次装夹）。"""
    prog: str                      # "O0010"
    title: str                     # "OP10 A 面朝上"（加工单）
    setup: str                     # 装夹说明（加工单表头/工件设定）
    z0: str                        # Z 基准说明（加工单）
    ops: List[Op] = field(default_factory=list)
    offset: Tuple[float, float] = (0.0, 0.0)   # 零件角相对 G54 毛坯角的偏移
    tag_en: str = ""               # 程序头/装夹注释（纯 ASCII，写进 NC）
    z0_en: str = ""                # Z 基准的 ASCII 注释


@dataclass
class Pocket:
    """顶面沉窝：stadium 形（长 half*2 + 两半圆 r*2，宽 r*2），从顶面往下 depth。"""
    cx: float
    cy: float
    half: float          # 直边半长（不含圆弧）
    r: float             # 半径 = 沉窝宽 / 2
    depth: float         # 从顶面算的深度

    @property
    def width(self) -> float:
        return 2 * self.r

    @property
    def length(self) -> float:
        return 2 * (self.half + self.r)


@dataclass
class Slot:
    """贯通长槽：stadium 形，Z 从 0 到 z1（z1 一般为沉窝底或板顶）。"""
    cx: float
    cy: float
    half: float
    r: float
    z1: Optional[float] = None    # None = 自动接到同心沉窝底；无沉窝则填板厚

    @property
    def width(self) -> float:
        return 2 * self.r

    @property
    def length(self) -> float:
        return 2 * (self.half + self.r)


@dataclass
class Hole:
    """顶面圆孔：轴线沿 Z（垂直大面），从顶面 Z=T 钻穿到底面。

    与 Slot 的区别：Slot 是 stadium（带直边），Hole 是整圆，用 circ2 建、只有两个半圆面。
    thread>0 表示要攻丝（值为螺纹公称直径），只用于工序安排，不影响几何。
    """
    cx: float
    cy: float
    r: float
    thread: float = 0.0          # 0 = 光孔；5.0 = M5
    ream: float = 0.0            # >0 表示配合孔：先钻 (2r - 2*ream) 再铰到 2r（H7 类）
    cham: float = 0.0            # 孔口倒角单独指定（如图纸标 C1）；0 = 用 Board.deburr

    @property
    def dia(self) -> float:
        return 2 * self.r

    @property
    def drill_dia(self) -> float:
        """钻孔用的直径：要铰的孔按留量算底孔，否则就是本身。"""
        return self.dia - 2 * self.ream if self.ream > 0 else self.dia


@dataclass
class SideHole:
    """侧面孔（轴线水平）。四种朝向：

    face='L' 从左端面 x=0 往里钻（轴 +X）；'R' 从右端面 x=L（轴 -X）；
    face='F' 从 y=W 面往里钻（轴 -Y）；'B' 从 y=0 面（轴 +Y）。

    y / z 的含义随 face 变：
      * L / R：y = 零件 Y 坐标（0..W），z = 零件 Z 坐标（0..T）
      * F / B：y = 零件 X 坐标（0..L），z = 零件 Z 坐标（0..T）
    （保留 y/z 这两个名字是为了让 C06 一类只用端面孔的 spec 不必改动。）

    r 半径，depth 为圆柱段深度，tip_deg 为钻尖半角（118° 钻头 = 59），0 表示平底。
    """
    face: str
    y: float
    z: float
    r: float
    depth: float
    tip_deg: float = 59.0
    thread_depth: float = 10.0   # 螺纹有效深（M5-6H 一般 10）
    thread: float = 0.0          # 螺纹规格（M5 -> 5.0）；0 表示纯光孔
    # 程序用的钻孔深（圆柱段）。None = 与 depth 相同。
    # 为什么要分两个：贯穿长孔的 3D 只能建到对面孔壁（锥尖触壁，否则锥面会跟
    # 大孔腔的圆柱面自相交，B-rep 非法），但车间必须钻穿整件 —— 3D 用 depth、
    # NC 用 nc_depth，两者各司其职（C05-001-014 侧向 M5 穿 59 就是这种）。
    nc_depth: float = None

    @property
    def axis_len(self) -> float:
        """孔在钻进方向上的总长（圆柱 + 锥尖），按程序深度算。"""
        tip = self.r / __import__("math").tan(__import__("math").radians(self.tip_deg)) \
            if self.tip_deg else 0.0
        return (self.nc_depth if self.nc_depth is not None else self.depth) + tip


@dataclass
class Board:
    """板类零件。"""
    name: str                      # 图号
    title: str                     # 零件名
    L: float
    W: float
    T: float
    corner: float = 0.0            # 四角 C 倒角（0 = 直角）
    # 异形外形轮廓（None = 矩形/corner 规则）。逆时针闭合，格式见 geom.outer_loop：
    #   ('L', a, b) / ('A', C, R, a, b, ccw)。给了 profile 就忽略 corner。
    profile: Optional[list] = None
    pockets: List[Pocket] = field(default_factory=list)
    slots: List[Slot] = field(default_factory=list)
    holes: List[Hole] = field(default_factory=list)
    side_holes: List[SideHole] = field(default_factory=list)
    blank: Optional[Tuple[float, float, float]] = None   # 毛坯 L,W,T
    material: str = "6061"
    deburr: float = 0.0            # 额外去毛刺倒角（0 = 严格按 3D，不切倒角）
    same_tool: bool = True         # 粗/精外形同一把刀、只换补正（省一次换刀）
    flange: float = 0.5            # 落料/通孔 Z 超出量（走 -T-flange）
    # 工件坐标系号（G54~G59）。同一台机多夹具/多工位时换号，不要手改程序。
    # 语义不变：该号的原点 = 毛坯左下角（端面工序 = 该端面左下角）。
    coord: str = "G54"
    # 2026-12-15 用户定：结束段用 M00、去掉 M01，原 opt_stop 开关随之废弃，不要再传。
    # 现在每把刀执行完由 M00 无条件停，操机确认后再按循环启动。
    # 零件角怎么定位（毛坯→零件的 2.5 偏移）：
    #   "macro"（默认）= G54 对毛坯角（现场对刀），由宏把目标号算出来：
    #                    #5241=#5221+2.5 / #5242=#5222+2.5 / #5243=#5223 → G90 G55
    #                    程序内不出现 G52（G52 是模态，漏取消会带到下一段/下一件）。
    #   "g52"          = 老写法：G90 G55 + G52 X2.5 Y2.5，每支尾部 G52 X0 Y0 取消。
    # 老机床不允许写 #5201 系列偏置（参数写保护）时用它。
    offset_via: str = "macro"
    # 阶梯件（TMC2400-A02-006 惰轮固定板）：顶面只有一块凸台到 T，其余降到 step_z。
    # boss = (x0, y0, x1, y1) 凸台矩形，boss_corner 为凸台四角 C。
    # 两者都为空 = 普通等厚板，所有逻辑走原路径（不许影响老件）。
    step_z: Optional[float] = None
    boss: Optional[Tuple[float, float, float, float]] = None
    boss_corner: float = 0.0
    # 改人工处理的工步代号（见文件头 MANUAL_LABEL / MANUAL_DEPS）。
    # 程序里会去掉该段、加工单加粗标注；空 = 全部机加工。
    manual: Tuple[str, ...] = ()
    # ---------------------------------------------------------------- 表驱动工序
    # "plate"  = 原板类骨架（op10/op20/op_end，老件全部走这条，不许受影响）
    # "table"  = 复合件：工序排布全在 jobs 里，走 mk_nc.gen_table
    mode: str = "plate"
    jobs: List[NCJob] = field(default_factory=list)
    # 客户 STEP 的 FreeCAD/OpenCASCADE 复核体积。复合件结构超出现有解析式能力
    # （悬臂立板 + U 形开口 + 圆凸台 + 三级孔），不假装能反算；这个值只用来核对
    # 客户 STEP 有没有被换掉/改过，run_all 仍按 >1% 偏差停车。
    volume_ref: Optional[float] = None
    # 孔位图特征；views.draw_table 消费，格式见 views.py 的 FEAT_* 说明
    features: list = field(default_factory=list)
    # 图纸与客户 3D 的冲突/报警，加工单备注区要显式列出
    conflicts: List[str] = field(default_factory=list)
    # STEP 特征核销清单（2026-12-16 新增，防漏特征）：chk_cover 从 --ref 客户 STEP 枚举
    # 全部面特征分组（cone/cham_plane/cyl/plane_z/torus/other），每项必须在此登记处置：
    #   (kind, signature, disp, note)
    #   disp: "cut" 机加工(note=工步代号) / "manual" 人工(note=工步代号) /
    #         "keep" 保留不加工(note=原因) / "confirm" 待现场确认(note=说明)
    # run_all 对 --ref 且 table/stepped 的件强制核销，少登记一项即停车。
    # 签名由 `cnc cover <spec> --ref <step>` 列出后原样抄入。
    cover: list = field(default_factory=list)
    # 连板排版（2026-12-16 新增，mode="panel"）：24 件 6×4 一次装夹。
    # dict 字段：part_l, part_w, nx, ny, pitch_x, pitch_y（首件左下角由对称公式算，
    # 板中心 = G54 X/Y 0，Z 顶面 = 0；排版必须与 L×W 正好齐边，不留边距）。
    panel: Optional[dict] = None
    # 连板孔位图数据（views.draw_panel 消费）：outline 折线 / circles [(x,y,r)] /
    # rects [(x0,y0,x1,y1)] / title / subtitle / detail_lines / notes；空则用旧硬编码图。
    panel_view: Optional[dict] = None
    # NC 仿真验证配置（sim.py 消费，2026-12-21 新增）：grid / d_table / floor_allow /
    # jobs{prog: {stock, xfer, target}}；为空则 run_all 只跑撞刀检查（不比对几何）。
    sim: Optional[dict] = None
    # 以下两项样例 spec 习惯在 Board(...) 之后用 `SPEC.gen_view = True` / `SPEC.outline2d = ...`
    # 动态赋值；同时声明为字段，避免 AI 按样例写法直接写进 Board(gen_view=True, ...) 构造参数时
    # 报 unexpected keyword argument（默认值与原 getattr 语义一致）。
    gen_view: bool = False
    outline2d: Optional[list] = None
    # 刀库调整（tools.py 默认只是常备刀库）：缺规格默认会自动临时分配本件未用刀位；
    # 需要指定刀位时写 {"drill": {4.5: 19}, "flat": {11: (8, 9)}, "tap": {6: 20}}。
    custom_tools: Optional[dict] = None

    def _cover_err(self):
        """cover 条目的基础合法性（不读 STEP；与 STEP 对账在 chk_cover.verify）。"""
        err = []
        seen = set()
        keys = {o.key for j in (self.jobs or []) for o in j.ops}
        for i, e in enumerate(self.cover or []):
            if not isinstance(e, (tuple, list)) or len(e) != 4:
                err.append("cover[%d] 必须是 (kind, signature, disp, note) 四元组：%r" % (i, e))
                continue
            kind, sig, disp, note = [str(x) for x in e]
            if kind not in ("cone", "cham_plane", "cyl", "plane_z", "torus", "other"):
                err.append("cover[%d] kind=%r 非法" % (i, kind))
            if disp not in ("cut", "manual", "keep", "confirm"):
                err.append("cover[%d] disp=%r 非法（cut/manual/keep/confirm）" % (i, disp))
            if not sig.strip() or not note.strip():
                err.append("cover[%d] signature/note 不能为空" % i)
            if (kind, sig) in seen:
                err.append("cover 重复登记：%s %s" % (kind, sig))
            seen.add((kind, sig))
            if self.tabled and disp in ("cut", "manual") and note not in keys:
                err.append("cover %s %s 处置 %s 指向的工步 %r 不在 jobs 里"
                           % (kind, sig, disp, note))
        return err

    @property
    def tabled(self) -> bool:
        return self.mode in ("table", "panel")

    @property
    def paneled(self) -> bool:
        return self.mode == "panel"

    @property
    def stepped(self) -> bool:
        return self.boss is not None and self.step_z is not None

    @property
    def step_drop(self) -> float:
        """台阶面距凸台顶面向下的深度，NC 里 Z = -step_drop。

        step_z 的定义是「台阶面距零件底面多高」（=底板厚），不是距顶面的深度。
        2026-12-14 对标准加工单发现 mk_nc 把两者混用，T15 件台阶面铣到 Z-8
        （应为 Z-7）。顶面所有 Z 深度必须经本属性换算，禁止直接拿 step_z 当深度。
        """
        return (self.T - self.step_z) if self.stepped else 0.0

    # ------------------------------------------------------------ 人工工步
    def manual_hit(self, key: str, face: Optional[str] = None) -> bool:
        """这一工步是否被设置为人工。

        key 用 MANUAL_LABEL 的代号；face 只在端面工序里给（L/R/F/B），
        用来支持 `side_R_tap` 这种「只改某一个面」的写法。
        """
        if not self.manual:
            return False
        cands = {key}
        if key.startswith("side_"):
            act = key[5:]                       # side_spot -> spot
            cands.add(act)                      # 写 "spot" 也管端面
            if face:
                cands.add("side_%s_%s" % (face, act))
        for m in self.manual:
            m = m.strip()
            if not m:
                continue
            if m == "*":
                return True
            if m in cands:
                return True
            # 前缀写法：tap -> tap_m5 / tap_m4；side_drill -> side_drill 精确已覆盖
            if any(c.startswith(m + "_") for c in cands):
                return True
        return False

    def manual_entries(self):
        """本件**实际存在**且被设为人工的工步（按特征过滤，避免 "*" 造出幽灵条目）。

        不按板件过滤会让"光孔钻孔"这种本件没有的工步也出现在人工清单里，
        程序里自然找不到留痕，终检就会误报。
        """
        if self.tabled:
            # 复合件：工步就是工序表里的 op.key，不套板类特征推导
            out = []
            for j in self.jobs:
                for o in j.ops:
                    if self.manual_hit(o.key) and o.key not in out:
                        out.append(o.key)
            return out
        out = []

        def has(k, cond=True):
            if cond and self.manual_hit(k):
                out.append(k)

        stk = (self.blank[2] - self.T) if self.blank else 0.0
        has("face_back", stk > 0.05)
        has("face", True)
        has("spot", bool(self.holes) or bool(self.side_holes))

        ream = [h for h in self.holes if h.ream > 0]
        has("drill_h7", bool(ream))
        has("ream", bool(ream))
        has("cham_h7", bool(ream) and self.deburr > 0)

        # 螺纹底孔按实际规格动态判（M4/M5/M6 都能覆盖，不写死）
        for h in self.holes:
            if h.thread > 0 and h.ream <= 0:
                has("drill_m%d" % int(round(h.thread)), True)
                has("tap_m%d" % int(round(h.thread)), True)
                has("cham_m%d" % int(round(h.thread)), self.deburr > 0)

        plain = [h for h in self.holes if h.thread <= 0 and h.ream <= 0]
        has("drill_plain", bool(plain))
        has("cham_plain", bool(plain) and self.deburr > 0)

        has("seat", bool(self.pockets))
        has("seat_cham", bool(self.pockets) and self.deburr > 0)
        has("seat_drill", bool(self.slots))
        has("slot", any(s.half > 1e-9 for s in self.slots))
        has("mill_rough", True)
        has("mill_finish", True)
        has("edge_cham", self.deburr > 0)

        for f in ("L", "R", "F", "B"):
            if not any(h.face == f for h in self.side_holes):
                continue
            for act in ("side_spot", "side_drill", "side_cham", "side_tap"):
                if act == "side_cham" and self.deburr <= 0:
                    continue
                # 端面是面级判断（side_L_tap 只影响 L 面），不能走 has() 的无面版本
                if self.manual_hit(act, f):
                    out.append(act)

        seen, res = set(), []
        for k in out:                     # 去重保序
            if k not in seen:
                seen.add(k)
                res.append(k)
        return res

    # ---------------------------------------------------------------- 校验
    def check(self):
        if self.tabled:
            return self._check_table()
        import math
        err = []
        if self.L <= 0 or self.W <= 0 or self.T <= 0:
            err.append("板尺寸必须为正")
        if self.corner < 0 or self.corner * 2 >= min(self.L, self.W):
            err.append("四角 C%.2f 过大" % self.corner)
        import re as _re
        if not _re.match(r"^G5[4-9]$", (self.coord or "").strip().upper()):
            err.append("coord = %r 非法（只支持 G54~G59，不带小数点/空格）" % self.coord)
        ov = (self.offset_via or "").strip().lower()
        if ov not in ("macro", "g52"):
            err.append("offset_via = %r 非法（只能 'macro' 或 'g52'）" % self.offset_via)
        elif ov == "macro" and (self.coord or "G54").strip().upper() == "G54":
            err.append("offset_via='macro' 但 coord=G54：宏是 #5221=#5221+2.5，"
                       "同号会每跑一次自加 2.5 —— 改 coord=G55 或 offset_via='g52'")
        for p in self.pockets:
            if p.r <= 0 or p.half < 0:
                err.append("沉窝 r/half 非法 @(%.2f,%.2f)" % (p.cx, p.cy))
            if not (0 < p.depth < self.T):
                err.append("沉窝深 %.2f 超板厚 @(%.2f,%.2f)" % (p.depth, p.cx, p.cy))
            if p.cx - p.half - p.r < -1e-9 or p.cx + p.half + p.r > self.L + 1e-9:
                err.append("沉窝 X 越界 @(%.2f,%.2f)" % (p.cx, p.cy))
            if p.cy - p.r < -1e-9 or p.cy + p.r > self.W + 1e-9:
                err.append("沉窝 Y 越界 @(%.2f,%.2f)" % (p.cx, p.cy))
        for s in self.slots:
            if s.z1 is not None and not (0 < s.z1 <= self.T + 1e-9):
                err.append("槽 z1 非法 @(%.2f,%.2f)" % (s.cx, s.cy))
            if s.cx - s.half - s.r < -1e-9 or s.cx + s.half + s.r > self.L + 1e-9:
                err.append("槽 X 越界 @(%.2f,%.2f)" % (s.cx, s.cy))
            if s.cy - s.r < -1e-9 or s.cy + s.r > self.W + 1e-9:
                err.append("槽 Y 越界 @(%.2f,%.2f)" % (s.cx, s.cy))
        # 沉窝与槽必须同心配套，且沉窝更大，否则台阶面退化
        for s in self.slots:
            mate = [p for p in self.pockets
                    if abs(p.cx - s.cx) < 1e-6 and abs(p.cy - s.cy) < 1e-6]
            if self.pockets and not mate:
                err.append("槽 (%.2f,%.2f) 找不到同心沉窝" % (s.cx, s.cy))
            for p in mate:
                # 台阶存在的条件是沉窝严格包含槽：
                #   宽度方向 p.r > s.r；长度方向 p.half+p.r > s.half+s.r。
                # 注意 half 可以相等（如 19.5x10 沉窝 vs 15x5.5 槽，half 都是 4.75）。
                if not (p.r > s.r + 1e-6 and p.half + p.r > s.half + s.r + 1e-6):
                    err.append("沉窝必须严格包含槽，否则无台阶 @(%.2f,%.2f)" % (s.cx, s.cy))
        # 顶面圆孔：不能超出板边，孔与孔、孔与槽/沉窝不能相交
        for h in self.holes:
            if h.r <= 0:
                err.append("顶面孔半径非法 @(%.2f,%.2f)" % (h.cx, h.cy))
            if not (h.r - 1e-9 <= h.cx <= self.L - h.r + 1e-9):
                err.append("顶面孔 X%.2f 越界" % h.cx)
            if not (h.r - 1e-9 <= h.cy <= self.W - h.r + 1e-9):
                err.append("顶面孔 Y%.2f 越界" % h.cy)
            # 四角倒角只影响板边附近的孔；在凸台里的孔由凸台四角 C 决定（下面单独算）
            if not (self.stepped and self.in_boss(h.cx, h.cy)):
                if h.cx + h.r > self.L - self.corner + 1e-9 or \
                   h.cy + h.r > self.W - self.corner + 1e-9 or \
                   h.cx - h.r < self.corner - 1e-9 or h.cy - h.r < self.corner - 1e-9:
                    err.append("顶面孔 (%.2f,%.2f) 与四角倒角干涉" % (h.cx, h.cy))
            elif self.boss_corner:
                bx0, by0, bx1, by1 = self.boss
                c = self.boss_corner
                if (h.cx - h.r < bx0 + c and h.cy - h.r < by0 + c) or \
                   (h.cx + h.r > bx1 - c and h.cy - h.r < by0 + c) or \
                   (h.cx - h.r < bx0 + c and h.cy + h.r > by1 - c) or \
                   (h.cx + h.r > bx1 - c and h.cy + h.r > by1 - c):
                    err.append("顶面孔 (%.2f,%.2f) 与凸台四角 C%.1f 干涉"
                               % (h.cx, h.cy, c))
        for i in range(len(self.holes)):
            for j in range(i + 1, len(self.holes)):
                a, b = self.holes[i], self.holes[j]
                if math.hypot(a.cx - b.cx, a.cy - b.cy) < a.r + b.r + 0.5:
                    err.append("顶面孔 (%.2f,%.2f) 与 (%.2f,%.2f) 相交"
                               % (a.cx, a.cy, b.cx, b.cy))
        for h in self.holes:                       # 孔与沉窝/槽（stadium）不相交
            for p in self.pockets:
                dx = max(abs(h.cx - p.cx) - p.half, 0.0)
                if math.hypot(dx, h.cy - p.cy) < h.r + p.r + 0.5:
                    err.append("顶面孔 (%.2f,%.2f) 与沉窝相交" % (h.cx, h.cy))

        for h in self.side_holes:
            if h.face not in ("L", "R", "F", "B"):
                err.append("侧面孔 face 只能是 L/R/F/B")
                continue
            span = self.L if h.face in ("F", "B") else self.W
            if not (self.corner - 1e-9 <= h.y <= span - self.corner + 1e-9):
                err.append("侧面孔 %s 面 Y/X%.2f 越界" % (h.face, h.y))
            if not (0 < h.z < self.T):
                err.append("侧面孔 Z%.2f 越界" % h.z)
            if h.axis_len > span:
                err.append("侧面孔深 %.2f 超板宽/长" % h.axis_len)
            # 孔不能钻到另一侧去：留 1mm 肉
            if h.depth + 1.0 > span:
                err.append("侧面孔 %.2f 太深，%s 面只剩不到 1mm" % (h.depth, h.face))

        # ---------------------------------------------------------- 阶梯件
        if (self.step_z is None) != (self.boss is None):
            err.append("阶梯件必须同时给 step_z 与 boss（只给一个会静默按等厚板走）")
        elif self.stepped:
            if not (0 < self.step_z < self.T):
                err.append("step_z %.2f 必须在 (0, T=%.2f) 之间" % (self.step_z, self.T))
            x0, y0, x1, y1 = self.boss
            if not (x1 - x0 > 0 and y1 - y0 > 0):
                err.append("boss 矩形退化")
            if x0 < -1e-9 or y0 < -1e-9 or x1 > self.L + 1e-9 or y1 > self.W + 1e-9:
                err.append("boss 超出板外（%.2f,%.2f)-(%.2f,%.2f)" % (x0, y0, x1, y1))
            if self.boss_corner and 2 * self.boss_corner >= min(x1 - x0, y1 - y0):
                err.append("boss_corner C%.2f 过大" % self.boss_corner)
            # 槽必须整条落在台阶区内（跨台阶面的槽 = 两部分厚度不同，本库不支持）
            for sl in self.slots:
                bx0, bx1 = sl.cx - sl.half - sl.r, sl.cx + sl.half + sl.r
                by0, by1 = sl.cy - sl.r, sl.cy + sl.r
                if bx1 > x0 - 1e-9 and bx0 < x1 + 1e-9 and by1 > y0 - 1e-9 and by0 < y1 + 1e-9:
                    err.append("槽 (%.2f,%.2f) 与凸台相交，本库只支持整条在台阶区内"
                               % (sl.cx, sl.cy))
            # 孔要么整根在凸台内，要么整根在外（骑在凸台边上 = 两种厚度，不支持）
            for h in self.holes:
                inside = self.in_boss(h.cx, h.cy)
                near = (h.cx + h.r > x0 and h.cx - h.r < x1
                        and h.cy + h.r > y0 and h.cy - h.r < y1)
                if near and not inside:
                    err.append("孔 (%.2f,%.2f) 骑在凸台边上，本库不支持" % (h.cx, h.cy))

        # 人工工步开关：拼错代号会静默失效（程序照出、加工单不标），必须当场报
        if self.manual:
            keys = set(MANUAL_LABEL)
            acts = {k[5:] for k in keys if k.startswith("side_")}   # spot/drill/cham/tap
            for m in self.manual:
                m = m.strip()
                if not m or m == "*":
                    continue
                ok = any(m == k or k.startswith(m + "_") for k in keys)
                if not ok and m.startswith("side_") and len(m) > 8 and m[6] == "_":
                    ok = m[5] in "LRFB" and m[7:] in acts      # side_L_tap 这类面级写法
                if not ok:
                    err.append("manual 里的「%s」不是有效工步代号（可用：%s）"
                               % (m, " / ".join(sorted(keys))))
            if not self.manual_entries():
                err.append("manual 写了但一个工步都没命中")
        err += self._cover_err()
        return err

    def _check_panel(self):
        """连板排版校验：阵列必须与板尺寸齐边、节距大于零件、分中 G54 直接可用。"""
        err = []
        p = self.panel or {}
        need = ("part_l", "part_w", "nx", "ny", "pitch_x", "pitch_y")
        for k in need:
            if k not in p:
                err.append("panel 缺字段 %s" % k)
        if err:
            return err
        pl, pw = float(p["part_l"]), float(p["part_w"])
        nx, ny = int(p["nx"]), int(p["ny"])
        px, py = float(p["pitch_x"]), float(p["pitch_y"])
        if pl <= 0 or pw <= 0 or nx < 1 or ny < 1:
            err.append("panel 尺寸/数量非法")
            return err
        if abs(px - pl) <= 1e-9 and nx > 1:
            err.append("panel 列节距必须大于零件宽（槽/轮廓会相撞）")
        if abs(py - pw) <= 1e-9 and ny > 1:
            err.append("panel 行节距必须大于零件高")
        # 3 列 + 5 列数：nx*pl + (nx-1)*(px-pl) 必须等于 L（齐边排版）
        span_x = nx * pl + (nx - 1) * (px - pl)
        span_y = ny * pw + (ny - 1) * (py - pw)
        if abs(span_x - self.L) > 1e-6:
            err.append("panel 横向排不满/超出：%d件×%.1f + %d筋×%.1f = %.3f ≠ L %.3f"
                       % (nx, pl, nx - 1, px - pl, span_x, self.L))
        if abs(span_y - self.W) > 1e-6:
            err.append("panel 纵向排不满/超出：%d件×%.1f + %d筋×%.1f = %.3f ≠ W %.3f"
                       % (ny, pw, ny - 1, py - pw, span_y, self.W))
        if (self.offset_via or "").strip().lower() == "macro":
            err.append("panel 件坐标系是 X/Y 分中直接 G54，不要用宏偏置")
        return err

    def _check_table(self):
        """复合件（表驱动工序）专用校验：跳过板类几何规则，但坐标系/装夹/
        工序表/人工代号一个都不能少校验。"""
        import re as _re
        err = []
        if self.L <= 0 or self.W <= 0 or self.T <= 0:
            err.append("外形尺寸必须为正")
        if not _re.match(r"^G5[4-9]$", (self.coord or "").strip().upper()):
            err.append("coord = %r 非法（只支持 G54~G59）" % self.coord)
        ov = (self.offset_via or "").strip().lower()
        if ov not in ("macro", "g52", "direct"):
            err.append("offset_via = %r 非法" % self.offset_via)
        elif ov == "macro" and (self.coord or "G54").strip().upper() == "G54":
            err.append("offset_via='macro' 但 coord=G54：同号宏会每跑一次自加偏移")
        if self.volume_ref is None or self.volume_ref <= 0:
            err.append("table 模式必须给 volume_ref（客户 STEP 的 FreeCAD 复核体积）")
        if not self.jobs:
            err.append("table 模式必须给 jobs（至少一支程序/一次装夹）")
        if self.paneled:
            err += self._check_panel()
        progs, keys = set(), set()
        for j in self.jobs:
            if not _re.match(r"^O\d{4}$", j.prog):
                err.append("程序号 %r 非法（应如 O0010）" % j.prog)
            if j.prog in progs:
                err.append("程序号 %s 重复" % j.prog)
            progs.add(j.prog)
            if not j.ops:
                err.append("%s 没有任何工步" % j.prog)
            for o in j.ops:
                if o.key in keys:
                    err.append("工步代号 %s 重复（manual 与加工单靠它定位）" % o.key)
                keys.add(o.key)
                if not _re.match(r"^[a-z0-9_]+$", o.key):
                    err.append("工步代号 %r 非法（只能小写字母/数字/下划线）" % o.key)
                if not (1 <= o.tool <= 24):
                    err.append("%s / %s 刀号 T%d 超出 1..24" % (j.prog, o.key, o.tool))
                if o.s <= 0 or o.f <= 0:
                    err.append("%s / %s 转速或进给非法" % (j.prog, o.key))
                if not o.lines:
                    err.append("%s / %s 没有 NC 正文" % (j.prog, o.key))
                if o.time < 0:
                    err.append("%s / %s 工时为负" % (j.prog, o.key))
                if o.stock and not _re.match(r"^\d+\.\d{2}/\d+\.\d{2}$", o.stock):
                    err.append("%s / %s 余量格式应为「侧/底」如 0.20/0.15，实为 %r"
                               % (j.prog, o.key, o.stock))
        for m in self.manual:
            m = m.strip()
            if not m or m == "*":
                continue
            if m not in keys and not any(k.startswith(m + "_") for k in keys):
                err.append("manual 里的「%s」不是工序表里的工步代号（可用：%s）"
                           % (m, " / ".join(sorted(keys))))
        err += self._cover_err()
        return err

    # ---------------------------------------------------------------- 派生量
    def _profile_area(self) -> float:
        """异形轮廓面积（格林公式；直线用鞋带，圆弧解析积分）。

        圆弧对 ∫(x dy - y dx)/2 的贡献 = [r·cx·sinθ - r·cy·cosθ + r²θ]/2，θ 取起止。
        """
        import math
        s = 0.0
        for g in self.profile:
            if g[0] == 'L':
                (x1, y1), (x2, y2) = g[1], g[2]
                s += x1 * y2 - x2 * y1
            else:
                _, (cx, cy), r, a, b, ccw = g
                t1 = math.atan2(a[1] - cy, a[0] - cx)
                t2 = math.atan2(b[1] - cy, b[0] - cx)
                d = (t2 - t1) % (2 * math.pi)
                if not ccw:
                    d = d - 2 * math.pi
                t2 = t1 + d
                def F(t):
                    return r * cx * math.sin(t) - r * cy * math.cos(t) + r * r * t
                s += F(t2) - F(t1)
        return abs(s / 2.0)

    def slot_z1(self, s: Slot) -> float:
        if s.z1 is not None:
            return s.z1
        for p in self.pockets:
            if abs(p.cx - s.cx) < 1e-6 and abs(p.cy - s.cy) < 1e-6:
                return self.T - p.depth
        # 阶梯件：槽在凸台之外，从台阶面往下贯穿（默认「完全贯穿」= 打穿底板）
        if self.stepped and not self.in_boss(s.cx, s.cy):
            return self.step_z
        return self.T

    # ------------------------------------------------------------ 阶梯件
    def in_boss(self, x: float, y: float) -> bool:
        """点是否落在凸台矩形内（凸台区厚度才是 T）。"""
        if not self.boss:
            return False
        x0, y0, x1, y1 = self.boss
        return x0 - 1e-9 <= x <= x1 + 1e-9 and y0 - 1e-9 <= y <= y1 + 1e-9

    def boss_area(self) -> float:
        x0, y0, x1, y1 = self.boss
        a = (x1 - x0) * (y1 - y0)
        if self.boss_corner:
            a -= 4 * 0.5 * self.boss_corner ** 2
        return a

    @property
    def volume_analytic(self) -> float:
        """解析体积，用来判体积自检是否跑偏（沉窝/槽按 stadium 面积 × 深，
        钻尖按圆锥体积，忽略端面孔与沉窝相交的极小重叠）。

        table 模式：复合件结构超出现有解析式能力，返回客户 STEP 的复核值，
        用途是核对客户 STEP 没被换掉/改过（run_all 仍按 >1% 停车），不是我方反算。
        明确写在文档里，不假装能算。
        """
        if self.tabled:
            return self.volume_ref or 0.0
        import math
        if self.profile:
            v = self._profile_area() * self.T
        elif self.stepped:
            # 阶梯件 = 底板（全轮廓 × step_z） + 凸台（凸台轮廓 × 剩余高度）
            base = self.L * self.W
            if self.corner:
                base -= 4 * 0.5 * self.corner ** 2
            v = base * self.step_z + self.boss_area() * (self.T - self.step_z)
        else:
            v = self.L * self.W * self.T
            # 四角倒角
            if self.corner:
                v -= 4 * (0.5 * self.corner ** 2) * self.T
        # 沉窝挖掉的部分（从顶面到沉窝底）
        for p in self.pockets:
            area = 2 * p.half * 2 * p.r + math.pi * p.r ** 2
            v -= area * p.depth
        # 槽在沉窝底以下的部分
        for s in self.slots:
            z1 = self.slot_z1(s)
            area = 2 * s.half * 2 * s.r + math.pi * s.r ** 2
            v -= area * z1
        # 顶面通孔（贯穿 = 减掉整根圆柱；阶梯件里不在凸台区的孔只到台阶面）
        for h in self.holes:
            depth = self.T if (not self.stepped or self.in_boss(h.cx, h.cy)) else self.step_z
            v -= math.pi * h.r ** 2 * depth
        # 端面孔：圆柱 + 锥尖（锥在孔深处，向里）
        for h in self.side_holes:
            v -= math.pi * h.r ** 2 * h.depth
            if h.tip_deg:
                v -= math.pi * h.r ** 2 * (h.r / math.tan(math.radians(h.tip_deg))) / 3
        return v
