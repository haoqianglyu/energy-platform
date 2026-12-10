-- P1-13a 用电分类（规划 3.5 条目 8）：大类字典、细分、项目区域、电表用电配置 4 张表，device 加 area_id；种子、回填。
-- 整文件一个事务，可重复执行（scripts/migrate.sh 级联时会重跑）：建表 / 加列 IF NOT EXISTS，种子和回填 ON CONFLICT DO NOTHING，
-- 重跑不覆盖平台管理员后来改过的名称，也不覆盖已有的 energy_meter 行。
--
-- 库里兜底的约束（13b 写接口另做同样的校验，给出可读的报错）：
--   energy_meter：总表不填大类和细分（CHECK）；填了细分必须填大类，且细分属于这个大类（复合外键）；细分是平台预置或本项目的、
--     电表必须是 kind = meter 的设备、station_id 与设备一致（触发器）；parent_meter_id 自引用、不等于自己（先留列，不读不写）。
--   device.area_id：区域必须属于设备所在项目（复合外键，区域删除时只把 area_id 置空）。
--   station_area：上级区域同项目（复合外键）、不等于自己（CHECK）、不成环（触发器）。
--   设备换项目：代码里没有改 device.station_id 的地方（配入建新行，移出 / 移回不改站）；手工改有用电配置的设备的 station_id → 触发器报错。
-- 锁：开头先锁 station、users（SHARE ROW EXCLUSIVE：挡写不挡读，新表的外键要它们），再给 device 加可空无默认值的列（只改目录不重写表，
--   ACCESS EXCLUSIVE，持有到提交，期间挡 device 读写）；之后不再升级锁。首次正迁时若 station / users 上有未提交的写，先等它（最多 5 秒，
--   这期间 device 还没被锁）；拿到锁后整文件毫秒级（device 只有几百行）。拿不到锁 5 秒放弃，migrate.sh 按 55P03 重试。
-- 授权：newco_api 只读 4 张表（13a 只有读接口）；13b 的写接口在 13b 的迁移里授权。newco_agent 不读设备（只读 station / alarm），不授权。
--
-- 回滚（不放在 deploy/db/init/ 里；先按 DEPLOYED 回退代码，再用 psql -v ON_ERROR_STOP=1 执行）：
--   BEGIN;
--   SET LOCAL lock_timeout = '5s';
--   CREATE TABLE IF NOT EXISTS energy_category_backup_99zl AS SELECT * FROM energy_category;
--   CREATE TABLE IF NOT EXISTS energy_subitem_backup_99zl AS SELECT * FROM energy_subitem;
--   CREATE TABLE IF NOT EXISTS station_area_backup_99zl AS SELECT * FROM station_area;
--   CREATE TABLE IF NOT EXISTS energy_meter_backup_99zl AS SELECT * FROM energy_meter;
--   CREATE TABLE IF NOT EXISTS device_area_backup_99zl AS SELECT id AS device_id, area_id FROM device WHERE area_id IS NOT NULL;
--   DROP TRIGGER IF EXISTS device_station_energy_chk ON device;
--   ALTER TABLE device DROP COLUMN IF EXISTS area_id;
--   DROP TABLE IF EXISTS energy_meter, energy_subitem, energy_category, station_area;
--   DROP FUNCTION IF EXISTS energy_meter_chk(), energy_subitem_chk(), station_area_chk(), device_station_energy_chk();
--   DELETE FROM schema_migrations WHERE filename = '99zl-energy-category.sql';
--   COMMIT;
-- 回退后的旧代码按 device.rated.role = main 判总表：本迁移不动 rated，回退后总功率 / 今日电量的取表与上线前相同。
BEGIN;
SET LOCAL lock_timeout = '5s';
-- 锁顺序：先拿新表外键要的 station / users 锁（SHARE ROW EXCLUSIVE，挡写不挡读），再拿 device 上最强的锁（ACCESS EXCLUSIVE）。
-- 每张表只拿一次、不升级（升级可能 40P01 死锁，migrate.sh 不重试它）；等 station / users 上未提交的写时还没锁住 device，读 device 不受影响。
LOCK TABLE station, users IN SHARE ROW EXCLUSIVE MODE;
ALTER TABLE device ADD COLUMN IF NOT EXISTS area_id bigint;

CREATE TABLE IF NOT EXISTS energy_category (
    code       text PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]{1,39}$'),
    name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 40),
    std_code   text CHECK (std_code IS NULL OR length(std_code) <= 40),
    sort       int  NOT NULL DEFAULT 0,
    status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE energy_category IS '用电大类，全平台一份，只有平台管理员能改（P1-13）';
COMMENT ON COLUMN energy_category.std_code IS '分项编码：对接政府 / 电网能耗平台时按对方编码表填；不唯一、不参与计算';

CREATE TABLE IF NOT EXISTS energy_subitem (
    id            bigserial PRIMARY KEY,
    category_code text NOT NULL REFERENCES energy_category (code),
    station_id    bigint REFERENCES station (id) ON DELETE CASCADE,
    name          text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 40),
    std_code      text CHECK (std_code IS NULL OR length(std_code) <= 40),
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, category_code)
);
COMMENT ON TABLE energy_subitem IS '用电细分：station_id 为空 = 平台预置（所有项目可选），非空 = 该项目自建';
CREATE UNIQUE INDEX IF NOT EXISTS energy_subitem_platform_name_uq ON energy_subitem (category_code, name) WHERE station_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS energy_subitem_station_name_uq ON energy_subitem (station_id, category_code, name) WHERE station_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS station_area (
    id         bigserial PRIMARY KEY,
    station_id bigint NOT NULL REFERENCES station (id) ON DELETE CASCADE,
    parent_id  bigint,
    name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 40),
    kind       text NOT NULL DEFAULT 'other' CHECK (kind IN ('building', 'floor', 'workshop', 'room', 'other')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, station_id),
    CONSTRAINT station_area_parent_self_chk CHECK (parent_id <> id),
    FOREIGN KEY (parent_id, station_id) REFERENCES station_area (id, station_id)
);
COMMENT ON TABLE station_area IS '项目里的区域（楼栋 / 楼层 / 车间 / 房间），可多级；设备经 device.area_id 挂区域';
CREATE INDEX IF NOT EXISTS station_area_station_idx ON station_area (station_id, parent_id);

CREATE TABLE IF NOT EXISTS energy_meter (
    device_id       bigint PRIMARY KEY REFERENCES device (id) ON DELETE CASCADE,
    station_id      bigint NOT NULL REFERENCES station (id),
    is_total        boolean NOT NULL DEFAULT false,
    category_code   text REFERENCES energy_category (code),
    subitem_id      bigint,
    parent_meter_id bigint REFERENCES energy_meter (device_id) ON DELETE SET NULL,
    max_kw          numeric CHECK (max_kw IS NULL OR max_kw > 0),
    updated_by      bigint REFERENCES users (id) ON DELETE SET NULL,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT energy_meter_parent_self_chk CHECK (parent_meter_id <> device_id),
    CONSTRAINT energy_meter_total_chk CHECK (NOT is_total OR (category_code IS NULL AND subitem_id IS NULL)),
    CONSTRAINT energy_meter_subitem_cat_chk CHECK (subitem_id IS NULL OR category_code IS NOT NULL),
    CONSTRAINT energy_meter_subitem_fk FOREIGN KEY (subitem_id, category_code) REFERENCES energy_subitem (id, category_code)
);
COMMENT ON TABLE energy_meter IS '电表的用电配置（一块电表一行）：总表、大类、细分；总表口径从这里读（取代 device.rated.role = main）';
COMMENT ON COLUMN energy_meter.parent_meter_id IS '上级电表：先留列，接口不写、计算不读（决策 #10）';
CREATE INDEX IF NOT EXISTS energy_meter_station_idx ON energy_meter (station_id) INCLUDE (is_total);
CREATE INDEX IF NOT EXISTS energy_meter_subitem_idx ON energy_meter (subitem_id) WHERE subitem_id IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_area_fk' AND conrelid = 'device'::regclass) THEN
        ALTER TABLE device ADD CONSTRAINT device_area_fk FOREIGN KEY (area_id, station_id)
            REFERENCES station_area (id, station_id) ON DELETE SET NULL (area_id);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS device_area_idx ON device (area_id) WHERE area_id IS NOT NULL;
COMMENT ON COLUMN device.area_id IS '所在区域（station_area，同项目）';

-- 电表配置：只给电表；station_id 跟设备走；细分是平台预置或本项目的
CREATE OR REPLACE FUNCTION energy_meter_chk() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE dev record; sub_station bigint;
BEGIN
    SELECT station_id, kind INTO dev FROM device WHERE id = NEW.device_id;
    IF NOT FOUND THEN
        RETURN NEW;   -- 外键报错
    END IF;
    IF dev.kind <> 'meter' THEN
        RAISE EXCEPTION 'energy_meter: 设备 % 不是电表（kind = %）', NEW.device_id, dev.kind USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.station_id IS NULL THEN
        NEW.station_id := dev.station_id;
    ELSIF NEW.station_id <> dev.station_id THEN
        RAISE EXCEPTION 'energy_meter: station_id % 与设备所在项目 % 不一致', NEW.station_id, dev.station_id USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.subitem_id IS NOT NULL THEN
        SELECT station_id INTO sub_station FROM energy_subitem WHERE id = NEW.subitem_id;
        IF sub_station IS NOT NULL AND sub_station <> NEW.station_id THEN
            RAISE EXCEPTION 'energy_meter: 细分 % 属于别的项目', NEW.subitem_id USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER energy_meter_chk BEFORE INSERT OR UPDATE ON energy_meter FOR EACH ROW EXECUTE FUNCTION energy_meter_chk();

-- 细分建好后不换项目（已被电表引用的细分换了项目，上面的检查就被绕过了）；换大类由复合外键挡
CREATE OR REPLACE FUNCTION energy_subitem_chk() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.station_id IS DISTINCT FROM OLD.station_id THEN
        RAISE EXCEPTION 'energy_subitem: 不能改所属项目' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER energy_subitem_chk BEFORE UPDATE ON energy_subitem FOR EACH ROW EXECUTE FUNCTION energy_subitem_chk();

-- 区域不成环：从新的上级往上走，走回自己就拒绝（层数上限 32 防意外）
CREATE OR REPLACE FUNCTION station_area_chk() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cur bigint := NEW.parent_id; n int := 0;
BEGIN
    WHILE cur IS NOT NULL LOOP
        IF cur = NEW.id OR n >= 32 THEN
            RAISE EXCEPTION 'station_area: 上级区域成环或层数过多（区域 %）', NEW.id USING ERRCODE = 'check_violation';
        END IF;
        SELECT parent_id INTO cur FROM station_area WHERE id = cur;
        n := n + 1;
    END LOOP;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER station_area_chk BEFORE INSERT OR UPDATE OF parent_id ON station_area FOR EACH ROW EXECUTE FUNCTION station_area_chk();

-- 有用电配置的设备不能换项目（只在改 station_id 时触发）
CREATE OR REPLACE FUNCTION device_station_energy_chk() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM energy_meter WHERE device_id = NEW.id) THEN
        RAISE EXCEPTION 'device: 设备 % 有用电配置，不能改所属项目', NEW.id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER device_station_energy_chk AFTER UPDATE OF station_id ON device FOR EACH ROW
    WHEN (OLD.station_id IS DISTINCT FROM NEW.station_id) EXECUTE FUNCTION device_station_energy_chk();

-- 种子：6 个大类（决策 #8），std_code 全空（决策 #9）。已有的不动（平台管理员改过的名称 / 排序保留）
INSERT INTO energy_category (code, name, sort) VALUES
    ('hvac', '暖通空调', 10), ('lighting', '照明', 20), ('production', '生产加工', 30),
    ('power', '动力', 40), ('office', '办公', 50), ('other', '其他', 60)
ON CONFLICT (code) DO NOTHING;

-- 平台预置细分：只在这个大类还没有任何平台细分时写入（首次建表），重跑不把改过名的按旧名补回来
INSERT INTO energy_subitem (category_code, name)
SELECT v.cat, v.name FROM (VALUES ('hvac', '主机', 1), ('hvac', '水泵', 2), ('hvac', '冷却塔', 3), ('hvac', '末端', 4),
                                  ('power', '空压', 5), ('power', '电梯', 6), ('power', '给排水', 7), ('power', '通风', 8)) v(cat, name, ord)
WHERE NOT EXISTS (SELECT 1 FROM energy_subitem e WHERE e.station_id IS NULL AND e.category_code = v.cat)
ORDER BY v.ord
ON CONFLICT DO NOTHING;

-- 回填 1：原来的总进线表（rated.role = main，含已移出的：「总表已移出」的说明要靠它）→ 总表
INSERT INTO energy_meter (device_id, station_id, is_total)
SELECT d.id, d.station_id, true FROM device d WHERE d.kind = 'meter' AND d.rated->>'role' = 'main'
ON CONFLICT (device_id) DO NOTHING;

-- 回填 2：显式对照表（站码 + 位号 → 大类、细分），不按设备类型猜；只列仓库里公开的演示 / 实验站，线上其他站由运维核对后另行配置
INSERT INTO energy_meter (device_id, station_id, category_code, subitem_id)
SELECT d.id, d.station_id, v.cat, sub.id
FROM (VALUES ('st-chiller-01', 'meter-ch1', 'hvac', '主机'), ('st-chiller-01', 'meter-ch2', 'hvac', '主机'),
             ('st-demo-01', 'meter-c1', 'power', '空压'), ('st-demo-01', 'meter-c2', 'power', '空压'), ('st-demo-01', 'meter-c3', 'power', '空压'),
             ('st-demo-02', 'meter-c1', 'power', '空压'), ('st-demo-02', 'meter-c2', 'power', '空压'), ('st-demo-02', 'meter-c3', 'power', '空压'),
             ('st-demo-03', 'meter-c1', 'power', '空压'), ('st-demo-03', 'meter-c2', 'power', '空压'),
             ('st-lab-01', 'meter-c1', 'power', '空压')) v(st, dev, cat, sub)
JOIN station s ON s.code = v.st
JOIN device d ON d.station_id = s.id AND d.code = v.dev AND d.kind = 'meter'
LEFT JOIN energy_subitem sub ON sub.station_id IS NULL AND sub.category_code = v.cat AND sub.name = v.sub
ON CONFLICT (device_id) DO NOTHING;

GRANT SELECT ON energy_category, energy_subitem, station_area, energy_meter TO newco_api;
COMMIT;
