-- P2-03a 类别加表单族等三列（第二期型号线，规划 4.2 条目 4「按类别用不同的添加页面」、4.3 条目 5「谁能建型号」）。
-- 本 PR 只做库：device_category 加三列并按对照表回填，newco_api 对 point 追加 UPDATE (measures_device_id)。没有接口读写这些列
-- （类别接口带出新列、按表单族校验、测点计量对象可写的接口都在 P2-03b，开关 CATEGORY_FORMS），类别接口按列名取值（CAT_SQL），
-- 不读新列，所以线上行为不变。
-- 新类别「房间温控器」（room_thermostat）不在这里插：平台管理员的类别列表不过滤状态、PATCH 能手工启用，插成 disabled 也会露出来。
--   它在 deploy/db/seed/room-thermostat.sql（不在 deploy/db/init/，migrate.sh 不会跑），打开 CATEGORY_FORMS 前手工执行一次。
-- 必填点不进库（规划问题 N8：放 newco/device_types.py 的 REQUIRED_KEYS，P2-08a），不加 required_keys 列。
-- 整文件一个事务，可重复执行（migrate.sh 级联时会重跑）：加列 IF NOT EXISTS；回填只补还空着的（form_kind / model_scope 先加成可空、
--   回填后再设默认值和 NOT NULL，重跑时没有空值，不会把 P2-03b 之后改过的值改回去）；约束先查 pg_constraint 再加；GRANT 重复执行不变。
--
-- form_kind 用哪一套表单（规划 4.2）：
--   meter 电表：power_meter
--   device 带协议的设备：compressor、chiller、pump、cooling_tower、vfd、ai_module；smart_plug（Wi-Fi 插座，只有通断点）、lora_node（485 转 LoRa 采集节点，同 ai_module）也归这里（没有量程，不按传感器校验；#167 评审后 Fable 裁定）；对照表没列的 power_supply、unknown（回填用）也归这里
--   sensor 传感器：pressure_sensor、th_sensor、flow_meter
--   gateway 网关类：edge_gateway、lora_gateway
--   thermostat 房间温控器：只有种子文件里的 room_thermostat
--   对照表之外的（界面上新建的类别）：role = gateway 归 gateway，其余归 device。迁移之后新建的类别取列默认值 device。
-- model_scope 这个类别的型号谁能建（规划 4.3）：带协议的设备那几类（上面 device 一行列出的 6 个）是 agent，其余（含 power_supply、unknown、
--   界面新建的）都是 platform。列默认值 platform：放开给代理商要显式改，不会因为新建类别就默认放开。
-- spec_schema 规格的额定参数表单定义（字段名、显示名、单位、是否必填），jsonb 数组，全部回填 '[]'；内容随 P2-05（新建型号按类别分表单）补。
--
-- 锁：开头拿 device_category ACCESS EXCLUSIVE（加列、加约束要；码表十几行，毫秒级，挡读写到提交），一次拿齐不升级。
--   point 只改授权（GRANT 改系统目录，不扫表）。SET LOCAL lock_timeout = '5s'，拿不到放弃，migrate.sh 按 55P03 重试。不碰 telemetry。
-- 授权：newco_api 对 point 追加 UPDATE (measures_device_id)（P2-03b 写测点的计量对象；现在 newco_api 对 point 只有 INSERT 和
--   UPDATE (expected_interval_s)）。device_category 的 UPDATE 本来就是整表授权（99p），新列自动带上。newco_ingest、newco_agent 不变。
-- 回滚：反向 SQL 在 deploy/db/rollback/99zu-category-forms.sql（不放 deploy/db/init/）；先按 DEPLOYED 回退代码，再用 psql -v ON_ERROR_STOP=1 执行。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE device_category IN ACCESS EXCLUSIVE MODE;

ALTER TABLE device_category ADD COLUMN IF NOT EXISTS form_kind text;
ALTER TABLE device_category ADD COLUMN IF NOT EXISTS model_scope text;
ALTER TABLE device_category ADD COLUMN IF NOT EXISTS spec_schema jsonb NOT NULL DEFAULT '[]';

-- ---------- 回填（只补空着的；device_category_guard 只拦改编码 / 解锁 / 删除，改这两列放行，也不动 updated_at） ----------
UPDATE device_category c SET form_kind = v.f FROM (VALUES
    ('power_meter', 'meter'),
    ('compressor', 'device'), ('chiller', 'device'), ('pump', 'device'), ('cooling_tower', 'device'), ('vfd', 'device'),
    ('ai_module', 'device'), ('power_supply', 'device'), ('unknown', 'device'),
    ('pressure_sensor', 'sensor'), ('th_sensor', 'sensor'), ('flow_meter', 'sensor'), ('smart_plug', 'device'), ('lora_node', 'device'),
    ('edge_gateway', 'gateway'), ('lora_gateway', 'gateway')
) AS v(code, f) WHERE c.code = v.code AND c.form_kind IS NULL;
UPDATE device_category SET form_kind = CASE role WHEN 'gateway' THEN 'gateway' ELSE 'device' END WHERE form_kind IS NULL;
UPDATE device_category SET model_scope = CASE WHEN code IN ('compressor', 'chiller', 'pump', 'cooling_tower', 'vfd', 'ai_module')
                                              THEN 'agent' ELSE 'platform' END
 WHERE model_scope IS NULL;

ALTER TABLE device_category ALTER COLUMN form_kind SET DEFAULT 'device', ALTER COLUMN form_kind SET NOT NULL,
                            ALTER COLUMN model_scope SET DEFAULT 'platform', ALTER COLUMN model_scope SET NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_category_form_kind_chk') THEN
        ALTER TABLE device_category ADD CONSTRAINT device_category_form_kind_chk
            CHECK (form_kind IN ('meter', 'device', 'thermostat', 'sensor', 'gateway'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_category_model_scope_chk') THEN
        ALTER TABLE device_category ADD CONSTRAINT device_category_model_scope_chk CHECK (model_scope IN ('platform', 'agent'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'device_category_spec_schema_chk') THEN
        ALTER TABLE device_category ADD CONSTRAINT device_category_spec_schema_chk CHECK (jsonb_typeof(spec_schema) = 'array');
    END IF;
END $$;

-- ---------- 授权 ----------
GRANT UPDATE (measures_device_id) ON point TO newco_api;
COMMIT;
