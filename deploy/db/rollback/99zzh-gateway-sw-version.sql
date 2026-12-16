-- 99zzh-gateway-sw-version.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署（configd 和 api 都不再读写 sw_version），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzh-gateway-sw-version.sql
-- 丢掉的只有网关自报的程序版本，网关重新上线或 configd 重连时会再报一次，不用备份。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway_config_state DROP COLUMN IF EXISTS sw_version;
DELETE FROM schema_migrations WHERE filename = '99zzh-gateway-sw-version.sql';
COMMIT;
