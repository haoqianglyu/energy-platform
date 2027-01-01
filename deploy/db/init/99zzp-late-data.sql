-- 断网 3～7 天后补传的数据：聚合和诊断都要重算。
-- 网关缓存 7 天（newco/gateway.py buffer.max_age_days），原来三个聚合的刷新策略只回看 3 天：更早的样本进了 telemetry，
-- telemetry_1m / 1h / 1d 不再重算，电量和曲线一直少。
-- 1. 三个聚合各加一条「3～10 天」的刷新策略，和原来「3 天以内」的首尾相接。
--    10 天 = 缓存 7 天 + 传完要的时间 + 日聚合要整天落在窗口里（最多 1 天）+ 余量；远小于原始数据保留的 90 天，不会拿已删的原始数据去重算。
--    刷新只重算登记过「有改动」的时段，没有补传时几乎不花时间；一次只提交一小批（1 天聚合一天一批），不长时间占着。
--    不改原来三条：95 / 99i 重跑时（新环境第一次部署会全量跑）要能认出自己那条；把它放宽会报「refresh interval overlaps」而中断部署。
-- 2. 新表 diag_late_hour：ingest 收到迟到样本时，和样本同一个事务记下「哪个站、哪个小时」；诊断任务（newco/diag_task.py）重算后删掉。
-- 库账号：newco_ingest 查询、插入、更新；newco_api 查询、删除。
-- 幂等：IF NOT EXISTS / if_not_exists；拿不到锁由 scripts/migrate.sh 重试。建外键对 station 拿一次瞬间的锁（挡写不挡读）。
-- 反向 SQL：deploy/db/rollback/99zzp-late-data.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS diag_late_hour (
    station_id  bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    hour        timestamptz NOT NULL,                               -- 整点（UTC）
    marked_at   timestamptz NOT NULL DEFAULT clock_timestamp(),     -- 每来一批就更新：算的时候又来了新数据，就不删，下一轮再算
    PRIMARY KEY (station_id, hour)
);
COMMENT ON TABLE diag_late_hour IS '有迟到样本、诊断小时聚合要重算的小时：ingest 写，诊断任务算完删';
GRANT SELECT, INSERT, UPDATE ON diag_late_hour TO newco_ingest;
GRANT SELECT, DELETE ON diag_late_hour TO newco_api;

DO $$ BEGIN
  PERFORM add_continuous_aggregate_policy('telemetry_1m', start_offset => INTERVAL '10 days', end_offset => INTERVAL '3 days',
    schedule_interval => INTERVAL '10 minutes', if_not_exists => true);
  PERFORM add_continuous_aggregate_policy('telemetry_1h', start_offset => INTERVAL '10 days', end_offset => INTERVAL '3 days',
    schedule_interval => INTERVAL '30 minutes', if_not_exists => true);
  PERFORM add_continuous_aggregate_policy('telemetry_1d', start_offset => INTERVAL '10 days', end_offset => INTERVAL '3 days',
    schedule_interval => INTERVAL '3 hours', if_not_exists => true, buckets_per_batch => 1);
END $$;

COMMIT;
