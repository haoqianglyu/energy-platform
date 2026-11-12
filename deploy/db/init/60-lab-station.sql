-- 业主 11-11：实验台建为一个分厂，用来验证多站点和权限逻辑。幂等：新数据卷由 initdb 执行，已有数据卷由 scripts/migrate.sh 补跑。
--
-- 演示集团 (t-demo)
--  ├─ 模拟厂（原「一号厂」改名）→ 1 号空压站（模拟）st-demo-01（原「1 号空压站」改名；code、设备、测点、数据都不变）
--  └─ 无锡实验室 → 实验台空压站 st-lab-01 ── 网关 gw-lab-01「树莓派 5（实验台）」
--       ├─ dlx-c1     德力西 DLX-ACC6024 无油空压机（600 W，12 L，单相，启停式 0.5 / 0.8 MPa）
--       ├─ meter-c1   正泰 DDSU666 单相电表（Modbus RTU），计量 dlx-c1
--       ├─ ai8-lab    微雪 8CH 模拟量采集模块：CH1 = p_tank，CH2 = p_outlet
--       ├─ pt-1/pt-2  建大仁科 PM300 压力变送器（4–20 mA，0–1.6 MPa），接 ai8-lab CH1 / CH2（本身无测点，测点在模块上）
--       └─ env-1      建大仁科温湿度 + 大气压变送器（RS485）
-- 测点先建好、状态「未接入」（point.status = 'pending'）；ingest 收到第一条数据时改成 'active'。
-- 测试账号 lab_manager（site_manager @ 无锡实验室）、sim_viewer（viewer @ 模拟厂）：这里只建账号和管辖范围，
-- 密码哈希由 scripts/seed-test-users.sh 从服务器 .env 写入（明文 / 哈希都不进 git）。

-- ---------- 测点：显示名 + 接入状态 ----------
ALTER TABLE point ADD COLUMN IF NOT EXISTS name text NOT NULL DEFAULT '';
ALTER TABLE point ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'active';
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'point_status_chk') THEN
    ALTER TABLE point ADD CONSTRAINT point_status_chk CHECK (status IN ('pending', 'active'));
  END IF;
END $$;
-- ingest 首次收到数据时把 pending 改成 active
GRANT UPDATE (status) ON point TO newco_ingest;

-- ---------- 模拟站改名（id / code 不变，数据不动） ----------
UPDATE org_unit SET name = '模拟厂' WHERE tenant_id = 't-demo' AND name = '一号厂' AND parent_id IS NULL;
UPDATE station SET name = '1 号空压站（模拟）' WHERE tenant_id = 't-demo' AND code = 'st-demo-01' AND name = '1 号空压站';
UPDATE users SET display_name = '模拟厂操作员' WHERE login = 'demo-operator' AND display_name = '一号厂操作员';

-- ---------- 无锡实验室 / 实验台空压站 ----------
INSERT INTO org_unit (tenant_id, parent_id, name, kind)
SELECT 't-demo', NULL, '无锡实验室', 'factory'
WHERE NOT EXISTS (SELECT 1 FROM org_unit WHERE tenant_id = 't-demo' AND name = '无锡实验室');

INSERT INTO station (tenant_id, org_unit_id, code, name)
SELECT 't-demo', id, 'st-lab-01', '实验台空压站' FROM org_unit WHERE tenant_id = 't-demo' AND name = '无锡实验室'
ON CONFLICT (tenant_id, code) DO NOTHING;

INSERT INTO gateway (id, tenant_id, station_id, name)
SELECT 'gw-lab-01', 't-demo', id, '树莓派 5（实验台）' FROM station WHERE tenant_id = 't-demo' AND code = 'st-lab-01'
ON CONFLICT (id) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, rated)
SELECT 't-demo', s.id, d.code, d.name, d.kind, d.model, d.gw, d.rated::jsonb
FROM station s, (VALUES
  ('dlx-c1',  '德力西无油空压机', 'compressor', 'DELIXI DLX-ACC6024', NULL,
   '{"rated_kw":0.6,"drive":"start_stop","oil_free":true,"tank_l":12,"phase":"1P","load_mpa":0.5,"unload_mpa":0.8}'),
  ('ai8-lab', '8CH 模拟量采集模块', 'ai_module', 'WAVESHARE-AI8CH', 'gw-lab-01', '{"channels":8,"signal":"4-20mA"}'),
  ('pt-1',    '压力变送器 #1（储气罐）', 'sensor', 'RIKA PM300', NULL,
   '{"signal":"4-20mA","range_mpa":[0,1.6],"ai_module":"ai8-lab","channel":1,"point":"p_tank"}'),
  ('pt-2',    '压力变送器 #2（出口）', 'sensor', 'RIKA PM300', NULL,
   '{"signal":"4-20mA","range_mpa":[0,1.6],"ai_module":"ai8-lab","channel":2,"point":"p_outlet"}'),
  ('env-1',   '温湿度 + 大气压变送器', 'sensor', 'RIKA RS485 温湿度大气压', 'gw-lab-01', '{"bus":"RS485","protocol":"Modbus RTU"}')
) AS d(code, name, kind, model, gw, rated)
WHERE s.tenant_id = 't-demo' AND s.code = 'st-lab-01'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, measures_device_id, rated)
SELECT 't-demo', s.id, 'meter-c1', '单相电表', 'meter', 'CHINT DDSU666', 'gw-lab-01', c.id,
       '{"phase":"1P","protocol":"Modbus RTU"}'::jsonb
FROM station s JOIN device c ON c.station_id = s.id AND c.code = 'dlx-c1'
WHERE s.tenant_id = 't-demo' AND s.code = 'st-lab-01'
ON CONFLICT (station_id, code) DO NOTHING;

-- 测点（key 和三相表 DTSU666 的同名测点保持一致，overview / 诊断按 key 取）
INSERT INTO point (tenant_id, device_id, key, unit, name, status)
SELECT 't-demo', d.id, p.key, p.unit, p.name, 'pending'
FROM station s JOIN device d ON d.station_id = s.id
JOIN (VALUES
  ('meter-c1', 'u',              'V',   '电压'),
  ('meter-c1', 'i',              'A',   '电流'),
  ('meter-c1', 'p_total',        'kW',  '有功功率'),
  ('meter-c1', 'pf_total',       '',    '功率因数'),
  ('meter-c1', 'freq',           'Hz',  '频率'),
  ('meter-c1', 'energy_imp_kwh', 'kWh', '有功总电能'),
  ('ai8-lab',  'p_tank',         'MPa', '储气罐压力（CH1，PM300 #1）'),
  ('ai8-lab',  'p_outlet',       'MPa', '出口压力（CH2，PM300 #2）'),
  ('env-1',    'temp_c',         '°C',  '环境温度'),
  ('env-1',    'rh_pct',         '%',   '相对湿度'),
  ('env-1',    'p_atm_kpa',      'kPa', '大气压')
) AS p(dev, key, unit, name) ON p.dev = d.code
WHERE s.tenant_id = 't-demo' AND s.code = 'st-lab-01'
ON CONFLICT (device_id, key) DO NOTHING;

-- ---------- 测试账号（无密码哈希；seed-test-users.sh 写） ----------
INSERT INTO users (tenant_id, login, display_name) VALUES
  ('t-demo', 'lab_manager', '无锡实验室负责人'),
  ('t-demo', 'sim_viewer',  '模拟厂只读')
ON CONFLICT (login) DO NOTHING;

INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id)
SELECT u.id, 't-demo', 'site_manager', o.id FROM users u, org_unit o
WHERE u.login = 'lab_manager' AND o.tenant_id = 't-demo' AND o.name = '无锡实验室'
ON CONFLICT DO NOTHING;
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id)
SELECT u.id, 't-demo', 'viewer', o.id FROM users u, org_unit o
WHERE u.login = 'sim_viewer' AND o.tenant_id = 't-demo' AND o.name = '模拟厂'
ON CONFLICT DO NOTHING;
