-- P2-01a 规格表和回填（第二期型号线，规划 4.1：型号按系列入库）。现有 device_model 当「系列」，下面加一层规格 model_spec。
-- 本 PR 只做库：建表、device / device_asset 加可空 spec_id、回填、授权。没有接口读写这些列（规格接口、配入带规格在 P2-01b），
-- 不改现有 device.rated（实时页越限、用能分析的物理上限照旧读它），所以线上行为不变。
-- 整文件一个事务，可重复执行（scripts/migrate.sh 级联时会重跑）：建表 / 加列 / 索引 IF NOT EXISTS，约束先查 pg_constraint 再加，
--   函数 CREATE OR REPLACE、触发器先 DROP IF EXISTS 再建，回填只补「还没有任何规格的型号」和「spec_id 还空着的设备 / 台账」，GRANT 重复执行不变。
--
-- model_spec：
--   suffix 规格后缀，'' = 默认规格（回填建的就是它）。同一系列下后缀归一后唯一（归一同型号号：忽略大小写、空白、连字符、下划线），
--     非空后缀归一后不能为空（免得「-」之类和默认规格撞）。
--   model_no 完整型号。同一品牌下唯一（同样的归一）——只约束非默认规格：默认规格的 model_no 就是系列自己的型号号，
--     系列之间已由 device_model_brand_no_key 查重；把默认规格也放进来，系列改名后默认规格的 model_no 没跟着改时，改品牌会撞索引，
--     让现有的「改型号」接口报错。非默认规格和「别的系列的型号号」之间的查重由 P2-01b 的接口做。
--   brand_id 冗余列（规划 4.1 的字段之外加的），只为上面那条唯一索引：插入 / 换型号时触发器从 device_model 抄，
--     复合外键 (model_id, brand_id) → device_model (id, brand_id) ON UPDATE CASCADE，型号改品牌时跟着改，不会不一致。
--   variant_id 这个规格默认用哪个用法（空 = 系列的默认用法），复合外键保证用法属于同一个系列。status 启用 / 停用（同 model_variant）。
-- device.spec_id / device_asset.spec_id：复合外键 (spec_id, model_id) → model_spec (id, model_id)，规格必须属于设备的型号；
--   device.model_id 可空，另加 CHECK：有规格就要有型号。
--   触发器 *_spec_follow：新插入的行没给 spec_id、或改了 model_id 却没改 spec_id 时，spec_id 取新型号的默认规格（没有就置空）。
--   现有接口（配入、更换设备换型号、registry 回填台账）不知道 spec_id，靠它保持一致，不会因为上面的外键报错。
-- 回填：每个还没有规格的型号建一条默认规格（后缀空、model_no 同型号、rated 抄 device_model.rated、variant_id 空）；
--   spec_id 空着的设备（含已移出的）和台账指向本型号的默认规格。device.rated 不动。
--   台账回填时临时停用 device_asset_guard（同一事务内，提交前恢复）：守卫拒改已报废的台账、会改 updated_at、会重查安装绑定，
--   回填只写 spec_id，不该被它们拦下或留下痕迹。
-- 默认规格是回填那一刻的快照：之后改系列的型号号 / 额定参数，默认规格不跟着变（库里不同步）。P2-01b 定配入时 rated 取规格还是系列、
--   改系列时要不要同步默认规格（同步就放应用层，和「新建型号建默认规格」一起）。
-- 迁移之后新建的型号（平台新建、import-models 导入新模板、backfill-assets 建占位型号）没有默认规格，由 P2-01b 在应用层补
--   （新建型号时建默认规格，开关关着也建），并补一次「没有规格的型号」；本文件重跑时也会补上。在那之前这些型号的设备 spec_id 为空。
-- 锁：按 device_model、model_variant → model_spec → device、device_asset 的顺序各拿一次、不升级（P2-01b 的写法是先规格后设备，
--   同序不会 40P01 死锁）：device_model、model_variant、model_spec SHARE ROW EXCLUSIVE（新外键、新唯一索引、重跑补规格要；挡写不挡读），
--   device、device_asset ACCESS EXCLUSIVE（加列、加约束、停用 / 恢复触发器；挡读写，持有到提交，几百行，毫秒级）。
--   拿不到 5 秒放弃，migrate.sh 按 55P03 重试。不碰 telemetry / point。
-- 授权：newco_api 对 model_spec 查 / 增 / 改（UPDATE 按列，不含 model_id / brand_id / created_at；不给 DELETE：只停用不删），对 device 追加 UPDATE (spec_id, rated)（P2-01b 配入时把规格的
--   rated 抄到设备上；99u 的授权清单里没有 rated）。device_asset 的 UPDATE 已是整表授权（99q），新列自动带上。
--   newco_ingest 不读规格；newco_agent 不授权。
-- 回滚：反向 SQL 在 deploy/db/rollback/99zr-model-spec.sql（不放 deploy/db/init/）；先按 DEPLOYED 回退代码，再用 psql -v ON_ERROR_STOP=1 执行。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_model, model_variant IN SHARE ROW EXCLUSIVE MODE;

CREATE UNIQUE INDEX IF NOT EXISTS device_model_id_brand_key ON device_model (id, brand_id);   -- model_spec 复合外键的引用目标

CREATE TABLE IF NOT EXISTS model_spec (
    id         bigserial PRIMARY KEY,
    model_id   bigint NOT NULL,
    brand_id   bigint NOT NULL,                     -- 冗余：触发器从 device_model 抄，只为同品牌查重
    suffix     text   NOT NULL DEFAULT '' CHECK (length(suffix) <= 40 AND suffix = btrim(suffix)
                                                 AND (suffix = '' OR lower(regexp_replace(suffix, '[[:space:]_-]+', '', 'g')) <> '')),
    model_no   text   NOT NULL CHECK (length(model_no) BETWEEN 1 AND 80 AND model_no = btrim(model_no)),
    rated      jsonb  NOT NULL DEFAULT '{}',
    variant_id bigint,
    status     text   NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    sort       int    NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, model_id),
    FOREIGN KEY (model_id, brand_id) REFERENCES device_model (id, brand_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (variant_id, model_id) REFERENCES model_variant (id, model_id) ON DELETE RESTRICT
);
LOCK TABLE model_spec IN SHARE ROW EXCLUSIVE MODE;   -- 重跑时挡住并发新建规格（下面按「没有规格」补默认规格）
LOCK TABLE device, device_asset IN ACCESS EXCLUSIVE MODE;
CREATE UNIQUE INDEX IF NOT EXISTS model_spec_model_suffix_key
    ON model_spec (model_id, lower(regexp_replace(suffix, '[[:space:]_-]+', '', 'g')));
CREATE UNIQUE INDEX IF NOT EXISTS model_spec_brand_no_key
    ON model_spec (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g'))) WHERE suffix <> '';

CREATE OR REPLACE FUNCTION model_spec_brand() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.brand_id := (SELECT brand_id FROM device_model WHERE id = NEW.model_id);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS model_spec_brand ON model_spec;
CREATE TRIGGER model_spec_brand BEFORE INSERT OR UPDATE OF model_id ON model_spec
    FOR EACH ROW EXECUTE FUNCTION model_spec_brand();

ALTER TABLE device ADD COLUMN IF NOT EXISTS spec_id bigint;
ALTER TABLE device_asset ADD COLUMN IF NOT EXISTS spec_id bigint;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_spec_fk') THEN
        ALTER TABLE device ADD CONSTRAINT device_spec_fk FOREIGN KEY (spec_id, model_id) REFERENCES model_spec (id, model_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_spec_model_chk') THEN
        ALTER TABLE device ADD CONSTRAINT device_spec_model_chk CHECK (spec_id IS NULL OR model_id IS NOT NULL);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_asset_spec_fk') THEN
        ALTER TABLE device_asset ADD CONSTRAINT device_asset_spec_fk FOREIGN KEY (spec_id, model_id) REFERENCES model_spec (id, model_id);
    END IF;
END $$;

-- 没给规格的新行、换了型号没换规格的行：跟到新型号的默认规格（没有就置空）。显式给了 spec_id 的不动（外键校验它属于这个型号）
CREATE OR REPLACE FUNCTION spec_follow_model() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.model_id IS NOT DISTINCT FROM OLD.model_id OR NEW.spec_id IS DISTINCT FROM OLD.spec_id THEN
            RETURN NEW;
        END IF;
    ELSIF NEW.spec_id IS NOT NULL THEN
        RETURN NEW;
    END IF;
    NEW.spec_id := (SELECT id FROM model_spec WHERE model_id = NEW.model_id AND suffix = '');
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS device_spec_follow ON device;
CREATE TRIGGER device_spec_follow BEFORE INSERT OR UPDATE OF model_id ON device
    FOR EACH ROW EXECUTE FUNCTION spec_follow_model();
DROP TRIGGER IF EXISTS device_asset_spec_follow ON device_asset;
CREATE TRIGGER device_asset_spec_follow BEFORE INSERT OR UPDATE OF model_id ON device_asset
    FOR EACH ROW EXECUTE FUNCTION spec_follow_model();

-- ---------- 回填 ----------
INSERT INTO model_spec (model_id, brand_id, suffix, model_no, rated)
SELECT m.id, m.brand_id, '', m.model_no, m.rated FROM device_model m
 WHERE NOT EXISTS (SELECT 1 FROM model_spec s WHERE s.model_id = m.id)
 ORDER BY m.id;
UPDATE device d SET spec_id = s.id FROM model_spec s
 WHERE d.spec_id IS NULL AND s.model_id = d.model_id AND s.suffix = '';
ALTER TABLE device_asset DISABLE TRIGGER device_asset_guard;
UPDATE device_asset a SET spec_id = s.id FROM model_spec s
 WHERE a.spec_id IS NULL AND s.model_id = a.model_id AND s.suffix = '';
ALTER TABLE device_asset ENABLE TRIGGER device_asset_guard;

-- ---------- 授权 ----------
GRANT SELECT, INSERT ON model_spec TO newco_api;
-- UPDATE 按列给。先撤整表 UPDATE（PG 撤表级权限时连同各列权限一起撤）再按列授，重跑结果相同
REVOKE UPDATE ON model_spec FROM newco_api;
GRANT UPDATE (suffix, model_no, rated, variant_id, status, sort, updated_at) ON model_spec TO newco_api;
GRANT USAGE ON SEQUENCE model_spec_id_seq TO newco_api;
GRANT UPDATE (spec_id, rated) ON device TO newco_api;
COMMIT;
