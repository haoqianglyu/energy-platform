-- 代理商层（11-14 业主定架构：刻度云（平台运营方）→ 代理商 → 项目（站点））。
-- 方案：不动现有组织树（tenant → org_unit → station；冷站挂在「华东一厂」下，viewer 靠它看到冷站），另建平台级代理商：
--   agent 表；station.agent_id（空 = 运营方直属）；user_scopes.agent_id + 角色 agent_admin（看该代理商名下全部站点）。
-- 幂等：新数据卷由 initdb 执行；已有数据卷由 scripts/migrate.sh 每次部署补跑（约束 / 索引 / 策略都是删掉重建）。
-- 示例账号 agent_demo 的登录密码由 scripts/seed-test-users.sh 从 .env 的 AGENT_DEMO_PASSWORD 写哈希（不进 git）。
BEGIN;

INSERT INTO roles (code, name, description) VALUES
  ('agent_admin', '代理商管理员', '代理商名下全部站点：看数据、确认告警')
ON CONFLICT (code) DO NOTHING;

CREATE TABLE IF NOT EXISTS agent (
    id          bigserial PRIMARY KEY,
    code        text NOT NULL UNIQUE,            -- 例：ag-wuxi-demo
    name        text NOT NULL,
    region      text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- 空 = 运营方直属。代理商不属于任何租户：一个代理商名下可以有不同租户的站
ALTER TABLE station ADD COLUMN IF NOT EXISTS agent_id bigint REFERENCES agent(id);
CREATE INDEX IF NOT EXISTS station_agent_idx ON station (agent_id) WHERE agent_id IS NOT NULL;
ALTER TABLE user_scopes ADD COLUMN IF NOT EXISTS agent_id bigint REFERENCES agent(id);

-- ---------- user_scopes 约束：10-schema.sql 里三个 CHECK 是自动命名的（user_scopes_check / _check1 / _check2），
-- 删掉它们和本文件自己的四个固定名字，按新规则重建（每次都删了重建，可重复执行）。
-- 只删这 7 个认识的名字：后面的文件（99c 起）加的 CHECK 不受每次部署重跑的影响。
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_check;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_check1;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_check2;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_one_target;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_platform_no_tenant;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_platform_whole;
ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS user_scopes_agent_scope;
-- 范围三选一（或都空）：org_unit / station / agent
ALTER TABLE user_scopes ADD CONSTRAINT user_scopes_one_target CHECK (num_nonnulls(org_unit_id, station_id, agent_id) <= 1);
-- 平台侧角色（platform_admin / agent_admin）不属于租户；租户内角色必须有租户
ALTER TABLE user_scopes ADD CONSTRAINT user_scopes_platform_no_tenant
  CHECK ((role IN ('platform_admin', 'agent_admin')) = (tenant_id IS NULL));
ALTER TABLE user_scopes ADD CONSTRAINT user_scopes_platform_whole
  CHECK (role <> 'platform_admin' OR num_nonnulls(org_unit_id, station_id, agent_id) = 0);
-- agent_admin 必须且只能用 agent 范围
ALTER TABLE user_scopes ADD CONSTRAINT user_scopes_agent_scope CHECK ((role = 'agent_admin') = (agent_id IS NOT NULL));

DROP INDEX IF EXISTS user_scopes_uniq;
CREATE UNIQUE INDEX user_scopes_uniq ON user_scopes
    (user_id, role, coalesce(tenant_id, ''), coalesce(org_unit_id, 0), coalesce(station_id, 0), coalesce(agent_id, 0));

-- ---------- api 账号：管理后台「代理商」页要用的最小写权限 ----------
GRANT SELECT ON agent TO newco_api;
GRANT INSERT (code, name, region) ON agent TO newco_api;
GRANT UPDATE (name, region) ON agent TO newco_api;
GRANT USAGE ON SEQUENCE agent_id_seq TO newco_api;
GRANT UPDATE (agent_id) ON station TO newco_api;                         -- 把站挂到 / 移出代理商
GRANT INSERT (login, display_name, password_hash) ON users TO newco_api; -- tenant_id 取默认 NULL，status 取默认 active
GRANT USAGE ON SEQUENCE users_id_seq TO newco_api;
GRANT INSERT ON user_scopes TO newco_api;
GRANT USAGE ON SEQUENCE user_scopes_id_seq TO newco_api;

-- 行级权限：api 账号只能新建 agent_admin 授权（防止 api 被利用后给自己造平台管理员 / 租户管理员）。
-- 表 owner（postgres，迁移 / 种子脚本）不受影响；读不受限（api 鉴权要读全部授权）。
ALTER TABLE user_scopes ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS user_scopes_read ON user_scopes;
CREATE POLICY user_scopes_read ON user_scopes FOR SELECT USING (true);
DROP POLICY IF EXISTS user_scopes_api_agent_admin ON user_scopes;
CREATE POLICY user_scopes_api_agent_admin ON user_scopes FOR INSERT TO newco_api
  WITH CHECK (role = 'agent_admin' AND agent_id IS NOT NULL AND tenant_id IS NULL
              AND org_unit_id IS NULL AND station_id IS NULL);

-- ---------- 示例数据：示例代理商（无锡）← 实验台 + 1 号冷站；账号 agent_demo ----------
-- 只在代理商第一次建出来时挂站：之后在管理后台移出的站，重跑迁移不会被挂回去
DO $$
DECLARE aid bigint;
BEGIN
  INSERT INTO agent (code, name, region) VALUES ('ag-wuxi-demo', '示例代理商（无锡）', '无锡')
  ON CONFLICT (code) DO NOTHING RETURNING id INTO aid;
  IF aid IS NOT NULL THEN
    UPDATE station SET agent_id = aid
    WHERE tenant_id = 't-demo' AND code IN ('st-lab-01', 'st-chiller-01') AND agent_id IS NULL;
  END IF;
END $$;

INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, 'agent_demo', '示例代理商管理员')
ON CONFLICT (login) DO NOTHING;
INSERT INTO user_scopes (user_id, tenant_id, role, agent_id)
SELECT u.id, NULL, 'agent_admin', a.id FROM users u, agent a WHERE u.login = 'agent_demo' AND a.code = 'ag-wuxi-demo'
ON CONFLICT DO NOTHING;

COMMIT;
