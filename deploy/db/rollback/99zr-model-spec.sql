-- 99zr-model-spec.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 库里跑过 99zzb-model-spec-owner.sql 的，先执行它的反向 SQL 再执行本文件：它在 device_model 上有触发器会写 model_spec，不先撤会留下一个指向没了的表的触发器。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zr-model-spec.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 规格和设备 / 台账指向的规格先备份到 *_backup_99zr（确认不要了再手工 DROP）。device.rated 正向迁移没动，这里也不动
--   （P2-01b 之后配入时抄进去的额定参数留在设备上，回退后的旧代码照常读）。
-- 备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 锁：同正向的顺序，开头一次拿齐（device_model、model_variant SHARE ROW EXCLUSIVE；model_spec、device、device_asset ACCESS EXCLUSIVE，挡读写，
--   持有到提交，毫秒级）。拿不到 5 秒放弃、整个事务中止（什么都没改），需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_model, model_variant IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE model_spec IN ACCESS EXCLUSIVE MODE;
LOCK TABLE device, device_asset IN ACCESS EXCLUSIVE MODE;
CREATE TABLE model_spec_backup_99zr AS SELECT * FROM model_spec;
CREATE TABLE device_spec_backup_99zr AS SELECT id AS device_id, spec_id FROM device WHERE spec_id IS NOT NULL;
CREATE TABLE device_asset_spec_backup_99zr AS SELECT id AS asset_id, spec_id FROM device_asset WHERE spec_id IS NOT NULL;
DROP TRIGGER IF EXISTS device_spec_follow ON device;
DROP TRIGGER IF EXISTS device_asset_spec_follow ON device_asset;
ALTER TABLE device DROP COLUMN IF EXISTS spec_id;           -- 连同 device_spec_fk、device_spec_model_chk 和列上的授权
ALTER TABLE device_asset DROP COLUMN IF EXISTS spec_id;     -- 连同 device_asset_spec_fk
DROP TABLE IF EXISTS model_spec;
DROP FUNCTION IF EXISTS spec_follow_model(), model_spec_brand();
DROP INDEX IF EXISTS device_model_id_brand_key;
REVOKE UPDATE (rated) ON device FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zr-model-spec.sql';
COMMIT;
