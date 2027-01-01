-- 只读：找出「原始数据里有、聚合里没算进去」的小时，按站列出差多少。什么都不改。
-- 用法（服务器 /opt/newco，一次一天，北京时间避开 00:15–04:30）：
--   docker compose exec -T -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=60s' db \
--     psql -X -U postgres -d newco -v ON_ERROR_STOP=1 -v day=2026-12-20 < scripts/late-data-check.sql
-- day 是 UTC 的一天。只查电表的功率和电能读数（电量只用这两种）。出两张表：小时和原始比、日和小时比；都没有输出行 = 这天没有漏算。
-- kwh_1h / kwh_raw：这个小时里电能表首末读数之差（只有功率的表按平均功率估），只用来看量级；准数以补算后的用能页为准。
WITH pts AS (
    SELECT p.id, p.key, s.code AS station, d.code AS meter
    FROM point p JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id
    WHERE d.kind = 'meter' AND p.key IN ('energy_imp_kwh', 'p_total')
), r AS (
    SELECT t.point_id, time_bucket(INTERVAL '1 hour', t.time) AS bucket, count(*) AS n,
           avg(value) FILTER (WHERE quality = 'GOOD') AS avg,
           last(value, t.time) FILTER (WHERE quality = 'GOOD') - first(value, t.time) FILTER (WHERE quality = 'GOOD') AS d
    FROM telemetry t
    WHERE t.point_id IN (SELECT id FROM pts) AND t.time >= (:'day' || ' 00:00+00')::timestamptz
      AND t.time < (:'day' || ' 00:00+00')::timestamptz + INTERVAL '1 day'
    GROUP BY 1, 2
), a AS (
    SELECT point_id, bucket, n, avg, last_v - first_v AS d FROM telemetry_1h
    WHERE point_id IN (SELECT id FROM pts) AND bucket >= (:'day' || ' 00:00+00')::timestamptz
      AND bucket < (:'day' || ' 00:00+00')::timestamptz + INTERVAL '1 day'
)
SELECT pts.station, pts.meter, pts.key, r.bucket AS hour_utc, a.n AS n_1h, r.n AS n_raw,
       round((CASE WHEN pts.key = 'p_total' THEN a.avg ELSE a.d END)::numeric, 2) AS kwh_1h,
       round((CASE WHEN pts.key = 'p_total' THEN r.avg ELSE r.d END)::numeric, 2) AS kwh_raw
FROM r LEFT JOIN a USING (point_id, bucket) JOIN pts ON pts.id = r.point_id
WHERE a.n IS DISTINCT FROM r.n
ORDER BY 1, 2, 3, 4;

-- 日聚合单独再比一遍（小时对、日不对也可能：原来的日策略不补卡在「3 天前」那条线上的那一天）
WITH pts AS (
    SELECT p.id, p.key, s.code AS station, d.code AS meter
    FROM point p JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id
    WHERE d.kind = 'meter' AND p.key IN ('energy_imp_kwh', 'p_total')
), h AS (
    SELECT point_id, sum(n) AS n FROM telemetry_1h WHERE point_id IN (SELECT id FROM pts) AND bucket >= (:'day' || ' 00:00+00')::timestamptz
      AND bucket < (:'day' || ' 00:00+00')::timestamptz + INTERVAL '1 day' GROUP BY 1
), d AS (
    SELECT point_id, n FROM telemetry_1d WHERE point_id IN (SELECT id FROM pts) AND bucket = (:'day' || ' 00:00+00')::timestamptz
)
SELECT pts.station, pts.meter, pts.key, :'day' AS day_utc, d.n AS n_1d, h.n AS n_1h
FROM h LEFT JOIN d USING (point_id) JOIN pts ON pts.id = h.point_id
WHERE d.n IS DISTINCT FROM h.n
ORDER BY 1, 2, 3;
