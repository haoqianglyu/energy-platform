-- 改名（2026-12-12 强哥）：界面上「代理商 / 经销商」改叫「服务商」，「项目报备」改叫「项目登记」。
-- 表结构、表名 / 字段名 / API 路径 / 代码变量名都不改（agent、application 之类），只改库里存着、界面会直接显示的文字值：
--   roles.agent_admin 的显示名和说明（账号页、授权列表的角色名取自这里）；
--   演示 / 测试用的服务商和账号名（99b 种的示例服务商、deploy/demo/tools/prep_accounts.py 建的两家演示服务商、网关测试用的一家）。
-- 幂等：每一列只在还是原来的旧文字时才改（名称和说明分开判）；已被人在后台改成别的的不动。99b 用 ON CONFLICT DO NOTHING，重跑不会改回去。
-- ag-test-gateb「测试代理商（可删）」只在生产库有：网关测试时手工建的，可删；按旧值判，别的库里没有这行就什么都不改。
-- 反向 SQL：deploy/db/rollback/99zx-rename-service-provider.sql。排在最后，执行它不会让别的文件级联重跑。
-- 锁：roles / agent / users 各改几行，行锁、毫秒级；不碰遥测。
BEGIN;
SET LOCAL lock_timeout = '5s';

UPDATE roles SET name = '服务商管理员' WHERE code = 'agent_admin' AND name = '代理商管理员';
UPDATE roles SET description = '服务商名下全部站点：看数据、确认告警' WHERE code = 'agent_admin' AND description = '代理商名下全部站点：看数据、确认告警';

UPDATE agent AS a SET name = v.new FROM (VALUES
    ('ag-wuxi-demo', '示例代理商（无锡）', '示例服务商（无锡）'),
    ('demo-hz', '杭州智能节能科技（演示代理商）', '杭州智能节能科技（演示服务商）'),
    ('demo-hz2', '浙江远航能源服务（第二代理商·演示）', '浙江远航能源服务（第二服务商·演示）'),
    ('ag-test-gateb', '测试代理商（可删）', '测试服务商（可删）')
) AS v(code, old, new) WHERE a.code = v.code AND a.name = v.old;

UPDATE users AS u SET display_name = v.new FROM (VALUES
    ('agent_demo', '示例代理商管理员', '示例服务商管理员'),
    ('demo-agent', '演示代理商管理员', '演示服务商管理员'),
    ('demo-agent2', '第二代理商管理员', '第二服务商管理员')
) AS v(login, old, new) WHERE u.login = v.login AND u.display_name = v.old;

COMMIT;
