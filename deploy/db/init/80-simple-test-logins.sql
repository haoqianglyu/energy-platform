-- 11-12 业主要求：测试阶段账号改简单（lab / viewer / east，密码在 .env 的 LAB_PASSWORD 等）。
-- 60/70 已改为新账号名；这里删掉旧账号（user_scopes 级联删除）。幂等。
DELETE FROM users WHERE login IN ('lab_manager', 'sim_viewer', 'east_manager');
