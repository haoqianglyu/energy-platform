-- 99zzd-automation-rules.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzd-automation-rules.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 前提：R4（接口）/ R5（评估线程）已回退或 AUTOMATION_RULES=0，automation 服务已停；以后依赖这些表的迁移（R10 模板等）先回退。
-- 做什么：规则、版本、运行记录、回放任务、法定节假日、项目例外日先备份到 *_backup_99zzd → 把还开着的 ur_ 告警恢复（没有线程判它们了，不恢复会一直挂着）
--   → 删函数和全部表 → 删台账行。计时状态和心跳不备份（重新跑起来就有）。告警本身保留，规则名在备份表里查。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖：先处理旧备份表再执行。
-- 锁：DROP 表要撤掉指向 alarm / station / users 的外键，会短暂拿这几张表的 AccessExclusiveLock（挡读也挡写，毫秒级）；
--   拿不到 5 秒放弃、整个事务中止，重新执行即可。执行时间避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE alarm, station, users IN ACCESS EXCLUSIVE MODE;
CREATE TABLE auto_rule_backup_99zzd AS SELECT * FROM auto_rule;
CREATE TABLE auto_rule_version_backup_99zzd AS SELECT * FROM auto_rule_version;
CREATE TABLE auto_rule_run_backup_99zzd AS SELECT * FROM auto_rule_run;
CREATE TABLE auto_job_backup_99zzd AS SELECT * FROM auto_job;
CREATE TABLE cn_calendar_backup_99zzd AS SELECT * FROM cn_calendar;
CREATE TABLE auto_calendar_day_backup_99zzd AS SELECT * FROM auto_calendar_day;
UPDATE alarm SET ended_at = now(), updated_at = now() WHERE ended_at IS NULL AND rule LIKE 'ur\_%';
DROP FUNCTION IF EXISTS auto_rule_disable(bigint, bigint, bigint, text);
ALTER TABLE auto_rule DROP CONSTRAINT auto_rule_published_fk, DROP CONSTRAINT auto_rule_draft_base_fk;   -- 和版本表互相引用，先拆开
DROP TABLE auto_job, auto_rule_run, auto_rule_state, auto_rule_version, auto_rule, auto_heartbeat, cn_calendar, auto_calendar_day;
DROP FUNCTION IF EXISTS auto_rule_version_guard(), auto_rule_lifecycle(), auto_rule_version_used();
DELETE FROM schema_migrations WHERE filename LIKE '%-cn-calendar-____.sql';   -- 各年的节假日种子：表没了，台账行留着的话以后重新合入会被当成跑过，日历一直是空的
DELETE FROM schema_migrations WHERE filename = '99zzd-automation-rules.sql';
COMMIT;
