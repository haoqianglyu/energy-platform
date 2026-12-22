-- 99zzn-agent-chat-file.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署（agent 领任务要读 agent_chat.file_ids，先删列会让问答停掉），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzn-agent-chat-file.sql
-- 附件本来只留 7 天，不备份，直接删。旧代码配新库照常跑，所以不是必须执行的。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE agent_chat DROP COLUMN IF EXISTS file_ids;
DROP TABLE IF EXISTS agent_chat_file;
DELETE FROM schema_migrations WHERE filename = '99zzn-agent-chat-file.sql';
COMMIT;
