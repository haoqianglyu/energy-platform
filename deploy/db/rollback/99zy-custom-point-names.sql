-- 99zy-custom-point-names.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zy-custom-point-names.sql
-- 不是必须执行：旧代码不写这两列，多出的权限不影响。
BEGIN;
REVOKE UPDATE (name, unit) ON point FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zy-custom-point-names.sql';
COMMIT;
