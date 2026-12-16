-- 网关远程升级：任务自动暂停后管理员点「继续」的时刻。configd 只拿它之后的失败当新的暂停由头，不然点了继续马上又停。可重复执行。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway_rollout ADD COLUMN IF NOT EXISTS resumed_at timestamptz;
GRANT UPDATE (resumed_at) ON gateway_rollout TO newco_api;
COMMIT;
