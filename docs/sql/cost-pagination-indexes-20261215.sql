-- 成本支出分页改造（P0）配套索引。
--
-- 为什么必须手工执行：生产部署是 deploy.sh = git pull + 重建镜像，没有迁移环节；
-- ensure_schema() 只会给已存在的表补「列」，create_all 不会给已存在的表加索引。
-- 这些索引不是功能正确性的前提，缺了也能跑，只是大数据量下筛选/分组/统计会退成全表扫描。
--
-- 执行方式（在服务器 MySQL 里，库名按实际 .env 的 DB_NAME）：
--   docker compose exec -T db mysql -uroot -p<密码> <库名> < /opt/zsd-back/docs/sql/cost-pagination-indexes-20261215.sql
-- 或在 mysql 客户端里逐条执行。重复执行会报 "Duplicate key name"，忽略即可（幂等靠人工确认）。
--
-- MySQL 5.7 不支持降序索引（DESC 会被忽略或报错），去掉三个 DESC 即可，
-- InnoDB 的 B+ 树可以反向扫描，效果一样。

-- 分组/游标分页的主索引：(purchase_date, id) 做倒序 keyset 续页
ALTER TABLE cost_records ADD INDEX idx_cost_scope_date (is_test, purchase_date DESC, id DESC);

-- 按 batch_id 取组内明细、按批次算合计
ALTER TABLE cost_records ADD INDEX idx_cost_scope_batch (is_test, batch_id, purchase_date);

-- 正式票 EXISTS 子查询 / 发票批量装配
ALTER TABLE cost_invoices ADD INDEX idx_inv_scope_formal (is_test, is_formal, cost_id, batch_id);
