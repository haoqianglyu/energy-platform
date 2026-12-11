-- 99zt-platform-reader.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zt-platform-reader.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）；而且新代码在表删掉后
--   会话校验会报错（查不到 platform_reader），所有接口 500。
-- 做什么：登记行先备份到 platform_reader_backup_99zt → 删登记账号的会话 → 停用登记账号并清掉密码哈希（不删账号：审计记录
--   引用它）→ 删表 → 删台账行。清密码是为了重新合入：正向迁移对「还没登记却已有密码 / 会话」的 ai-chat 报错中止。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 重新合入：正向迁移建账号是 ON CONFLICT DO NOTHING、不回写 status，停用的 ai-chat 不会被改回启用；要用时手工
--   UPDATE users SET status = 'active' WHERE login = 'ai-chat'; 再跑 scripts/seed-test-users.sh 重新写密码哈希
--   （.env 的 AGENT_CHAT_API_PASSWORD 还在就用它）。
-- 锁：DROP 表要撤掉指向 users 的外键，会拿 users 的 AccessExclusiveLock（挡读也挡写，持有到提交，正常毫秒级）。
--   拿不到 5 秒放弃、整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE platform_reader_backup_99zt AS SELECT * FROM platform_reader;
DELETE FROM auth_session WHERE user_id IN (SELECT user_id FROM platform_reader);
UPDATE users SET status = 'disabled', password_hash = NULL WHERE id IN (SELECT user_id FROM platform_reader);
DROP TABLE IF EXISTS platform_reader;
DELETE FROM schema_migrations WHERE filename = '99zt-platform-reader.sql';
COMMIT;
