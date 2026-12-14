-- 99zza-station-address.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先关开关 ADMIN_STATION_ADDRESS_EDIT（或回退代码）并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zza-station-address.sql
-- 不是必须执行：开关关着时没有代码写这两列，多出的权限不影响。
BEGIN;
REVOKE UPDATE (address, city_code) ON station FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zza-station-address.sql';
COMMIT;
