-- 99zzh-gateway-sw-version.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，SERVICES 里要带 configd（缺省不含）：configd、api 都不再读写 sw_version 之后再执行，
-- 否则还在跑的新 configd 写库报错、反复退出，配置下发会停
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzh-gateway-sw-version.sql
-- 丢掉的只有网关自报的程序版本，网关重新上线或 configd 重连时会再报一次，不用备份。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway_config_state DROP COLUMN IF EXISTS sw_version;
DELETE FROM schema_migrations WHERE filename = '99zzh-gateway-sw-version.sql';
COMMIT;
