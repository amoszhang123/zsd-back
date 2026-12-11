-- Full cleanup v3: delete contracts HTSIT20261207001 / HTSIT20261207002
-- with their items, the orders generated from them, and everything downstream.
--
-- v2 failed with ERROR 1137 (Can't reopen table): MySQL forbids referencing the
-- same TEMPORARY table twice inside one statement, and the preview UNION hit it.
-- v3 uses ordinary staging tables (re-openable), dropped at the very end.
--
-- Pure ASCII.

-- ---------- 0. stage the target contracts + orders (read only) ----------
DROP TABLE IF EXISTS stg_contracts_20261211, stg_orders_20261211,
                     stg_wo_20261211, stg_disp_20261211;

CREATE TABLE stg_contracts_20261211 (id VARCHAR(40) PRIMARY KEY);
INSERT INTO stg_contracts_20261211
SELECT id FROM contracts
WHERE id IN ('HTSIT20261207001','HTSIT20261207002')
   OR purchase_no IN ('SIT20261207001','SIT20261207002');

SELECT 'contracts' AS item, COUNT(*) AS cnt FROM stg_contracts_20261211;

-- contracts, items, and orders that will be removed
SELECT c.id AS contract_id, c.purchase_no, c.party_a, c.total_amount, c.signed_at
FROM contracts c
WHERE c.id IN (SELECT id FROM stg_contracts_20261211);

SELECT contract_id, COUNT(*) AS items, COUNT(order_id) AS linked_orders
FROM contract_items
WHERE contract_id IN (SELECT id FROM stg_contracts_20261211)
GROUP BY contract_id;

CREATE TABLE stg_orders_20261211 (order_id VARCHAR(20) PRIMARY KEY);
INSERT INTO stg_orders_20261211
SELECT o.id FROM orders o
WHERE (   o.id IN (SELECT ci.order_id FROM contract_items ci
                   WHERE ci.contract_id IN (SELECT id FROM stg_contracts_20261211)
                     AND ci.order_id IS NOT NULL)
       OR o.order_no IN ('SIT20261207001','SIT20261207002') )
  AND NOT EXISTS (
      SELECT 1 FROM contract_items x
      WHERE x.order_id = o.id
        AND x.contract_id NOT IN (SELECT id FROM stg_contracts_20261211)
  );

SELECT 'orders' AS item, COUNT(*) AS cnt FROM stg_orders_20261211;
SELECT o.id, o.order_no, o.product, o.quantity, o.current_step, o.fulfilled_at
FROM orders o WHERE o.id IN (SELECT order_id FROM stg_orders_20261211);

CREATE TABLE stg_wo_20261211 (id INT PRIMARY KEY);
INSERT INTO stg_wo_20261211
SELECT DISTINCT i.work_order_id FROM work_order_items i
WHERE i.order_id IN (SELECT order_id FROM stg_orders_20261211);

SELECT 'work_orders' AS item, COUNT(*) AS cnt FROM stg_wo_20261211;

-- ---------- 1. backup ----------
DROP TABLE IF EXISTS bak_contracts_20261211c, bak_contract_items_20261211c,
                     bak_orders_20261211c, bak_work_orders_20261211c;

CREATE TABLE bak_contracts_20261211c      AS SELECT * FROM contracts      WHERE id IN (SELECT id FROM stg_contracts_20261211);
CREATE TABLE bak_contract_items_20261211c AS SELECT * FROM contract_items WHERE contract_id IN (SELECT id FROM stg_contracts_20261211);
CREATE TABLE bak_orders_20261211c         AS SELECT * FROM orders         WHERE id IN (SELECT order_id FROM stg_orders_20261211);
CREATE TABLE bak_work_orders_20261211c    AS SELECT * FROM work_orders    WHERE id IN (SELECT id FROM stg_wo_20261211);

SELECT (SELECT COUNT(*) FROM bak_contracts_20261211c)      AS contracts,
       (SELECT COUNT(*) FROM bak_contract_items_20261211c) AS items,
       (SELECT COUNT(*) FROM bak_orders_20261211c)         AS orders,
       (SELECT COUNT(*) FROM bak_work_orders_20261211c)    AS work_orders;

-- ---------- 2. delete ----------
START TRANSACTION;

-- loss owners first (polymorphic pairs, no real FK)
DELETE d FROM disposition_owners d
JOIN rework_orders r ON d.disposition_type = 'rework' AND d.disposition_id = r.id
WHERE r.order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE d FROM disposition_owners d
JOIN scrap_orders s ON d.disposition_type = 'scrap' AND d.disposition_id = s.id
WHERE s.order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE d FROM disposition_owners d
JOIN repair_orders p ON d.disposition_type = 'repair' AND d.disposition_id = p.id
WHERE p.order_id IN (SELECT order_id FROM stg_orders_20261211);

DELETE FROM rework_orders WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM scrap_orders  WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM repair_orders WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM qc_inspections WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);

-- a work_order may carry several orders: strip our rows, then delete only the empty ones
DELETE FROM work_order_items WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);

DELETE e FROM work_order_employees e
JOIN stg_wo_20261211 t ON e.work_order_id = t.id
WHERE NOT EXISTS (SELECT 1 FROM work_order_items i WHERE i.work_order_id = t.id);

DELETE w FROM work_orders w
WHERE w.id IN (SELECT id FROM stg_wo_20261211)
  AND NOT EXISTS (SELECT 1 FROM work_order_items i WHERE i.work_order_id = w.id);

DELETE FROM order_programmers   WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM order_contributions WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM order_steps         WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM order_materials     WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM quality_results     WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);

DELETE FROM shipment_items WHERE order_id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM shipments      WHERE contract_id IN (SELECT id FROM stg_contracts_20261211);

-- items before orders: contract_items.order_id references orders.id
DELETE FROM contract_items WHERE contract_id IN (SELECT id FROM stg_contracts_20261211);
DELETE FROM orders         WHERE id IN (SELECT order_id FROM stg_orders_20261211);
DELETE FROM contracts      WHERE id IN (SELECT id FROM stg_contracts_20261211);

COMMIT;

-- ---------- 3. verify: every count must be 0 ----------
SELECT 'contracts' AS item, COUNT(*) AS cnt FROM contracts
  WHERE id IN ('HTSIT20261207001','HTSIT20261207002')
UNION ALL
SELECT 'contract_items', COUNT(*) FROM contract_items
  WHERE contract_id IN ('HTSIT20261207001','HTSIT20261207002')
UNION ALL
SELECT 'orders', COUNT(*) FROM orders
  WHERE id IN (SELECT id FROM bak_orders_20261211c)
UNION ALL
SELECT 'work_orders', COUNT(*) FROM work_orders
  WHERE id IN (SELECT id FROM bak_work_orders_20261211c);

-- ---------- 4. drop staging tables (backups are kept) ----------
DROP TABLE IF EXISTS stg_contracts_20261211, stg_orders_20261211, stg_wo_20261211;

-- ---------- 5. rollback (only if needed; keep this order) ----------
-- INSERT INTO contracts      SELECT * FROM bak_contracts_20261211c;
-- INSERT INTO contract_items SELECT * FROM bak_contract_items_20261211c;
-- INSERT INTO orders         SELECT * FROM bak_orders_20261211c;
-- INSERT INTO work_orders    SELECT * FROM bak_work_orders_20261211c;

-- ---------- 6. clean up bak tables from the earlier no-op runs ----------
-- DROP TABLE bak_contracts_20261211, bak_contract_items_20261211,
--            bak_orders_20261211, bak_work_orders_20261211,
--            bak_contracts_20261211b, bak_contract_items_20261211b,
--            bak_orders_20261211b, bak_work_orders_20261211b;
