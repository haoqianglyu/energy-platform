-- 网关状态 / 设备库 / 概览里的「最近上报」是关联子查询 max(ts_recv) FROM ingest_batch WHERE gateway_id = g.id AND ts_recv > now()-30d。
-- 网关只有个位数时 ANALYZE 估 gateway_id 的 n_distinct 很小（生产 5），规划器认为每个网关占 1/5 的行，选了 ingest_batch_recv_idx（按时间）
-- 再逐行过滤 gateway_id；新登记、还没上报过的网关要把 30 天的批次全扫一遍（生产 600 万行，单网关 12–75 s，页面卡死）。
-- 固定 n_distinct = 500 后规划器改走 ingest_batch_gateway_recv_idx（gateway_id, ts_recv DESC），整条查询约 2 ms（生产只读事务里实测后回滚）。
-- 只改列统计，不改数据；SHARE UPDATE EXCLUSIVE 锁，不阻塞写入。可重复执行。文件名 99zf- < 99zg-（字节序）。
ALTER TABLE ingest_batch ALTER COLUMN gateway_id SET (n_distinct = 500);
ANALYZE ingest_batch (gateway_id);
