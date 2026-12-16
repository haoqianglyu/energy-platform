-- 网关程序版本（远程升级 P0）：status 消息里的 version 存下来，网关列表显示。configd 写、api 读，两个账号对这张表已有表级权限（99w）。
-- 幂等：整列判断存在与否，约束随列一起建。加可空列只改系统表，不重写数据。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE gateway_config_state ADD COLUMN IF NOT EXISTS sw_version text
    CHECK (sw_version IS NULL OR sw_version ~ '^[0-9]{1,4}(\.[0-9]{1,4}){0,3}$');
COMMIT;
