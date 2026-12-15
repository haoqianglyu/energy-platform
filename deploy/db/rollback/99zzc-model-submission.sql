-- 99zzc-model-submission.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzc-model-submission.sql
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 旧代码不读这张表，所以不是必须执行的；执行前要把关人确认。
-- 提交单先备份到 model_submission_backup_99zzc（确认不要了再手工 DROP）；备份表已存在时整个事务报错中止、什么都没改，先处理旧备份。
-- 已经通过、转成公共的型号不会变回私有。
-- 锁：DROP 表要撤掉指向 device_model / agent / users 的外键，会短暂拿这几张表的 AccessExclusiveLock；拿不到 5 秒放弃，重新执行即可。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE TABLE model_submission_backup_99zzc AS SELECT * FROM model_submission;
DROP TABLE IF EXISTS model_submission;
DROP FUNCTION IF EXISTS model_submission_guard();
DELETE FROM schema_migrations WHERE filename = '99zzc-model-submission.sql';
COMMIT;
