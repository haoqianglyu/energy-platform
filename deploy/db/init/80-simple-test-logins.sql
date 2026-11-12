-- 11-12 业主要求：测试阶段账号改简单（lab / viewer / east，密码在 .env 的 LAB_PASSWORD 等）。
-- 60/70 已改为新账号名；这里删掉旧账号（user_scopes 级联删除）。幂等。
DELETE FROM users WHERE login IN ('lab_manager', 'sim_viewer', 'east_manager');

-- viewer 的范围：60 里按旧名「模拟厂」建，组织已改名为「华东一厂（模拟）」，这里补上。
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id)
SELECT u.id, 't-demo', 'viewer', o.id FROM users u, org_unit o
WHERE u.login = 'viewer' AND o.tenant_id = 't-demo' AND o.name = '华东一厂（模拟）'
ON CONFLICT DO NOTHING;
