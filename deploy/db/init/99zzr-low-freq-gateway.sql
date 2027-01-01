-- 低频网关的在线判断（开关 UC100_SPLIT，默认关）：纯 LoRa 站每 60–120 秒才来一批数据，按 15 / 30 秒判会一直在线、离线来回跳。
-- gateway.low_freq_period_s：平台管理员给某一台网关登记的上报周期（秒），空 = 普通网关，判断方法和原来完全一样。
-- 登记过的：按它名下测点最近一个采样时刻判，宽限 = 3 × 周期。补传的旧数据采样时刻是旧的，不会把离线的网关判回在线。
-- 只加一个可空列和一个视图，不改、不扫现有数据，可重复执行。回滚见 deploy/db/rollback/99zzr-low-freq-gateway.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS low_freq_period_s integer CHECK (low_freq_period_s BETWEEN 31 AND 600);
GRANT UPDATE (low_freq_period_s) ON gateway TO newco_api;

-- live_at：普通网关 = 最近一批的入库时间（30 天内）；登记过的低频网关 = 近 1 小时内最近一个采样时刻（网关时钟快 5 秒以内的照认）
CREATE OR REPLACE VIEW gateway_live AS
SELECT g.id, g.station_id, g.low_freq_period_s * 3 AS grace_s,
       CASE WHEN g.low_freq_period_s IS NULL THEN b.t ELSE s.t END AS live_at
FROM gateway g
LEFT JOIN LATERAL (SELECT max(ib.ts_recv) AS t FROM ingest_batch ib
                   WHERE g.low_freq_period_s IS NULL AND ib.gateway_id = g.id AND ib.ts_recv > now() - interval '30 days') b ON true
LEFT JOIN LATERAL (SELECT max(l.time) AS t FROM device d JOIN point p ON p.device_id = d.id
                   CROSS JOIN LATERAL (SELECT x.time FROM telemetry x WHERE x.point_id = p.id AND x.time > now() - interval '1 hour'
                                         AND x.time <= now() + interval '5 seconds' ORDER BY x.time DESC LIMIT 1) l
                   WHERE g.low_freq_period_s IS NOT NULL AND d.gateway_id = g.id AND d.status <> 'retired') s ON true;
GRANT SELECT ON gateway_live TO newco_api, newco_auto;   -- newco_auto：自动化规则判网关在不在线（newco/automation/rules_loop.py）
COMMIT;
