-- 99zzo-twin-suggest.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzo-twin-suggest.sql
-- 只是任务记录，不备份。旧代码配新库照常跑，所以不是必须执行的。
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP TABLE IF EXISTS twin_suggest;
DELETE FROM schema_migrations WHERE filename = '99zzo-twin-suggest.sql';
COMMIT;
