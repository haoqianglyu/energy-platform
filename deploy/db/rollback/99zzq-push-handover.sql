-- 99zzq-push-handover.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。先回退代码并部署，再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzq-push-handover.sql
BEGIN;
SET LOCAL lock_timeout = '5s';
REVOKE UPDATE (clear_pending) ON gateway_config_push FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zzq-push-handover.sql';
COMMIT;
