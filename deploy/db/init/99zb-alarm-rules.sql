-- 二期第 15 段：告警规则入库（设备与告警管理计划 §5.1 / §5.2）。可重复执行。
-- 文件名排在最后（不是计划里的 99m）：scripts/migrate.sh 会把排在被执行文件后面的迁移全部重跑。
-- 本段只建表 + 种子（python -m newco.alarm_rules seed）+ 解析器；ALARM_RULES_SOURCE 缺省 yaml，评估仍读 YAML，行为不变。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 建外键会短暂锁 users / station / device；拿不到就 55P03，migrate.sh 会重试

-- 级别定义（三行，不增删；本段只存，通知 / 升级在第 17 段用）
CREATE TABLE IF NOT EXISTS alarm_level (
    severity      text PRIMARY KEY CHECK (severity IN ('critical', 'warning', 'info')),
    name          text NOT NULL,
    sort          smallint NOT NULL,
    notify        boolean NOT NULL,
    escalate_min  integer[] NOT NULL DEFAULT '{}',
    notify_roles  text[] NOT NULL DEFAULT '{}',
    auto_close    boolean NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    updated_by    bigint REFERENCES users(id)
);
INSERT INTO alarm_level (severity, name, sort, notify, escalate_min, notify_roles, auto_close) VALUES
    ('critical', '严重', 1, true,  '{10,30}', '{admin,operator}', false),
    ('warning',  '警告', 2, true,  '{}',      '{admin,operator}', false),
    ('info',     '提示', 3, false, '{}',      '{}',               true)
ON CONFLICT (severity) DO NOTHING;

-- 规则定义：platform = 平台规则；scene = 场景规则（module = aircomp 时 scene 为空 = 全部空压站的默认；
-- 其他模块按场景配置文件的站码存）；model = 型号默认（第 19 段）。
-- params：platform / aircomp 行原样存 alarm-rules.yaml 的整条规则；其他场景模块存原始数值（threshold、clear、op、severity、
-- 防抖等），判定仍读场景 YAML（第 19 段再改）。seed_params = 上次种子写入的值（没人改过时 params = seed_params）。
CREATE TABLE IF NOT EXISTS alarm_rule_def (
    id                bigserial PRIMARY KEY,
    code              text NOT NULL CHECK (code ~ '^[a-z][a-z0-9_]{1,62}$'),
    scope             text NOT NULL CHECK (scope IN ('platform', 'scene', 'model')),
    module            text NOT NULL CHECK (module ~ '^[a-z][a-z0-9_]{1,30}$'),
    scene             text,
    model_variant_id  bigint,
    sort              integer NOT NULL DEFAULT 0,
    params            jsonb NOT NULL CHECK (jsonb_typeof(params) = 'object'),
    seed_params       jsonb,
    enabled           boolean NOT NULL DEFAULT true,
    rev               integer NOT NULL DEFAULT 1,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    updated_by        bigint REFERENCES users(id),
    CHECK (params->>'severity' IS NULL OR params->>'severity' IN ('critical', 'warning', 'info')),
    CHECK ((scope = 'platform') = (module = 'platform')),
    CHECK (scope <> 'platform' OR (scene IS NULL AND model_variant_id IS NULL)),
    CHECK (scope <> 'scene' OR model_variant_id IS NULL),
    CHECK ((scope = 'model') = (model_variant_id IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS alarm_rule_def_key
    ON alarm_rule_def (code, scope, coalesce(scene, ''), coalesce(model_variant_id, 0));

-- 项目 / 设备覆盖：params 只放改动的键（浅合并）；enabled = false 即 YAML 里的 null（本站不评估）。
CREATE TABLE IF NOT EXISTS alarm_rule_override (
    id            bigserial PRIMARY KEY,
    rule_code     text NOT NULL,
    scope_type    text NOT NULL CHECK (scope_type IN ('station', 'device')),
    station_id    bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    device_id     bigint REFERENCES device(id) ON DELETE CASCADE,
    params        jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(params) = 'object'),
    enabled       boolean NOT NULL DEFAULT true,
    seed_params   jsonb,
    seed_enabled  boolean,
    reason        text,
    rev           integer NOT NULL DEFAULT 1,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    updated_by    bigint REFERENCES users(id),
    CHECK ((scope_type = 'station') = (device_id IS NULL)),
    CHECK (params->>'severity' IS NULL OR params->>'severity' IN ('critical', 'warning', 'info'))
);
CREATE UNIQUE INDEX IF NOT EXISTS alarm_rule_override_key
    ON alarm_rule_override (rule_code, station_id, coalesce(device_id, 0));

-- rev / updated_at 由触发器维护（手工改库也算一次修改）
CREATE OR REPLACE FUNCTION alarm_rule_bump_rev() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ROW(NEW.*) IS DISTINCT FROM ROW(OLD.*) THEN
        NEW.rev := OLD.rev + 1;
        NEW.updated_at := now();
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS alarm_rule_def_rev ON alarm_rule_def;
CREATE TRIGGER alarm_rule_def_rev BEFORE UPDATE ON alarm_rule_def
    FOR EACH ROW EXECUTE FUNCTION alarm_rule_bump_rev();
DROP TRIGGER IF EXISTS alarm_rule_override_rev ON alarm_rule_override;
CREATE TRIGGER alarm_rule_override_rev BEFORE UPDATE ON alarm_rule_override
    FOR EACH ROW EXECUTE FUNCTION alarm_rule_bump_rev();

-- 种子命令在 api 容器里用 api 账号跑（同 import-models）；本段没有写接口
GRANT SELECT ON alarm_level TO newco_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON alarm_rule_def, alarm_rule_override TO newco_api;
GRANT USAGE ON SEQUENCE alarm_rule_def_id_seq, alarm_rule_override_id_seq TO newco_api;

COMMIT;
