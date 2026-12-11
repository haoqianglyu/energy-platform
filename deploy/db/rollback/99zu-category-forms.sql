-- 99zu-category-forms.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被 migrate.sh / test-db.sh / CI 当正向迁移执行）。
-- 用法：先按服务器 /opt/newco/DEPLOYED 回退代码并部署（迁移文件和 compose.yaml 的挂载一起没了），再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zu-category-forms.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 三列的值和（手工执行过种子时的）房间温控器类别整行先备份到 device_category_backup_99zu（确认不要了再手工 DROP）。
--   备份表已存在（以前回滚过、还没清）时整个事务报错中止，不覆盖也不跳过备份：先处理旧备份表再执行。
-- 房间温控器类别（deploy/db/seed/room-thermostat.sql 插的，form_kind = thermostat）：没有型号引用就删掉（含已锁定的），回到迁移前的类别列表；
--   迁移前就有的同名自建类别不删。种子建的那行已经有型号用它时整个事务报错中止
--   （什么都没改）——旧代码不认识这个类别，要先把这些型号改到别的类别（停用不算：型号还引用着类别），再回滚。
-- 测点 measures_device_id 的值不动（P2-03b 写进去的计量对象留在 point 上，旧代码照常读），只撤回 newco_api 的列授权。
-- 锁：device_category ACCESS EXCLUSIVE（码表，毫秒级）；拿不到 5 秒放弃、整个事务中止，需要手工重跑。执行时间同部署，避开 REVIEW.md 12.3 第 6 条的时段。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_category IN ACCESS EXCLUSIVE MODE;
CREATE TABLE device_category_backup_99zu AS SELECT * FROM device_category WHERE true;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM device_model m JOIN device_category c ON c.code = m.category_code
                WHERE c.code = 'room_thermostat' AND c.form_kind = 'thermostat') THEN
        RAISE EXCEPTION '类别 room_thermostat（种子建的温控器类别）已有型号引用，先把这些型号改到别的类别再回滚';
    END IF;
END $$;
-- 只删种子建的那一行：form_kind = 'thermostat' 只有种子会写（迁移回填不会给任何已有行写 thermostat，本 PR 也没有接口能写这一列）。
-- 迁移前就有、同名的自建类别（合并前平台管理员可以在界面上建这个编码）form_kind 是回填的 device / gateway，保留，只撤列。
-- 没有型号引用但已锁定（建过温控器型号、后来改成了别的类别：锁只加不解）也要删：守卫只认 locked，这里临时停用（同一事务内，下一行恢复）
ALTER TABLE device_category DISABLE TRIGGER device_category_guard;
DELETE FROM device_category WHERE code = 'room_thermostat' AND form_kind = 'thermostat';
ALTER TABLE device_category ENABLE TRIGGER device_category_guard;
ALTER TABLE device_category DROP COLUMN IF EXISTS form_kind,      -- 连同 device_category_form_kind_chk
                            DROP COLUMN IF EXISTS model_scope,    -- 连同 device_category_model_scope_chk
                            DROP COLUMN IF EXISTS spec_schema;    -- 连同 device_category_spec_schema_chk
REVOKE UPDATE (measures_device_id) ON point FROM newco_api;
DELETE FROM schema_migrations WHERE filename = '99zu-category-forms.sql';
COMMIT;
