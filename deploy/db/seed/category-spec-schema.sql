-- 各类别的规格参数表单定义（device_category.spec_schema，P2-05 补）。依据：docs/platform-plan/phase2-model-ai.md 的 P2-05 条目
--   （规格参数表单按 spec_schema 生成）和第 3 节开关清单 CATEGORY_FORMS 一行（何时执行）；9 个类别、各项参数和 type 的裁定见本 PR 描述，
--   清单同 tests/test_category_spec_seed.py 的 EXPECTED_ROWS。不是迁移：不放 deploy/db/init/，
--   migrate.sh / test-db.sh / CI 都不会跑它，compose.yaml 也不挂载。
-- 什么时候执行：99zu 之后、打开开关 CATEGORY_FORMS 之前手工执行一次（和 room-thermostat.sql 同一批，先后无所谓）。
--   开关关着时类别接口不带 spec_schema，执行后对线上没有可见影响；开关开着时执行，新建型号对话框立刻多出这些输入框（必填项挡提交），先跟业务方说一声。
-- 前提：99zu-category-forms.sql 已执行（没执行会报列不存在，什么都不改）。
-- 用法：docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < deploy/db/seed/category-spec-schema.sql
--   把 psql 输出的 UPDATE n 贴进部署记录（第一次执行应是 UPDATE 9；库里少了哪个类别就少几行，不报错、不建类别）。
-- 只补空的：只改 spec_schema = '[]' 的行，非空的（界面 / 接口改过的）不覆盖（唯一例外：空压机缺 drive 时补上这一项，见文件末尾）；不动其它列（含 updated_at、locked），不插类别。
-- 开关打开后不要再整份重跑：认不出「有意清空成 []」的类别，重跑会把它填回去。要补某一类就单独 PATCH 那个类别。
-- 撤掉本种子：category-spec-schema-rollback.sql（只把和下面的值完全相等的行改回 []）。两个文件的 VALUES 必须一字不差（测试钉住）。
-- 键名跟分析代码读的走（rated_kw、cap_kw、fad_m3min …）；不放表单族固定字段（phase、ext_ct、range）、配入写的（wiring、ct_ratio、access）、
--   现场设定值（load_mpa 等）。type：number 只收数，text 一律存字符串。
BEGIN;
SET LOCAL lock_timeout = '5s';
UPDATE device_category c SET spec_schema = v.s::jsonb
  FROM (VALUES
    ('compressor', '[{"key": "rated_kw", "name": "额定功率", "unit": "kW", "required": true, "type": "number"},
                     {"key": "fad_m3min", "name": "额定排气量", "unit": "m³/min", "required": true, "type": "number"},
                     {"key": "rated_mpa", "name": "额定排气压力", "unit": "MPa", "required": false, "type": "number"},
                     {"key": "sp_kw_per_m3min", "name": "机组比功率", "unit": "kW/(m³/min)", "required": false, "type": "number"},
                     {"key": "cooling", "name": "冷却方式", "unit": "", "required": false, "type": "text"},
                     {"key": "drive", "name": "驱动方式", "unit": "", "required": false, "type": "choice",
                      "options": [{"value": "fixed", "label": "定频"}, {"value": "vsd", "label": "变频"}, {"value": "start_stop", "label": "启停式"}]}]'),
    ('chiller', '[{"key": "cap_kw", "name": "额定制冷量", "unit": "kW", "required": true, "type": "number"},
                  {"key": "rated_kw", "name": "额定输入功率", "unit": "kW", "required": true, "type": "number"},
                  {"key": "cop", "name": "额定 COP", "unit": "", "required": false, "type": "number"},
                  {"key": "iplv", "name": "IPLV", "unit": "", "required": false, "type": "number"},
                  {"key": "chw_m3h", "name": "冷冻水额定流量", "unit": "m³/h", "required": false, "type": "number"},
                  {"key": "cw_m3h", "name": "冷却水额定流量", "unit": "m³/h", "required": false, "type": "number"},
                  {"key": "refrigerant", "name": "制冷剂", "unit": "", "required": false, "type": "text"}]'),
    ('pump', '[{"key": "rated_kw", "name": "电机额定功率", "unit": "kW", "required": true, "type": "number"},
               {"key": "flow_m3h", "name": "额定流量", "unit": "m³/h", "required": false, "type": "number"},
               {"key": "head_m", "name": "额定扬程", "unit": "m", "required": false, "type": "number"},
               {"key": "speed_rpm", "name": "额定转速", "unit": "r/min", "required": false, "type": "number"}]'),
    ('cooling_tower', '[{"key": "rated_kw", "name": "风机功率", "unit": "kW", "required": true, "type": "number"},
                        {"key": "flow_m3h", "name": "额定水流量", "unit": "m³/h", "required": false, "type": "number"}]'),
    ('vfd', '[{"key": "rated_kw", "name": "适配电机功率", "unit": "kW", "required": true, "type": "number"},
              {"key": "rated_a", "name": "额定输出电流", "unit": "A", "required": false, "type": "number"}]'),
    ('power_meter', '[{"key": "i_max_a", "name": "最大电流", "unit": "A", "required": false, "type": "number"},
                      {"key": "accuracy", "name": "精度等级", "unit": "", "required": false, "type": "text"}]'),
    ('pressure_sensor', '[{"key": "output", "name": "输出信号", "unit": "", "required": false, "type": "text"},
                          {"key": "accuracy", "name": "精度", "unit": "", "required": false, "type": "text"}]'),
    ('th_sensor', '[{"key": "accuracy", "name": "精度", "unit": "", "required": false, "type": "text"}]'),
    ('flow_meter', '[{"key": "dn_mm", "name": "口径", "unit": "mm", "required": false, "type": "number"},
                     {"key": "output", "name": "输出信号", "unit": "", "required": false, "type": "text"},
                     {"key": "accuracy", "name": "精度", "unit": "", "required": false, "type": "text"}]')
  ) AS v(code, s)
 WHERE c.code = v.code AND c.spec_schema = '[]'::jsonb;
-- 2026-12-18 补「驱动方式」：跑过旧版种子（或人工改过、非空）的空压机，没有 drive 键就把它补在末尾；已有 drive 键的不碰。重跑幂等。
UPDATE device_category SET spec_schema = spec_schema || '[{"key": "drive", "name": "驱动方式", "unit": "", "required": false, "type": "choice", "options": [{"value": "fixed", "label": "定频"}, {"value": "vsd", "label": "变频"}, {"value": "start_stop", "label": "启停式"}]}]'::jsonb
 WHERE code = 'compressor' AND jsonb_typeof(spec_schema) = 'array' AND spec_schema <> '[]'::jsonb
   AND NOT spec_schema @> '[{"key": "drive"}]'::jsonb;
COMMIT;
