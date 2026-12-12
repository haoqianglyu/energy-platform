-- 99zx-rename-service-provider.sql 的反向 SQL（不放 deploy/db/init/：那里的文件会被当正向迁移执行）。
-- 用法：先回退代码并部署，再执行
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zx-rename-service-provider.sql
-- deploy.sh 的 rsync 带 --delete，回退后服务器上就没有本文件了：回退前先从本 PR 的提交里取出来保存。
-- 顺序不能反：只回滚库、不回退代码，下次部署 migrate.sh 会把正向迁移重新跑一遍（台账行已删）。
-- 不是必须执行：新名字配旧代码只是这些名字显示成「服务商」。每一列只改回仍是新文字的（名称和说明分开判）。
BEGIN;
SET LOCAL lock_timeout = '5s';

UPDATE roles SET name = '代理商管理员' WHERE code = 'agent_admin' AND name = '服务商管理员';
UPDATE roles SET description = '代理商名下全部站点：看数据、确认告警' WHERE code = 'agent_admin' AND description = '服务商名下全部站点：看数据、确认告警';

UPDATE agent AS a SET name = v.new FROM (VALUES
    ('ag-wuxi-demo', '示例服务商（无锡）', '示例代理商（无锡）'),
    ('demo-hz', '杭州智能节能科技（演示服务商）', '杭州智能节能科技（演示代理商）'),
    ('demo-hz2', '浙江远航能源服务（第二服务商·演示）', '浙江远航能源服务（第二代理商·演示）'),
    ('ag-test-gateb', '测试服务商（可删）', '测试代理商（可删）')
) AS v(code, old, new) WHERE a.code = v.code AND a.name = v.old;

UPDATE users AS u SET display_name = v.new FROM (VALUES
    ('agent_demo', '示例服务商管理员', '示例代理商管理员'),
    ('demo-agent', '演示服务商管理员', '演示代理商管理员'),
    ('demo-agent2', '第二服务商管理员', '第二代理商管理员')
) AS v(login, old, new) WHERE u.login = v.login AND u.display_name = v.old;

DELETE FROM schema_migrations WHERE filename = '99zx-rename-service-provider.sql';
COMMIT;
