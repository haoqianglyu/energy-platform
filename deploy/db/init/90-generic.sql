-- 平台通用化 · 现有表加 6 列（方案 v3 修订 §6.2 / §6.3）。不新建表。
-- 幂等、单事务：新数据卷由 initdb 执行；已有数据卷由 scripts/migrate.sh 补跑（连续跑两遍、中断重跑结果一致）。
-- 回填用显式映射（站 code + 设备 code → 类型 / 模板 / 被测设备），不按 kind 推断；映射外的设备留空并在最后列出。
BEGIN;

ALTER TABLE point  ADD COLUMN IF NOT EXISTS expected_interval_s integer NOT NULL DEFAULT 1;   -- stale = max(60, 3 × 周期)
ALTER TABLE point  ADD COLUMN IF NOT EXISTS measures_device_id bigint;                         -- 这个测点量的是哪台设备（通道设备）
ALTER TABLE device ADD COLUMN IF NOT EXISTS device_type text;                                  -- 设备类型（代码 newco/device_types.py 校验）
ALTER TABLE device ADD COLUMN IF NOT EXISTS template text;                                     -- 产品模板名（config/pointmap.yaml），不做外键
ALTER TABLE diag_result ADD COLUMN IF NOT EXISTS module text NOT NULL DEFAULT 'aircomp';
ALTER TABLE alarm       ADD COLUMN IF NOT EXISTS module text NOT NULL DEFAULT 'aircomp';

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'point_measures_device_fk') THEN
    ALTER TABLE point ADD CONSTRAINT point_measures_device_fk
      FOREIGN KEY (tenant_id, measures_device_id) REFERENCES device (tenant_id, id);
  END IF;
END $$;

-- 平台级规则（不属于任何场景模块）
UPDATE alarm SET module = 'platform' WHERE rule IN ('gateway_offline', 'point_stale', 'lora_offline', 'sensor_open')
  AND module <> 'platform';

-- ---------- 设备类型 / 模板：显式映射 ----------
UPDATE device d SET device_type = m.device_type, template = m.template
FROM station s, (VALUES
  ('st-demo-01', 'c1', 'compressor', NULL), ('st-demo-01', 'c2', 'compressor', NULL), ('st-demo-01', 'c3', 'compressor', NULL),
  ('st-demo-01', 'meter-c1', 'power_meter', 'dtsu666'), ('st-demo-01', 'meter-c2', 'power_meter', 'dtsu666'),
  ('st-demo-01', 'meter-c3', 'power_meter', 'dtsu666'), ('st-demo-01', 'ai8-01', 'ai_module', 'ai8ch_pressure'),
  ('st-demo-02', 'c1', 'compressor', NULL), ('st-demo-02', 'c2', 'compressor', NULL), ('st-demo-02', 'c3', 'compressor', NULL),
  ('st-demo-02', 'meter-c1', 'power_meter', 'dtsu666'), ('st-demo-02', 'meter-c2', 'power_meter', 'dtsu666'),
  ('st-demo-02', 'meter-c3', 'power_meter', 'dtsu666'), ('st-demo-02', 'ai8-01', 'ai_module', 'ai8ch_pressure'),
  ('st-demo-03', 'c1', 'compressor', NULL), ('st-demo-03', 'c2', 'compressor', NULL),
  ('st-demo-03', 'meter-c1', 'power_meter', 'dtsu666'), ('st-demo-03', 'meter-c2', 'power_meter', 'dtsu666'),
  ('st-demo-03', 'ai8-01', 'ai_module', 'ai8ch_pressure'),
  ('st-lab-01', 'dlx-c1', 'compressor', NULL), ('st-lab-01', 'meter-c1', 'power_meter', 'ddsu666'),
  ('st-lab-01', 'ai8-lab', 'ai_module', 'waveshare_ai8ch'),
  ('st-lab-01', 'pt-1', 'pressure_sensor', NULL), ('st-lab-01', 'pt-2', 'pressure_sensor', NULL),
  ('st-lab-01', 'env-1', 'th_sensor', 'rika_thp'),
  ('st-lab-01', 'env-2', 'th_sensor', NULL), ('st-lab-01', 'em300-1', 'th_sensor', 'em300_th'),
  ('st-lab-01', 'uc100-1', 'lora_node', 'uc100_rika_thp'), ('st-lab-01', 'ug65-1', 'lora_gateway', NULL),
  ('st-lab-01', 'plug-c1', 'smart_plug', 'xiaomi_plug4'), ('st-lab-01', 'psu-24v', 'power_supply', NULL)
) AS m(station, code, device_type, template)
WHERE s.id = d.station_id AND s.code = m.station AND d.code = m.code AND s.tenant_id = 't-demo'
  AND (d.device_type IS DISTINCT FROM m.device_type OR d.template IS DISTINCT FROM m.template);

-- ---------- 通道设备：测点量的是哪台设备 ----------
UPDATE point p SET measures_device_id = t.id
FROM device d, station s, device t, (VALUES
  ('st-lab-01', 'ai8-lab', 'p_outlet', 'pt-1'), ('st-lab-01', 'ai8-lab', 'p_tank', 'pt-2'),   -- 11-22 真机：PT-1 接 CH1、调压阀后
  ('st-lab-01', 'uc100-1', 'temp_c', 'env-2'), ('st-lab-01', 'uc100-1', 'rh_pct', 'env-2'),
  ('st-lab-01', 'uc100-1', 'p_atm_kpa', 'env-2')
) AS m(station, dev, key, target)
WHERE p.device_id = d.id AND d.station_id = s.id AND s.code = m.station AND d.code = m.dev AND p.key = m.key
  AND t.station_id = s.id AND t.code = m.target AND p.measures_device_id IS DISTINCT FROM t.id;

-- ---------- 预期周期（与 config/pointmap.yaml / site-*.yaml 一致；其余 1 s） ----------
UPDATE point p SET expected_interval_s = m.iv
FROM device d, station s, (VALUES
  ('st-lab-01', 'meter-c1', 'energy_imp_kwh', 60),
  ('st-lab-01', 'env-1', 'temp_c', 10), ('st-lab-01', 'env-1', 'rh_pct', 10), ('st-lab-01', 'env-1', 'p_atm_kpa', 10),
  ('st-lab-01', 'em300-1', 'temp_c', 120), ('st-lab-01', 'em300-1', 'rh_pct', 120), ('st-lab-01', 'em300-1', 'battery_pct', 86400),
  ('st-lab-01', 'em300-1', 'rssi_dbm', 120), ('st-lab-01', 'em300-1', 'snr_db', 120),
  ('st-lab-01', 'uc100-1', 'temp_c', 120), ('st-lab-01', 'uc100-1', 'rh_pct', 120), ('st-lab-01', 'uc100-1', 'p_atm_kpa', 120),
  ('st-lab-01', 'uc100-1', 'rssi_dbm', 120), ('st-lab-01', 'uc100-1', 'snr_db', 120),
  ('st-lab-01', 'plug-c1', 'power_on', 10)
) AS m(station, dev, key, iv)
WHERE p.device_id = d.id AND d.station_id = s.id AND s.code = m.station AND d.code = m.dev AND p.key = m.key
  AND p.expected_interval_s <> m.iv;

COMMIT;

-- 映射外的设备（device_type 为空）：列出来人工确认
SELECT s.code AS station, d.code AS device, d.kind FROM device d JOIN station s ON s.id = d.station_id
WHERE d.device_type IS NULL ORDER BY 1, 2;
