-- 已装设备记住「上次按规格写额定值时，规格的额定参数是什么」（开关 MODEL_SPEC 打开前补的）：型号规格改了以后，
-- 拿它和规格现在的额定参数比，不一样就提示「型号参数有更新」，由人点同步；不自动改 device.rated。
-- device.spec_rated：空 = 没有规格。新插入的行、换了规格的行由触发器抄当时的规格（配入、更换、回填不用各写一遍）。
-- 现有设备按当前规格回填，所以上线那一刻没有一台会提示；device.rated 一个字不动。
-- 可重复执行：只补还空着的行。触发器名字排在 device_spec_follow 之后（同一时机按名字先后触发），换型号时先定规格再抄参数。
-- 锁：device ACCESS EXCLUSIVE，几百行，毫秒级；拿不到 5 秒放弃，migrate.sh 按 55P03 重试。
-- 回滚：deploy/db/rollback/99zzl-device-spec-rated.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE model_spec IN SHARE MODE;
ALTER TABLE device ADD COLUMN IF NOT EXISTS spec_rated jsonb;

CREATE OR REPLACE FUNCTION device_spec_rated() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.spec_id IS DISTINCT FROM OLD.spec_id THEN
        NEW.spec_rated := (SELECT rated FROM model_spec WHERE id = NEW.spec_id);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS device_spec_rated ON device;
CREATE TRIGGER device_spec_rated BEFORE INSERT OR UPDATE OF model_id, spec_id ON device
    FOR EACH ROW EXECUTE FUNCTION device_spec_rated();

UPDATE device d SET spec_rated = s.rated FROM model_spec s WHERE s.id = d.spec_id AND d.spec_rated IS NULL;
GRANT UPDATE (spec_rated) ON device TO newco_api;
COMMIT;
