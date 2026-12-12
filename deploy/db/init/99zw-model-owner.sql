-- P2-06a：型号和品牌的归属、可见范围（第二期型号线，规划 phase2-model-ai.md 2.2、问题 N5）。
-- 内容：device_model 加 owner_agent_id（空 = 平台）和 visibility（public / private）；device_brand 加 owner_agent_id（空 = 公共品牌）。
--   现有行一律是平台的公共型号 / 品牌：visibility 用常量默认值 'public' 直接加（PG 11 起只改目录、不重写表、不触发行触发器），
--   不跑回填 UPDATE；owner_agent_id 为空。另加 CHECK：私有型号必须有归属代理商（平台自己没有「私有」型号）。
--   本 PR 之后库里没有私有行（建私有型号 / 品牌在 P2-06b，开关 AGENT_MODELS），接口的过滤见 newco/model_vis.py。
-- 唯一索引 device_model_brand_no_key（99p：品牌 + 归一型号号）改成带归属：(品牌, 归一型号号, owner_agent_id) NULLS NOT DISTINCT（PG 15+），
--   平台型号（归属为空）之间照旧互相查重；不同代理商的私有型号、私有型号和公共型号之间不再互相撞号（否则代理商 B 建型号时会因为
--   A 的私有型号报重复，泄露 A 有什么）。私有和公共同号的提示由 P2-06b 的接口做。
--   做法：先用临时名建新索引，再删旧的，最后改回原名（99p 级联重跑时 CREATE UNIQUE INDEX IF NOT EXISTS 按名字跳过，不会把旧的窄索引
--   建回来）。新索引比旧的宽（现有归属全空时两者判重结果相同），建索引不会因现有数据失败。
-- 幂等：ADD COLUMN IF NOT EXISTS（外键、CHECK 随加列一起建）；行级 CHECK 先查 pg_constraint；索引看定义里有没有 owner_agent_id。整文件一个事务。
-- 锁：device_brand、device_model 按这个顺序拿 ACCESS EXCLUSIVE（加列、换索引；挡读写，持有到提交）；外键对 agent 拿 SHARE ROW EXCLUSIVE。
--   两张表都是码表（假设各在几百行以内：品牌几十条，型号 = pointmap 模板 + 手工建的，几十到几百条），只改目录 + 重建一个
--   几百行的索引，毫秒级。不碰 device / device_asset / point / telemetry。SET LOCAL lock_timeout = '5s'：拿不到锁放弃、整个事务中止，
--   scripts/migrate.sh 按 55P03 重试。排在最后（99zv 之后），不会让别的文件级联重跑。
-- 库账号：newco_api 对两张表本来就是表级 SELECT / INSERT / UPDATE（99p），新列自动带上，不另授权。newco_ingest / newco_agent 不读型号库。
-- 反向 SQL：deploy/db/rollback/99zw-model-owner.sql（先备份再删；有私有行时中止）。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_brand, device_model IN ACCESS EXCLUSIVE MODE;

ALTER TABLE device_brand ADD COLUMN IF NOT EXISTS owner_agent_id bigint REFERENCES agent(id) ON DELETE RESTRICT;
ALTER TABLE device_model ADD COLUMN IF NOT EXISTS owner_agent_id bigint REFERENCES agent(id) ON DELETE RESTRICT,
                         ADD COLUMN IF NOT EXISTS visibility text NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'private'));
COMMENT ON COLUMN device_brand.owner_agent_id IS '空 = 公共品牌；否则 = 该代理商的私有品牌（P2-06a）';
COMMENT ON COLUMN device_model.owner_agent_id IS '空 = 平台；私有型号 = 归属代理商；转公共后留作贡献者（P2-06a / 09b）';
COMMENT ON COLUMN device_model.visibility IS 'public = 所有人可见；private = 只有平台和归属代理商可见（P2-06a）';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_model_private_owner_check' AND conrelid = 'device_model'::regclass) THEN
        ALTER TABLE device_model ADD CONSTRAINT device_model_private_owner_check CHECK (visibility = 'public' OR owner_agent_id IS NOT NULL);
    END IF;
    IF coalesce(pg_get_indexdef(to_regclass('device_model_brand_no_key')), '') NOT LIKE '%owner_agent_id%' THEN
        CREATE UNIQUE INDEX device_model_brand_no_owner_key
            ON device_model (brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g')), owner_agent_id) NULLS NOT DISTINCT;
        DROP INDEX IF EXISTS device_model_brand_no_key;
        ALTER INDEX device_model_brand_no_owner_key RENAME TO device_model_brand_no_key;
    END IF;
END $$;
COMMIT;
