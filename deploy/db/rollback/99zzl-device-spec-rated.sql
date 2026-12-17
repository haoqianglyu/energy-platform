-- 99zzl-device-spec-rated.sql 的反向 SQL。先关 MODEL_SPEC、回退代码并部署，再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzl-device-spec-rated.sql
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP TRIGGER IF EXISTS device_spec_rated ON device;
DROP FUNCTION IF EXISTS device_spec_rated();
ALTER TABLE device DROP COLUMN IF EXISTS spec_rated;
DELETE FROM schema_migrations WHERE filename = '99zzl-device-spec-rated.sql';
COMMIT;
