-- 99zx-rename-service-provider.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zx-rename-service-provider.sql
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 不是必须执行：新名字配旧代码只是角色名显示成「服务商管理员」。只改回仍是新文字的行。
BEGIN;
SET LOCAL lock_timeout = '5s';

UPDATE roles SET name = '代理商管理员', description = '代理商名下全部站点：看数据、确认告警'
WHERE code = 'agent_admin' AND name = '服务商管理员';

UPDATE agent SET name = '示例代理商（无锡）' WHERE code = 'ag-wuxi-demo' AND name = '示例服务商（无锡）';

UPDATE users SET display_name = '示例代理商管理员' WHERE login = 'agent_demo' AND display_name = '示例服务商管理员';

DELETE FROM schema_migrations WHERE filename = '99zx-rename-service-provider.sql';
COMMIT;
