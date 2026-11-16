-- 二期第 6 段：网关登记（设备与告警管理计划 §2.4、§4.5）。可重复执行，只增不减，整体一个事务。
-- 本段：gateway 加 status / config_source / desired_config_id / caps，网关凭据表 gateway_credential。
-- 配置版本 gateway_config 见 99u（第 7 段，含 desired_config_id 外键）；下发记录 gateway_config_push 在第 11 段。
BEGIN;
-- ALTER gateway 要强表锁：最多等 5 秒，拿不到就失败重来，不长时间堵住 ingest
SET LOCAL lock_timeout = '5s';

ALTER TABLE gateway ADD COLUMN IF NOT EXISTS status text;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS config_source text NOT NULL DEFAULT 'yaml';
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS desired_config_id bigint;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS caps jsonb NOT NULL DEFAULT '{}'::jsonb;
-- 网关额外订阅（如 LoRa NS 上行），和 v1 主题一起由库生成 ACL；停用即一并撤销（原 acl.static 里 gw-lab-01 的静态读权限迁到这里，Codex 审 PR #33）
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS extra_read_topics text[] NOT NULL DEFAULT '{}';
-- 现有网关：静态 acl / .env 里有账号的 4 个 = active；gw-sim-03（「未部署」，没有账号）和其他 = pending。暂定，按 Fable。
-- 只填空值：重跑不会把后来停用 / 启用过的状态改回去
UPDATE gateway SET status = CASE WHEN id IN ('gw-sim-01', 'gw-sim-02', 'gw-lab-01', 'gw-chiller-01') THEN 'active' ELSE 'pending' END
WHERE status IS NULL;
ALTER TABLE gateway ALTER COLUMN status SET DEFAULT 'pending';
ALTER TABLE gateway ALTER COLUMN status SET NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_status_chk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_status_chk CHECK (status IN ('pending', 'active', 'disabled'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_config_source_chk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_config_source_chk CHECK (config_source IN ('yaml', 'db'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_extra_read_chk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_extra_read_chk CHECK (cardinality(extra_read_topics) <= 16
            AND array_position(extra_read_topics, NULL) IS NULL
            AND array_to_string(extra_read_topics, ' ') ~ '^(lora/[a-z0-9][a-z0-9._-]{0,63}/uplink( |$))*$');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_caps_chk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_caps_chk CHECK (jsonb_typeof(caps) = 'object' AND pg_column_size(caps) <= 4096);
    END IF;
    -- id 同时是 MQTT 账号名和主题段：小写字母数字和 . _ -（新网关 gw- + 6 位，由接口生成）
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'gateway_id_chk') THEN
        ALTER TABLE gateway ADD CONSTRAINT gateway_id_chk CHECK (id ~ '^[a-z0-9][a-z0-9._-]{0,63}$') NOT VALID;
    END IF;
END $$;

-- 网关凭据：只存 mosquitto $7$ 哈希，明文只在生成时出现在开通包里一次。重置 = 旧行写 revoked_at + 插新行。
UPDATE gateway SET extra_read_topics = ARRAY['lora/ug65-lab-01/uplink'] WHERE id = 'gw-lab-01' AND extra_read_topics = '{}';

CREATE TABLE IF NOT EXISTS gateway_credential (
    id          bigserial PRIMARY KEY,
    gateway_id  text NOT NULL REFERENCES gateway(id),
    secret_hash text NOT NULL CHECK (secret_hash ~ '^\$7\$[0-9]+\$[A-Za-z0-9+/]+=*\$[A-Za-z0-9+/]+=*$'),
    issued_by   bigint REFERENCES users(id),
    issued_at   timestamptz NOT NULL DEFAULT now(),
    revoked_at  timestamptz,
    revoked_by  bigint REFERENCES users(id),
    CONSTRAINT gateway_credential_revoke_chk CHECK (revoked_at IS NULL OR revoked_at >= issued_at)
);
-- 每个网关同时最多一条有效凭据（并发重置时第二个撞唯一约束 → 409）
CREATE UNIQUE INDEX IF NOT EXISTS gateway_credential_active_key ON gateway_credential (gateway_id) WHERE revoked_at IS NULL;
CREATE INDEX IF NOT EXISTS gateway_credential_gw_idx ON gateway_credential (gateway_id, issued_at DESC, id DESC);

-- 凭据行不可改：只允许 revoked_at / revoked_by 从空写成一次值；不能删
CREATE OR REPLACE FUNCTION gateway_credential_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '网关凭据不能删除，只能吊销' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.id <> OLD.id OR NEW.gateway_id <> OLD.gateway_id OR NEW.secret_hash <> OLD.secret_hash
       OR NEW.issued_by IS DISTINCT FROM OLD.issued_by OR NEW.issued_at <> OLD.issued_at
       OR OLD.revoked_at IS NOT NULL THEN
        RAISE EXCEPTION '网关凭据不可修改（只能吊销一次）' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gateway_credential_guard ON gateway_credential;
CREATE TRIGGER gateway_credential_guard BEFORE UPDATE OR DELETE ON gateway_credential
    FOR EACH ROW EXECUTE FUNCTION gateway_credential_guard();

GRANT SELECT, INSERT ON gateway_credential TO newco_api;
GRANT UPDATE (revoked_at, revoked_by) ON gateway_credential TO newco_api;
GRANT USAGE ON SEQUENCE gateway_credential_id_seq TO newco_api;
GRANT INSERT ON gateway TO newco_api;
GRANT UPDATE (name, status) ON gateway TO newco_api;

COMMIT;
