-- 99zzi-gateway-ota.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先把 GATEWAY_OTA 关掉，回退代码并部署（SERVICES 要带 configd，缺省不含）；确认没有网关正在升级，再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzi-gateway-ota.sql
-- 会丢掉全部发布版本、升级任务和结果的记录（包文件在 otadata 卷里，不受影响）。要留着就先 pg_dump 这几张表。
-- 指令序号也没了：以后重建，网关会以「序号太旧」拒收第一条指令，平台按回执里的水位自动补上。
BEGIN;
SET LOCAL lock_timeout = '5s';
UPDATE alarm SET ended_at = now(), updated_at = now() WHERE rule = 'ota_failed' AND ended_at IS NULL;
DROP FUNCTION IF EXISTS raise_ota_alarm(bigint, text);
DROP FUNCTION IF EXISTS clear_ota_alarm(text);
DROP TABLE IF EXISTS gateway_ota_state, gateway_rollout_target, gateway_rollout, gateway_release_artifact, gateway_release;
ALTER TABLE gateway_config_state DROP COLUMN IF EXISTS sw_arch, DROP COLUMN IF EXISTS sw_python, DROP COLUMN IF EXISTS ota;
DELETE FROM schema_migrations WHERE filename IN ('99zzi-gateway-ota.sql', '99zzj-ota-alarm.sql', '99zzk-ota-resume.sql', '99zzl-ota-retry.sql');
COMMIT;
