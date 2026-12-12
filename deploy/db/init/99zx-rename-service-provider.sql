-- 改名（2026-12-12 强哥）：界面上「代理商 / 经销商」改叫「服务商」，「项目报备」改叫「项目登记」。
-- 表名 / 字段名 / API 路径 / 代码变量名都不改（agent、application 之类），只改库里存着、界面会直接显示的几处文字：
--   roles.agent_admin 的显示名和说明（账号页、授权列表的角色名取自这里）；示例服务商（无锡）和它的示例账号（99b 种的演示数据）。
-- 幂等：只在还是旧文字时改；已被人在后台改成别的名字的不动。99b 用 ON CONFLICT DO NOTHING，重跑不会把名字改回去。
-- 锁：roles / agent / users 各改一两行，行锁、毫秒级；不碰遥测。
BEGIN;
SET LOCAL lock_timeout = '5s';

UPDATE roles SET name = '服务商管理员', description = '服务商名下全部站点：看数据、确认告警'
WHERE code = 'agent_admin' AND name = '代理商管理员';

UPDATE agent SET name = '示例服务商（无锡）' WHERE code = 'ag-wuxi-demo' AND name = '示例代理商（无锡）';

UPDATE users SET display_name = '示例服务商管理员' WHERE login = 'agent_demo' AND display_name = '示例代理商管理员';

COMMIT;
