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
