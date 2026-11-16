-- 二期第 1 段：型号库（类别 → 品牌 → 型号 → 点表版本）。设备与告警管理计划 §2.1。可重复执行，只增不减。
-- 文件名：计划原定 99j，但 99j / 99k 已被一期（平台设置、运营概览）占用；设备线改用 99p–99r，告警线 99m–99o 不变。
-- 点表数据（config/pointmap.yaml → 型号 + v1）由 python -m newco.registry import-models 导入（SQL 读不了 YAML），deploy.sh 在迁移后调用。

-- 第 2 段改结构（未部署过，可直接改）：一个型号可有多个点表用法（model_variant），点表版本挂在用法下；
-- 驱动列改名 transport（点表协议层 modbus / lorawan / miot，总线驱动名属于 site 配置）；型号号归一后唯一。
-- 旧结构（model_profile 没有 variant_id）的库：删掉型号 / 版本两张表重建，数据由 import-models 重灌。
-- 整文件一个事务（关口 E Codex 必修 1）：DROP 之后建表 / 触发器 / 授权任一步失败，整体回滚，旧表原样留着。
-- 锁等待最多 5 秒（采集在跑时宁可迁移失败重来，也不长时间堵住 ingest）。
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$
DECLARE
    old regclass[];
    n   bigint;
BEGIN
    IF to_regclass('model_profile') IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('model_profile') AND attname = 'variant_id' AND NOT attisdropped) THEN
        -- 只认和 model_profile 同一 schema 的三张表（不按 search_path 去别的 schema 找）
        SELECT array_agg(oid::regclass) INTO old FROM pg_class
         WHERE relnamespace = (SELECT relnamespace FROM pg_class WHERE oid = to_regclass('model_profile'))
           AND relname IN ('model_profile', 'model_variant', 'device_model') AND relkind = 'r';
        -- 先拿排他锁再查（关口 E Codex 复审必修）：否则计数之后、DROP 之前别的连接提交的新行会被一起删掉
        EXECUTE 'LOCK TABLE ' || array_to_string(old::text[], ', ') || ' IN ACCESS EXCLUSIVE MODE';
        -- 删之前查预期外的依赖：三张表以外的外键、视图 / 规则引用它们，就中止（不让 CASCADE 静默删掉别人的约束）
        IF EXISTS (SELECT 1 FROM pg_constraint WHERE contype = 'f' AND confrelid = ANY (old) AND NOT conrelid = ANY (old))
           OR EXISTS (SELECT 1 FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
                      WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass AND d.refobjid = ANY (old) AND NOT r.ev_class = ANY (old)) THEN
            RAISE EXCEPTION '99p: 旧型号库表被三张表以外的对象引用（外键或视图），中止重建，请人工核对';
        END IF;
        -- 旧表里有数据也中止：旧版有手工建型号 / 点表的接口，import-models 重灌不回来（生产旧表为空）
        n := 0;
        FOR i IN 1 .. cardinality(old) LOOP
            EXECUTE format('SELECT %s + count(*) FROM %s', n, old[i]) INTO n;
        END LOOP;
        IF n > 0 THEN
            RAISE EXCEPTION '99p: 旧型号库表里有 % 行数据，重建会丢，中止，请人工核对', n;
        END IF;
        EXECUTE 'DROP TABLE ' || array_to_string(old::text[], ', ');   -- 不加 CASCADE：上面已确认没有外部依赖
    END IF;
END $$;

-- 类别：编码沿用 newco/device_types.py 的 DEVICE_TYPES 键。被型号引用后 locked：只能改名称 / 分组 / 排序，不能改编码、不能删。
CREATE TABLE IF NOT EXISTS device_category (
    code        text PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]{1,39}$'),
    name        text NOT NULL,
    group_name  text NOT NULL DEFAULT '',
    role        text NOT NULL CHECK (role IN ('asset', 'acq', 'gateway')),   -- 被测设备 / 采集设备 / 网关
    legacy_kind text NOT NULL CHECK (legacy_kind IN ('compressor', 'meter', 'ai_module', 'sensor', 'other')),   -- 新设备的 device.kind
    sort        int  NOT NULL DEFAULT 0,
    status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    locked      boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- 品牌：别名防「正泰 / CHINT / chnt」录成三条（查重在接口里按名称 + 别名做）。
CREATE TABLE IF NOT EXISTS device_brand (
    id         bigserial PRIMARY KEY,
    code       text NOT NULL UNIQUE CHECK (code ~ '^[a-z][a-z0-9_-]{1,39}$'),
    name       text NOT NULL,
    aliases    text[] NOT NULL DEFAULT '{}',
    status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    locked     boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS device_model (
    id            bigserial PRIMARY KEY,
    category_code text NOT NULL REFERENCES device_category(code) ON UPDATE RESTRICT ON DELETE RESTRICT,
    brand_id      bigint NOT NULL REFERENCES device_brand(id) ON DELETE RESTRICT,
    model_no      text NOT NULL CHECK (length(model_no) BETWEEN 1 AND 80 AND model_no = btrim(model_no)),
    name          text NOT NULL DEFAULT '',
    rated         jsonb NOT NULL DEFAULT '{}',
    status        text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    verify        text NOT NULL DEFAULT 'manual' CHECK (verify IN ('manual', 'capture', 'field')),
    twin_template text,
    note          text NOT NULL DEFAULT '',
    created_by    bigint REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS device_model_category_idx ON device_model (category_code);
-- 同一品牌下型号号唯一：忽略大小写、空白、连字符、下划线（不去「.」，免得误并规格后缀）
CREATE UNIQUE INDEX IF NOT EXISTS device_model_brand_no_key
    ON device_model (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g')));

-- 点表用法：同一硬件的不同点表（微雪 8CH 接压力 / 接温度；DTSU666 全点表 / 精简点表）。只有一种用法的型号就一条 default。
-- 第 3 段设备资产只引用型号；第 7 段项目配置引用 用法 + 版本。
CREATE TABLE IF NOT EXISTS model_variant (
    id              bigserial PRIMARY KEY,
    model_id        bigint NOT NULL REFERENCES device_model(id) ON DELETE RESTRICT,
    code            text NOT NULL DEFAULT 'default' CHECK (code ~ '^[a-z][a-z0-9_]{0,39}$'),
    name            text NOT NULL DEFAULT '',
    note            text NOT NULL DEFAULT '',
    source_template text UNIQUE,   -- 从 pointmap.yaml 导入时的模板名（导入幂等的依据；手工建的为空）
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (model_id, code),
    UNIQUE (id, model_id)
);

-- 点表版本：整份 jsonb。published 之后内容不可改（触发器兜底）；改 = 新版本。
CREATE TABLE IF NOT EXISTS model_profile (
    id           bigserial PRIMARY KEY,
    model_id     bigint NOT NULL REFERENCES device_model(id) ON DELETE RESTRICT,
    variant_id   bigint NOT NULL,
    version      int NOT NULL CHECK (version >= 1),   -- 每个用法各自从 1 递增
    transport    text NOT NULL CHECK (transport IN ('modbus', 'lorawan', 'miot')),
    content      jsonb NOT NULL,
    content_hash text NOT NULL DEFAULT '',
    status       text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'retired')),
    note         text NOT NULL DEFAULT '',
    created_by   bigint REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    published_by bigint REFERENCES users(id),
    published_at timestamptz,
    UNIQUE (variant_id, version),
    FOREIGN KEY (variant_id, model_id) REFERENCES model_variant (id, model_id) ON DELETE RESTRICT
);

-- ---------- 触发器 ----------
-- 型号引用到的类别 / 品牌自动锁定
CREATE OR REPLACE FUNCTION device_model_lock_refs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE device_category SET locked = true WHERE code = NEW.category_code AND NOT locked;
    UPDATE device_brand SET locked = true WHERE id = NEW.brand_id AND NOT locked;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS device_model_lock_refs ON device_model;
CREATE TRIGGER device_model_lock_refs AFTER INSERT OR UPDATE OF category_code, brand_id ON device_model
    FOR EACH ROW EXECUTE FUNCTION device_model_lock_refs();

-- 锁定的类别 / 品牌：不能改编码、不能解锁、不能删
CREATE OR REPLACE FUNCTION device_code_table_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.locked THEN
            RAISE EXCEPTION '% % 已被型号引用（locked），不能删除', TG_TABLE_NAME, OLD.code USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.locked AND (NEW.code IS DISTINCT FROM OLD.code OR NOT NEW.locked) THEN
        RAISE EXCEPTION '% % 已被型号引用（locked），不能改编码或解锁', TG_TABLE_NAME, OLD.code USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS device_category_guard ON device_category;
CREATE TRIGGER device_category_guard BEFORE UPDATE OR DELETE ON device_category
    FOR EACH ROW EXECUTE FUNCTION device_code_table_guard();
DROP TRIGGER IF EXISTS device_brand_guard ON device_brand;
CREATE TRIGGER device_brand_guard BEFORE UPDATE OR DELETE ON device_brand
    FOR EACH ROW EXECUTE FUNCTION device_code_table_guard();

-- 点表版本：哈希由库算；非草稿不能改内容 / 版本号 / 所属型号；状态只能 draft → published → retired（或 draft → retired）；只能删草稿
CREATE OR REPLACE FUNCTION model_profile_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'draft' THEN
            RAISE EXCEPTION '点表版本 % v% 已发布，不能删除', OLD.model_id, OLD.version USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status <> 'draft' AND (NEW.content IS DISTINCT FROM OLD.content OR NEW.transport IS DISTINCT FROM OLD.transport
                OR NEW.version <> OLD.version OR NEW.model_id <> OLD.model_id OR NEW.variant_id <> OLD.variant_id) THEN
            RAISE EXCEPTION '点表版本 % v% 已发布，内容不能改（改 = 新版本）', OLD.model_id, OLD.version USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status <> OLD.status AND NOT ((OLD.status = 'draft' AND NEW.status IN ('published', 'retired'))
                OR (OLD.status = 'published' AND NEW.status = 'retired')) THEN
            RAISE EXCEPTION '点表版本状态不能从 % 改成 %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    NEW.content_hash := encode(sha256(convert_to(NEW.content::text, 'UTF8')), 'hex');
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS model_profile_guard ON model_profile;
CREATE TRIGGER model_profile_guard BEFORE INSERT OR UPDATE OR DELETE ON model_profile
    FOR EACH ROW EXECUTE FUNCTION model_profile_guard();

-- ---------- 种子（已存在的行不覆盖：界面上改过的名称 / 排序保留） ----------
INSERT INTO device_category (code, name, group_name, role, legacy_kind, sort) VALUES
    ('compressor',      '空压机',        '空压站', 'asset',   'compressor', 10),
    ('pressure_sensor', '压力变送器',    '传感器', 'acq',     'sensor',     20),
    ('th_sensor',       '温湿度传感器',  '传感器', 'acq',     'sensor',     30),
    ('flow_meter',      '流量计',        '传感器', 'acq',     'sensor',     40),
    ('power_meter',     '电表',          '电气',   'acq',     'meter',      50),
    ('ai_module',       '采集模块',      '电气',   'acq',     'ai_module',  60),
    ('smart_plug',      '智能插座',      '电气',   'acq',     'other',      70),
    ('power_supply',    '电源',          '电气',   'asset',   'other',      80),
    ('vfd',             '变频器',        '电气',   'acq',     'other',      90),
    ('chiller',         '冷机',          '冷站',   'asset',   'other',      100),
    ('pump',            '水泵',          '冷站',   'asset',   'other',      110),
    ('cooling_tower',   '冷却塔',        '冷站',   'asset',   'other',      120),
    ('lora_node',       'LoRa 采集节点', '网关',   'acq',     'other',      130),
    ('lora_gateway',    'LoRa 网关',     '网关',   'gateway', 'other',      140),
    ('edge_gateway',    '边缘网关',      '网关',   'gateway', 'other',      150)
ON CONFLICT (code) DO NOTHING;

INSERT INTO device_brand (code, name, aliases) VALUES
    ('chint',        '正泰',             '{CHINT,CHNT}'),
    ('waveshare',    '微雪',             '{Waveshare}'),
    ('rika',         '建大仁科',         '{RIKA,仁科}'),
    ('milesight',    '星纵物联',         '{Milesight,星纵}'),
    ('xiaomi',       '小米',             '{Xiaomi,MI}'),
    ('generic',      '通用（映射表）',   '{}'),
    ('unregistered', '未登记',           '{}')
ON CONFLICT (code) DO NOTHING;

GRANT SELECT, INSERT, UPDATE, DELETE ON device_category, device_brand TO newco_api;   -- 未被引用的类别 / 品牌可删
GRANT SELECT, INSERT, UPDATE ON device_model, model_variant, model_profile TO newco_api;   -- 不给 DELETE：只停用不删（留痕）
REVOKE DELETE ON device_model, model_variant, model_profile FROM newco_api;
GRANT USAGE ON SEQUENCE device_brand_id_seq, device_model_id_seq, model_variant_id_seq, model_profile_id_seq TO newco_api;

COMMIT;
