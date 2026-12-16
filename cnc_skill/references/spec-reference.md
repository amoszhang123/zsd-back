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

其中 `tap_mN`/`drill_mN`/`cham_mN` 支持任意螺纹规格（N 按图纸，如 M3 写 `tap_m3`、M6 写 `tap_m6`）；人工攻丝不查丝锥刀库，程序只钻底孔、整段攻丝裁成 `REN GONG` 留痕。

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
| `Op.s` / `f` | 工艺转速与进给；`S5000 M03` 模板后由 `s` 覆盖生效 |
| `Op.time` | 程控切削用时 min；没有依据不许填，装夹/毛刺/首检一律不计 |
| `Op.lines` | NC 正文，**源码形态**：坐标系按 G54 写、Z0 为本工序顶面；不要写换刀/转速/G43/结束段，段头 `[K:key]` 由 `gen_table` 生成 |
| `Op.tag_en` | 段头注释（纯 ASCII） |

生成链：`mk_nc.gen_table` 把 `jobs` 拼成源码 NC → `_strip_manual` → `_post`
（坐标系换号、段标记清除、注释压平、`_tool_frame` 刀段框架）。
复合件与板类件共用同一套出厂规则，不复制第二套。
