-- P2-06b-1：规格层的唯一性带上归属（第二期型号线，规划 phase2-model-ai.md P2-06b；打开 AGENT_MODELS 的前提）。
-- 为什么：99zr 的 model_spec_brand_no_key 是（品牌, 归一型号号），不分归属。服务商一建私有的非默认规格，平台 pointmap 导入会整批报错、
--   别家建同号规格会报重复（等于告诉他别家有什么）。型号那层 99zw 已经带归属，这里把规格层补齐。
-- 内容：model_spec 加 owner_agent_id（冗余，= 所属型号的 device_model.owner_agent_id，空 = 平台），只为查重，不是权限依据（权限看型号）。
--   两个触发器维护它，接口不写、也没有授权改：插入 / 换型号时从型号抄；型号的归属变了跟着改（现在没有改归属的接口，防手工改漏）。
--   后一个要更新 newco_api 没有 UPDATE 权限的列，所以用 SECURITY DEFINER，函数里固定 search_path。
--   唯一索引改成（品牌, 归一型号号, 归属）NULLS NOT DISTINCT，仍只管非默认规格；平台规格之间照旧互相查重。
-- 幂等：ADD COLUMN IF NOT EXISTS；触发器 DROP + CREATE；回填只改不一致的行（现在没有私有型号，一行都不改）；索引看定义里有没有 owner_agent_id。
--   99zr 级联重跑时索引按名字跳过，不会建回旧的窄索引；触发器用自己的函数，不和 99zr 的 model_spec_brand 混在一起。
-- 锁：device_model → model_spec（同 99zr 的顺序）。device_model 拿 SHARE ROW EXCLUSIVE（建触发器、挡并发建型号；不挡读），model_spec 拿
--   ACCESS EXCLUSIVE（加列、换索引）。规格表几百行，毫秒级。外键对 agent 拿 SHARE ROW EXCLUSIVE。
--   业务事务是先读 model_spec 查重、再写 device_model，和这里顺序相反：等锁只等 500 毫秒（短于 1 秒的死锁检测），让迁移先放弃、
--   migrate.sh 按 55P03 重试，不然会死锁，还可能是业务那边报错。
-- 反向 SQL：deploy/db/rollback/99zzb-model-spec-owner.sql。
BEGIN;
SET LOCAL lock_timeout = '500ms';
LOCK TABLE device_model IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE model_spec IN ACCESS EXCLUSIVE MODE;

ALTER TABLE model_spec ADD COLUMN IF NOT EXISTS owner_agent_id bigint REFERENCES agent(id) ON DELETE RESTRICT;
COMMENT ON COLUMN model_spec.owner_agent_id IS '冗余：所属型号的归属（触发器抄，空 = 平台），只为同品牌查重（P2-06b）';

CREATE OR REPLACE FUNCTION model_spec_owner() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.owner_agent_id := (SELECT owner_agent_id FROM device_model WHERE id = NEW.model_id FOR SHARE);   -- 和并发改归属互斥，不然会留下旧归属
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS model_spec_owner ON model_spec;
CREATE TRIGGER model_spec_owner BEFORE INSERT OR UPDATE OF model_id, owner_agent_id ON model_spec
    FOR EACH ROW EXECUTE FUNCTION model_spec_owner();

CREATE OR REPLACE FUNCTION device_model_owner_sync() RETURNS trigger LANGUAGE plpgsql
    SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.model_spec SET owner_agent_id = NEW.owner_agent_id WHERE model_id = NEW.id;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION device_model_owner_sync() FROM PUBLIC;
DROP TRIGGER IF EXISTS device_model_owner_sync ON device_model;
CREATE TRIGGER device_model_owner_sync AFTER UPDATE OF owner_agent_id ON device_model
    FOR EACH ROW WHEN (OLD.owner_agent_id IS DISTINCT FROM NEW.owner_agent_id) EXECUTE FUNCTION device_model_owner_sync();

UPDATE model_spec s SET owner_agent_id = m.owner_agent_id FROM device_model m
 WHERE m.id = s.model_id AND s.owner_agent_id IS DISTINCT FROM m.owner_agent_id;

DO $$
BEGIN
    IF coalesce(pg_get_indexdef(to_regclass('model_spec_brand_no_key')), '') NOT LIKE '%owner_agent_id%' THEN
        CREATE UNIQUE INDEX model_spec_brand_no_owner_key
            ON model_spec (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g')), owner_agent_id) NULLS NOT DISTINCT
            WHERE suffix <> '';
        DROP INDEX IF EXISTS model_spec_brand_no_key;
        ALTER INDEX model_spec_brand_no_owner_key RENAME TO model_spec_brand_no_key;
    END IF;
END $$;
COMMIT;
