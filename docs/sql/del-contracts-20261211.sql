-- Delete contracts SIT20261207001 / SIT20261207002 (and the orders generated from them).
-- ASCII only on purpose: Chinese aliases break when the client charset is not utf8mb4.
-- Run order: section 1 (backup) -> section 2 (preview) -> section 3 or 4 (pick ONE).

-- ========== 1. backup (DDL auto-commits, keep it out of the transaction) ==========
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

-- ========== 2. preview (read only) ==========
SELECT 'contracts' AS item, COUNT(*) AS cnt FROM contracts
  WHERE id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT 'contract_items', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT 'orders_from_items', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL
UNION ALL
SELECT 'orders_shared_by_other_contract', COUNT(*) FROM contract_items ci
  WHERE ci.contract_id IN ('SIT20261207001','SIT20261207002') AND ci.order_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM contract_items o
                WHERE o.order_id = ci.order_id
                  AND o.contract_id NOT IN ('SIT20261207001','SIT20261207002'))
UNION ALL
SELECT 'work_order_items', COUNT(*) FROM work_order_items
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL)
UNION ALL
SELECT 'qc_inspections', COUNT(*) FROM qc_inspections
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL)
UNION ALL
SELECT 'rework_scrap_repair', (SELECT COUNT(*) FROM rework_orders WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
                            + (SELECT COUNT(*) FROM scrap_orders  WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
                            + (SELECT COUNT(*) FROM repair_orders WHERE order_id IN (SELECT order_id FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL))
UNION ALL
SELECT 'shipments', COUNT(*) FROM shipments
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT 'shipment_items', COUNT(*) FROM shipment_items
  WHERE order_id IN (SELECT order_id FROM contract_items
                     WHERE contract_id IN ('SIT20261207001','SIT20261207002') AND order_id IS NOT NULL);

-- order list with status: keep this output before deleting anything
SELECT o.id AS order_id, o.product, o.quantity, o.current_step,
       o.fulfilled_at, ci.seq AS contract_seq, ci.contract_id
FROM contract_items ci
JOIN orders o ON o.id = ci.order_id
WHERE ci.contract_id IN ('SIT20261207001','SIT20261207002')
ORDER BY ci.contract_id, ci.seq;

-- ========== 3. full cleanup: contracts + items + generated orders + downstream ==========
START TRANSACTION;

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

-- loss owners (polymorphic columns, no real FK): delete by disposition type first
DELETE d FROM disposition_owners d
JOIN rework_orders r ON d.disposition_type = 'rework' AND d.disposition_id = r.id
WHERE r.order_id IN (SELECT order_id FROM tmp_orders);
DELETE d FROM disposition_owners d
JOIN scrap_orders s ON d.disposition_type = 'scrap' AND d.disposition_id = s.id
WHERE s.order_id IN (SELECT order_id FROM tmp_orders);
DELETE d FROM disposition_owners d
JOIN repair_orders p ON d.disposition_type = 'repair' AND d.disposition_id = p.id
WHERE p.order_id IN (SELECT order_id FROM tmp_orders);

DELETE FROM rework_orders WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM scrap_orders  WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM repair_orders WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM qc_inspections WHERE order_id IN (SELECT order_id FROM tmp_orders);

-- one work_order can carry several orders: drop the order rows first,
-- only delete a work_order when nothing is left inside it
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

DELETE FROM order_programmers   WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM order_contributions WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM order_steps         WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM order_materials     WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM quality_results     WHERE order_id IN (SELECT order_id FROM tmp_orders);

DELETE FROM shipment_items WHERE order_id IN (SELECT order_id FROM tmp_orders);
DELETE FROM shipments      WHERE contract_id IN ('SIT20261207001','SIT20261207002');

-- items MUST go before orders: contract_items.order_id references orders.id
DELETE FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002');
DELETE FROM orders         WHERE id IN (SELECT order_id FROM tmp_orders);
DELETE FROM contracts      WHERE id IN ('SIT20261207001','SIT20261207002');

COMMIT;

-- ========== 4. verify: all counts should be 0 ==========
SELECT 'contracts' AS item, COUNT(*) AS cnt FROM contracts
  WHERE id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT 'contract_items', COUNT(*) FROM contract_items
  WHERE contract_id IN ('SIT20261207001','SIT20261207002')
UNION ALL
SELECT 'orders', COUNT(*) FROM orders
  WHERE id IN (SELECT id FROM bak_orders_20261211)
UNION ALL
SELECT 'work_orders', COUNT(*) FROM work_orders
  WHERE id IN (SELECT id FROM bak_work_orders_20261211);

-- ========== 4b. ALTERNATIVE: delete contracts only, keep orders (do NOT run together with 3) ==========
-- START TRANSACTION;
-- DELETE FROM contract_items WHERE contract_id IN ('SIT20261207001','SIT20261207002');
-- DELETE FROM contracts      WHERE id IN ('SIT20261207001','SIT20261207002');
-- COMMIT;

-- ========== 5. rollback (if ever needed, keep this order) ==========
-- INSERT INTO contracts      SELECT * FROM bak_contracts_20261211;
-- INSERT INTO contract_items SELECT * FROM bak_contract_items_20261211;
-- INSERT INTO orders         SELECT * FROM bak_orders_20261211;
-- INSERT INTO work_orders    SELECT * FROM bak_work_orders_20261211;

-- ========== 6. drop backups later ==========
-- DROP TABLE bak_contracts_20261211, bak_contract_items_20261211,
--            bak_orders_20261211, bak_work_orders_20261211;
