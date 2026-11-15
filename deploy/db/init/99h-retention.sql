-- 第 15 段：按客户（租户）的原始数据保留天数。可重复执行，只增不减。
-- 当前 telemetry 仍是全平台统一 90 天（10-schema.sql 的 add_retention_policy）；按客户清理任务上线后才读这一列。
ALTER TABLE tenant ADD COLUMN IF NOT EXISTS raw_retention_days integer NOT NULL DEFAULT 90;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tenant_raw_retention_days_check') THEN
        ALTER TABLE tenant ADD CONSTRAINT tenant_raw_retention_days_check CHECK (raw_retention_days >= 90);
    END IF;
END $$;
GRANT UPDATE (raw_retention_days) ON tenant TO newco_api;   -- 只有这一列；接口层限平台管理员

-- 关口 D（Fable）：网关状态页 / 侧栏离线角标按网关取最近上报，原来只有 (ts_recv) 索引，生产 86 万行 EXPLAIN 1.8 s。
-- CONCURRENTLY 不阻塞入库写入（本文件不在事务里）；IF NOT EXISTS 可重复执行。
CREATE INDEX CONCURRENTLY IF NOT EXISTS ingest_batch_gateway_recv_idx ON ingest_batch (gateway_id, ts_recv DESC);
