-- 99zv-profile-import.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zv-profile-import.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 旧代码配新库照常跑（旧代码不读这两张表和 model_profile 的三个新列），所以本文件不是必须执行的，执行前要把关人确认。
-- 会丢的数据先备份（确认不要了再手工 DROP）：导入任务 → profile_import_backup_99zv，原始文件 → profile_import_file_backup_99zv，
--   model_profile 三列 → model_profile_backup_99zv（id + 三列）。操作日志里的 model.import_* 记录只追加、不删。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 锁：model_profile 删列拿 ACCESS EXCLUSIVE（只改目录，毫秒级）；DROP 表要撤掉指向 device_model / model_variant / agent / users /
--   model_profile 的外键，会拿这几张表的 AccessExclusiveLock（挡读也挡写，持有到提交，正常毫秒级）。拿不到 5 秒放弃、整个事务中止
--   （什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段（整点后 10 分钟、00:15–00:45、02:55–03:30、
--   04:10–04:30 北京时间）。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE model_profile_backup_99zv AS SELECT id, source, import_id, verified_at FROM model_profile;
CREATE TABLE profile_import_backup_99zv AS SELECT * FROM profile_import;
CREATE TABLE profile_import_file_backup_99zv AS SELECT * FROM profile_import_file;
ALTER TABLE model_profile DROP COLUMN IF EXISTS source,        -- 连同 CHECK
                          DROP COLUMN IF EXISTS import_id,     -- 连同指向 profile_import 的外键
                          DROP COLUMN IF EXISTS verified_at;
DROP TABLE IF EXISTS profile_import_file;
DROP TABLE IF EXISTS profile_import;
DELETE FROM schema_migrations WHERE filename = '99zv-profile-import.sql';
COMMIT;
