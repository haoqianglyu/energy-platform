-- 99zw-model-owner.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 库里跑过 99zzb-model-spec-owner.sql 的，先执行它的反向 SQL 再执行本文件：它的触发器认 device_model.owner_agent_id，不先撤这里删列会报错中止。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zw-model-owner.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 旧代码配新库照常跑（旧代码不读新列；没有私有行时新唯一索引和旧的判重结果相同），所以本文件不是必须执行的，执行前要把关人确认。
-- 库里已有私有型号 / 私有品牌（P2-06b 打开 AGENT_MODELS 之后才会有）时整个事务报错中止：删掉归属后它们会变成所有人可见的公共型号，
--   而且同号的私有型号会让旧唯一索引建不起来。先人工处理（停用、并入或删掉）再执行。
-- 会丢的数据先备份（确认不要了再手工 DROP）：device_model 的 id + 两列 → device_model_backup_99zw，device_brand 的 id + 归属 → device_brand_backup_99zw。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 唯一索引：删列会连带删掉带 owner_agent_id 的 device_model_brand_no_key，再按 99p 的原定义同名建回。
-- 锁：device_brand、device_model 按这个顺序拿 ACCESS EXCLUSIVE（删列、建索引；码表、毫秒级），删外键碰 agent。拿不到 5 秒放弃、
--   整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段（整点后 10 分钟、00:15–00:45、
--   02:55–03:30、04:10–04:30 北京时间）。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_brand, device_model IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM device_model WHERE visibility <> 'public' OR owner_agent_id IS NOT NULL)
       OR EXISTS (SELECT 1 FROM device_brand WHERE owner_agent_id IS NOT NULL) THEN
        RAISE EXCEPTION '99zw 回滚：库里有代理商的私有 / 贡献型号或私有品牌，删掉归属会让它们对所有人可见，中止；先人工处理';
    END IF;
END $$;
CREATE TABLE device_model_backup_99zw AS SELECT id, owner_agent_id, visibility FROM device_model;
CREATE TABLE device_brand_backup_99zw AS SELECT id, owner_agent_id FROM device_brand;
ALTER TABLE device_model DROP CONSTRAINT IF EXISTS device_model_private_owner_check,
                         DROP COLUMN IF EXISTS owner_agent_id,   -- 连同外键和 device_model_brand_no_key
                         DROP COLUMN IF EXISTS visibility;       -- 连同 CHECK
ALTER TABLE device_brand DROP COLUMN IF EXISTS owner_agent_id;
CREATE UNIQUE INDEX IF NOT EXISTS device_model_brand_no_key
    ON device_model (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g')));
DELETE FROM schema_migrations WHERE filename = '99zw-model-owner.sql';
COMMIT;
