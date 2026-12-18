-- deploy/db/seed/category-spec-schema.sql 的反向操作：只把 spec_schema 和种子值完全相等的类别改回 []。人工执行，不是迁移。
-- 人工改过的（和种子值不等）保留；已按这些输入框建出来的型号，rated 里的值不动。
-- 回滚 99zu 之前不必先跑本文件：99zu 的反向 SQL 直接删列。
-- 用法：docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < deploy/db/seed/category-spec-schema-rollback.sql
-- 下面的 VALUES 和种子文件一字不差（测试钉住），改一边就要改另一边。
BEGIN;
SET LOCAL lock_timeout = '5s';
UPDATE device_category c SET spec_schema = '[]'::jsonb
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
 WHERE c.code = v.code AND c.spec_schema = v.s::jsonb;
-- 人工改过、被种子末尾补了 drive 的空压机：只拿掉和种子一模一样的 drive 这一项，其余保留。
UPDATE device_category SET spec_schema = COALESCE((SELECT jsonb_agg(e ORDER BY i) FROM jsonb_array_elements(spec_schema) WITH ORDINALITY t(e, i)
                                                    WHERE e <> '{"key": "drive", "name": "驱动方式", "unit": "", "required": false, "type": "choice", "options": [{"value": "fixed", "label": "定频"}, {"value": "vsd", "label": "变频"}, {"value": "start_stop", "label": "启停式"}]}'::jsonb), '[]'::jsonb)
 WHERE code = 'compressor' AND jsonb_typeof(spec_schema) = 'array' AND spec_schema @> '[{"key": "drive", "name": "驱动方式", "unit": "", "required": false, "type": "choice", "options": [{"value": "fixed", "label": "定频"}, {"value": "vsd", "label": "变频"}, {"value": "start_stop", "label": "启停式"}]}]'::jsonb;
COMMIT;
