-- 权限合一（管理平台计划第 1 段）：user_scopes 加授权人和到期时间。可重复执行，只增不减。
-- expires_at 非空且不晚于 now() 的授权不生效（newco/authz.py 的 SCOPE_SQL）；撤销 = 把 expires_at 设为当前时间，不删行。
-- 平台侧 / 租户侧的归属触发器、station(code) 全局唯一索引在第 2 段加。
ALTER TABLE user_scopes ADD COLUMN IF NOT EXISTS granted_by bigint REFERENCES users(id);
ALTER TABLE user_scopes ADD COLUMN IF NOT EXISTS expires_at timestamptz;
COMMENT ON COLUMN user_scopes.granted_by IS '授权人（users.id）；空 = 迁移 / 种子脚本授予';
COMMENT ON COLUMN user_scopes.expires_at IS '授权到期时间；空 = 长期有效；不晚于 now() 即不生效';
