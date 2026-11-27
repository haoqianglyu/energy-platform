-- 二期第 16 段：告警生命周期的索引（列在 99zc 里加）。可重复执行。
-- CONCURRENTLY 不阻塞告警写入（本文件不在事务里）。文件名 99zc- < 99zd-（任何 locale 下都成立；改名自 99zc1，避免 en_US 下 99zc1 排到 99zc- 前面）。
-- 若 CONCURRENTLY 中途失败会留下 INVALID 索引，IF NOT EXISTS 不会重建：先 DROP INDEX CONCURRENTLY 该索引再重跑本文件。
-- (started_at DESC, id DESC) 已有 99t 的 alarm_start_id_idx，不再建。
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_unclosed_start_idx ON alarm (started_at DESC, id DESC) WHERE closed_at IS NULL;   -- 告警中心默认「未关闭」
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_device_start_idx ON alarm (device_id, started_at DESC) WHERE device_id IS NOT NULL;   -- 按设备看告警
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_archive_idx ON alarm (ended_at) WHERE closed_at IS NULL AND ended_at IS NOT NULL;   -- 归档任务

-- 收尾：本文件建的索引都必须存在且 VALID（照 99t：不自动重建，报错让人看一眼再处理）
DO $$
DECLARE n text; ok boolean;
BEGIN
    FOREACH n IN ARRAY ARRAY['alarm_unclosed_start_idx', 'alarm_device_start_idx', 'alarm_archive_idx'] LOOP
        SELECT i.indisvalid INTO ok FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE c.relname = n AND c.relnamespace = 'public'::regnamespace;
        IF ok IS NULL THEN RAISE EXCEPTION '99zd: 索引 % 不存在', n; END IF;
        IF NOT ok THEN RAISE EXCEPTION '99zd: 索引 % 是 INVALID（CONCURRENTLY 中途失败）；先 DROP INDEX CONCURRENTLY % 再重跑本文件', n, n; END IF;
    END LOOP;
END $$;
