-- 表结构（方案 4.1 / 3.5 + 业主 11-11 组织层级要求）。只在数据卷首次初始化时执行。
-- 组织层级：tenant → org_unit（自引用多级树）→ station（空压站）→ device → point
-- 所有业务表带 tenant_id；跨表外键都带上 tenant_id（复合外键），保证子对象和父对象同属一个租户。
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------- 组织层级 ----------
CREATE TABLE tenant (
    id          text PRIMARY KEY,                -- 例：t-demo（也是 MQTT 主题里的 {tenant}）
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- 分公司 / 分厂 / 厂区……层数不固定，parent_id 为空表示租户下的顶层节点
CREATE TABLE org_unit (
    id          bigserial PRIMARY KEY,
    tenant_id   text NOT NULL REFERENCES tenant(id),
    parent_id   bigint,
    name        text NOT NULL,
    kind        text NOT NULL DEFAULT 'unit',    -- branch / factory / area / unit，仅作显示
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, parent_id) REFERENCES org_unit (tenant_id, id),
    CHECK (parent_id IS NULL OR parent_id <> id)
);
CREATE INDEX org_unit_parent_idx ON org_unit (tenant_id, parent_id);

CREATE TABLE station (
    id           bigserial PRIMARY KEY,
    tenant_id    text NOT NULL REFERENCES tenant(id),
    org_unit_id  bigint NOT NULL,
    code         text NOT NULL,                  -- 例：st-demo-01（也是 MQTT 主题里的 {site}）
    name         text NOT NULL,
    timezone     text NOT NULL DEFAULT 'Asia/Shanghai',
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (tenant_id, org_unit_id) REFERENCES org_unit (tenant_id, id)
);

-- 网关挂在站下；ingest 用它核对「主题里的网关 ↔ 租户/站」是否匹配
CREATE TABLE gateway (
    id          text PRIMARY KEY,                -- 例：gw-sim-01（= MQTT 账号名）
    tenant_id   text NOT NULL,
    station_id  bigint NOT NULL,
    name        text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);

-- 设备：空压机本体、电表、模拟量模块都是 device。
-- measures_device_id = 计量关联（这块电表量的是哪台机）；额定参数放 rated（jsonb，字段随机型走）
CREATE TABLE device (
    id                  bigserial PRIMARY KEY,
    tenant_id           text NOT NULL,
    station_id          bigint NOT NULL,
    code                text NOT NULL,           -- 例：meter-c1（= 网关点表里的 device id）
    name                text NOT NULL,
    kind                text NOT NULL CHECK (kind IN ('compressor', 'meter', 'ai_module', 'sensor', 'other')),
    model               text,
    gateway_id          text REFERENCES gateway(id),
    measures_device_id  bigint,
    rated               jsonb NOT NULL DEFAULT '{}',
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (station_id, code),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    FOREIGN KEY (tenant_id, measures_device_id) REFERENCES device (tenant_id, id)
);

-- 测点：挂在设备下。ingest 首次见到某 (device, key) 时自动登记（设备必须已存在）
CREATE TABLE point (
    id          serial PRIMARY KEY,
    tenant_id   text NOT NULL,
    device_id   bigint NOT NULL,
    key         text NOT NULL,
    unit        text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (device_id, key),
    FOREIGN KEY (tenant_id, device_id) REFERENCES device (tenant_id, id)
);

-- ---------- 用户与管辖范围（一期只建表，鉴权逻辑以后做） ----------
CREATE TABLE roles (
    code         text PRIMARY KEY,
    name         text NOT NULL,
    description  text NOT NULL DEFAULT ''
);

-- tenant_id 为空 = 平台侧账号（platform_admin）
CREATE TABLE users (
    id             bigserial PRIMARY KEY,
    tenant_id      text REFERENCES tenant(id),
    login          text NOT NULL UNIQUE,
    display_name   text NOT NULL,
    password_hash  text,                         -- 1b 做登录时填写；为空则不能登录
    status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);

-- 一人可多条。范围：org_unit_id（含其所有下级节点和站）或 station_id，二选一；
-- 两者都为空 = 整个租户（tenant_admin 常用）或整个平台（platform_admin）。
CREATE TABLE user_scopes (
    id           bigserial PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tenant_id    text REFERENCES tenant(id),
    role         text NOT NULL REFERENCES roles(code),
    org_unit_id  bigint,
    station_id   bigint,
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, org_unit_id) REFERENCES org_unit (tenant_id, id),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    CHECK (num_nonnulls(org_unit_id, station_id) <= 1),
    CHECK ((role = 'platform_admin') = (tenant_id IS NULL)),
    CHECK (role <> 'platform_admin' OR num_nonnulls(org_unit_id, station_id) = 0)
);
CREATE UNIQUE INDEX user_scopes_uniq ON user_scopes
    (user_id, role, coalesce(tenant_id, ''), coalesce(org_unit_id, 0), coalesce(station_id, 0));

-- ---------- 时序与去重 ----------
-- time = 网关采样时刻 ts_sample（记录身份，事后不改）
CREATE TABLE telemetry (
    time          timestamptz NOT NULL,
    tenant_id     text NOT NULL,
    point_id      integer NOT NULL,
    value         double precision,
    quality       text NOT NULL,
    time_quality  text NOT NULL
);
SELECT create_hypertable('telemetry', by_range('time', INTERVAL '1 day'));
CREATE INDEX telemetry_point_time_idx ON telemetry (point_id, time DESC);

-- 压缩设在 8 天后（与补传期一致），原始数据保留 90 天（方案 4.2 / 4.5）
ALTER TABLE telemetry SET (timescaledb.compress,
    timescaledb.compress_segmentby = 'tenant_id, point_id', timescaledb.compress_orderby = 'time DESC');
SELECT add_compression_policy('telemetry', INTERVAL '8 days');
SELECT add_retention_policy('telemetry', INTERVAL '90 days');

-- 去重表（普通表）：hypertable 上无法按 seq 建唯一约束，所以按批次去重，和 telemetry 写入同一事务
CREATE TABLE ingest_batch (
    tenant_id     text NOT NULL,
    gateway_id    text NOT NULL,
    session_uuid  uuid NOT NULL,
    seq_from      bigint NOT NULL,
    seq_to        bigint NOT NULL,
    cfg_version   text,
    n_rows        integer NOT NULL,
    ts_recv       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (gateway_id, session_uuid, seq_from)
);
CREATE INDEX ingest_batch_recv_idx ON ingest_batch (ts_recv);
-- TODO(第 2 周)：ingest_batch 保留 30 天的定期清理
