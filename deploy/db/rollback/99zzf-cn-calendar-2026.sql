-- 99zzf-cn-calendar-2026.sql 的反向 SQL：清掉 2026 年的节假日。之后「工作日」按周一到周五算，发布规则时会提醒。
-- 用法：先回退代码并部署（不然台账行删了，下次部署 migrate.sh 会把它又跑一遍），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzf-cn-calendar-2026.sql
-- 和 99zzd 一起撤：不用单独执行这份，99zzd 的反向 SQL 会连表带台账行一起删。
BEGIN;
SET LOCAL lock_timeout = '3s';
DELETE FROM cn_calendar WHERE day BETWEEN '2026-01-01' AND '2026-12-31';
DELETE FROM schema_migrations WHERE filename = '99zzf-cn-calendar-2026.sql';
COMMIT;
