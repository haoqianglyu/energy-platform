-- 演示数据：演示集团 → 一号厂 → 1 号空压站 → 3 台空压机（各配一块三相表）+ 1 块 8CH 压力模块
INSERT INTO roles (code, name, description) VALUES
  ('platform_admin', '平台管理员', '平台方，跨租户'),
  ('tenant_admin',   '租户管理员', '客户集团管理员，管理本租户全部组织和站'),
  ('site_manager',   '站点负责人', '管辖范围内的站：看数据、管告警和报告'),
  ('operator',       '操作员',     '管辖范围内的站：看数据、确认告警'),
  ('viewer',         '只读',       '管辖范围内的站：只看');

INSERT INTO tenant (id, name) VALUES ('t-demo', '演示集团');

WITH ou AS (
  INSERT INTO org_unit (tenant_id, parent_id, name, kind) VALUES ('t-demo', NULL, '一号厂', 'factory') RETURNING id
)
INSERT INTO station (tenant_id, org_unit_id, code, name) SELECT 't-demo', id, 'st-demo-01', '1 号空压站' FROM ou;

INSERT INTO gateway (id, tenant_id, station_id, name)
SELECT 'gw-sim-01', 't-demo', id, '模拟站网关' FROM station WHERE code = 'st-demo-01';

-- 3 台定频空压机（参数与 config/site-sim.yaml 一致）
INSERT INTO device (tenant_id, station_id, code, name, kind, model, rated)
SELECT 't-demo', s.id, c.code, c.name, 'compressor', 'SIM-37kW-FIXED', c.rated::jsonb
FROM station s, (VALUES
  ('c1', '1# 空压机', '{"rated_kw":37,"drive":"fixed","fad_m3min":6.2,"load_mpa":0.62,"unload_mpa":0.75}'),
  ('c2', '2# 空压机', '{"rated_kw":37,"drive":"fixed","fad_m3min":6.2,"load_mpa":0.60,"unload_mpa":0.72}'),
  ('c3', '3# 空压机', '{"rated_kw":37,"drive":"fixed","fad_m3min":6.0,"load_mpa":0.57,"unload_mpa":0.68}')
) AS c(code, name, rated)
WHERE s.code = 'st-demo-01';

-- 电表（计量关联到对应空压机）和压力模块，由 gw-sim-01 采集
INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, measures_device_id)
SELECT 't-demo', s.id, m.code, m.name, 'meter', 'DTSU666', 'gw-sim-01', c.id
FROM station s
JOIN (VALUES ('meter-c1', '1# 电表', 'c1'), ('meter-c2', '2# 电表', 'c2'), ('meter-c3', '3# 电表', 'c3'))
     AS m(code, name, comp) ON true
JOIN device c ON c.station_id = s.id AND c.code = m.comp
WHERE s.code = 'st-demo-01';

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id)
SELECT 't-demo', id, 'ai8-01', '压力采集模块', 'ai_module', 'WAVESHARE-AI8CH', 'gw-sim-01'
FROM station WHERE code = 'st-demo-01';

-- 演示账号（无密码，不能登录；鉴权以后做）
INSERT INTO users (tenant_id, login, display_name) VALUES
  (NULL,     'platform-admin', '平台管理员'),
  ('t-demo', 'demo-admin',     '演示集团管理员'),
  ('t-demo', 'demo-operator',  '一号厂操作员');

INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id, station_id)
SELECT id, NULL, 'platform_admin', NULL, NULL FROM users WHERE login = 'platform-admin';
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id, station_id)
SELECT id, 't-demo', 'tenant_admin', NULL, NULL FROM users WHERE login = 'demo-admin';
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id, station_id)
SELECT u.id, 't-demo', 'operator', o.id, NULL FROM users u, org_unit o WHERE u.login = 'demo-operator' AND o.name = '一号厂';
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id, station_id)
SELECT u.id, 't-demo', 'viewer', NULL, s.id FROM users u, station s WHERE u.login = 'demo-operator' AND s.code = 'st-demo-01';
