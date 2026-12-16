-- 99zzk-ota-resume.sql 的反向 SQL。先回退代码并部署（SERVICES 要带 configd），再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzk-ota-resume.sql
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway_rollout DROP COLUMN IF EXISTS resumed_at;
DELETE FROM schema_migrations WHERE filename = '99zzk-ota-resume.sql';
COMMIT;
