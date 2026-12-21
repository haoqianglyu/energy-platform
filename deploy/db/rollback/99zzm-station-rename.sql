-- 99zzm-station-rename.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先关开关 ADMIN_STATION_ADDRESS_EDIT（或回退代码）并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzm-station-rename.sql
-- 不是必须执行：没有代码写这两列时，多出的权限不影响。已经改过的名称不会改回去（旧名在操作日志 station.rename 里）。
BEGIN;
REVOKE UPDATE (name) ON station FROM newco_api;
REVOKE UPDATE (name) ON org_unit FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zzm-station-rename.sql';
COMMIT;
