-- 二期第 7 段：项目设备配置（设备与告警管理计划 §2.3、§2.5、§2.6 第 4 步、§3.3、§3.4）。可重复执行，只增不减，整体一个事务。
-- 本段：gateway_bus 总线表；device 加 bus_id / conn / params / overrides / profile_id / status；gateway 加 site_params；
-- station 加 module / simulated；配置版本 gateway_config（不可变）+ desired_config_id 外键。下发记录 gateway_config_push 在第 11 段。
BEGIN;
-- ALTER device / gateway 要强表锁：最多等 5 秒，拿不到就失败重来，不长时间堵住 ingest
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS gateway_bus (
    id          bigserial PRIMARY KEY,
    gateway_id  text NOT NULL REFERENCES gateway(id),
    code        text NOT NULL CHECK (code ~ '^[a-z0-9][a-z0-9_-]{0,31}$'),
    driver      text NOT NULL CHECK (driver ~ '^[a-z][a-z0-9_]{0,31}$'),
    params      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(params) = 'object' AND octet_length(params::text) <= 2048),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (gateway_id, code)
);

ALTER TABLE device ADD COLUMN IF NOT EXISTS bus_id     bigint REFERENCES gateway_bus(id);
ALTER TABLE device ADD COLUMN IF NOT EXISTS conn       jsonb NOT NULL DEFAULT '{}';
ALTER TABLE device ADD COLUMN IF NOT EXISTS params     jsonb NOT NULL DEFAULT '{}';
ALTER TABLE device ADD COLUMN IF NOT EXISTS overrides  jsonb NOT NULL DEFAULT '{}';
ALTER TABLE device ADD COLUMN IF NOT EXISTS profile_id bigint REFERENCES model_profile(id);
ALTER TABLE device ADD COLUMN IF NOT EXISTS status     text NOT NULL DEFAULT 'active';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_status_chk') THEN
        ALTER TABLE device ADD CONSTRAINT device_status_chk CHECK (status IN ('active', 'retired'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_cfg_json_chk') THEN
        ALTER TABLE device ADD CONSTRAINT device_cfg_json_chk CHECK (
            jsonb_typeof(conn) = 'object' AND jsonb_typeof(params) = 'object' AND jsonb_typeof(overrides) = 'object'
            AND octet_length(conn::text) + octet_length(params::text) + octet_length(overrides::text) <= 8192);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS device_bus_idx ON device (bus_id) WHERE bus_id IS NOT NULL;

ALTER TABLE gateway ADD COLUMN IF NOT EXISTS site_params jsonb NOT NULL DEFAULT '{}';
ALTER TABLE station ADD COLUMN IF NOT EXISTS module    text;
ALTER TABLE station ADD COLUMN IF NOT EXISTS simulated boolean;

CREATE TABLE IF NOT EXISTS gateway_config (
    id          bigserial PRIMARY KEY,
    gateway_id  text NOT NULL REFERENCES gateway(id),
    seq         int NOT NULL CHECK (seq >= 1),
    cfg_version text NOT NULL CHECK (cfg_version ~ '^[0-9a-f]{12}$'),
    content     jsonb NOT NULL,
    rollback_of bigint REFERENCES gateway_config(id),
    note        text NOT NULL DEFAULT '' CHECK (length(note) <= 200),
    created_by  bigint REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (gateway_id, seq)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_desired_config_fk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_desired_config_fk FOREIGN KEY (desired_config_id) REFERENCES gateway_config(id);
    END IF;
END $$;

-- 配置版本不可变（§2.5）：改、删一律拒
CREATE OR REPLACE FUNCTION gateway_config_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '配置版本提交后不可修改或删除' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS gateway_config_guard ON gateway_config;
CREATE TRIGGER gateway_config_guard BEFORE UPDATE OR DELETE ON gateway_config
    FOR EACH ROW EXECUTE FUNCTION gateway_config_guard();

GRANT SELECT, INSERT, UPDATE ON gateway_bus TO newco_api;
GRANT DELETE ON gateway_bus TO newco_api;
GRANT USAGE ON SEQUENCE gateway_bus_id_seq TO newco_api;
GRANT SELECT, INSERT ON gateway_config TO newco_api;
GRANT USAGE ON SEQUENCE gateway_config_id_seq TO newco_api;
GRANT INSERT ON device TO newco_api;
GRANT UPDATE (name, kind, model, gateway_id, bus_id, conn, params, overrides, profile_id, status, asset_id, model_id, managed_by) ON device TO newco_api;
GRANT USAGE ON SEQUENCE device_id_seq TO newco_api;
GRANT UPDATE (site_params) ON gateway TO newco_api;
GRANT UPDATE (module, simulated) ON station TO newco_api;
GRANT INSERT ON point TO newco_api;
GRANT USAGE ON SEQUENCE point_id_seq TO newco_api;

COMMIT;
