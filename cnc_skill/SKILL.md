---
name: cnc-fanuc-programmer
description: 从板类铝件图纸 PDF（可附客户标准 STEP）生成 FANUC 三轴加工程序、纸质式程序加工单 Excel 和孔位图。用于 CNC 编程、出程序单/加工单、工艺排布、装夹与刀具排布、攻丝等工步改人工、阶梯凸台与端面孔。当用户给出零件图纸或 STEP 并要求出 .nc 程序、加工单、孔位图时使用；支持板材、四角倒角、顶面沉窝、贯通长槽、顶面螺纹孔、端面孔、阶梯凸台。
agent_created: true
---

# CNC 板类件编程（FANUC / 加工单 / 孔位图）

把一张图纸变成可直接上机的三件套：`O*.nc` 程序、`程序加工单_*.xlsx`、`img_views.png` 孔位图。几何全部用 `specs/*.py` 数据描述，生成器只读 spec，不在代码里藏尺寸。

## 适用边界

- 适用：矩形板类铝件，四角 C 倒角、顶面沉窝（stadium）、贯通长槽、顶面圆孔/螺纹孔、端面 L/R/F/B 孔、单侧阶梯凸台。
- 不适用：曲面/斜面、盲沉窝（必须有同心贯通槽）、平底端面孔、非贯通顶面孔、五轴特征。
- **结构不同的复合件不许硬套板类骨架**：走 `mode="table"` 表驱动工序通道，工序排布写进
  `Board.jobs`（`NCJob`/`Op`），`mk_nc.gen_table` 拼装后照样过 `_strip_manual` + `_post`，
  最新出厂标准（宏偏置 / 刀段框架 / 结束 M00 无 M01 / 人工裁段）自动生效。样例见
  `scripts/specs/0e26604217.py` 与 `scripts/xlsx/mk_xlsx_0e26604217.py`。
- **24 件连板**：`mode="panel"` + `offset_via="direct"`（G54 X/Y 分中、Z 顶零、直接 G90 G54，
  无宏无 G52），`panel={part_l,part_w,nx,ny,pitch_x,pitch_y}` 必须齐边；槽/外形留 0.20 底膜。
  样例 `scripts/specs/tmc2400_006_panel.py` 与 `scripts/xlsx/mk_xlsx_tmc006_panel.py`。
- 不交付自建 STEP：客户 STEP 只作几何基准，自建件仅内部算体积/拓扑，跑完即弃。

## 五分钟上手

```bash
cd <skill>/scripts
python3 cnc.py doctor                          # 查依赖/字体/FreeCAD
python3 cnc.py new tmc2400_006                 # 复制模板到 specs/
# 按图纸改 specs/tmc2400_006.py
python3 cnc.py run specs/tmc2400_006.py /tmp/out --ref 客户件.step
python3 cnc.py selftest                        # 改库/改模板后必跑
```

`run` 六步全过才算完：几何自检 → STEP 自检/客户件核对 → NC 生成 → NC 检查 → 人工工步终检 → **仿真验证**（高度场材料去除：撞刀检查 + 与客户 STEP 目标逐格比对残留/过切；`spec.sim` 配了 target 才做遗漏比对，否则仅撞刀）。任何一步失败都会非 0 退出，不要带病交付；仿真报残留/过切先查真因改 spec 重出，不许手改 NC 或靠放宽容差绕过。

## 强制流程（不可跳）

1. **先把图纸读成一张表，再写 spec**。逐项列：每个标注、引线指向哪个视图/哪个面、横向量是 X 还是 Y、深度是钻尖到达还是圆柱段。侧孔必须确认四件事：标在哪个面、横向量、`↧深` 口径、是否穿壁顶丝孔。
2. **STEP 特征核销（防漏硬闸门，2026-12-16 起）**：写完 spec 骨架立即跑 `cnc cover <spec> --ref <客户 STEP>`，把 STEP 全部面特征分组（锥面/斜面/柱面/水平面/圆环/其他）逐项写进 `spec.cover=(kind, signature, disp, note)`：`cut`/`manual` 指向真实工步代号，`keep` 写原因，`confirm` 写说明并同步进 conflicts。**只凭图纸「未注倒 C0.5」挑孔口必然漏台阶内角、凸台顶边、某层去料**。`run_all` 对 table/阶梯件缺 cover 或任一项未核销直接停；改工步/改 STEP 后复跑 `cnc cover` 确认零「未核销」。
3. **只读用户当次指定的文件**。不得参考同目录其他图纸/STEP。
4. **图纸与客户 3D 冲突时以 3D 为准**，但在加工单里显式报警并列出差异。
5. 写 spec → `run` → 读输出里的体积/面数/刀序/特征核销结果，确认不是"只是通过"。
6. 加工单必须用 `xlsx_preview.py` 过版面（文字溢出、图片 0 尺寸、合并格边框），再交给用户。
7. 交付时列出需用户确认的项：毛坯、装夹、刀位、图纸/3D 取舍、是否连板、cover 里所有 confirm/keep 项。

## 工程硬规则（每条都是返工换来的）

- **阶梯件深度换算**：`step_z` = 台阶面**距底面**高度（底板厚）。顶面 Z0 以下深度一律用 `Board.step_drop = T - step_z`，禁止直接拿 `step_z` 当深度。例：T15、step_z8 → 台阶面 Z-7，不是 Z-8。
- **攻丝默认人工**：新件 spec 默认把 `tap_*` 与 `side_tap` 写进 `manual`，除非当次明确要求机加工。只改 spec 一处，程序裁段、加工单六处联动、终检自动对齐；禁止手改 NC 或已生成的 xlsx。
- **坐标系与暂停**：坐标系号只走 `spec.coord`（G54~G59），源码按 G54 写、`mk_nc._post` 统一换号与注释；禁止手改 `.nc`。零件角偏移默认走 `spec.offset_via="macro"`：现场只对 G54，程序用 `#524x=#522x+2.5` 宏推导目标号、全程序无 G52 模态（老机床写保护才用 `"g52"`，且 `macro+G54` 会被 `spec.check()` 拒绝）。`chk_nc.audit_frame` 双模式逐支核对，缺一支就失败。
- **刀段框架（2026-12-15 用户定，以后都按这个来）**：每把刀封闭成一段。开始前 5 行 `G91 G28 Z0.` / `M06 Txx` / `G90 G00 G5x` / `S5000 M03` / `G90 G00 G43 Z70. Hxx`（H 与 T 同号）+ `M8` 开冷却；执行完 5 行 `G0 Z50.` / `M05` / `M09` / `G80` / `M00`（**收尾就是 M00 无条件停，去掉 M01**，出厂程序不许再出现 M01；`spec.opt_stop` 已废弃）。**停止点不许跟在换刀行后面**——刀没切削就确认等于没确认。模板 `S5000 M03` 只是换刀后起转，各刀工艺转速紧随其后覆盖生效（刚性攻丝 S400 配 F=S×P，真跑 5000 会乱牙）。统一在 `mk_nc._tool_frame()`（`_post` 内、`_strip_manual` 之后），`audit_frame` 逐支查 5 行完整性、结束段数量与 M01 残留。
- **工时口径**：加工单「切削用时」只计工步表时间列求和（程控切削）。装夹、去毛刺、首检、手工攻丝没有定额依据，一律不计入总工时，由现场按实际上浮覆盖；不要写"估时"当总计。
- **连板判断**：按单件尺寸 + 给定件数综合考虑是否用连板工艺，不默认单件。连板时坐标改 X/Y 分中、Z 顶零、一次装夹，毛坯与工时按整板算。
- **完全镜像豁免**：与标准件差异若只是整套 180° 旋转/单轴镜像，且外轮廓、板厚、倒角、孔径、槽形尺寸全部相同、逐点可重合，一句话说明即可。只要有一个特征对不上，就按真差异报警。
- **通孔攻丝 + 502 粘板**：攻深 = T+2，底板对应位必须先钻 Φ10 通孔/沉窝避空，写进装夹栏与备注。
- **孔口倒角**：刀心绕孔心走 `(r − C)` 的圆，刀缘在 Z−C 处切到孔口；走 `I0 J(r)` 是偏心整圆。

## 能力清单

| 能力 | 入口 | 产出/判据 |
|---|---|---|
| spec 数据模型 + 解析体积 | `spec.py` | 越界/干涉/阶梯/槽孔校验当场报 |
| spec → STEP AP214 | `mk_step.py` | 仅等厚板；阶梯件跳过 |
| STEP 自检 | `chk_step.py` | 拓扑闭合、包围盒、面朝向、柱面解析体积；有告警用 FreeCAD 复核 |
| spec → FANUC 程序 | `mk_nc.py` | 板类骨架 `gen`/`gen_step`；复合件 `gen_table`（工序表驱动）；G83/G84 M29/G42、#524x 宏偏置（或 G52） |
| 表驱动工序通道 | `spec.py` 的 `Board.jobs` + `mk_nc.gen_table` | 复合件工序排布落数据；出厂规则复用 `_post`，不复制第二套 |
| NC 自检 | `chk_nc.py` | 圆弧 I/J 闭合、G41/G40、H 与 T 一致、行程、S/F、人工留痕审计 |
| 孔位图 | `views.py` | 两视图 + 坐标链 + 图例，内建排版断言（文字越界/尺寸重叠/特征守恒） |
| xlsx 版面检查 | `xlsx_preview.py` | 按列宽行高逐格渲染，溢出即非 0 |
| 两 STEP 比对 | `cmp_step.py` | 自动识别平移/旋转/镜像，报"被比件独有面" |
| STEP 特征核销 | `chk_cover.py` / `cnc cover` | 枚举客户 STEP 全部面特征分组，逐项对 `spec.cover` 核销；未登记/签名不存在/工步不存在即停 |
| 回归基线 | `selftest.py` | C06 结构/体积/块数/刀序 + 阶梯件 Z-7 + 人工裁段 |

## spec 速查

```python
SPEC = Board(
    name="图号", title="零件名",
    L=40.0, W=23.0, T=15.0,
    corner=3.0,                       # 四角 C；图纸写 R 要先问清，R≠C
    # 阶梯件（可选）：凸台矩形 + 台阶面距底面高度
    step_z=8.0, boss=(0.0, 0.0, 12.0, 23.0), boss_corner=3.0,
    holes=[Hole(6.0, 11.5, 3.4, thread=8)],          # cx, cy, 半径, 螺纹规格
    slots=[Slot(26.0, 6.0, 6.5, 2.25)],              # cx, cy, 直边半长, 半径
    pockets=[Pocket(cx, cy, half, r, depth)],        # 必须配同心贯通槽
    side_holes=[
        SideHole('F', y=6.0, z=8.0, r=1.65, depth=8.1, thread=4.0, thread_depth=8.1),
        # L/R：y=零件 Y；F/B：y=零件 X（字段名沿用，注意）
    ],
    blank=(45.0, 28.0, 16.0), material="6061",
    deburr=0.5, same_tool=True,
    manual=("tap_m8", "side_tap"),    # 空 () = 全机加工
)
```

异形轮廓用 `profile=[('L',x,y),('A',...)…]`，必须逆时针；体积用解析式反算校验。

复合件（板类骨架覆盖不了）改用表驱动工序，不用 `holes/slots/pockets`：

```python
SPEC = Board(
    name="图号", title="零件名", L=46.0, W=84.5, T=24.0,
    mode="table", coord="G55", offset_via="macro",
    volume_ref=49067.95,                       # 客户 STEP 的 FreeCAD 复核体积（不是反算）
    blank=(50, 88, 26), material="PTFE+Cabon",
    conflicts=["图纸与 3D 的冲突/工艺取舍，自动进工单备注"],
    features=[dict(kind="hole", x=23, y=24.5, d=28, tag="Φ28 G7")],  # 孔位图
    jobs=[NCJob(
        prog="O0010", title="OP10 A 面朝上", setup="装夹说明", z0="Z0 说明",
        tag_en="OP10 A FACE UP", z0_en="Z0 = A FACE", offset=(2.5, 2.5),
        ops=[Op(key="drill14", tool=6, name="Φ14 贯通", s=2500, f=200,
                tag_en="D14 ZUAN TONG", cutter="Φ14 钻头", holder="BT40 钻夹头",
                time=1.2, note="备注", lines=["G0 X23. Y60.", "G99 G83 Z-24.2 R2. Q3. F200.", "G80"])],
    )],
    manual=(),      # 工步代号就是 op.key；攻丝若存在，默认写进 manual
)
```

`Op.lines` 按「源码形态」写（G54、Z0 为本工序顶面），不要写换刀/转速/G43/结束段；
段头 `[K:key]` 由 `gen_table` 生成。`tag_en`/`z0_en` 是纯 ASCII 的 NC 注释（中文写不进程序）。
`run_all` 对 table 模式强制 `--no-build --ref`；工单从 `jobs` 反读工步与刀排。

## 工步改人工：只改 spec

```python
manual=("tap_m5", "tap_m4", "side_tap")   # 常用：tap_mN / side_tap / edge_cham / seat_cham / ream
```

程序里该段整段去掉、留 `(=== REN GONG: KEY ... ===)`；加工单对应行加粗+淡橙底+`【人工】`；`chk_nc.audit_manual` 四条复核。加工单必须同步六处：刀号`手`、S/F/装刀长/刀补/避空`—`、夹持器`手用`、时间`手`且工时剔除、换刀链**从 NC 反读**、刀排改「本单不装」、汇总工序链加（人工）。只加粗不改这些，工单会和程序打架。

## 加工单

版式每件文案不同，`scripts/xlsx/` 提供两份可运行样例（前立板 014、惰轮板 006），复制改文案与工步表：

```bash
python3 scripts/xlsx/mk_xlsx_tmc006.py /tmp/out/程序加工单_xxx.xlsx
python3 scripts/cnc.py preview /tmp/out/程序加工单_xxx.xlsx --out /tmp/pv
```

硬约束：A4 横向 1 页宽；`print_area` 要容下插图；合并格 border 逐格写；图片 `OneCellAnchor` 必须给 `ext`；换刀链从 `^T(\d+)\s*M6` 反读。

## 自我迭代（每次交付后必做，不是可选项）

这个 skill 的价值不在代码量，在**同一个坑不踩第二次**。每次交付后按三步收尾，漏掉就等于白跑一件。

**1. 判性质**（决定改哪儿）

| 性质 | 动作 |
|---|---|
| 库缺陷：生成器 / CAM 逻辑 / 校验逻辑错 | 改 `scripts/`，**同时**补 `selftest.py` 断言；不许只手改成品 |
| spec 数据错：读图读错 | 只改 `scripts/specs/<件>.py`，重跑全链 |
| 图纸与 3D 冲突 | 按 3D 执行，工单备注报警，判定规则写进 `references/process-rules.md` |
| 工艺 / 工时 / 装夹口径变化（用户新规则） | 写进 `references/process-rules.md`，必要时加 spec 字段 |

**2. 固化**：改库必须带断言。`selftest.py` 是回归基线——没有断言，同样的错下次照样出。改完先 `cnc selftest`。

**3. 记账 → 升版 → 重打包**

```bash
python3 scripts/cnc.py log "台阶面深度换算反了" \
  --kind 库缺陷 --part TMC2400-A02-006 \
  --what "精铣台阶写 Z-8，标准单与客户 3D 都是 Z-7" \
  --why "step_z 语义是距底面，被当成距顶面深度用" \
  --fix "Board.step_drop = T - step_z；selftest 加 Z-7. 断言"

python3 scripts/cnc.py bump patch --note "修台阶面深度换算"   # 先跑 selftest，不过就拒绝升版
python3 scripts/cnc.py pack                                  # dist/cnc-fanuc-programmer-<ver>.zip
```

**硬规矩**

1. 成品（`.nc` / `.xlsx`）**不许手改**来“修好”问题——手改的下一件还会错。改 spec 或改库，重出。
2. `selftest` 未全过，`bump` 会拒绝执行；`--skip-check` 只允许在纯改文案时用。
3. `log` 不写 `--why` 等于没记：只有现象，下次照样复现（命令会当场警告）。
4. **开工先 `cnc doctor`**：看版本、迭代条数，以及是否与 `~/WorkBuddy/cnc_kit` 分叉；分叉先统一再干活。
5. 每 10 条用 `cnc lessons` 通读一次：重复的坑提炼成 `references/pitfalls.md` 的规则，再删掉重复条目。

**新件开工前**：`cnc lessons --grep 阶梯`（或 槽 / 端面 / 攻丝）先查同类件踩过的坑，比通读文档快。

## 目录

```
scripts/            全部可执行代码（spec/geom/mk_nc/chk_nc/views/run_all…）
scripts/specs/      新件模板与已交付样例
scripts/xlsx/       加工单生成器样例
references/         详细规范、工艺规则、踩坑清单、迭代日志、原始 README
VERSION             当前版本（cnc bump 维护）
CHANGELOG.md        变更记录（cnc bump 维护）
dist/               打包产物（cnc pack 生成）
bin/cnc             命令行启动器
install.sh          服务器独立部署
```

## 服务器独立部署

```bash
unzip cnc-fanuc-programmer.zip -d /opt
cd /opt/cnc-fanuc-programmer
bash install.sh                 # pip 装 openpyxl/Pillow，链接 ~/.local/bin/cnc
export CNC_FONT=/usr/share/fonts/.../NotoSansCJK-Regular.ttc   # 无中文字体时
export FREECAD_CMD=/usr/bin/freecadcmd                          # 可选，体积复核
cnc doctor
```

依赖只有 Python 3.8+、openpyxl、Pillow。FreeCAD 可选；未装时 `chk_step` 自算体积，遇到客户 STEP 朝向告警会提示不可采信。字体也可用 `CNC_FONT` 指定。

**升级 / 迭代同步**（服务器上已经跑着自己积累的 lessons，别被覆盖掉）：

```bash
cp dist/cnc-fanuc-programmer-<新版本>.zip /opt/
cd /opt && unzip -o cnc-fanuc-programmer-<新版本>.zip   # 覆盖代码
# references/lessons.md 若在服务器上新增过，先备份再合并：
#   cp references/lessons.md references/lessons.server.bak && 手工并入
cnc doctor && cnc selftest
```

## 已知限制（明确报错，不静默降级）

1. 仅板类件；盲沉窝、平底端面孔、非贯通顶面孔不支持。
2. `mk_step` 只支持等厚板；阶梯件必须给客户 STEP 并 `--no-build`。
3. NC 板类骨架只覆盖（面铣→台阶/沉窝→槽→钻→攻→倒角→落料→端面孔）；**结构不同的复合件走 `mode="table"` 工序表通道，不要给老骨架加 if、不要硬套模板**。轮廓刀路仍是工序级骨架，上机前须按客户 3D 复核，列进确认项。
   有**真实加工单步骤**时按它逐条排（references/process-rules.md 4.9）：大孔/断差优先一把 Φ12 粗+一把 Φ12 精铣（工步分开、刀号可共用），外形粗/精放最后；1×45° 由外形轮廓带出，倒角刀只倒未注 C0.5；Φ10 沉孔优先 Φ10 平刀插孔（无则 Φ6 螺旋插补 Φ10，末圈沿孔形平走一圈）；粗铣留 0.1、螺旋 1.0/圈、外形粗 3.0/层、精铣单圈/单层一把到底；倒角下刀点放孔中心空处，⑦ 倒角清单按客户 STEP 锥面枚举（别漏台阶内角，如 Φ20→Φ14 内角 C0.5）；外形深度看装夹（虎钳 Z-19.5 / 粘胶水 Z-23.8）。详见 references/process-rules.md 4.9~4.11。
4. 加工单生成器按件写文案；table 模式工步表/刀排从 `jobs` 反读，与程序同源；`xlsx_preview` 只负责检查。
5. 客户 STEP 自算体积遇朝向告警会偏（实例差 5%），一律以 FreeCAD/OpenCASCADE 复核值为准。

## 参考文件

- `references/process-rules.md`：图纸读表、侧孔四问、图纸/3D 冲突、人工六处联动、工时与连板口径。
- `references/spec-reference.md`：Board/Hole/Slot/Pocket/SideHole 全字段与校验规则。
- `references/work-order.md`：加工单版面、孔位表、首检、刀排、备注写法。
- `references/pitfalls.md`：STEP/体积/Excel/比对踩坑清单（**已提炼成规则的静态清单**）。
- `references/lessons.md`：按时间序的迭代日志（`cnc log` 追加，**交付后先读最近几条**）。
- `references/kit-readme.md`：工具链原始完整 README（最详细，冲突时以代码为准）。
