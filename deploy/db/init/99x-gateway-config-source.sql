-- 网关配置来源切换（设备与告警管理计划，二期第 13 段）：api 能改 gateway.config_source（平台管理员「切换为平台管理 / 切回本机」）。
-- 可重复执行、整文件一个事务、lock_timeout。已有数据卷用 scripts/migrate.sh 补跑。
BEGIN;
SET LOCAL lock_timeout = '5s';
GRANT UPDATE (config_source) ON gateway TO newco_api;
COMMIT;
