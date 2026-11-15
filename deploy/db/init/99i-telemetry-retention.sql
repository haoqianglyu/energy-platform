-- 数据保留与压缩（11-15 18:06 技术负责人批准的方案，11-16 凌晨上线）。可重复执行；不能放进事务（refresh 不允许）。
--   原始 telemetry：保留 90 天（10-schema.sql 已有），3 天后压缩（原 8 天）
--   telemetry_1m：保留 25 个月（原 90 天，761 天 ≈ 25 个月），7 天后压缩
--   telemetry_1h / telemetry_1d：新建连续聚合，永久保留；avg / min / max / n_good / n + first / last（GOOD 样本，电量计数器用 last − first）
--   业务表：小时巡检（agent_insight kind = patrol）1 年、llm_call 180 天（表存在时）、ingest_batch 30 天 —— 每日清理任务
--   /api/runs 冷查询（Fable 11-16 选 A）：reorder 策略按 (point_id, time) 重排未压缩 chunk + 每日 00:30 重排最近封口的 chunk
-- 顺序：先建（聚合 / 回填 / 策略），后删（缩短压缩时间、放长 1m 保留不删数据；业务清理任务明天 04:20 才第一次跑）。

-- ---------- 1 h / 1 d 连续聚合 ----------
CREATE MATERIALIZED VIEW IF NOT EXISTS telemetry_1h
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT point_id,
       time_bucket(INTERVAL '1 hour', time) AS bucket,
       avg(value) FILTER (WHERE quality = 'GOOD') AS avg,
       min(value) FILTER (WHERE quality = 'GOOD') AS min,
       max(value) FILTER (WHERE quality = 'GOOD') AS max,
       count(*) FILTER (WHERE quality = 'GOOD') AS n_good,
       count(*) AS n,
       first(value, time) FILTER (WHERE quality = 'GOOD') AS first_v,
       last(value, time) FILTER (WHERE quality = 'GOOD') AS last_v
FROM telemetry
GROUP BY point_id, time_bucket(INTERVAL '1 hour', time)
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS telemetry_1d
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT point_id,
       time_bucket(INTERVAL '1 day', time) AS bucket,
       avg(value) FILTER (WHERE quality = 'GOOD') AS avg,
       min(value) FILTER (WHERE quality = 'GOOD') AS min,
       max(value) FILTER (WHERE quality = 'GOOD') AS max,
       count(*) FILTER (WHERE quality = 'GOOD') AS n_good,
       count(*) AS n,
       first(value, time) FILTER (WHERE quality = 'GOOD') AS first_v,
       last(value, time) FILTER (WHERE quality = 'GOOD') AS last_v
FROM telemetry
GROUP BY point_id, time_bucket(INTERVAL '1 day', time)
WITH NO DATA;

CREATE INDEX IF NOT EXISTS telemetry_1h_point_bucket_idx ON telemetry_1h (point_id, bucket DESC);
CREATE INDEX IF NOT EXISTS telemetry_1d_point_bucket_idx ON telemetry_1d (point_id, bucket DESC);
GRANT SELECT ON telemetry_1h, telemetry_1d TO newco_api;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_agent') THEN
    -- agent 账号若已能读 telemetry_1m，同样给 1h / 1d
    IF has_table_privilege('newco_agent', 'telemetry_1m', 'SELECT') THEN
      GRANT SELECT ON telemetry_1h, telemetry_1d TO newco_agent;
    END IF;
  END IF;
END $$;

-- 回填：只在聚合还没物化过任何数据时做（重复执行跳过）。按天从旧到新逐段 CALL，每段单独提交，不长时间阻塞写入。
-- 只回填整天；当天由刷新策略补上。
SELECT format('CALL refresh_continuous_aggregate(%L, %L::timestamptz, %L::timestamptz)', v, d, d + INTERVAL '1 day')
FROM (VALUES ('telemetry_1h'), ('telemetry_1d')) AS a(v)
CROSS JOIN LATERAL generate_series(
    (SELECT date_trunc('day', min(range_start), 'UTC') FROM timescaledb_information.chunks WHERE hypertable_name = 'telemetry'),
    date_trunc('day', now(), 'UTC') - INTERVAL '1 day', INTERVAL '1 day') AS d
WHERE NOT EXISTS (SELECT 1 FROM timescaledb_information.continuous_aggregates ca
                  JOIN timescaledb_information.chunks ch ON ch.hypertable_schema = ca.materialization_hypertable_schema
                   AND ch.hypertable_name = ca.materialization_hypertable_name
                  WHERE ca.view_name = a.v)
ORDER BY v DESC, d
\gexec

-- 刷新策略（窗口起点 3 天 < 原始保留 90 天：原始数据删掉后不会把聚合刷空）；不加保留策略 = 永久
DO $$ BEGIN
  PERFORM add_continuous_aggregate_policy('telemetry_1h', start_offset => INTERVAL '3 days',
    end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '30 minutes', if_not_exists => true);
  PERFORM add_continuous_aggregate_policy('telemetry_1d', start_offset => INTERVAL '3 days',
    end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '1 hour', if_not_exists => true);
END $$;

-- ---------- telemetry_1m：保留 25 个月、7 天后压缩 ----------
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.jobs WHERE proc_name = 'policy_retention'
                 AND hypertable_name = 'telemetry_1m' AND config->>'drop_after' = '761 days') THEN
    PERFORM remove_retention_policy('telemetry_1m', if_exists => true);
    PERFORM add_retention_policy('telemetry_1m', INTERVAL '761 days', if_not_exists => true);
  END IF;
END $$;
DO $$ BEGIN
  IF NOT (SELECT compression_enabled FROM timescaledb_information.continuous_aggregates WHERE view_name = 'telemetry_1m') THEN
    EXECUTE 'ALTER MATERIALIZED VIEW telemetry_1m SET (timescaledb.compress = true)';
  END IF;
  PERFORM add_compression_policy('telemetry_1m', compress_after => INTERVAL '7 days', if_not_exists => true);
END $$;

-- ---------- 原始 telemetry：3 天后压缩（原 8 天） ----------
DO $$ DECLARE j int; BEGIN
  SELECT job_id INTO j FROM timescaledb_information.jobs WHERE proc_name = 'policy_compression' AND hypertable_name = 'telemetry';
  IF j IS NULL THEN
    PERFORM add_compression_policy('telemetry', compress_after => INTERVAL '3 days');
  ELSIF (SELECT config->>'compress_after' FROM timescaledb_information.jobs WHERE job_id = j) <> '3 days' THEN
    PERFORM alter_job(j, config => (SELECT config FROM timescaledb_information.jobs WHERE job_id = j)
                                   || '{"compress_after": "3 days"}'::jsonb);
  END IF;
END $$;

-- ---------- /api/runs：按测点物理重排 ----------
-- 策略重排较旧的未压缩 chunk；最近封口的（昨天的）由每日 00:30（北京时间）任务补上。重排只锁该 chunk，入库写当前 chunk 不受影响。
CREATE OR REPLACE PROCEDURE newco_reorder_recent(job_id int, config jsonb) LANGUAGE plpgsql AS $$
DECLARE ch regclass;
BEGIN
  FOR ch IN SELECT format('%I.%I', chunk_schema, chunk_name)::regclass FROM timescaledb_information.chunks
            WHERE hypertable_name = 'telemetry' AND NOT is_compressed
              AND range_end <= now() - INTERVAL '10 minutes' AND range_end > now() - INTERVAL '2 days'
            ORDER BY range_start LOOP
    PERFORM reorder_chunk(ch, 'telemetry_point_time_idx'::regclass);
    COMMIT;
  END LOOP;
END $$;

-- ---------- 业务表清理 ----------
CREATE OR REPLACE PROCEDURE newco_business_retention(job_id int, config jsonb) LANGUAGE plpgsql AS $$
BEGIN
  DELETE FROM agent_insight WHERE kind = 'patrol' AND created_at < now() - INTERVAL '1 year';
  IF to_regclass('public.llm_call') IS NOT NULL THEN
    EXECUTE 'DELETE FROM llm_call WHERE ts < now() - INTERVAL ''180 days''';
  END IF;
  DELETE FROM ingest_batch WHERE ts_recv < now() - INTERVAL '30 days';
END $$;

DO $$ DECLARE cst_midnight timestamptz := (date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') + INTERVAL '1 day') AT TIME ZONE 'Asia/Shanghai';
BEGIN
  PERFORM add_reorder_policy('telemetry', 'telemetry_point_time_idx', if_not_exists => true,
                             initial_start => cst_midnight + INTERVAL '40 minutes');
  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.jobs WHERE proc_name = 'newco_reorder_recent') THEN
    PERFORM add_job('newco_reorder_recent', INTERVAL '1 day', initial_start => cst_midnight + INTERVAL '30 minutes');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.jobs WHERE proc_name = 'newco_business_retention') THEN
    PERFORM add_job('newco_business_retention', INTERVAL '1 day', initial_start => cst_midnight + INTERVAL '4 hours 20 minutes');
  END IF;
END $$;
