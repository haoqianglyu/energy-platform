-- 二期第 9 段：ingest 准入控制的拒收记录（设备与告警管理计划 第 9 段）。可重复执行，只增不减，整体一个事务。
-- 一行 = 一个 (网关, 设备 code, 测点 key, 原因) 组合，count 累加、last_at 刷新。设备类原因 point_key 记空串（不用 NULL，唯一键才能去重）。
-- device_code / point_key 来自网关载荷，不可信：只存文本、不建外键，长度限 64。count 是近似值（批次失败重投可能多计）。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS ingest_reject (
    id          bigserial PRIMARY KEY,
    tenant_id   text NOT NULL,
    gateway_id  text NOT NULL,
    device_code text NOT NULL DEFAULT '' CHECK (length(device_code) <= 64),
    point_key   text NOT NULL DEFAULT '' CHECK (length(point_key) <= 64),
    reason      text NOT NULL CHECK (reason IN ('device_unknown', 'device_wrong_gateway', 'device_unregistered', 'point_unknown')),
    count       bigint NOT NULL DEFAULT 0 CHECK (count >= 0),
    first_at    timestamptz NOT NULL DEFAULT now(),
    last_at     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ingest_reject_combo_key ON ingest_reject (gateway_id, device_code, point_key, reason);
CREATE INDEX IF NOT EXISTS ingest_reject_gw_last_idx ON ingest_reject (gateway_id, last_at DESC, id DESC);

GRANT SELECT, INSERT, UPDATE ON ingest_reject TO newco_ingest;
GRANT USAGE ON SEQUENCE ingest_reject_id_seq TO newco_ingest;
GRANT SELECT ON device_asset TO newco_ingest;   -- REGISTRY_ENFORCE：核对设备是否在设备库登记
GRANT SELECT ON ingest_reject TO newco_api;
COMMIT;
