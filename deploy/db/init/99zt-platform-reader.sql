-- P2-12c 问答专用全站只读账号（规划 phase2-model-ai.md 2.4 节 P2-12c、4.2 节「N3 的做法」）：
-- 登记表 platform_reader + 平台侧账号 ai-chat（tenant_id 为空、无密码）并登记进表。
-- 登记的账号在 newco/authz.py 的 load 里可见站 = 当前全部站（请求时现查，以后新建的站自动覆盖、跨租户），站上角色记成
-- platform_reader（不进 roles 表、能力表、ACK_ROLES，所以管理平台和告警处置一律拒绝）；它的 user_scopes 不看。
-- 另有三道限制在 api 里：所有非 GET 请求 403（退出除外）；带 X-Forwarded-For 的登录直接拒绝；管理平台不能停用 / 启用 / 重置密码。
--
-- 整文件一个事务，可重复执行（scripts/migrate.sh 级联时会重跑）：建表 IF NOT EXISTS；建账号和登记都 ON CONFLICT DO NOTHING，
-- **不回写 status / password_hash**：紧急关闭（运维 SQL 把 ai-chat 停用）之后迁移重跑也不会把它启用。
-- 不动 user_scopes 的表、约束、触发器，不改旧迁移，不动 ai-agent（巡检账号）的账号和授权。
-- 防误登记：库里已有同名 ai-chat 但它是租户账号或有任何授权 → 报错中止，什么都不改；还没登记进 platform_reader 时，
--   已有密码或有效会话也算冲突（不是本迁移刚建的空账号：登记了就会把原密码 / 会话的持有人升级成全站只读）。
--   已登记之后的重跑不看密码和会话（seed-test-users.sh 写过哈希、agent 有会话都是正常的），保持幂等。
-- 密码：本迁移不设。.env 配了 AGENT_CHAT_API_PASSWORD 时 scripts/seed-test-users.sh 才写哈希；没配 = 登不上 = 关。
-- 授权：newco_api 对登记表只 SELECT（会话校验顺带查）——api 进程被利用也造不出第二个全站只读账号，登记 / 撤销只能走迁移
--   或运维 SQL；newco_agent 不授权。
-- 锁：新表外键指向 users，建外键要 users 的 SHARE ROW EXCLUSIVE（挡写不挡读，毫秒级），一次拿齐、不升级；拿不到 5 秒放弃，
--   migrate.sh 按 55P03 重试。不碰 telemetry / device / point / station，不挡 ingest。
-- 只差大小写的账号（例如 AI-Chat）：存在就报错中止。api 对带 X-Forwarded-For 的登录按小写认登记账号，这种账号从公网会登不上，
--   先人工处理（改名；只停用不够，检查不看状态）再合入。
-- 回滚：反向 SQL 在 deploy/db/rollback/99zt-platform-reader.sql（删会话 → 停用账号并清掉密码哈希 → 删表 → 删台账行）。
--   回滚后重新合入时，本迁移不会把停用的 ai-chat 改回启用：要手工 UPDATE users SET status = 'active' WHERE login = 'ai-chat'，
--   再跑 scripts/seed-test-users.sh 写回密码。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS platform_reader (
    user_id    bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    note       text NOT NULL DEFAULT '' CHECK (length(note) <= 200),
    created_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE platform_reader IS '全站只读账号登记（P2-12c）：登记的账号可见站 = 全部站、只能 GET、只能内网登录；只经迁移 / 运维 SQL 增删';

INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, 'ai-chat', 'AI 问答（全站只读）')
ON CONFLICT (login) DO NOTHING;

DO $$
DECLARE r record;
BEGIN
    SELECT u.id, u.tenant_id, u.password_hash IS NOT NULL AS has_pw,
           EXISTS (SELECT 1 FROM user_scopes us WHERE us.user_id = u.id) AS has_scope,
           EXISTS (SELECT 1 FROM auth_session s WHERE s.user_id = u.id AND s.expires_at > now()) AS has_session,
           EXISTS (SELECT 1 FROM platform_reader pr WHERE pr.user_id = u.id) AS registered
      INTO r FROM users u WHERE u.login = 'ai-chat';
    IF r.tenant_id IS NOT NULL OR r.has_scope THEN
        RAISE EXCEPTION '99zt: 已有登录名 ai-chat 的账号（id %）是租户账号或带授权，不登记为全站只读；先人工核对', r.id;
    END IF;
    IF EXISTS (SELECT 1 FROM users WHERE lower(login) = 'ai-chat' AND login <> 'ai-chat') THEN
        RAISE EXCEPTION '99zt: 已有和 ai-chat 只差大小写的账号，带 X-Forwarded-For 时会被当成登记账号拒绝登录；先人工处理再合入';
    END IF;
    IF NOT r.registered AND (r.has_pw OR r.has_session) THEN
        RAISE EXCEPTION '99zt: 已有登录名 ai-chat 的账号（id %）还没登记却已有密码或有效会话，不登记为全站只读；先人工核对'
                        '（回滚后重新合入：反向 SQL 已清掉密码，账号有密码说明有人另外设过）', r.id;
    END IF;
END $$;

INSERT INTO platform_reader (user_id, note)
SELECT id, '看板问答（P2-12c），密码只在 agent 容器' FROM users WHERE login = 'ai-chat'
ON CONFLICT (user_id) DO NOTHING;

GRANT SELECT ON platform_reader TO newco_api;

COMMIT;
