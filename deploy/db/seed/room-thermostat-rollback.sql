-- deploy/db/seed/room-thermostat.sql 的反向操作：删掉种子建的房间温控器类别。人工执行，不是迁移，migrate.sh / CI 都不会跑它。
-- 只在确实执行过种子时才跑：「这一行是不是种子建的」由执行人确认（查执行记录），本文件按 code = 'room_thermostat' AND form_kind = 'thermostat' 删，
--   不能分辨人工改成 thermostat 的旧行（种子说明里已禁止这样改）。没有这一行时什么都不删。
-- 什么时候用：关掉 CATEGORY_FORMS 后要撤掉温控器类别时；回滚 99zu（deploy/db/rollback/99zu-category-forms.sql）之前，执行过种子的必须先跑本文件。
-- 用法：docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < room-thermostat-rollback.sql
-- 已有型号引用这个类别时整个事务中止（什么都没改）：旧代码不认识这个类别，先把这些型号改到别的类别（停用不算：型号还引用着类别）。
-- 删之前整行备份到 device_category_backup_room_thermostat（确认不要了再手工 DROP）；备份表已存在时整个事务中止，先处理旧备份表。
-- 没有型号引用但已锁定（建过温控器型号、后来改成了别的类别：锁只加不解）也要删：守卫只认 locked，临时停用，同一事务内恢复。
-- 锁：device_category ACCESS EXCLUSIVE（码表，毫秒级）；拿不到 5 秒放弃、整个事务中止。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_category IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM device_model WHERE category_code = 'room_thermostat') THEN
        RAISE EXCEPTION '类别 room_thermostat 已有型号引用，先把这些型号改到别的类别再撤种子';
    END IF;
END $$;
CREATE TABLE device_category_backup_room_thermostat AS
    SELECT * FROM device_category WHERE code = 'room_thermostat' AND form_kind = 'thermostat';
ALTER TABLE device_category DISABLE TRIGGER device_category_guard;
DELETE FROM device_category WHERE code = 'room_thermostat' AND form_kind = 'thermostat';
ALTER TABLE device_category ENABLE TRIGGER device_category_guard;
COMMIT;
