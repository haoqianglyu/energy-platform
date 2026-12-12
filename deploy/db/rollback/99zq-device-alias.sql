-- 99zq-device-alias.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zq-device-alias.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 旧代码配新库照常跑（旧代码不读这张表），所以本文件不是必须执行的，执行前要把关人确认。
-- 已有的别名先备份到 device_alias_backup_99zq（确认不要了再手工 DROP）；操作日志里的 device_alias.* 记录只追加、不删。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 锁：DROP 表要撤掉指向 device / users 的外键，会拿 device、users 的 AccessExclusiveLock（挡读也挡写，持有到提交，
--   正常毫秒级）。拿不到 5 秒放弃、整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的
--   时段（整点后 10 分钟、00:15–00:45、02:55–03:30、04:10–04:30 北京时间）。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE device_alias_backup_99zq AS SELECT id, device_id, alias, source, created_by, created_at FROM device_alias;
DROP TABLE IF EXISTS device_alias;
DROP FUNCTION IF EXISTS device_alias_norm(text);
DELETE FROM schema_migrations WHERE filename = '99zq-device-alias.sql';
COMMIT;
