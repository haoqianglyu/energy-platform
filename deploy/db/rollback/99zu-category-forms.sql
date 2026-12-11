-- 99zu-category-forms.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zu-category-forms.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 三列的值先备份到 device_category_backup_99zu（整张类别表；确认不要了再手工 DROP）。
--   备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 房间温控器类别：本文件不删任何类别行。库里有 code = 'room_thermostat' 且 form_kind = 'thermostat' 的行时整个事务中止（什么都没改）：
--   先确认这一行确实是种子插入的：当次执行种子的 psql 输出里是 INSERT 0 1（INSERT 0 0 表示那次没插，行是原来就有的；输出应贴在部署记录里）。
--   确认是种子插的，再执行 deploy/db/seed/room-thermostat-rollback.sql 撤掉种子，然后执行本文件。
--   确认不了就不要执行撤种子文件，保留这一行，找平台负责人处理。form_kind 不能可靠证明一行是谁建的（迁移前就有的同名自建类别也可能被人工
--   改成 thermostat），所以本文件只拦、不猜。
--   迁移前就有、form_kind 不是 thermostat 的同名自建类别：保留这一行，只撤列。
-- 测点 measures_device_id 的值不动（P2-03b 写进去的计量对象留在 point 上，旧代码照常读），只撤回 newco_api 的列授权。
-- 锁：device_category ACCESS EXCLUSIVE（码表，毫秒级）；拿不到 5 秒放弃、整个事务中止，需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_category IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM device_category WHERE code = 'room_thermostat' AND form_kind = 'thermostat') THEN
        RAISE EXCEPTION '库里有温控器类别 room_thermostat（form_kind = thermostat），回滚中止。先确认它确实是种子插入的（当次执行种子的输出是 INSERT 0 1），确认后执行 deploy/db/seed/room-thermostat-rollback.sql 撤掉种子再回滚；确认不了就不要执行它，保留该行，找平台负责人处理';
    END IF;
END $$;
CREATE TABLE device_category_backup_99zu AS SELECT * FROM device_category WHERE true;
ALTER TABLE device_category DROP COLUMN IF EXISTS form_kind,      -- 连同 device_category_form_kind_chk
                            DROP COLUMN IF EXISTS model_scope,    -- 连同 device_category_model_scope_chk
                            DROP COLUMN IF EXISTS spec_schema;    -- 连同 device_category_spec_schema_chk
REVOKE UPDATE (measures_device_id) ON point FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zu-category-forms.sql';
COMMIT;
