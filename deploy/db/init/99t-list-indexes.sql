-- 列表分页规范 §5.2（P2 告警部分）：游标分页用的复合索引。可重复执行。
-- CONCURRENTLY 不阻塞告警写入（本文件不在事务里）；先建新的，再删被替换的两个旧索引（新索引是旧索引的超集，查询计划照样能用）。
-- 若 CONCURRENTLY 中途失败会留下 INVALID 索引，IF NOT EXISTS 不会重建：先 DROP INDEX CONCURRENTLY 该索引再重跑本文件。
-- P4 再往本文件追加 device_asset 的索引。
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_station_start_id_idx ON alarm (station_id, started_at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_active_station_start_idx ON alarm (station_id, started_at DESC, id DESC) WHERE ended_at IS NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_unacked_station_start_idx ON alarm (station_id, started_at DESC, id DESC) WHERE acked_at IS NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_start_id_idx ON alarm (started_at DESC, id DESC);
DROP INDEX CONCURRENTLY IF EXISTS alarm_station_start_idx;
DROP INDEX CONCURRENTLY IF EXISTS alarm_started_at_idx;
-- P3 操作日志：游标（替换 audit_log_at_idx）、项目详情页的日志页签、我的账号 mine=1
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_at_id_idx ON audit_log (at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_station_at_idx ON audit_log (station_id, at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_actor_at_idx ON audit_log (actor_id, at DESC, id DESC);
DROP INDEX CONCURRENTLY IF EXISTS audit_log_at_idx;

-- P4 设备库默认排序（录入时间倒序，再按 id 倒序）
CREATE INDEX CONCURRENTLY IF NOT EXISTS device_asset_created_idx ON device_asset (created_at DESC, id DESC);
