-- 99zn-twin-layout.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zn-twin-layout.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 已发布的版本和草稿先备份到 *_backup_99zn（确认不要了再手工 DROP）；回退后这些站回到仓库文件 / 自动图，不报错。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 锁：DROP 两张表要撤掉指向 station / users 的外键，会拿 station、users 的 AccessExclusiveLock（挡读也挡写，持有到提交，
--   正常毫秒级）。拿不到 5 秒放弃、整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的
--   时段（整点后 10 分钟、00:15–00:45、02:55–03:30、04:10–04:30 北京时间）。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE twin_layout_version_backup_99zn AS SELECT * FROM twin_layout_version;
CREATE TABLE twin_layout_backup_99zn AS SELECT * FROM twin_layout;
DROP TABLE IF EXISTS twin_layout;
DROP TABLE IF EXISTS twin_layout_version;
DROP FUNCTION IF EXISTS twin_layout_version_guard();
DELETE FROM schema_migrations WHERE filename = '99zn-twin-layout.sql';
COMMIT;
