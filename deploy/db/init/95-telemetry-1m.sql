-- 历史曲线用的 1 min 连续聚合（数据监控页，11-12）。大范围（> 2 h）一律查它，不拉原始数据：
--   ≤ 2 天 1 min；≤ 10 天在它上面再 time_bucket 成 15 min；更长 1 h（newco/monitor.py:pick_bucket）。
-- 幂等：新数据卷由 initdb 执行；已有数据卷由 scripts/migrate.sh 补跑。不能放进事务（refresh 不允许）。
CREATE MATERIALIZED VIEW IF NOT EXISTS telemetry_1m
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT point_id,
       time_bucket(INTERVAL '1 minute', time) AS bucket,
       avg(value) FILTER (WHERE quality = 'GOOD') AS avg,
       min(value) FILTER (WHERE quality = 'GOOD') AS min,
       max(value) FILTER (WHERE quality = 'GOOD') AS max,
       count(*) FILTER (WHERE quality = 'GOOD') AS n_good,
       count(*) AS n
FROM telemetry
GROUP BY point_id, time_bucket(INTERVAL '1 minute', time)
WITH NO DATA;

CREATE INDEX IF NOT EXISTS telemetry_1m_point_bucket_idx ON telemetry_1m (point_id, bucket DESC);

DO $$ BEGIN
  PERFORM add_continuous_aggregate_policy('telemetry_1m', start_offset => INTERVAL '3 days',
    end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '1 minute', if_not_exists => true);
  PERFORM add_retention_policy('telemetry_1m', INTERVAL '90 days', if_not_exists => true);
END $$;

GRANT SELECT ON telemetry_1m TO newco_api;

-- 首次 / 预灌历史后补算（只处理失效区间，已算过的很快）
CALL refresh_continuous_aggregate('telemetry_1m', NULL, now() - INTERVAL '1 minute');
