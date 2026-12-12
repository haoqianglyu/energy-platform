-- 99zz-notify-channels.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zz-notify-channels.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 前提：N3（automation 服务）/ N4（渠道接口）已回退或从没上线——它们要用这里删掉的表、函数和账号；R2 等以后给 newco_auto
--   授权的迁移也要先回退（DROP OWNED BY 会把它们给 newco_auto 的授权一并删掉）。
-- 做什么：三张表的数据先备份到 *_backup_99zz（N4 上线前是空表）→ 删函数和三张表 → 删账号 newco_auto（先收回它的全部授权）
--   → 恢复 99ze 给 newco_api 的 notify_task / notification 写权限 → 严重级升级间隔按 notify_escalate_99zz 恢复
--   （只恢复本迁移真改过、之后也没人再改的；迁移前本来就是 {30,120} 的不动）→ 删记录表和台账行。
-- 不恢复：被标成 skipped / backlog 的积压任务（没有消费者，恢复了也只是继续堆着）。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖：先处理旧备份表再执行。
-- 锁：DROP 表要撤掉指向 alarm / users / station / agent / tenant 的外键，会短暂拿这几张表的 AccessExclusiveLock（挡读也挡写，
--   持有到提交，正常毫秒级）。拿不到 5 秒放弃、整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;   -- 同正向：先锁 alarm，再动 notify_task 的授权和 alarm_level
CREATE TABLE notify_channel_backup_99zz AS SELECT * FROM notify_channel;
CREATE TABLE notify_subscription_backup_99zz AS SELECT * FROM notify_subscription;
CREATE TABLE notify_delivery_backup_99zz AS SELECT * FROM notify_delivery;
DROP FUNCTION IF EXISTS notify_request_test(bigint, bigint);
DROP TABLE IF EXISTS notify_delivery, notify_subscription, notify_channel;
DROP FUNCTION IF EXISTS notify_channel_reverify();
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_auto') THEN
        DROP OWNED BY newco_auto;   -- 本库里给它的授权（它不拥有任何对象）
        DROP ROLE newco_auto;
    END IF;
END $$;
GRANT SELECT, INSERT, UPDATE ON notify_task, notification TO newco_api;
GRANT USAGE ON SEQUENCE notify_task_id_seq, notification_id_seq TO newco_api;
UPDATE alarm_level l SET escalate_min = m.old_value, updated_at = now()
FROM notify_escalate_99zz m
WHERE l.severity = m.severity AND l.escalate_min = m.new_value AND l.updated_by IS NULL;
DROP TABLE notify_escalate_99zz;
DELETE FROM schema_migrations WHERE filename = '99zz-notify-channels.sql';
COMMIT;
