-- ============================================================================
-- 删除两笔合同：SIT20261207001 / SIT20261207002
-- 数据库：factory_erp（MySQL 8.0，容器 zsd-db）
-- 生成时间：2026-12-11
--
-- 执行方式（服务器上）：
--   docker exec -i zsd-db mysql -uroot -p'<密码>' factory_erp < 本文件.sql
--   或进 mysql 客户端后 source 本文件
--
-- 执行顺序：第 1 节（备份）→ 第 2 节（预览，看清数字）→ 第 3 节 **或** 第 4 节（二选一）
--
-- 为什么不能只删 contracts 一行：
--   contract_items.contract_id → contracts.id   （外键 RESTRICT，必须先删明细）
--   contract_items.order_id    → orders.id      （工单号挂在这张明细上，删明细前要先记下来）
--   工单下游还有：开工单明细、质检批次、返工/报废/维修单、损耗归属、出货明细
--   外键默认 RESTRICT，顺序错了会直接报 1451 停下，不会静默删错 —— 但仍要按顺序写
-- ============================================================================


-- ============================================================================
-- 1. 备份（把要删的行整行拷到 bak_ 表；出问题可以原样插回去）
--    建表是 DDL，会自动提交，必须放在事务之前
-- ============================================================================
CREATE TABLE IF NOT EXISTS bak_contracts_20261211      AS SELECT * FROM contracts      WHERE id IN ('SIT20261207001','SIT20261207002');
CREATE TABLE IF NOT EXISTS bak_contract_items_20261211 AS SELECT * FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002');

CREATE TABLE IF NOT EXISTS bak_orders_20261211 AS
SELECT o.* FROM orders o
WHERE o.id IN (SELECT order_id FROM contract_items
               WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL);

CREATE TABLE IF NOT EXISTS bak_work_orders_20261211 AS
SELECT w.* FROM work_orders w
WHERE w.id IN (SELECT i.work_order_id FROM work_order_items i
               WHERE i.order_id IN (SELECT order_id FROM contract_items
                                    WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL));


-- ============================================================================
-- 2. 预览：不改任何数据。数字跟你的预期对不上就别往下走
-- ============================================================================
SELECT '合同' AS 对象, COUNT(*) AS 行数 FROM contracts
  WHERE id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT '合同明细', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT '由明细生成的工单', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL
UNION ALL
SELECT '其中被其他合同也挂着的（不会删）', COUNT(*) FROM contract_items ci
  WHERE ci.contract_id IN ('SIT20261207001','SIT20261207002') AND ci.order_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM contract_items o
                WHERE o.order_id = ci.order_id
                  AND o.contract_id NOT IN ('SIT20261207001','SIT20261207002'))
UNION ALL
SELECT '开工单明细（work_order_items）', COUNT(*) FROM work_order_items
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL)
UNION ALL
SELECT '质检批次（qc_inspections）', COUNT(*) FROM qc_inspections
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL)
UNION ALL
SELECT '返工/报废/维修单', (SELECT COUNT(*) FROM rework_orders WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
                        + (SELECT COUNT(*) FROM scrap_orders  WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
                        + (SELECT COUNT(*) FROM repair_orders WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
UNION ALL
SELECT '出货单（shipments）', COUNT(*) FROM shipments
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT '出货明细（shipment_items）', COUNT(*) FROM shipment_items
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL);

-- 工单清单与状态：已经出货/完结的会显示时间，说明删的不只是“导错了”，先把这份清单留档
SELECT o.id AS 工单号, o.product AS 品名, o.quantity AS 数量, o.current_step AS 当前工序,
       o.fulfilled_at AS 全量出货时间, ci.seq AS 合同序号, ci.contract_id AS 合同号
FROM contract_items ci
JOIN orders o ON o.id = ci.order_id
WHERE ci.contract_id IN ('SIT20261207001','SIT20261207002')
ORDER BY ci.contract_id, ci.seq;


-- ============================================================================
-- 3. 完整清理（合同 + 明细 + 由它生成的工单及其全部下游）
--    适用：这两笔是导入错了 / 测试数据，线上不该留痕迹
--    ⚠️ 与第 4 节二选一，不要都执行
-- ============================================================================
START TRANSACTION;

-- 3.1 固定要删的工单号
--     注意那个 NOT EXISTS：一个工单号如果还被别的合同明细挂着（同一零件出现在两张合同里），
--     绝不能删 —— 删了等于把另一张合同的在制工单连同工序、质检一起清空
DROP TEMPORARY TABLE IF EXISTS tmp_orders;
CREATE TEMPORARY TABLE tmp_orders (order_id VARCHAR(20) PRIMARY KEY);
INSERT INTO tmp_orders
SELECT DISTINCT ci.order_id FROM contract_items ci
WHERE ci.contract_id IN ('SIT20261207001','SIT20261207002')
  AND ci.order_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM contract_items o
      WHERE o.order_id = ci.order_id
        AND o.contract_id NOT IN ('SIT20261207001','SIT20261207002')
  );

-- 3.2 损耗归属（多态外键：disposition_type + disposition_id，库层面没有真约束，只能手工按类型删）
DELETE d FROM disposition_owners d
JOIN rework_orders r ON d.disposition_type = 'rework' AND d.disposition_id = r.id
WHERE r.order_id IN (SELECT order_id FROM tmp_orders);
DELETE d FROM disposition_owners d
JOIN scrap_orders s ON d.disposition_type = 'scrap' AND d.disposition_id = s.id
WHERE s.order_id IN (SELECT order_id FROM tmp_orders);
DELETE d FROM disposition_owners d
JOIN repair_orders p ON d.disposition_type = 'repair' AND d.disposition_id = p.id
WHERE p.order_id IN (SELECT order_id FROM tmp_orders);

-- 3.3 返工 / 报废 / 维修单
DELETE FROM rework_orders WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM scrap_orders  WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM repair_orders WHERE order_id IN (SELECT order_id FROM tmp_orders);

-- 3.4 质检批次
DELETE FROM qc_inspections WHERE order_id IN (SELECT order_id FROM tmp_orders);

-- 3.5 开工单：一张开工单可以同时带多个工单，所以不能整张删
--     先记住涉及到的开工单 → 只摘掉这几张工单的明细 → 明细空了（说明原本只服务这几张）才删开工单
DROP TEMPORARY TABLE IF EXISTS tmp_wo;
CREATE TEMPORARY TABLE tmp_wo (id INT PRIMARY KEY);
INSERT INTO tmp_wo
SELECT DISTINCT i.work_order_id FROM work_order_items i
WHERE i.order_id IN (SELECT order_id FROM tmp_orders);

DELETE FROM work_order_items WHERE order_id IN (SELECT order_id FROM tmp_orders);

DELETE e FROM work_order_employees e
JOIN tmp_wo t ON e.work_order_id = t.id
WHERE NOT EXISTS (SELECT 1 FROM work_order_items i WHERE i.work_order_id = t.id);

DELETE w FROM work_orders w
JOIN tmp_wo t ON w.id = t.id
WHERE NOT EXISTS (SELECT 1 FROM work_order_items i WHERE i.work_order_id = w.id);

-- 3.6 编程 / 工时归集
DELETE FROM order_programmers   WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM order_contributions WHERE order_id IN (SELECT order_id FROM tmp_orders);

-- 3.7 工单的工序 / 备料 / 旧质检结果
DELETE FROM order_steps     WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM order_materials WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM quality_results WHERE order_id IN (SELECT order_id FROM tmp_orders);

-- 3.8 出货明细 → 出货单（只删挂在这两张合同上的出货单）
DELETE FROM shipment_items WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM shipments      WHERE contract_id IN ('SIT20261207001','SIT20261207002');

-- 3.9 合同明细（必须在删工单之前：contract_items.order_id 外键指着 orders.id）
DELETE FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002');

-- 3.10 工单本体（工单号已固定在 tmp_orders，不再依赖明细）
DELETE FROM orders WHERE id IN (SELECT order_id FROM tmp_orders);

-- 3.11 合同
DELETE FROM contracts WHERE id IN ('SIT20261207001','SIT20261207002');

COMMIT;


-- ============================================================================
-- 4. 备选：只删合同、保留工单
--    适用：合同本身是错的（客户/单号/价格不对），但车间已经照着工单在做了
--    ⚠️ 与第 3 节二选一，不要都执行
--
--    工单的「合同号」是从 contract_items 关联出来的，明细一删，工单仍留在接单管理里，
--    合同号显示「—」，可以之后再挂到正确的合同明细上。
-- ============================================================================
-- START TRANSACTION;
-- DELETE FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002');
-- DELETE FROM contracts      WHERE id IN ('SIT20261207001','SIT20261207002');
-- COMMIT;


-- ============================================================================
-- 5. 验证（删完再跑，应该全是 0）
-- ============================================================================
SELECT '合同' AS 对象, COUNT(*) AS 剩余 FROM contracts
  WHERE id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT '合同明细', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT '工单', COUNT(*) FROM orders
  WHERE id IN (SELECT id FROM bak_orders_20261211)
UNION ALL
SELECT '开工单', COUNT(*) FROM work_orders
  WHERE id IN (SELECT id FROM bak_work_orders_20261211);


-- ============================================================================
-- 6. 回滚（真需要时再执行；注意顺序与外键一致）
-- ============================================================================
-- INSERT INTO contracts      SELECT * FROM bak_contracts_20261211;
-- INSERT INTO contract_items SELECT * FROM bak_contract_items_20261211;
-- INSERT INTO orders         SELECT * FROM bak_orders_20261211;
-- INSERT INTO work_orders    SELECT * FROM bak_work_orders_20261211;
-- 下游表（开工明细、质检批次、不良单等）如要一并恢复，需按同样方式提前备份。


-- ============================================================================
-- 7. 清理备份表（确认线上没问题、且不想留档时再执行）
-- ============================================================================
-- DROP TABLE bak_contracts_20261211, bak_contract_items_20261211,
--            bak_orders_20261211, bak_work_orders_20261211;
