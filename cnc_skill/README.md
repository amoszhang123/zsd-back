# cnc-fanuc-programmer

板类铝件 CNC 编程工具链：**图纸/spec → FANUC 程序 + 程序加工单 + 孔位图**。可独立部署在服务器上，不需要 WorkBuddy、CAD 或 Office。

当前版本见 `VERSION`（`cnc doctor` 首行显示）。版本由 `cnc bump` 维护，改库不过 `selftest` 不许升版。

## 能做什么

- 等厚板 / 异形轮廓 / 单侧阶梯凸台 / 24 件连板（6×4 一次装夹）
- 四角 C 倒角、顶面沉窝、贯通长槽、顶面圆孔/螺纹孔、端面 L/R/F/B 孔
- FANUC 三轴程序：面铣、台阶、沉窝、槽、G83 钻、G84/M29 刚性攻丝、G41/G42 刀补、G52 偏置、落料
- 程序检查：圆弧 I/J 闭合、刀补闭合、H/T 一致、行程、转速进给
- 加工单：工步表、孔位表、首检、换刀链、24 工位刀排、备注
- 孔位图：两视图 + 坐标链 + 图例，内建排版断言
- 工步改人工：改 spec 一处，程序/工单/终检自动对齐
- 几何比对：两个 STEP 自动识别平移/旋转/镜像
- 体积反算：解析式 + FreeCAD/OpenCASCADE（可选）复核

## 安装（服务器）

```bash
unzip cnc-fanuc-programmer.zip -d /opt
cd /opt/cnc-fanuc-programmer
bash install.sh
export PATH="$HOME/.local/bin:$PATH"
cnc doctor
```

依赖：Python 3.8+、openpyxl、Pillow。可选：FreeCAD（体积复核）、中文字体（`CNC_FONT` 指定）。

## 用法

```bash
cd /opt/cnc-fanuc-programmer
cnc new tmc2400_006
# 编辑 scripts/specs/tmc2400_006.py
cnc run scripts/specs/tmc2400_006.py /tmp/out --ref 客户件.step
cnc selftest
```

加工单按件写：复制 `scripts/xlsx/mk_xlsx_tmc006.py` 改工步表和文案，然后

```bash
python3 scripts/xlsx/mk_xlsx_xxx.py /tmp/out/程序加工单_xxx.xlsx
cnc preview /tmp/out/程序加工单_xxx.xlsx --out /tmp/pv
```

## 输出

- `O*.nc`（FANUC，ASCII）
- `img_views.png`
- `程序加工单_*.xlsx`（单独生成）

不输出自建 STEP；客户 STEP 只作几何基准。

## 规则要点

- 图纸先读成表，再写 spec；只读当次指定文件。
- 图纸与 3D 冲突以 3D 为准，工单必须报警。
- 阶梯件 `step_z` 是距底面高度，顶面深度用 `T-step_z`。
- 攻丝默认人工；改人工只改 `manual`，不手改 NC/工单。
- 坐标系号走 `coord`（默认 G54）；每把刀结束段统一 M00（无 M01）；连板走 `mode="panel"` + `offset_via="direct"`，都不手改 NC。
- 切削用时只计程控切削；装夹/毛刺/首检/手攻不计。
- 连板按单件尺寸 + 件数综合判断，不默认单件。

详细规则见 `references/process-rules.md`，字段见 `references/spec-reference.md`，踩坑见 `references/pitfalls.md`。

## 命令

```bash
cnc run SPEC OUT [--ref STEP] [--keep-step] [--no-build]
cnc new NAME
cnc step SPEC OUT
cnc nc SPEC OUT
cnc check-step FILE.step [--spec SPEC]
cnc check-nc OUT --spec SPEC
cnc views SPEC OUT
cnc preview FILE.xlsx [--out DIR]
cnc cmp REF.step CAND.step [--dev --diag]
cnc selftest
cnc doctor

# 自我迭代
cnc log "标题" --what 现象 --why 根因 --fix 固化 [--part 件号] [--kind 类别]
cnc lessons [--limit N] [--grep 关键词]
cnc bump [patch|minor|major] [--note 说明] [--skip-check]
cnc pack [--dest 目录]
```

## 自我迭代（这是它不容易退化的原因）

每交付一件，如果出过问题，收尾三步：

```bash
cnc log "台阶面深度换算反了" --kind 库缺陷 --part TMC2400-A02-006 \
  --what "精铣台阶写 Z-8，标准单与 3D 都是 Z-7" \
  --why "step_z 语义是距底面，被当成距顶面深度用" \
  --fix "Board.step_drop = T - step_z；selftest 加 Z-7. 断言"
cnc bump patch --note "修台阶面深度换算"   # 先跑 selftest，不通过就拒绝升版
cnc pack                                  # dist/<name>-<ver>.zip，解压即用
```

- `references/lessons.md`：按时间序的迭代日志，`--why` 不填会当场警告（只记现象等于没记）。
- `references/pitfalls.md`：把重复出现的坑提炼成规则后放这里，可删日志里的重复条目。
- `selftest.py`：改库必须加断言，否则 `bump` 会拦下你。
- `cnc doctor` 会对比 `~/WorkBuddy/cnc_kit`：两套拷贝分叉时直接点名哪些文件不一致。

## 限制

仅板类件；不支持盲沉窝、平底端面孔、非贯通顶面孔、曲面/斜面。`mk_step` 只支持等厚板，阶梯件必须给客户 STEP 并 `--no-build`。加工单版式按件改，生成器不通用。
