-- 回滚 99zzr：先把代码退回不读 gateway_live 的版本再执行（api 和 automation 都读这个视图，先删会报错；automation 不在默认部署清单里，要单独退）。登记过的周期会丢，需要的先导出：
--   SELECT id, low_freq_period_s FROM gateway WHERE low_freq_period_s IS NOT NULL;
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP VIEW IF EXISTS gateway_live;
ALTER TABLE gateway DROP COLUMN IF EXISTS low_freq_period_s;
DELETE FROM schema_migrations WHERE filename = '99zzr-low-freq-gateway.sql';
COMMIT;
