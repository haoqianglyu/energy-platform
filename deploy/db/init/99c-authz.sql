-- 权限合一（管理平台计划第 1 段）：user_scopes 加授权人和到期时间。可重复执行，只增不减。
-- expires_at 非空且不晚于 now() 的授权不生效（newco/authz.py 的 SCOPE_SQL）；撤销 = 把 expires_at 设为当前时间，不删行。
-- 第 2 段（本文件下半部分）：归属触发器 user_scopes_owner_chk、station(code) 全局唯一索引。
ALTER TABLE user_scopes ADD COLUMN IF NOT EXISTS granted_by bigint REFERENCES users(id);
ALTER TABLE user_scopes ADD COLUMN IF NOT EXISTS expires_at timestamptz;
COMMENT ON COLUMN user_scopes.granted_by IS '授权人（users.id）；空 = 迁移 / 种子脚本授予';
COMMENT ON COLUMN user_scopes.expires_at IS '授权到期时间；空 = 长期有效；不晚于 now() 即不生效';

-- ==================== 第 2 段：两个安全缺口（计划 §1.2 G16 / §3 99c） ====================
BEGIN;

-- ---------- 授权归属触发器 user_scopes_owner_chk ----------
-- 平台侧账号（users.tenant_id 为空）只能有 platform_admin / agent_admin；
-- 租户账号只能有租户内角色，且授权的 tenant_id 必须等于账号的 tenant_id（站 / 组织节点经外键 (tenant_id, x) 绑在同一租户）。
-- 定义者权限 + 固定 search_path：触发器读 users 不依赖调用者的权限，也不能被临时 schema 劫持。
CREATE OR REPLACE FUNCTION user_scopes_owner_violation(u_tenant text, s_tenant text, s_role text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT CASE
    WHEN u_tenant IS NULL AND s_role NOT IN ('platform_admin', 'agent_admin')
      THEN format('平台侧账号不能有租户内角色 %s', s_role)
    WHEN u_tenant IS NOT NULL AND s_role IN ('platform_admin', 'agent_admin')
      THEN format('租户账号不能有平台侧角色 %s', s_role)
    WHEN u_tenant IS NOT NULL AND s_tenant IS DISTINCT FROM u_tenant
      THEN format('租户账号（%s）不能被授权别的租户（%s）', u_tenant, coalesce(s_tenant, '空'))
  END
$$;

-- 建之前先查现有违规行：有就报错列出，不删（预期为 0）
DO $$
DECLARE bad text;
BEGIN
  SELECT string_agg(format('user_scopes.id=%s 账号 %s：%s', us.id, u.login,
                           user_scopes_owner_violation(u.tenant_id, us.tenant_id, us.role)), E'\n' ORDER BY us.id)
    INTO bad
  FROM user_scopes us JOIN users u ON u.id = us.user_id
  WHERE user_scopes_owner_violation(u.tenant_id, us.tenant_id, us.role) IS NOT NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION E'user_scopes 有归属不一致的授权，请人工处理后再部署：\n%', bad;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION user_scopes_owner_chk() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE ut text; msg text;
BEGIN
  -- FOR SHARE：与并发的「改账号租户」（UPDATE users 取行锁）互斥，防止两个事务各自读到旧租户后交错提交（关口 A Codex 3）
  SELECT u.tenant_id INTO ut FROM users u WHERE u.id = NEW.user_id FOR SHARE;
  IF NOT FOUND THEN
    RETURN NEW;   -- 账号不存在：交给外键报错
  END IF;
  msg := user_scopes_owner_violation(ut, NEW.tenant_id, NEW.role);
  IF msg IS NOT NULL THEN
    RAISE EXCEPTION 'user_scopes_owner_chk: %', msg USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS user_scopes_owner_chk ON user_scopes;
CREATE TRIGGER user_scopes_owner_chk BEFORE INSERT OR UPDATE OF user_id, tenant_id, role ON user_scopes
  FOR EACH ROW EXECUTE FUNCTION user_scopes_owner_chk();

-- 反方向：改账号的 tenant_id 时，已有授权也必须仍然一致（否则改一下账号归属就能绕过上面的触发器）
CREATE OR REPLACE FUNCTION users_tenant_scope_chk() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE msg text;
BEGIN
  SELECT user_scopes_owner_violation(NEW.tenant_id, us.tenant_id, us.role) INTO msg
  FROM user_scopes us WHERE us.user_id = NEW.id AND user_scopes_owner_violation(NEW.tenant_id, us.tenant_id, us.role) IS NOT NULL
  LIMIT 1;
  IF msg IS NOT NULL THEN
    RAISE EXCEPTION 'user_scopes_owner_chk（改账号租户 %）: %', NEW.login, msg USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS users_tenant_scope_chk ON users;
CREATE TRIGGER users_tenant_scope_chk BEFORE UPDATE OF tenant_id ON users
  FOR EACH ROW WHEN (OLD.tenant_id IS DISTINCT FROM NEW.tenant_id) EXECUTE FUNCTION users_tenant_scope_chk();

-- ---------- station(code) 全局唯一（G16）：站码也是 MQTT 主题里的 {site}，多处按裸站码取配置 ----------
DO $$
DECLARE dup text;
BEGIN
  SELECT string_agg(format('%s ×%s', code, n), ', ') INTO dup
  FROM (SELECT code, count(*) n FROM station GROUP BY code HAVING count(*) > 1) d;
  IF dup IS NOT NULL THEN
    RAISE EXCEPTION '站码重复，不能加全局唯一索引，请人工处理：%', dup;
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS station_code_uniq ON station (code);

COMMIT;
