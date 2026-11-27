-- 二期第 17 段 PR-A：alarm 上的两个部分索引（第 16 段核对第 8 条；方案 s17-design.md §2.6）。可重复执行。
-- CONCURRENTLY 不阻塞告警写入（本文件不在事务里）。文件名 99ze- < 99zf-，排在现有全部迁移之后（字节序，任何 locale 下都成立）。
-- 若 CONCURRENTLY 中途失败会留下 INVALID 索引，IF NOT EXISTS 不会重建：先 DROP INDEX CONCURRENTLY 该索引再重跑本文件。
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_prev_idx ON alarm (prev_alarm_id) WHERE prev_alarm_id IS NOT NULL;   -- 详情的 next 查询、删告警时外键置空
CREATE INDEX CONCURRENTLY IF NOT EXISTS alarm_assignee_idx ON alarm (assignee_id, started_at DESC) WHERE assignee_id IS NOT NULL;   -- 「我负责的」筛选

-- 收尾：本文件建的索引都必须存在且 VALID（照 99zd：不自动重建，报错让人看一眼再处理）
DO $$
DECLARE n text; ok boolean;
BEGIN
    FOREACH n IN ARRAY ARRAY['alarm_prev_idx', 'alarm_assignee_idx'] LOOP
        SELECT i.indisvalid INTO ok FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE c.relname = n AND c.relnamespace = 'public'::regnamespace;
        IF ok IS NULL THEN RAISE EXCEPTION '99zf: 索引 % 不存在', n; END IF;
        IF NOT ok THEN RAISE EXCEPTION '99zf: 索引 % 是 INVALID（CONCURRENTLY 中途失败）；先 DROP INDEX CONCURRENTLY % 再重跑本文件', n, n; END IF;
    END LOOP;
END $$;
