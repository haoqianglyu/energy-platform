-- 99zzp-late-data.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzp-late-data.sql
-- 已经重算好的聚合是对的，留着。旧代码配新库照常跑，所以不是必须执行的；只想停掉重算，把三条作业 alter_job(…, scheduled => false) 就行。
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT delete_job(job_id) FROM timescaledb_information.jobs
WHERE proc_name = 'policy_refresh_continuous_aggregate' AND hypertable_name IN ('telemetry_1m', 'telemetry_1h', 'telemetry_1d')
  AND (config->>'start_offset')::interval = INTERVAL '10 days' AND (config->>'end_offset')::interval = INTERVAL '3 days';
DROP TABLE IF EXISTS diag_late_hour;
DELETE FROM schema_migrations WHERE filename = '99zzp-late-data.sql';
COMMIT;
