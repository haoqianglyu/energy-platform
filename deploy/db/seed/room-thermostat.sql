-- 新类别「房间温控器」（P2-03a，规划 4.2）。不是迁移：不放 deploy/db/init/，migrate.sh / test-db.sh / CI 都不会跑它，compose.yaml 也不挂载。
-- 什么时候执行：打开开关 CATEGORY_FORMS 之前手工执行一次（写在规划第 3 节开关表的前提里）。开关关着时库里没有这一行，
--   类别列表、下拉、PATCH 都不用加过滤，和合并前逐条相同。
-- 前提：99zu-category-forms.sql 已执行（要用它加的 form_kind / model_scope / spec_schema 三列；没执行会报列不存在，什么都不改）。
-- 用法：docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < deploy/db/seed/room-thermostat.sql
-- 可重复执行：已存在就不动（ON CONFLICT DO NOTHING，界面上改过的名称 / 排序保留，同 99p 的种子写法）。
-- 取值：被测设备（asset，同空压机：孪生图上图）、旧 kind other、资产编码前缀 RT、表单族 thermostat、只有平台能建型号（规划 4.3）；
--   设备类型同名登记在 newco/device_types.py 的 GATED_TYPES，5 个标准点（室温沿用 temp_c，另 4 个新 key）在 GATED_KEYS。
BEGIN;
SET LOCAL lock_timeout = '5s';
INSERT INTO device_category (code, name, group_name, role, legacy_kind, sort, code_prefix, form_kind, model_scope, spec_schema) VALUES
    ('room_thermostat', '房间温控器', '暖通', 'asset', 'other', 160, 'RT', 'thermostat', 'platform', '[]')
ON CONFLICT (code) DO NOTHING;
COMMIT;
