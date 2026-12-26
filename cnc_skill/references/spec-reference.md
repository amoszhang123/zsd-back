# spec 字段参考

坐标系：原点在零件**左下角**，X 向右、Y 向上、Z 向上，底面 Z=0、顶面 Z=T。客户 SolidWorks 件常把原点放左上、Y 向下，属镜像/平移，比对脚本会自动判定。

## Board

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | str | 图号（程序头/工单用） |
| `title` | str | 零件名 |
| `L` / `W` / `T` | float | 长/宽/厚 |
| `corner` | float | 四角 C 倒角；`0` = 直角。图纸写 R 要先问清，R≠C |
| `profile` | list? | 异形外形，逆时针闭合：`('L', (x1,y1), (x2,y2))` / `('A', (cx,cy), r, (x1,y1), (x2,y2), ccw)`；给了就忽略 `corner` |
| `pockets` | List[Pocket] | 顶面沉窝（stadium） |
| `slots` | List[Slot] | 贯通长槽（stadium） |
| `holes` | List[Hole] | 顶面圆孔（贯穿） |
| `side_holes` | List[SideHole] | 端面孔 |
| `blank` | (L,W,T)? | 毛坯尺寸；单边余量决定落料风险，一般 ≥ 刀半径+3 |
| `material` | str | 默认 6061 |
| `deburr` | float | 额外去毛刺倒角；严格按 3D 填 0 |
| `same_tool` | bool | 粗/精外形同一把刀、只换补正 |
| `flange` | float | 落料/通孔 Z 超出量，默认 0.5 |
| `step_z` | float? | 阶梯件：台阶面距底面高度（底板厚） |
| `boss` | (x0,y0,x1,y1)? | 阶梯件：凸台矩形 |
| `boss_corner` | float | 凸台四角 C（45° 直倒角） |
| `manual` | tuple[str] | 人工工步代号；空 = 全机加工 |
| `coord` | str | 工件坐标系号 G54~G59，默认 G54；该号原点 = 毛坯左下角（端面工序 = 端面左下角） |
| ~~`opt_stop`~~ | — | **已废弃**（2026-12-15 用户定：结束段用 M00，去掉 M01），不要再传；出厂程序的停止点在每把刀结束段的 M00 |
| `offset_via` | str | 零件角定位方式，默认 `"macro"`：`"macro"` = 现场只对 G54，程序用 `#5241=#5221+2.5` 类宏推导目标号、全程序无 G52；`"g52"` = 老写法 `G90 G55 + G52 X2.5 Y2.5`，尾部 `G52 X0. Y0.` 取消。老机床 #52xx 写保护时用 `g52` |
| `mode` | str | `"plate"`（默认，板类骨架）/ `"table"`（复合件表驱动工序通道） |
| `jobs` | List[NCJob] | table 模式专用：一支程序 = 一次装夹 |
| `volume_ref` | float? | table 模式必填，客户 STEP 的 FreeCAD/OpenCASCADE 复核体积；不是我方解析反算，只用来核对客户件没被换掉 |
| `features` | list | table 模式孔位图特征（dict：`kind` / 坐标 / `tag`），由 `views.draw_table` 消费 |
| `conflicts` | List[str] | 图纸与 3D 冲突/工艺取舍，自动进加工单备注区 |

**`mode` 的校验分支**：`table` 走 `_check_table()`——跳过板类几何规则（孔越界/沉窝配槽），
但坐标系、装夹、程序号唯一、工步代号唯一、刀号 1..24、S/F/lines、`manual` 代号命中
全部要校验；`volume_analytic` 直接返回 `volume_ref`。`plate` 走原 `check()`，老件不受影响。
`run_all` 对 table 强制 `--no-build --ref`，并显式调 `check()`（原来只有 `mk_step.build` 会调）。

`offset_via` 的硬约束（写进 `spec.check()`）：`macro` 模式下 `coord` 不能是 G54 —— 会变成
`#5221=#5221+2.5`，程序每跑一次偏置自加 2.5。要 macro 就得给 G55~G59，或改回 `g52`。

派生属性：

- `stepped` = `boss` 与 `step_z` 都给了。
- `step_drop` = `T - step_z`，**顶面 Z0 以下的台阶深度**；NC 只能用它。
- `in_boss(x,y)`、`boss_area()`、`volume_analytic`。

## Pocket（顶面沉窝）

```python
Pocket(cx, cy, half, r, depth)
```

| 字段 | 说明 |
|---|---|
| `cx, cy` | 中心 |
| `half` | 直边半长（不含圆弧） |
| `r` | 半径 = 沉窝宽/2 |
| `depth` | 从顶面算的深度 |

长度 = `2*(half+r)`，宽度 = `2*r`。**本库只支持与贯通槽同心的沉窝**，否则台阶会退化/拓扑开口。

## Slot（贯通长槽）

```python
Slot(cx, cy, half, r, z1=None)
```

`z1=None` 自动接同心沉窝底；无沉窝时按板顶/台阶面。长度/宽度同 Pocket。

- 阶梯件里必须整条落在台阶区，跨凸台边会报错。
- 槽从台阶面往下贯穿时，`slot_z1()` 返回 `step_z`。

## Hole（顶面圆孔）

```python
Hole(cx, cy, r, thread=0.0, ream=0.0)
```

| 字段 | 说明 |
|---|---|
| `cx, cy` | 孔心 |
| `r` | 半径（成品） |
| `thread` | 螺纹公称直径；`0` = 光孔，`5.0` = M5。只影响工序，不影响几何 |
| `ream` | >0 表示 H7 类配合孔：先钻 `2r-2*ream` 再铰到 `2r` |

顶面孔一律贯穿（阶梯件里不在凸台区的孔只到台阶面）。

## SideHole（端面孔）

```python
SideHole(face, y, z, r, depth, tip_deg=59.0,
         thread_depth=10.0, thread=0.0, nc_depth=None)
```

| 字段 | 说明 |
|---|---|
| `face` | `L`(x=0) / `R`(x=L) / `F`(y=W) / `B`(y=0) |
| `y` | L/R 面 = 零件 Y；**F/B 面 = 零件 X**（字段名沿用，注意） |
| `z` | 零件 Z（0..T） |
| `r` | 半径 |
| `depth` | **3D 圆柱段深度**（触壁值） |
| `tip_deg` | 钻尖半角，118° 钻头 = 59；0（平底）不支持 |
| `thread_depth` | 螺纹有效深 |
| `thread` | 螺纹规格；0 = 光孔 |
| `nc_depth` | 程序钻孔圆柱段深度；`None` = 与 depth 相同。贯穿长孔时 3D 用 depth、程序用 nc_depth |
| `axis_len` | 只读：钻尖到达的总深（圆柱 + 锥尖），孔位图/工单写这个 |

## 校验规则（`Board.check()`）

- 外形、倒角、沉窝、槽、孔越界/相交。
- 沉窝必须包含同心槽，`r` 必须不同。
- 顶面孔与沉窝/槽/其他孔干涉。
- 侧孔：face 合法、横向量在范围内、Z 在 (0,T)、不钻穿到另一侧（留 1mm）。
- 阶梯件：`step_z` 在 (0,T)、boss 不越界、槽不跨凸台边、孔不骑凸台边、凸台四角 C 不过大。
- `manual` 代号必须在 `MANUAL_LABEL` 里，且至少命中一个本件实际存在的工步。

## 体积反算

`volume_analytic` 优先信这个，再用客户 STEP/FreeCAD 复核：

- 等厚板：`L*W*T − 四角 C − 沉窝 − 槽 − 顶面孔 − 端面孔（圆柱+锥尖）`
- 阶梯件：`底板轮廓×step_z + 凸台轮廓×(T−step_z)`，再减槽/孔
- 异形：格林公式算轮廓面积 × T

偏差 >0.5% 先查特征有无；>1% 停止。注意离散误差（NARC=48）本身有 0.002%～0.08%，锥尖扇形离散有千分之几偏差，属正常。

## 工步代号（`MANUAL_LABEL` 摘要）

`face_back`、`face`、`spot`、`drill_h7`、`ream`、`cham_h7`、`drill_mN`、`cham_mN`、`tap_mN`、`drill_plain`、`cham_plain`、`seat`、`seat_drill`、`slot`、`seat_cham`、`mill_rough`、`mill_finish`、`edge_cham`、`side_spot`、`side_drill`、`side_cham`、`side_tap`。

上下游依赖（`MANUAL_DEPS`）：攻丝改人工时底孔仍在机加工是正常的；底孔也人工会提示先钻后攻。

## NCJob / Op（table 模式，2026-12-15 新增）

```python
NCJob(prog="O0010", title="OP10 A 面朝上", setup="装夹说明", z0="Z0 说明",
      tag_en="OP10 A FACE UP", z0_en="Z0 = A FACE", offset=(2.5, 2.5), ops=[...])
Op(key="drill14", tool=6, name="Φ14 贯通", s=2500, f=200,
   tag_en="D14 ZUAN TONG", cutter="Φ14 钻头", holder="BT40 钻夹头",
   time=1.2, note="备注", lines=["G0 X23. Y60.", "G99 G83 Z-24.2 R2. Q3. F200.", "G80"])
```

| 字段 | 说明 |
|---|---|
| `NCJob.prog` | 程序号 `O####`，全局唯一；同时决定输出文件名 |
| `NCJob.title` / `setup` / `z0` | 加工单表头、装夹栏、Z 基准（中文） |
| `NCJob.tag_en` / `z0_en` | 纯 ASCII 的 NC 程序头/装夹/Z 基准注释（中文写不进程序） |
| `NCJob.offset` | 零件角相对 G54 毛坯角的偏移，交给 `_origin` 出宏偏置或 G52 |
| `Op.key` | 工步代号，`manual` 匹配、`[K:key]` 段头、加工单联动、终检留痕都靠它；只允许小写字母/数字/下划线 |
| `Op.tool` | 刀号 1..24，同时作 H 号；出厂换刀写 `M06 Txx` |
| `Op.name` / `cutter` / `holder` / `note` | 加工单工步表的工步名/刀具/夹持器/备注 |
| `Op.stock` | 余量（侧/底，mm），格式 `0.20/0.15`（两位小数、斜杠分隔），空则工单写 `—`；`_check_table` 校验格式 |
| `Op.s` / `f` | 工艺转速与进给；`S5000 M03` 模板后由 `s` 覆盖生效 |
| `Op.time` | 程控切削用时 min；没有依据不许填，装夹/毛刺/首检一律不计 |
| `Op.lines` | NC 正文，**源码形态**：坐标系按 G54 写、Z0 为本工序顶面；不要写换刀/转速/G43/结束段，段头 `[K:key]` 由 `gen_table` 生成 |
| `Op.tag_en` | 段头注释（纯 ASCII） |

生成链：`mk_nc.gen_table` 把 `jobs` 拼成源码 NC → `_strip_manual` → `_post`
（坐标系换号、段标记清除、注释压平、`_tool_frame` 刀段框架）。
复合件与板类件共用同一套出厂规则，不复制第二套。

## STEP 特征核销 `Board.cover`（2026-12-16 新增，防漏倒角/漏去料）

```python
cover=[
    # (kind, signature, disp, note)
    ("cone", "C0.50 r7.00-7.50 z-11.50..-11.00", "cut", "cham_a"),          # Φ20→Φ14 台阶内角
    ("cone", "C0.50 r19.25-19.75 z2.00..2.50", "confirm", "B面凸台顶边 C0.5 未纳入 OP20，待确认"),
    ("cyl", "R5.00 z-21.50..-15.80", "cut", "cbore10"),
    ("plane_z", "z-13.50", "cut", "mill12_finish"),
]
```

- `kind`：`cone`（锥面/倒角）/`cham_plane`（斜边平面）/`cyl`（Z 轴柱面）/`plane_z`（水平面）/`torus`/`other`；
  `signature` 从 `cnc cover <spec> --ref <step>` 输出原样复制，不要手编。
- `disp`：`cut` 机加工 / `manual` 人工 / `keep` 保留不加工 / `confirm` 待现场确认；
  `cut`/`manual` 的 note 必须是 `jobs` 里真实工步代号，`keep`/`confirm` 必须写原因并同步进 `conflicts`。
- 校验：`spec.check()` 查条目格式/重复/工步存在；`run_all` 用客户 STEP 调 `chk_cover.verify`
  查漏核销与幽灵条目，table/阶梯件缺 cover 直接停。`selftest` 第 14 项含反例。

## 连板 `Board.panel` 与 `offset_via="direct"`（2026-12-16 新增）

| 字段 | 说明 |
|---|---|
| `mode="panel"` | 连板通道：复用表驱动 `jobs`，`tabled` 为 True、`paneled` 为 True |
| `panel` | `{part_l, part_w, nx, ny, pitch_x, pitch_y}`：单件长宽、列数行数、列距行距 |
| `offset_via="direct"` | 直接 `G90 G54`（X/Y 分中、Z 顶零），无宏、无 G52、无 `#52xx` |
| `volume_ref` | 连板写 件数 × 单件体积（无整板 STEP 时仅作成品体积基准） |
| `panel_view` | 可选 dict：`outline` 单件折线 / `circles` [(u,v,r)] / `rects` [(u0,v0,u1,v1)] / `title` / `subtitle` / `detail_lines` / `notes`；`views.draw_panel` 优先用它画通用连板图，空则退回旧惰轮板硬编码图 |
| `sim` | 可选 dict：NC 仿真验证配置（`sim.py` 消费）。`grid` 网格 mm / `d_table` {D号:半径} / `floor_allow` 允许入底板深 / `jobs{prog: {stock=(x0,y0,x1,y1,zb,zt), xfer=dict(flip_x,flip_y,flip_z), target=dict(step,xform,copies,fill,fill_band,allow_film,edge_allow,tol)}}`；不写则 run_all 只做撞刀检查 |

校验 `_check_panel()`：字段齐全；`pitch > 零件`；阵列跨度 `nx*pl+(nx-1)*(px-pl)==L`、
`ny*pw+(ny-1)*(py-pw)==W`（齐边）；`offset_via` 不许 `macro`。
连板 spec 不写 `cover`（几何基准是单件客户 STEP，整板无 STEP 可枚举）。

## 双面/多工序工艺口径落地（2026-12-21 用户确认，细则见 process-rules 4.16）

| 主题 | spec / 生成器里的落地方式 |
|---|---|
| 双面坐标只翻 X 不翻 Y | OP20 `Op.lines` 全部按 `x' = −Xp`、`y' = Yp`、`z' = Z − 板厚` 写；`sim.jobs[OP20].xfer = dict(flip_x=0.0, flip_z=T)`（flip_x 是 X 轴翻转基准 k，x' = k − x；flip_z 使 `Z' = −Z − flip_z`）。不再写 `flip_y=总高` 的绕 X 轴翻面 |
| 刀具少而集中、刃长按最大深度配 | `NCJob.ops` 里同规格拆一粗一精两个 Op（如 D10 粗/精各一把刀号），`Op.holder/cutter` 写清规格+刃长；工单“刀长”栏 = 最大切深 + 余量 |
| 开粗连续刀路 | 粗加工 `Op.lines` 生成函数：0.6/层（末层到留量）、F5000；螺旋下刀留 0.1~0.15；平面为连续长环线不抬刀、刀心可出零件外 |
| 精修单层满深 + 弧切 + 重叠 | 精加工 `Op.lines`：单层满深（或 Z 深度带），G2/G3 切入切出，闭圈后 +0.1~0.15 重叠 |
| 清角 D4 手术式 | 小圆角局部清根 Op（0.3/层，小圈）+ D4 整面精平 Op + 岛轮廓单圈精修 Op；不生成“全轮廓外偏多层”路径 |
| 工序顺序服务刚性 | `NCJob.ops` 顺序：面铣→点孔→钻孔→开粗→精孔/断差→沉孔→倒角→切外形下段（留 0.2 底膜最后切） |

## NX .prt 批量导入与第二版标准工艺落地（2026-12-22）

- 文件链：`prt_import.py`（xtopen 解 .prt 内 XT 流→STEP，非 ASCII 清洗）→ `prt_build.py`
  `make_board(d)` → `Board(mode="table", coord="G54", offset_via="direct")` → `run_all` → `mk_xlsx_gen.py`。
- 几何 JSON（`specs/prt16/*.json`）：`bbox`（已居中到 0）、`components`（每个：`outline` + `cyl_v`）、
  `ribs`（03/04 多筋轮廓）、`rail={n,pitch,unit_w,stock_L}`、`through_mode="fixture"|` 缺省 film、
  `profile_tools=[粗刀号,精刀号]`、`profile_step`、`n_prog`、`max_bore_r`、`cover_feats`。
- `Board.sim`：`grid`（长条 0.8，小件 0.25）、`d_table`、`jobs{prog:{stock}}`、`floor_allow=2.0`（fixture 模式）。
- 关键约束：所有刀路在 `Op.lines` 内只写运动（G0/G1/G2/G3/G41/G40/G81/G83/G80），不写 M06/S/G43/M30；
  `Op.tag_en` 对铣刀须以 `D{径}` 开头（sim 解析刀径）；`Op.stock` 必须 `xx.xx/yy.yy`；
  G41 只用于闭合外轮廓（顺时针多段线 + 起刀点在第一边反向延长线外 + 末边延长线外 G40）。
- 覆盖映射：`cylmap` 由钻孔/沉孔/大孔实际面签名 `(R,z0,z1)` 生成；未匹配的特征一律 confirm 并进 conflicts。

## 装夹口径：默认优先吸盘，其他方式保留（2026-12-22 用户确认）

- **首选真空吸盘**：平底面优先；`Board(coord="G54", offset_via="direct")`，`NCJob.setup` 写
  「真空吸盘吸附，X/Y 分中，Z 顶零（G54 直接分中）」，`offset=(0,0)`。
  - 不切穿：外形精铣到 `Z=-(T-film)`，`film=0.20`（长条 03/04 `0.25`），粗铣底留 0.30、侧留 0.10；
    通孔常规 `Z=-(T-1.0)` 留 1.0mm 膜；`through_mode="fixture"` 时通孔到 `Z=-(T+2.5)`，吸盘位避空，
    `sim.floor_allow=2.0`；孔口/台阶等按 cover 逐项核销。
  - 参数/字段：`prt_build.py` 的 `through_mode`（缺省 `film`，`fixture` 入吸盘 2.5）、`film`、`d_table`、
    `sim.floor_allow`；工单必须写吸盘、分中、顶零、留膜/避空。
- **其他装夹仍保留可选（非禁用）**，按件评估并写进 `spec.setup`/工单，不得默认一律吸盘：
  - 整面粘胶（可牺牲底板）：PTFE/低表面能件、无吸盘、薄件翻面满支撑、需留 0.2 连接膜；
  - 虎钳/平口钳+垫铁：规则板件侧面可夹，外形深度按虎钳口径（如 Z-19.5 留 0.5 给翻面）；
  - 502 粘板/压板/角铁：切穿落料、异形/重切削；攻丝/穿板处底板避空。
  - 换装夹必须同步改 `z0`/刀路深度/`through_mode`、工单设定栏与备注并重出程序，不许只改工单。
- 判断顺序：能吸盘→优先吸盘；无吸盘/无避空/不能留膜/吸盘尺寸不匹配/夹持刚性不足→按 4.10 选虎钳/粘胶/502。
  旧 0E26604217 的整面粘胶仅作为“不用吸盘时”的案例保留，不是新件默认。

## D-/C/J 刀具刀号命名、参数表与刀补=D=刀号（2026-12-22 标准单口径）

- **命名与刀号**：`D{直径}-C`=粗铣、`D{直径}-J`=精铣，**刀号=T号=D号**：
  T2/D3-C、T3/D3-J、T4/D4-C、T5/D4-J、T6/D6-C、T7/D6-J、T8/D8-C、T9/D8-J、T10/D10-C、T11/D10-J；
  面铣 T24 FD63（窄长件用 T11 D10-J 面铣）；T1 中心钻；T18 Φ6 倒角刀 90°；
  钻头 T12 Φ2.5、T13 Φ3.3、T14 Φ4.2、T15 Φ5.0、T16 Φ4.5、T17 Φ5.5~5.8、T21 Φ6.6
  （其余径自动占 T19/T22/T23 等未用号，同件不重号）。
- **刀补**：`G41 D刀号`（刀补号=D=刀号）。`D_TABLE`（sim 用）：
  `{2:1.6, 3:1.5, 4:2.1, 5:2.0, 6:3.1, 7:3.0, 8:4.1, 9:4.0, 10:5.1, 11:5.0}`；
  粗刀=半径+0.1（侧留 0.1），精刀=半径。外轮廓/筋/底座顺时针走 G41（左偏=外侧），
  圆腔/沉孔/大孔精修用预偏置刀心并在工单刀补列标 D 号。
- **参数表（S/F/切深/余量）**：

| 工序 | 刀号/规格 | S | F | 切深/策略 | 余量(侧/底) | 刀补 |
|---|---|---|---|---|---|---|
| 面铣大件 | T24 FD63 | 3500 | 1200 | Z0，行距≤42 越边 | 0.20/0.00 | — |
| 面铣窄长件 | T11 D10-J | 3500 | 1200 | Z0，行距 8 越边 | 0.20/0.00 | — |
| 中心钻 | T1 Φ6 | 3000 | 200 | G81 Z-2.2/-2.5 | 0/0 | — |
| 钻孔 | T12~T23 | 3000~1200 按径 | 150~200 | G83 Q2/Q3 R2 | 0/0 | — |
| 粗铣 D10-C | T10 | 6500 | 3500 | 0.6/层；长条清料行距 8 | 0.10/0.30 | G41 D10=5.1 |
| 粗铣 D8-C | T8 | 7000 | 3000 | 0.6/层 | 0.10/0.30 | G41 D8=4.1 |
| 沉孔粗 | T6 D6-C | 3800 | 2200 | 螺旋 0.5/层 | 0.05/0.05 | 预偏置 |
| 沉孔精 | T7 D6-J | 4500 | 800 | 单层满深+0.15 重叠 | 0.00/0.00 | D7=3.0 |
| 大孔粗/精 | T10/T8 → T11/T9 | 6500/7000 → 7500/9000 | 3500/3000 → 1500 | 螺旋 0.6/层 → 单层满深+0.15 | 0.05/0.10 → 0/0.20 | 预偏置 |
| 外形/筋/底座精 | T11/T9/T7/T5 | 7500/9000/4500/4500 | 1500/1500/800/500 | 单层满深到 -T+0.20（长条 -22.75）+0.15 重叠 | 0.00/0.20（长条 0.25） | G41 D=刀号 |
| 倒角 | T18 Φ6 90° | 7500（小件 5000） | 2000（小件 600） | 刀尖 Z-0.5、刀心在棱边沿外形 | 0/0 | — |

- **落地**：`tests/specs` 的 `specs/prt16/*` 用 `Op.stock` 填余量，加工单 `xlsx/mk_xlsx_gen.py` 反读工步并写
  `刀补 G41 Dxx`；`selftest` 第 18 项锁定 direct G54、D 刀号/刀补、留膜、02 多体/03 多块/05 四程序。
- **注意**：D4-C/D4-J/D3-C/D3-J/D2-J 为备用/标准单口径（D4 S4500/F1500、D4-J F500、D3-C S8000/F800、
  D3-J F300、D2-J S8500/F600），本批 14 件未全部使用；现场备刀以各件工步表为准。

## NX .prt 多 body 取成品体固定规则（prt_import / prt_build 必守）

一个 NX `.prt`（SPLMSSTR 容器）内可能含多个 XT 流/独立 body：成品体、毛坯盒、布尔负体、
重复件或装配体；**`stream_index` 只是序号，不能默认取 0 当成品**。固定判别顺序：

1. **列流/几何核对**：`xtopen.extract_prt(data).streams` 逐流导出 STEP（清非 ASCII），
   记录每个 body 的 `bbox`（X/Y/Z 尺寸）、体积、面数、圆柱/锥面/孔特征；
   用标准单/图纸的工件尺寸（L×W×T）与视图（几块、几列、几孔）先做筛选。
2. **直接成品体（最常见）**：某流 `bbox` 与图纸成品尺寸完全一致且含全部孔/台阶/槽特征（面数最多）→ 选它；
   e.g. 01/05/06/07/08/09/10/11/12/13/14 的成品体可单独取，05/06 等 5 面/6 面闭合体需去毛刺特征。
3. **多块阵列（毛坯条上多件）**：若出现“毛坯盒 bbox=长条(如 557×63×23 / 415×63×23) 且 6 面、
   无孔”的流 + 多个 `60×63×23` 单元体流、各单元 translate 排布 → 毛坯盒是 stock，单元体是成品
   （03=8 块、04=6 块，节距 71、间隙 11）；`prt_build` 用 `components[]` 在 stock 坐标重建每块并合成
   `volume_ref`（或单块作 cover 基准）+ `rail` 参数；不要把 stock 大盒子当成品。
4. **一板多件（多成品体）**：若 stock 为 `178×125×10`（6 面）而其他流是 130×117 主板、两个 38×57.5
   小座以及同轴 Φ49.6 垫片/圆盘等 → 成品是这些子体按其在 stock 中的坐标集合（02 类型）；
   `components` 逐件输出 outline/cyl_v，同板分别钻/沉孔/铣外形；纯 stock 盒与重复辅助体丢弃。
5. **毛坯 − 负体（布尔求差）**：若没有直接成品体，只有 stock 盒 + 负体（挖腔/挖孔/切外形）→ 用
   FreeCAD `stock.cut(union(negatives))` 求差，再按 1 的 bbox/体积/孔特征校验；不要把负体当成品。
6. **强制校验**：最终 `geometry` 的 `bbox` 必须等于标准单/图纸尺寸（或按已知排板/间隙解释），
   体积须与 `chk_step` FreeCAD 复核值一致；`run_all` 用客户 STEP `--ref` 做体积/拓扑与 `cover` 核销，
   任何偏差 >1% 停止重选流。02/03/04 的 stock 尺寸与标准单一致（178×125×10、557×63×23、415×63×23），
   选体前先与标准单表头尺寸逐项对。

## 三装夹块件（水平孔）table 写法与通用孔位图（2026-12-22，清洗摆臂2）
- **三装夹**：每支程序一个 `NCJob`（O0010/O0020/O0030），`Board(mode="table", coord="G54",
  offset_via="direct")`，每支 `offset=(0,0)`；`sim.jobs` 每支按各自装夹后的毛坯给 `stock`
  （如顶面 29×18×14：stock=(-14.5,-9,14.5,9,-14,0)；+Y/-Y 面装夹 29×14×18：stock=(-14.5,-7,14.5,7,-18,0)）。
- **人工攻丝行**：`manual=("tap_m3","tap_rc","tap_m5")`；对应 `Op` 必须有 s>0/f>0 和占位 lines
  （例如 `["G0 X-1.5 Y0."]`）、`holder="手用"`、`cutter` 含「锥」字（sim.tools_for_job 跳过手用丝锥），
  `time=0.0`；`_strip_manual` 会整段替换为 REN GONG 注释并补 G0 Z50.，`_tool_frame` 收尾段完整。
- **孔口倒角**：90°V 刀 `G0 孔心 → G0 Z2. → G1 Z-0.5 → G1 孔心+(0,R) → G2 I0 J-R（整圆）→ G0 Z5`；
  R=孔半径（刀心在孔口棱边）；`G2` 整圆起点终点相同 I0 J-R 圆心=孔心。
- **孔位图**：`SPEC.gen_view=True` → `views._draw_generic_plate`：bbox + hole/cbore/circle + `rect`
  （横孔投影虚线）+ `side`（右侧水平孔列表：face/d/depth/x/z）；S 按画区自适应放大；
  不套 `draw_table`（0E 专用硬编码几何）。


## 立板吸盘 + 端面立装（table + direct，2026-12-23 气缸固定板1）
- **spec**：`mode="table"`，`L,W,T` = 成品外形；`OUTLINE`（居中逆时针 16 点，含 C1 折线）经
  `prt_build._poly_clean` 转顺时针后走 `_contour_lines`（G41 粗）+ 自写 `_profile_finish_lines`（G41 精 + 0.15 重叠 +
  G40 到缺口空处）。`SPEC.gen_view=True` + `SPEC.outline2d=OUTLINE` → 通用孔位图按实际轮廓画。
- **端面立装**：每端 `NCJob`（O0020/O0030），坐标 `X=图纸 50 向（居中）`、`Y=厚度向（居中）`、`Z=端面顶零`；
  两端同坐标（翻面绕 X 180°）。spec.sim：`stock=(-L/2,-T/2,L/2,T/2,-W,0)`，
  `stock_cols=[(x0,x1,y0,y1,zlo,zhi)]` 把已铣轮廓的缺口/C1 带修成列区间，`O0030` 用
  `xfer=dict(flip_y=0.0, flip_z=W)` 接 `O0020` 的高度场后与成品目标比对。
- **视图**：`view_sheet.make_sheet_view_plate(board, step, png, front_cap=..., top_cap=...)`；
  轴测 `iso_edges(step, rot="none")`（STEP Y 为长轴）vs 旧 `rot="x-90"`（STEP Z 为厚度，块件）。
