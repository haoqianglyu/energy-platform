-- 自动化 A 期 R5b：给规则判定线程（automation 服务，库账号 newco_auto）的授权。只有 GRANT，可重复执行。
-- 读：设备和测点（含点表里的量程）、最近的读数、网关最近上报、规则和日历（99zzd 已给）。不给用户、凭证、配置下发这些表。
-- 写：开 / 重开 / 恢复告警。只给要写的列：确认、关闭、指派、屏蔽由接口和触发器管，它改不了；删不了告警。
--   告警的触发器（99zc 生命周期、99ze 通知入队）是 SECURITY DEFINER，不用另外授权。
-- 没有代码会用到，直到 AUTOMATION_RULES=1 且 automation 服务启动。反向 SQL：deploy/db/rollback/99zze-automation-eval.sql。
BEGIN;
GRANT SELECT ON point, model_profile, telemetry, ingest_batch TO newco_auto;
REVOKE INSERT, UPDATE ON alarm FROM newco_auto;   -- 先撤表级（连同各列）再按列授，重跑结果相同
GRANT INSERT (tenant_id, station_id, rule, subject, severity, title, descr, value, threshold, started_at, prev_alarm_id, module) ON alarm TO newco_auto;
GRANT UPDATE (ended_at, severity, title, descr, value, threshold, updated_at) ON alarm TO newco_auto;
GRANT USAGE ON SEQUENCE alarm_id_seq TO newco_auto;
COMMIT;
