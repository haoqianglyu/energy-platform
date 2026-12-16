-- 99zzg-cn-calendar-2027.sql 的反向 SQL：清掉 2027 年的节假日。之后「工作日」按周一到周五算，发布规则时会提醒。
-- 不用先回退代码。执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzg-cn-calendar-2027.sql
BEGIN;
SET LOCAL lock_timeout = '3s';
DELETE FROM cn_calendar WHERE day BETWEEN '2027-01-01' AND '2027-12-31';
DELETE FROM schema_migrations WHERE filename = '99zzg-cn-calendar-2027.sql';
COMMIT;
