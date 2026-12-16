-- 网关远程升级：「重试」时 api 把 clear_pending 置真，让 configd 先撤掉上一次可能还留在 broker 上的指令，再签新的。可重复执行。
BEGIN;
SET LOCAL lock_timeout = '5s';
GRANT UPDATE (clear_pending) ON gateway_rollout_target TO newco_api;
COMMIT;
