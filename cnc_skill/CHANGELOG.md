# 变更记录

规则：改代码或改工艺规则才升版，升版必须 `cnc bump`（会先跑 selftest）；只改文案可用 `--skip-check`。

## v0.3.9 · 2026-12-16

- 任意螺纹规格人工攻丝：spec.manual 支持 tap_mN/drill_mN/cham_mN（如 M3/M6），人工攻丝在 mk_nc 跳过丝锥刀库查询、只钻底孔并裁段留痕；spec 动态生成人工标签与依赖，chk_nc 审计同步；selftest 新增 M3/M6 人工攻丝回归（15 项基线）

## v0.3.8 · 2026-12-16

- 0E26604217 装夹定整面粘胶，外形 Z-23.5/-23.8 留 0.2，工单写明装夹/贴胶/深度/底板牺牲

## v0.3.7 · 2026-12-16

- OP10 按真实 9 步重排：Φ12 粗/精铣体系、外形粗精放末、插孔与外形深度口径；v0.3.7

## v0.3.6 · 2026-12-15

- 修正 0E26604217 悬臂板漏加工：OP10 补 Z-13 清面+外形落料，OP20 重写 Z-5 清面/岛轮廓与 U 槽 G41 贯通；selftest 加回归断言

## v0.3.5 · 2026-12-15

- 新增表驱动工序通道，支持复合支架件 0E26604217；selftest 扩到 14 项

## v0.3.4 · 2026-12-15

- 结束段用 M00、去掉 M01（用户定案）；废弃 spec.opt_stop；audit_frame 改为禁 M01 + 结束 5 行段数=换刀数；selftest 反例与块数基线同步；工单/README/process-rules/pitfalls/SKILL/spec-reference 口径联动

## v0.3.3 · 2026-12-15

- 刀段框架：M01 移到每把刀执行完之后；每把刀开始前 5 行/结束 5 行封闭段；换刀出厂改写 M06 Txx；模板 S5000 后补工艺转速覆盖；audit_frame/selftest/工单同步

## v0.3.2 · 2026-12-14

- 新增 spec.offset_via：macro 模式由 #524x 从 G54 推导目标坐标系（无 G52 模态），g52 保留老写法；_origin/_tail_offset/_post/audit_frame 双模式；selftest 第12项补 macro+g52 正反例；工单坐标系口径同步

## v0.3.1 · 2026-12-14

- 程序出厂语法修复：[K:] 段标记统一删除、注释嵌套括号压平、chk_nc.audit_syntax 审计（selftest 第 13 项）

## v0.3.0 · 2026-12-14

- 新增 spec.coord / spec.opt_stop：NC 坐标系号可按件换（G54~G59），每次换刀后出 M01 可选停止；chk_nc.audit_frame 逐支核对，selftest 第 12 项含反例

## v0.2.0 · 2026-12-14

- 加入自我迭代闭环：`cnc log` 记坑（强制写根因）、`cnc lessons` 回看、`cnc bump` 升版（selftest 不过拒绝）、`cnc pack` 重打包；`doctor` 增加版本、迭代条数、与 `~/WorkBuddy/cnc_kit` 的分叉对比。
- 新增 `references/lessons.md`、`VERSION`、`CHANGELOG.md`；SKILL.md 增加「自我迭代」强制流程。

## v0.1.0 · 2026-12-14

- 首次封装：全量工具链（spec/geom/mk_step/mk_nc/chk_step/chk_nc/views/run_all/xlsx_preview/cmp_step/selftest）+ 7 个 spec 样例 + 2 份加工单生成器样例。
- 统一 CLI `cnc`，`install.sh` 支持服务器独立部署；字体/FreeCAD 路径可用 `CNC_FONT` / `FREECAD_CMD` 覆盖。
- 内建回归：selftest 11 项（含阶梯件 Z-7、M8 攻丝人工）。
