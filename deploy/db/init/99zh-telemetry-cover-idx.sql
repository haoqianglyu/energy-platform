-- /api/runs 近 24 小时超时（12-09 线上诊断）：给 telemetry 加一个「带值」的索引，按测点取一段原始数据时不再回表。可重复执行。
--
-- 为什么慢：数据块（chunk）按北京时间 08:00 切，重排任务（99i 的 newco_reorder_recent，00:30）只排已封口的块，
--   所以近 24 小时的数据总落在没排过的块上；各测点一秒一拍交错写入，一个测点每行各占一个数据页——
--   24 小时 8.6 万行要读 8.7 万个页（约 680 MB），冷的时候 25–27 秒，超过接口 20 秒的上限。
-- 为什么这样修：查询只用 point_id / time / value / quality 四列，都放进索引后走 Index Only Scan，
--   一个测点 24 小时只读约 600 个索引页；还没被自动清理标成「全部可见」的尾巴（线上约一成，是最近写入的）仍要回表。
--   不改任何口径，结果和原来逐位一致。
-- 旧索引 telemetry_point_time_idx 留着：重排任务和重排策略按名字用它。要不要删（省回空间）另行评估。
--
-- 锁和耗时：transaction_per_chunk = 一个块一个事务，建哪块锁哪块（挡这块的写入，不挡读），不长时间锁整张表。
--   只在未压缩的块上建（线上 4–5 块，每块约 1330 万行，本机同量数据 3 秒，线上估 1–2 分钟一块）；
--   已封口的块没人写，无影响；当前块在建的时候入库会排队，所以放在当前块刚开不久（北京时间 08:00 之后）执行最省事。
-- 空间：每个未压缩块多约 500–650 MB；块压缩后这部分随之释放。
-- 回滚：SET lock_timeout = '5s'; DROP INDEX telemetry_point_time_cover_idx;（要短暂锁父表和每个块；拿不到锁就过几秒重来，
--   别不设超时干等——排在长查询后面时会挡住入库。删掉后查询自动回到旧索引）
-- 中途失败（例如拿锁超时）会留下 INVALID 的父索引（TimescaleDB 逐块建时先标 INVALID、全部建完才标 VALID）：
--   本文件开头发现 INVALID 就先删掉再重建，所以 scripts/migrate.sh 拿锁超时后的自动重试能接着跑，不用人工 DROP。
-- 本文件不能放在事务里跑（transaction_per_chunk 的要求）；scripts/migrate.sh 和 initdb 都是逐条执行，满足。
-- 拿锁最多等 5 秒（本会话有效，文件跑完即恢复）：建当前块要等正在进行的写入提交，排队时会挡住后面的写入，
--   所以宁可超时（55P03，migrate.sh 按 2/4/8/15 秒重试）也不无限排队。
SET lock_timeout = '5s';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
               WHERE c.relname = 'telemetry_point_time_cover_idx' AND c.relnamespace = 'public'::regnamespace
                 AND NOT i.indisvalid) THEN
        RAISE NOTICE '99zh: 上次建到一半的 telemetry_point_time_cover_idx 是 INVALID，先删掉再重建';
        DROP INDEX telemetry_point_time_cover_idx;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS telemetry_point_time_cover_idx ON telemetry (point_id, time DESC) INCLUDE (value, quality)
    WITH (timescaledb.transaction_per_chunk);

-- 收尾：索引必须存在且 VALID
DO $$
DECLARE ok boolean;
BEGIN
    SELECT i.indisvalid INTO ok FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
    WHERE c.relname = 'telemetry_point_time_cover_idx' AND c.relnamespace = 'public'::regnamespace;
    IF ok IS NULL THEN RAISE EXCEPTION '99zh: 索引 telemetry_point_time_cover_idx 不存在'; END IF;
    IF NOT ok THEN
        RAISE EXCEPTION '99zh: 索引 telemetry_point_time_cover_idx 是 INVALID（建到一半失败）；重跑本文件即可（开头会先删掉它）';
    END IF;
END $$;
