-- 管理平台第 5 段：操作审计表 + 代理商档案补列 + 「刻度云直营」+ 每个站必挂代理商。
-- 名词：这里的 agent = 代理商（agent 表 / agent_admin），不是 AI 巡检（newco/agent/、99-agent.sql）。
-- 可重复执行（scripts/migrate.sh 每次部署重跑）；只增不减。
BEGIN;

-- ---------- audit_log：只追加。api 账号只有 INSERT / SELECT；触发器拦 UPDATE / DELETE / TRUNCATE（对表 owner 也生效）----------
-- 不对 users / agent / station 建外键：对象被删或改名后审计原样保留（登录名、角色另存一份快照）。
CREATE TABLE IF NOT EXISTS audit_log (
    id              bigserial PRIMARY KEY,
    at              timestamptz NOT NULL DEFAULT now(),
    actor_id        bigint,                 -- 登录失败时为空
    actor_login     text NOT NULL DEFAULT '',
    actor_role      text NOT NULL DEFAULT '',
    actor_agent_id  bigint,                 -- 操作人所属代理商（agent_admin）
    action          text NOT NULL,          -- auth.login / auth.login_failed / auth.logout / alarm.ack / agent.create …
    target_type     text NOT NULL DEFAULT '',
    target_id       text NOT NULL DEFAULT '',
    agent_id        bigint,                 -- 关联代理商（对象本身是代理商，或站当时所属代理商）
    station_id      bigint,
    tenant_id       text,
    detail          jsonb NOT NULL DEFAULT '{}',
    ip              text NOT NULL DEFAULT '',
    result          text NOT NULL DEFAULT 'ok' CHECK (result IN ('ok', 'failed', 'denied'))
);
-- audit_log_at_idx 已由 99t 的 audit_log_at_id_idx (at DESC, id DESC) 替换，这里不再建
CREATE INDEX IF NOT EXISTS audit_log_agent_idx ON audit_log (agent_id, at DESC);
CREATE INDEX IF NOT EXISTS audit_log_actor_agent_idx ON audit_log (actor_agent_id, at DESC);
CREATE INDEX IF NOT EXISTS audit_log_target_idx ON audit_log (target_type, target_id, at DESC);

CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only (% not allowed)', TG_OP USING ERRCODE = 'insufficient_privilege';
END $$;
DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log;
CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log;
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only();

REVOKE ALL ON audit_log FROM newco_api;
GRANT SELECT, INSERT ON audit_log TO newco_api;
GRANT USAGE ON SEQUENCE audit_log_id_seq TO newco_api;

-- ---------- agent 档案补列 ----------
ALTER TABLE agent ADD COLUMN IF NOT EXISTS status        text NOT NULL DEFAULT 'active';
ALTER TABLE agent ADD COLUMN IF NOT EXISTS is_direct     boolean NOT NULL DEFAULT false;
ALTER TABLE agent ADD COLUMN IF NOT EXISTS contact_name  text NOT NULL DEFAULT '';
ALTER TABLE agent ADD COLUMN IF NOT EXISTS contact_phone text NOT NULL DEFAULT '';
ALTER TABLE agent ADD COLUMN IF NOT EXISTS credit_code   text NOT NULL DEFAULT '';
ALTER TABLE agent ADD COLUMN IF NOT EXISTS region_codes  text[] NOT NULL DEFAULT '{}';   -- 负责区域：市级区划码，可多个（G7 按市判跨区）
ALTER TABLE agent ADD COLUMN IF NOT EXISTS note          text NOT NULL DEFAULT '';
ALTER TABLE agent ADD COLUMN IF NOT EXISTS updated_at    timestamptz NOT NULL DEFAULT now();
ALTER TABLE agent DROP CONSTRAINT IF EXISTS agent_status_chk;
ALTER TABLE agent ADD CONSTRAINT agent_status_chk CHECK (status IN ('active', 'disabled'));
CREATE UNIQUE INDEX IF NOT EXISTS agent_direct_uniq ON agent (is_direct) WHERE is_direct;         -- 直营最多一行
CREATE UNIQUE INDEX IF NOT EXISTS agent_credit_code_uniq ON agent (credit_code) WHERE credit_code <> '';

INSERT INTO agent (code, name, is_direct, note) VALUES ('ag-direct', '刻度云直营', true, '平台运营方直属项目')
ON CONFLICT (code) DO NOTHING;
-- 已有编码为 ag-direct 的普通代理商（旧接口可以建）：不自动提升为直营（会把未归属站连同其管理员授权一起送过去），中止等人工处理
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM agent WHERE code = 'ag-direct' AND NOT is_direct) THEN
    RAISE EXCEPTION '已有编码 ag-direct 的普通代理商，不能自动设为直营；请先改掉它的编码或确认后手工 UPDATE is_direct';
  END IF;
END $$;

-- 直营不能停用、不能改编码、不能取消直营标记（应用层也拦，这里兜底）
CREATE OR REPLACE FUNCTION agent_direct_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.is_direct AND (NOT NEW.is_direct OR NEW.status <> 'active' OR NEW.code <> OLD.code) THEN
    RAISE EXCEPTION 'agent % is the direct agent: cannot disable, rename code or unset is_direct', OLD.code
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS agent_direct_guard ON agent;
CREATE TRIGGER agent_direct_guard BEFORE UPDATE ON agent FOR EACH ROW EXECUTE FUNCTION agent_direct_guard();

GRANT INSERT (code, name, region, contact_name, contact_phone, credit_code, region_codes, note) ON agent TO newco_api;
GRANT UPDATE (name, region, status, contact_name, contact_phone, credit_code, region_codes, note, updated_at) ON agent TO newco_api;

-- ---------- station.agent_id：回填直营 → 空值自动落直营（插入和改成空都算）→ 非空 ----------
-- 「移出代理商」= 移回直营（把 agent_id 改成空也会被触发器改成直营）。
UPDATE station SET agent_id = (SELECT id FROM agent WHERE is_direct) WHERE agent_id IS NULL;

CREATE OR REPLACE FUNCTION station_default_agent() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.agent_id IS NULL THEN
    NEW.agent_id := (SELECT id FROM agent WHERE is_direct);
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS station_default_agent ON station;
CREATE TRIGGER station_default_agent BEFORE INSERT OR UPDATE OF agent_id ON station
  FOR EACH ROW EXECUTE FUNCTION station_default_agent();

ALTER TABLE station ALTER COLUMN agent_id SET NOT NULL;

COMMIT;
