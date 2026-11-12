-- 登录（1b）：会话表 + api 账号读用户/权限表的授权。幂等：新数据卷由 initdb 执行，已有数据卷由 scripts/migrate.sh 补跑。
-- 初始管理员账号不在这里写（密码哈希不进 git）：由 scripts/seed-admin.sh 从服务器 .env 的 ADMIN_INITIAL_PASSWORD
-- 生成 argon2id 哈希后写入（deploy.sh 自动跑）。

ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at timestamptz;

-- 服务端会话：cookie 里是随机 token，库里只存它的 SHA-256；退出登录 = 删行
CREATE TABLE IF NOT EXISTS auth_session (
    token_hash   bytea PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    ip           text
);
CREATE INDEX IF NOT EXISTS auth_session_expires_idx ON auth_session (expires_at);

-- api：读用户 / 管辖范围；写会话；只能改 users 的最近登录时间（不能改密码哈希）
GRANT SELECT ON users, user_scopes TO newco_api;
GRANT UPDATE (last_login_at) ON users TO newco_api;
GRANT SELECT, INSERT, DELETE ON auth_session TO newco_api;
