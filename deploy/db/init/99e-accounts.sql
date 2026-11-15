-- 账号与授权（管理平台计划第 8 段，§3 99e / §1.2 G4–G6 / §1.3 细则 2）。可重复执行，只增不减。
-- 决定 4（11-15）：首登强制改密暂不做，所以不加 must_change_password。
-- 应用层（newco/authz.py 的 GRANTABLE / can_grant）判「谁能授什么」；这里只兜底 api 库账号被利用时的上限：
--   能新增 agent_admin（99b 旧策略）和三个项目角色（必须带 station_id）；永远不能新增 platform_admin / tenant_admin；
--   能改 expires_at / granted_by（撤销 = 设为当前时间，重新授权 = 同一行改回，G6），但不能动 platform_admin 的行。
BEGIN;

ALTER TABLE users ADD COLUMN IF NOT EXISTS phone text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS created_by bigint REFERENCES users(id);
COMMENT ON COLUMN users.created_by IS '建账号的人（users.id）；空 = 迁移 / 种子脚本建';

-- api：建租户账号（tenant_id 必须给，归属触发器保证与授权一致）、改显示名 / 手机 / 状态 / 密码哈希
GRANT INSERT (tenant_id, login, display_name, password_hash, phone, created_by) ON users TO newco_api;
GRANT UPDATE (display_name, phone, status, password_hash) ON users TO newco_api;
GRANT UPDATE (expires_at, granted_by) ON user_scopes TO newco_api;
GRANT SELECT ON roles TO newco_api;

DROP POLICY IF EXISTS user_scopes_api_project_roles ON user_scopes;
CREATE POLICY user_scopes_api_project_roles ON user_scopes FOR INSERT TO newco_api
  WITH CHECK (role IN ('site_manager', 'operator', 'viewer') AND tenant_id IS NOT NULL AND station_id IS NOT NULL
              AND org_unit_id IS NULL AND agent_id IS NULL);
DROP POLICY IF EXISTS user_scopes_api_expire ON user_scopes;
CREATE POLICY user_scopes_api_expire ON user_scopes FOR UPDATE TO newco_api
  USING (role <> 'platform_admin') WITH CHECK (role <> 'platform_admin');

-- C4：界面统一叫法
UPDATE roles SET name = '管理员', description = '本项目：看数据、确认告警、管本项目的运维员 / 巡查员账号' WHERE code = 'site_manager';
UPDATE roles SET name = '运维员', description = '本项目：看数据、确认告警' WHERE code = 'operator';
UPDATE roles SET name = '巡查员', description = '本项目：只看' WHERE code = 'viewer';

COMMIT;
