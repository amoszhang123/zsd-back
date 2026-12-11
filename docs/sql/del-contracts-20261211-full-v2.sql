-- Full cleanup (v2): delete the contracts whose purchase_no is SIT20261207001 / SIT20261207002
-- with their items, the orders generated from them, and everything downstream.
--
-- WHY v2: contracts.id is NOT the purchase number. import_contract() writes
--   contract_id = 'HT' + purchase_no   ->  HTSIT20261207001
-- v1 matched contracts.id against the raw purchase number and deleted nothing.
-- This version resolves the id from purchase_no first, so it cannot miss.
--
-- Pure ASCII (safe to paste into any mysql client).

-- ---------- 0. resolve target contracts (read only, check the counts first) ----------
DROP TEMPORARY TABLE IF EXISTS tmp_contracts;
CREATE TEMPORARY TABLE tmp_contracts (id VARCHAR(40) PRIMARY KEY);

INSERT INTO tmp_contracts
SELECT id FROM contracts
WHERE purchase_no IN ('SIT20261207001','SIT20261207002')
   OR id IN ('HTSIT20261207001','HTSIT20261207002');

SELECT * FROM tmp_contracts;

SELECT 'contracts' AS item, COUNT(*) AS cnt FROM tmp_contracts
UNION ALL
SELECT 'contract_items', COUNT(*) FROM contract_items
  WHERE contract_id IN (SELECT id FROM tmp_contracts)
UNION ALL
SELECT 'orders_from_items', COUNT(*) FROM contract_items
  WHERE contract_id IN (SELECT id FROM tmp_contracts) AND order_id IS NOT NULL
UNION ALL
SELECT 'orders_by_order_no', COUNT(*) FROM orders
  WHERE order_no IN ('SIT20261207001','SIT20261207002');

-- take a look before deleting
SELECT c.id AS contract_id, c.purchase_no, c.party_a, c.total_amount,
       COUNT(ci.id) AS items, COUNT(ci.order_id) AS linked_orders
FROM contracts c
LEFT JOIN contract_items ci ON ci.contract_id = c.id
WHERE c.id IN (SELECT id FROM tmp_contracts)
GROUP BY c.id, c.purchase_no, c.party_a, c.total_amount;

-- ---------- 1. backup (DDL auto-commits: keep outside the transaction) ----------
DROP TABLE IF EXISTS bak_contracts_20261211b, bak_contract_items_20261211b,
                     bak_orders_20261211b, bak_work_orders_20261211b;

CREATE TABLE bak_contracts_20261211b      AS SELECT * FROM contracts      WHERE id IN (SELECT id FROM tmp_contracts);
CREATE TABLE bak_contract_items_20261211b AS SELECT * FROM contract_items WHERE contract_id IN (SELECT id FROM tmp_contracts);

-- orders: linked through contract_items, or carrying the same order_no
DROP TEMPORARY TABLE IF EXISTS tmp_orders;
CREATE TEMPORARY TABLE tmp_orders (order_id VARCHAR(20) PRIMARY KEY);

INSERT INTO tmp_orders
SELECT o.id FROM orders o
WHERE (   o.id IN (SELECT ci.order_id FROM contract_items ci
                   WHERE ci.contract_id IN (SELECT id FROM tmp_contracts) AND ci.order_id IS NOT NULL)
       OR o.order_no IN ('SIT20261207001','SIT20261207002') )
  AND NOT EXISTS (
      SELECT 1 FROM contract_items x
      WHERE x.order_id = o.id
        AND x.contract_id NOT IN (SELECT id FROM tmp_contracts)
  );

SELECT order_id FROM tmp_orders;

CREATE TABLE bak_orders_20261211b AS SELECT o.* FROM orders o WHERE o.id IN (SELECT order_id FROM tmp_orders);

CREATE TABLE bak_work_orders_20261211b AS
SELECT w.* FROM work_orders w
WHERE w.id IN (SELECT i.work_order_id FROM work_order_items i
               WHERE i.order_id IN (SELECT order_id FROM tmp_orders));

-- ---------- 2. delete ----------
START TRANSACTION;

-- loss owners first (polymorphic pairs, no real FK)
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

-- a work_order may carry several orders: strip our rows, then delete only the empty ones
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
DELETE FROM shipments      WHERE contract_id IN (SELECT id FROM tmp_contracts);

-- items before orders: contract_items.order_id references orders.id
DELETE FROM contract_items WHERE contract_id IN (SELECT id FROM tmp_contracts);
DELETE FROM orders         WHERE id IN (SELECT order_id FROM tmp_orders);
DELETE FROM contracts      WHERE id IN (SELECT id FROM tmp_contracts);

COMMIT;

-- ---------- 3. verify: every count must be 0 ----------
SELECT 'contracts' AS item, COUNT(*) AS cnt FROM contracts
  WHERE purchase_no IN ('SIT20261207001','SIT20261207002')
     OR id IN ('HTSIT20261207001','HTSIT20261207002')
UNION ALL
SELECT 'contract_items', COUNT(*) FROM contract_items
  WHERE contract_id IN ('HTSIT20261207001','HTSIT20261207002')
UNION ALL
SELECT 'orders', COUNT(*) FROM orders
  WHERE id IN (SELECT id FROM bak_orders_20261211b)
UNION ALL
SELECT 'work_orders', COUNT(*) FROM work_orders
  WHERE id IN (SELECT id FROM bak_work_orders_20261211b);

-- what was actually deleted (sanity check)
SELECT (SELECT COUNT(*) FROM bak_contracts_20261211b)      AS contracts,
       (SELECT COUNT(*) FROM bak_contract_items_20261211b) AS items,
       (SELECT COUNT(*) FROM bak_orders_20261211b)         AS orders,
       (SELECT COUNT(*) FROM bak_work_orders_20261211b)    AS work_orders;

-- ---------- 4. rollback (only if needed; keep this order) ----------
-- INSERT INTO contracts      SELECT * FROM bak_contracts_20261211b;
-- INSERT INTO contract_items SELECT * FROM bak_contract_items_20261211b;
-- INSERT INTO orders         SELECT * FROM bak_orders_20261211b;
-- INSERT INTO work_orders    SELECT * FROM bak_work_orders_20261211b;

-- ---------- 5. drop the empty bak_ tables from the v1 (no-op) run ----------
-- DROP TABLE bak_contracts_20261211, bak_contract_items_20261211,
--            bak_orders_20261211, bak_work_orders_20261211;
