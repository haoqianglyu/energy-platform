-- 99zzb-model-spec-owner.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzb-model-spec-owner.sql
-- 顺序不能反：新代码查重时读 model_spec.owner_agent_id，先删列会让新建型号 / 规格、pointmap 导入报错。
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 旧代码配新库照常跑（不读新列，触发器自己维护），所以不是必须执行的；执行前要把关人确认。
-- 不用备份：这一列是从 device_model 抄的，重跑正向迁移就能补回来。
-- 库里已有不同归属的同号规格时，旧的唯一索引建不起来，整个事务报错中止、什么都没改；先人工处理那几条再执行。
-- 锁：同正向，等 500 毫秒拿不到就报 55P03、什么都没改，重新执行即可。
BEGIN;
SET LOCAL lock_timeout = '500ms';
LOCK TABLE device_model IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE model_spec IN ACCESS EXCLUSIVE MODE;
DROP TRIGGER IF EXISTS device_model_owner_sync ON device_model;
DROP FUNCTION IF EXISTS device_model_owner_sync();
DROP TRIGGER IF EXISTS model_spec_owner ON model_spec;
DROP FUNCTION IF EXISTS model_spec_owner();
DROP INDEX IF EXISTS model_spec_brand_no_key;
ALTER TABLE model_spec DROP COLUMN IF EXISTS owner_agent_id;
CREATE UNIQUE INDEX model_spec_brand_no_key
    ON model_spec (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g'))) WHERE suffix <> '';
DELETE FROM schema_migrations WHERE filename = '99zzb-model-spec-owner.sql';
COMMIT;
