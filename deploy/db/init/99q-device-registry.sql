-- 二期第 3 段：设备库（设备与告警管理计划 §2.2、§3.1–3.4）。可重复执行，只增不减。
-- 文件名：计划原定 99k，已被一期占用，设备线改用 99p–99r（见计划进度记录第 1 段）。
-- 回填（现有设备 / 网关 → device_asset）不在这里做：有模板的设备要对上 import-models 导入的型号，
-- 由 python -m newco.registry backfill-assets 在 import-models 之后执行（deploy.sh；幂等）。暂定，按 Fable。
-- 本段只给 device / gateway 加 asset_id、model_id、managed_by；总线、地址、点表版本、覆盖等列在第 7 段加。

-- 类别：资产编码前缀（KD-<前缀>-<6 位>）。显式列、种子写死，不按编码推导（避免 PS 撞号、改名漂移）。暂定，按 Fable。
ALTER TABLE device_category ADD COLUMN IF NOT EXISTS code_prefix text;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_category_code_prefix_chk') THEN
        ALTER TABLE device_category ADD CONSTRAINT device_category_code_prefix_chk CHECK (code_prefix ~ '^[A-Z]{2}$');
    END IF;
END $$;
-- 未分类：只给回填用（没有 device_type、kind 也对不上的旧设备），录入 / 导入不可选
INSERT INTO device_category (code, name, group_name, role, legacy_kind, sort) VALUES
    ('unknown', '未分类（回填）', '其他', 'asset', 'other', 9000)
ON CONFLICT (code) DO NOTHING;
UPDATE device_category c SET code_prefix = v.p FROM (VALUES
    ('compressor', 'CP'), ('pressure_sensor', 'PT'), ('th_sensor', 'TH'), ('flow_meter', 'FM'), ('power_meter', 'EM'),
    ('ai_module', 'AI'), ('smart_plug', 'SP'), ('power_supply', 'PS'), ('vfd', 'VF'), ('chiller', 'CH'), ('pump', 'PU'),
    ('cooling_tower', 'CT'), ('lora_node', 'LN'), ('lora_gateway', 'LG'), ('edge_gateway', 'GW'), ('unknown', 'UN')
) AS v(code, p) WHERE c.code = v.code AND c.code_prefix IS NULL;

-- 资产编码：KD-<类别前缀>-<6 位 Crockford base32>，生成后终身不变
CREATE OR REPLACE FUNCTION asset_code_new(prefix text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    alphabet constant text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
    s text;
BEGIN
    LOOP
        s := 'KD-' || prefix || '-';
        FOR i IN 1..6 LOOP
            s := s || substr(alphabet, 1 + floor(random() * 32)::int, 1);
        END LOOP;
        EXIT WHEN NOT EXISTS (SELECT 1 FROM device_asset WHERE asset_code = s);
    END LOOP;
    RETURN s;
END $$;

CREATE TABLE IF NOT EXISTS asset_import_batch (
    id         bigserial PRIMARY KEY,
    filename   text NOT NULL DEFAULT '',
    rows       int NOT NULL CHECK (rows >= 0),
    created_by bigint REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS device_asset (
    id             bigserial PRIMARY KEY,
    asset_code     text NOT NULL UNIQUE,
    model_id       bigint NOT NULL REFERENCES device_model(id) ON DELETE RESTRICT,
    sn             text NOT NULL CHECK (length(sn) BETWEEN 1 AND 80 AND sn = btrim(sn)),
    sn_source      text NOT NULL DEFAULT 'vendor' CHECK (sn_source IN ('vendor', 'platform', 'legacy')),
    ownership      text NOT NULL DEFAULT 'platform' CHECK (ownership IN ('platform', 'customer')),
    status         text NOT NULL DEFAULT 'in_stock' CHECK (status IN ('in_stock', 'allocated', 'installed', 'repair', 'scrapped')),
    agent_id       bigint REFERENCES agent(id),
    station_id     bigint REFERENCES station(id),
    device_id      bigint REFERENCES device(id),
    gateway_id     text REFERENCES gateway(id),
    hw             jsonb NOT NULL DEFAULT '{}',
    mfg_date       date,
    warranty_until date,
    batch_id       bigint REFERENCES asset_import_batch(id),
    note           text NOT NULL DEFAULT '',
    created_by     bigint REFERENCES users(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (model_id, sn),
    -- 不变量（Fable 补充）：在库无代理商；已分配有代理商；只有已安装才绑站点 / 设备行；客户设备不经过在库 / 分配
    CONSTRAINT device_asset_in_stock_chk  CHECK (status <> 'in_stock' OR agent_id IS NULL),
    CONSTRAINT device_asset_allocated_chk CHECK (status <> 'allocated' OR agent_id IS NOT NULL),
    CONSTRAINT device_asset_installed_chk CHECK ((status = 'installed') = (station_id IS NOT NULL)),
    CONSTRAINT device_asset_binding_chk   CHECK (status = 'installed' OR (device_id IS NULL AND gateway_id IS NULL)),
    CONSTRAINT device_asset_customer_chk  CHECK (ownership <> 'customer' OR status NOT IN ('in_stock', 'allocated'))
);
CREATE UNIQUE INDEX IF NOT EXISTS device_asset_device_key ON device_asset (device_id) WHERE device_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS device_asset_gateway_key ON device_asset (gateway_id) WHERE gateway_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS device_asset_agent_idx ON device_asset (agent_id, status);
CREATE INDEX IF NOT EXISTS device_asset_status_idx ON device_asset (status, model_id);

-- 履历：只追加
CREATE TABLE IF NOT EXISTS device_asset_event (
    id          bigserial PRIMARY KEY,
    asset_id    bigint NOT NULL REFERENCES device_asset(id),
    at          timestamptz NOT NULL DEFAULT now(),
    actor_id    bigint REFERENCES users(id),
    action      text NOT NULL CHECK (action IN ('create', 'import', 'backfill', 'allocate', 'recall', 'install', 'remove',
                                                'replace', 'repair', 'return', 'scrap', 'register')),
    from_status text,
    to_status   text NOT NULL,
    agent_id    bigint,
    station_id  bigint,
    device_id   bigint,
    detail      jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS device_asset_event_asset_idx ON device_asset_event (asset_id, at DESC, id DESC);

-- 项目设备 / 网关指向资产。这一列非空 = 「添加过的设备」
ALTER TABLE device  ADD COLUMN IF NOT EXISTS asset_id bigint REFERENCES device_asset(id);
ALTER TABLE device  ADD COLUMN IF NOT EXISTS model_id bigint REFERENCES device_model(id);
ALTER TABLE device  ADD COLUMN IF NOT EXISTS managed_by text NOT NULL DEFAULT 'yaml';
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS asset_id bigint REFERENCES device_asset(id);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_managed_by_chk') THEN
        ALTER TABLE device ADD CONSTRAINT device_managed_by_chk CHECK (managed_by IN ('yaml', 'db'));
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS device_asset_id_key ON device (asset_id) WHERE asset_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS gateway_asset_id_key ON gateway (asset_id) WHERE asset_id IS NOT NULL;

-- ---------- 触发器 ----------
-- 状态机兜底（接口另校验一遍）。暂定，按 Fable：
--   in_stock → allocated / repair / scrapped；allocated → in_stock / installed / repair / scrapped；
--   installed → allocated（移出）/ repair（只供「更换」在同一事务里用）；repair → allocated / in_stock / scrapped；
--   客户设备另有 installed → scrapped、repair → installed；scrapped 终态。
--   INSERT 只能是 in_stock（平台硬件）或 installed。资产编码、归属不能改。
CREATE OR REPLACE FUNCTION device_asset_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    ok boolean;
    pfx text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('in_stock', 'installed') THEN
            RAISE EXCEPTION '新登记的设备只能是在库或已安装，不能是 %', NEW.status USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.asset_code IS NULL THEN
            SELECT coalesce(c.code_prefix, upper(left(c.code, 2))) INTO pfx
              FROM device_model m JOIN device_category c ON c.code = m.category_code WHERE m.id = NEW.model_id;
            NEW.asset_code := asset_code_new(coalesce(pfx, 'XX'));
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.asset_code IS DISTINCT FROM OLD.asset_code OR NEW.ownership IS DISTINCT FROM OLD.ownership THEN
        RAISE EXCEPTION '资产编码和归属登记后不能改' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> OLD.status THEN
        ok := CASE OLD.status
            WHEN 'in_stock'  THEN NEW.status IN ('allocated', 'repair', 'scrapped')
            WHEN 'allocated' THEN NEW.status IN ('in_stock', 'installed', 'repair', 'scrapped')
            WHEN 'installed' THEN NEW.status IN ('allocated', 'repair') OR (OLD.ownership = 'customer' AND NEW.status = 'scrapped')
            WHEN 'repair'    THEN NEW.status IN ('allocated', 'in_stock', 'scrapped') OR (OLD.ownership = 'customer' AND NEW.status = 'installed')
            ELSE false END;
        IF NOT ok THEN
            RAISE EXCEPTION '设备状态不能从 % 改成 %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
        END IF;
    ELSIF OLD.status = 'scrapped' THEN
        RAISE EXCEPTION '已报废的设备不能再修改' USING ERRCODE = 'check_violation';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS device_asset_guard ON device_asset;
CREATE TRIGGER device_asset_guard BEFORE INSERT OR UPDATE ON device_asset
    FOR EACH ROW EXECUTE FUNCTION device_asset_guard();

CREATE OR REPLACE FUNCTION device_asset_event_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '设备履历只能追加' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS device_asset_event_guard ON device_asset_event;
CREATE TRIGGER device_asset_event_guard BEFORE UPDATE OR DELETE ON device_asset_event
    FOR EACH ROW EXECUTE FUNCTION device_asset_event_guard();

-- ---------- 授权：不给 DELETE（报废留痕）；履历只给 INSERT / SELECT ----------
GRANT SELECT, INSERT, UPDATE ON device_asset TO newco_api;
GRANT SELECT, INSERT ON device_asset_event, asset_import_batch TO newco_api;
GRANT UPDATE (asset_id, model_id) ON device TO newco_api;
GRANT UPDATE (asset_id) ON gateway TO newco_api;
GRANT USAGE ON SEQUENCE device_asset_id_seq, device_asset_event_id_seq, asset_import_batch_id_seq TO newco_api;
