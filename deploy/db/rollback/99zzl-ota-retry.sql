-- 99zzl-ota-retry.sql 的反向 SQL。先回退代码并部署（SERVICES 要带 api），再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzl-ota-retry.sql
BEGIN;
SET LOCAL lock_timeout = '5s';
REVOKE UPDATE (clear_pending) ON gateway_rollout_target FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zzl-ota-retry.sql';
COMMIT;
