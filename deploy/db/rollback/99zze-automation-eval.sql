-- 99zze-automation-eval.sql 的反向 SQL：收回判定线程的授权。不动数据。
-- 用法：先设 AUTOMATION_RULES=0 并停掉 automation 服务，回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zze-automation-eval.sql
-- 还开着的规则告警（ur_）会留着：要一起恢复就接着执行 99zzd 的反向 SQL，它会恢复。
BEGIN;
REVOKE SELECT ON point, model_profile, telemetry, ingest_batch FROM newco_auto;
REVOKE INSERT, UPDATE ON alarm FROM newco_auto;
REVOKE USAGE ON SEQUENCE alarm_id_seq FROM newco_auto;
DELETE FROM schema_migrations WHERE filename = '99zze-automation-eval.sql';
COMMIT;
