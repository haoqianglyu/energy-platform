-- 业主 11-12 确认的组织树。幂等：新数据卷由 initdb 执行，已有数据卷由 scripts/migrate.sh 补跑。
-- 整个项目作为一个集团；实验室是真分厂，其余分厂是模拟的，专门用来测多站点和权限。
-- 11-12：名称不再带「（模拟）」后缀（站点选择器上改为「模拟」徽标，来源 config/stations.yaml），下面注释里的旧名仅作历史说明。
--
-- AI 节能示范项目（原「演示集团」，tenant id 仍是 t-demo）
--  ├─ 无锡实验室 → 实验台空压站 st-lab-01（真实设备，等待接入；60-lab-station.sql 建，这里不动）
--  ├─ 华东一厂（模拟）（原「模拟厂」改名，org_unit id 不变）→ 1 号空压站（模拟）st-demo-01（数据不动）
--  ├─ 华东二厂（模拟）→ 2 号空压站（模拟）st-demo-02 ── 网关 gw-sim-02（config/site-sim-02.yaml，模拟器 simulator-02）
--  │     2 台 75 kW 定频 + 1 台 55 kW 变频，压力带 0.62–0.72 MPa；测点由 ingest 首次收到数据时登记
--  └─ 华南分厂（模拟）→ 3 号空压站（模拟）st-demo-03：只建结构、设备和「未接入」测点，不接数据
--        （测「等待接入」显示和空站权限）
-- 账号：sim_viewer（viewer @ 华东一厂，60 里建的范围随改名自动跟过来）；east_manager（site_manager @ 华东一厂 + 华东二厂）。
-- 密码哈希由 scripts/seed-test-users.sh 从服务器 .env 写入。

-- ---------- 改名（id 不变） ----------
UPDATE tenant SET name = 'AI 节能示范项目' WHERE id = 't-demo';
UPDATE org_unit SET name = '华东一厂'
WHERE tenant_id = 't-demo' AND parent_id IS NULL AND name IN ('模拟厂', '一号厂', '华东一厂（模拟）');
-- 11-12 站点选择器重做：名称去掉「（模拟）」后缀，「模拟」改由 config/stations.yaml 的标记 + 数据源判断（不加列）
UPDATE org_unit SET name = '华东二厂' WHERE tenant_id = 't-demo' AND parent_id IS NULL AND name = '华东二厂（模拟）';
UPDATE org_unit SET name = '华南分厂' WHERE tenant_id = 't-demo' AND parent_id IS NULL AND name = '华南分厂（模拟）';
UPDATE station SET name = '2 号空压站' WHERE tenant_id = 't-demo' AND code = 'st-demo-02' AND name = '2 号空压站（模拟）';
UPDATE station SET name = '3 号空压站' WHERE tenant_id = 't-demo' AND code = 'st-demo-03' AND name = '3 号空压站（模拟）';
UPDATE station SET name = '1 号空压站' WHERE tenant_id = 't-demo' AND code = 'st-demo-01';
UPDATE users SET display_name = 'AI 节能示范项目管理员' WHERE login = 'demo-admin';
UPDATE users SET display_name = '华东一厂操作员' WHERE login = 'demo-operator';
UPDATE users SET display_name = '华东一厂只读' WHERE login = 'viewer';

-- ---------- 华东二厂（模拟）/ 2 号空压站（模拟） ----------
INSERT INTO org_unit (tenant_id, parent_id, name, kind)
SELECT 't-demo', NULL, '华东二厂', 'factory'
WHERE NOT EXISTS (SELECT 1 FROM org_unit WHERE tenant_id = 't-demo' AND name = '华东二厂');

INSERT INTO station (tenant_id, org_unit_id, code, name)
SELECT 't-demo', id, 'st-demo-02', '2 号空压站' FROM org_unit WHERE tenant_id = 't-demo' AND name = '华东二厂'
ON CONFLICT (tenant_id, code) DO NOTHING;

INSERT INTO gateway (id, tenant_id, station_id, name)
SELECT 'gw-sim-02', 't-demo', id, '模拟站网关（2 号站）' FROM station WHERE tenant_id = 't-demo' AND code = 'st-demo-02'
ON CONFLICT (id) DO NOTHING;

-- 参数与 config/site-sim-02.yaml 一致
INSERT INTO device (tenant_id, station_id, code, name, kind, model, rated)
SELECT 't-demo', s.id, c.code, c.name, 'compressor', c.model, c.rated::jsonb
FROM station s, (VALUES
  ('c1', '1# 空压机（75 kW 定频）', 'SIM-75kW-FIXED',
   '{"rated_kw":75,"drive":"fixed","fad_m3min":13.0,"load_mpa":0.64,"unload_mpa":0.72}'),
  ('c2', '2# 空压机（75 kW 定频）', 'SIM-75kW-FIXED',
   '{"rated_kw":75,"drive":"fixed","fad_m3min":12.6,"load_mpa":0.62,"unload_mpa":0.70}'),
  ('c3', '3# 空压机（55 kW 变频）', 'SIM-55kW-VSD',
   '{"rated_kw":55,"drive":"vsd","fad_m3min":10.0,"target_mpa":0.67,"min_speed":0.3}')
) AS c(code, name, model, rated)
WHERE s.tenant_id = 't-demo' AND s.code = 'st-demo-02'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, measures_device_id)
SELECT 't-demo', s.id, m.code, m.name, 'meter', 'DTSU666', 'gw-sim-02', c.id
FROM station s
JOIN (VALUES ('meter-c1', '1# 电表', 'c1'), ('meter-c2', '2# 电表', 'c2'), ('meter-c3', '3# 电表', 'c3'))
     AS m(code, name, comp) ON true
JOIN device c ON c.station_id = s.id AND c.code = m.comp
WHERE s.tenant_id = 't-demo' AND s.code = 'st-demo-02'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id)
SELECT 't-demo', id, 'ai8-01', '压力采集模块', 'ai_module', 'WAVESHARE-AI8CH', 'gw-sim-02'
FROM station WHERE tenant_id = 't-demo' AND code = 'st-demo-02'
ON CONFLICT (station_id, code) DO NOTHING;

-- ---------- 华南分厂（模拟）/ 3 号空压站（模拟）：不接数据 ----------
INSERT INTO org_unit (tenant_id, parent_id, name, kind)
SELECT 't-demo', NULL, '华南分厂', 'factory'
WHERE NOT EXISTS (SELECT 1 FROM org_unit WHERE tenant_id = 't-demo' AND name = '华南分厂');

INSERT INTO station (tenant_id, org_unit_id, code, name)
SELECT 't-demo', id, 'st-demo-03', '3 号空压站' FROM org_unit WHERE tenant_id = 't-demo' AND name = '华南分厂'
ON CONFLICT (tenant_id, code) DO NOTHING;

INSERT INTO gateway (id, tenant_id, station_id, name)
SELECT 'gw-sim-03', 't-demo', id, '模拟站网关（3 号站，未部署）' FROM station WHERE tenant_id = 't-demo' AND code = 'st-demo-03'
ON CONFLICT (id) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, rated)
SELECT 't-demo', s.id, c.code, c.name, 'compressor', c.model, c.rated::jsonb
FROM station s, (VALUES
  ('c1', '1# 空压机（90 kW 变频）', 'SIM-90kW-VSD', '{"rated_kw":90,"drive":"vsd","fad_m3min":16.0}'),
  ('c2', '2# 空压机（90 kW 定频）', 'SIM-90kW-FIXED',
   '{"rated_kw":90,"drive":"fixed","fad_m3min":16.0,"load_mpa":0.63,"unload_mpa":0.73}')
) AS c(code, name, model, rated)
WHERE s.tenant_id = 't-demo' AND s.code = 'st-demo-03'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, measures_device_id)
SELECT 't-demo', s.id, m.code, m.name, 'meter', 'DTSU666', 'gw-sim-03', c.id
FROM station s
JOIN (VALUES ('meter-c1', '1# 电表', 'c1'), ('meter-c2', '2# 电表', 'c2')) AS m(code, name, comp) ON true
JOIN device c ON c.station_id = s.id AND c.code = m.comp
WHERE s.tenant_id = 't-demo' AND s.code = 'st-demo-03'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id)
SELECT 't-demo', id, 'ai8-01', '压力采集模块', 'ai_module', 'WAVESHARE-AI8CH', 'gw-sim-03'
FROM station WHERE tenant_id = 't-demo' AND code = 'st-demo-03'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO point (tenant_id, device_id, key, unit, name, status)
SELECT 't-demo', d.id, p.key, p.unit, p.name, 'pending'
FROM station s JOIN device d ON d.station_id = s.id
JOIN (VALUES
  ('meter-c1', 'p_total', 'kW', '有功功率'), ('meter-c1', 'energy_imp_kwh', 'kWh', '有功总电能'),
  ('meter-c2', 'p_total', 'kW', '有功功率'), ('meter-c2', 'energy_imp_kwh', 'kWh', '有功总电能'),
  ('ai8-01', 'p_tank', 'MPa', '储气罐压力'), ('ai8-01', 'p_outlet', 'MPa', '出口压力')
) AS p(dev, key, unit, name) ON p.dev = d.code
WHERE s.tenant_id = 't-demo' AND s.code = 'st-demo-03'
ON CONFLICT (device_id, key) DO NOTHING;

-- ---------- 账号 ----------
INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', 'east', '华东区负责人')
ON CONFLICT (login) DO NOTHING;

INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id)
SELECT u.id, 't-demo', 'site_manager', o.id FROM users u, org_unit o
WHERE u.login = 'east' AND o.tenant_id = 't-demo' AND o.name IN ('华东一厂', '华东二厂')
ON CONFLICT DO NOTHING;
