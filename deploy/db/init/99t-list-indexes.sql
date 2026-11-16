-- 列表分页规范 §5.2（P2 告警部分）：游标分页用的复合索引。可重复执行。
-- CONCURRENTLY 不阻塞告警写入（本文件不在事务里）；先建新的，再删被替换的两个旧索引（新索引是旧索引的超集，查询计划照样能用）。
-- 若 CONCURRENTLY 中途失败会留下 INVALID 索引，IF NOT EXISTS 不会重建：先 DROP INDEX CONCURRENTLY 该索引再重跑本文件。
-- 删旧索引前逐个确认替代它的新索引存在且 indisvalid（Codex 关口 P 必修 1）：不满足就 RAISE 中止（psql ON_ERROR_STOP），旧索引原样保留，
-- 不自动重建 INVALID 索引（Fable 建议：报错让人看一眼再处理）。
-- P4 再往本文件追加 device_asset 的索引。
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_station_start_id_idx ON alarm (station_id, started_at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_active_station_start_idx ON alarm (station_id, started_at DESC, id DESC) WHERE ended_at IS NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_unacked_station_start_idx ON alarm (station_id, started_at DESC, id DESC) WHERE acked_at IS NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_start_id_idx ON alarm (started_at DESC, id DESC);
DO $$
DECLARE n text; ok boolean;
BEGIN
    FOREACH n IN ARRAY ARRAY['alarm_station_start_id_idx', 'alarm_start_id_idx'] LOOP
        SELECT i.indisvalid INTO ok FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE c.relname = n AND c.relnamespace = 'public'::regnamespace;
        IF ok IS NULL THEN RAISE EXCEPTION '99t: 新索引 % 不存在，不删旧索引', n; END IF;
        IF NOT ok THEN RAISE EXCEPTION '99t: 新索引 % 是 INVALID（CONCURRENTLY 中途失败），不删旧索引；先 DROP INDEX CONCURRENTLY % 再重跑本文件', n, n; END IF;
    END LOOP;
END $$;
DROP INDEX CONCURRENTLY IF EXISTS alarm_station_start_idx;
DROP INDEX CONCURRENTLY IF EXISTS alarm_started_at_idx;
-- P3 操作日志：游标（替换 audit_log_at_idx）、项目详情页的日志页签、我的账号 mine=1
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_at_id_idx ON audit_log (at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_station_at_idx ON audit_log (station_id, at DESC, id DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_log_actor_at_idx ON audit_log (actor_id, at DESC, id DESC);
DO $$
DECLARE n text; ok boolean;
BEGIN
    FOREACH n IN ARRAY ARRAY['audit_log_at_id_idx'] LOOP
        SELECT i.indisvalid INTO ok FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE c.relname = n AND c.relnamespace = 'public'::regnamespace;
        IF ok IS NULL THEN RAISE EXCEPTION '99t: 新索引 % 不存在，不删旧索引', n; END IF;
        IF NOT ok THEN RAISE EXCEPTION '99t: 新索引 % 是 INVALID（CONCURRENTLY 中途失败），不删旧索引；先 DROP INDEX CONCURRENTLY % 再重跑本文件', n, n; END IF;
    END LOOP;
END $$;
DROP INDEX CONCURRENTLY IF EXISTS audit_log_at_idx;

-- P4 设备库默认排序（录入时间倒序，再按 id 倒序）
CREATE INDEX CONCURRENTLY IF NOT EXISTS device_asset_created_idx ON device_asset (created_at DESC, id DESC);

-- 收尾：本文件建的索引都必须是 VALID（不替代旧索引的那几个若留下 INVALID，IF NOT EXISTS 会一直跳过而不报错）
DO $$
DECLARE bad text;
BEGIN
    SELECT string_agg(c.relname, ', ') INTO bad FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
    WHERE NOT i.indisvalid AND c.relnamespace = 'public'::regnamespace AND c.relname = ANY (ARRAY[
        'alarm_station_start_id_idx', 'alarm_active_station_start_idx', 'alarm_unacked_station_start_idx', 'alarm_start_id_idx',
        'audit_log_at_id_idx', 'audit_log_station_at_idx', 'audit_log_actor_at_idx', 'device_asset_created_idx']);
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION '99t: 以下索引是 INVALID：%（先 DROP INDEX CONCURRENTLY 再重跑本文件）', bad;
    END IF;
END $$;
