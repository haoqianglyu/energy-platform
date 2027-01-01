-- 项目换服务商时，原服务商还没生效的配置下发作废（newco/api_admin_configpush.py:cancel_agent_pushes）。
-- api 要能登记「清掉 broker 上的保留消息」：多给 clear_pending 一列的写权限，清的动作还是 configd 做。
-- 只有授权，可重复执行。反向 SQL：deploy/db/rollback/99zzq-push-handover.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';
GRANT UPDATE (clear_pending) ON gateway_config_push TO newco_api;
COMMIT;
