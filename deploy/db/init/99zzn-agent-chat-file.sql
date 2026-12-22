-- 问 AI 的附件（开关 AI_CHAT_FILES，默认 0；newco/chat_files.py）。
-- 内容：新表 agent_chat_file（一个附件一行，字节存库，和点表导入的原始文件同样做法）；agent_chat 加一列 file_ids（这一问带了哪些附件）。
--   只加不改，默认没有任何行。同一个附件可以被同一个人在同一个站的几问用到（反问之后点选重问）。
-- 保留：7 天后、或传了 1 小时没用上，由 agent 的问答线程把 content 和 content_text 清空，行留着（文件名、大小、时间，也用来算每天的额度）。
--   每日备份不含本表内容（scripts/backup-db.sh）。
-- 库账号：newco_api 查询、按列插入、只能改 used_at；newco_agent 查询、只能改 content / content_text（清空、存读出的文字）。都没有 DELETE。
-- 锁：加列只改目录（可空、没有默认值）；新表外键对 station、users 各拿一次 SHARE ROW EXCLUSIVE。5 秒拿不到放弃，scripts/migrate.sh 重试。
-- 幂等。反向 SQL：deploy/db/rollback/99zzn-agent-chat-file.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS agent_chat_file (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    station_id   bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
    kind         text NOT NULL CHECK (kind IN ('image', 'file')),
    mime         text NOT NULL,
    size         integer NOT NULL CHECK (size BETWEEN 1 AND 8388608),
    content      bytea CHECK (octet_length(content) BETWEEN 1 AND 8388608),
    content_text text,
    used_at      timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE agent_chat_file ALTER COLUMN content SET STORAGE EXTERNAL;   -- 本身都压缩过，不再试压
COMMENT ON TABLE agent_chat_file IS '问 AI 的附件：只有上传的人在同一个站能看；7 天后清空内容';
COMMENT ON COLUMN agent_chat_file.content IS '图片（已去掉拍摄信息）或文件的字节；清空后为 NULL';
COMMENT ON COLUMN agent_chat_file.content_text IS '读出来的文字（同一个附件再问时不重读）；和 content 一起清空';
COMMENT ON COLUMN agent_chat_file.used_at IS '第一次随问题提交的时间；空 = 传了还没用上';

CREATE INDEX IF NOT EXISTS agent_chat_file_created_idx ON agent_chat_file (created_at);
CREATE INDEX IF NOT EXISTS agent_chat_file_alive_idx ON agent_chat_file (created_at) WHERE content IS NOT NULL;

ALTER TABLE agent_chat ADD COLUMN IF NOT EXISTS file_ids uuid[];
COMMENT ON COLUMN agent_chat.file_ids IS '这一问带的附件（agent_chat_file.id），没带为空';

GRANT SELECT, INSERT (station_id, user_id, name, kind, mime, size, content), UPDATE (used_at) ON agent_chat_file TO newco_api;
GRANT INSERT (file_ids) ON agent_chat TO newco_api;
GRANT SELECT, UPDATE (content, content_text) ON agent_chat_file TO newco_agent;

COMMIT;
