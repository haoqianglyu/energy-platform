-- 2026-11-22 实验台切真机（PR「实验台切真实 485 设备」）。幂等；新数据卷由 initdb 执行，已有数据卷由 scripts/migrate.sh 补跑。
-- 现场：只装了 PT-1，接 8CH CH1，位于调压阀后（出口压力 p_outlet）；CH2（PT-2，以后装三通测罐压 p_tank）未接线，网关不读不报。
-- UC100 只配了 Modbus 通道 1/2（湿度、温度），没配大气压通道；
-- 小米插座 plug-c1 负责人决定暂不接入（不读不控）。这些测点改回「未接入」（pending）：不参与测点超时 / LoRa 离线判断，
-- 以后真有数据进来时 ingest 会自动改成 active。
BEGIN;
SET LOCAL lock_timeout = '5s';

-- 测点显示名
UPDATE point p SET name = m.name
FROM device d, station s, (VALUES
  ('ai8-lab', 'p_outlet',  '出口压力（CH1 · PT-1，调压阀后）'),
  ('ai8-lab', 'p_tank',    '储气罐压力（CH2 · PT-2，未接，待装三通）'),
  ('uc100-1', 'p_atm_kpa', '大气压（#2 变送器，UC100 未配通道）'),
  ('plug-c1', 'power_on',  '插座通电（暂不接入）')
) AS m(dev, key, name)
WHERE p.device_id = d.id AND d.station_id = s.id AND s.code = 'st-lab-01' AND d.code = m.dev AND p.key = m.key
  AND p.name IS DISTINCT FROM m.name;

-- 接入状态：未接线 / 不上报的测点改回 pending（只改一次：已经 pending 的不动；有数据后 ingest 会改回 active）
UPDATE point p SET status = 'pending'
FROM device d, station s, (VALUES
  ('ai8-lab', 'p_tank'), ('uc100-1', 'p_atm_kpa'), ('plug-c1', 'power_on')
) AS m(dev, key)
WHERE p.device_id = d.id AND d.station_id = s.id AND s.code = 'st-lab-01' AND d.code = m.dev AND p.key = m.key
  AND p.status = 'active'
  AND NOT EXISTS (SELECT 1 FROM telemetry t WHERE t.point_id = p.id AND t.time > now() - interval '10 minutes');

-- 变送器 ↔ 通道：PT-1 = CH1 = p_outlet（调压阀后），PT-2 = CH2 = p_tank（未接）
UPDATE device d SET name = m.name, rated = d.rated || m.rated::jsonb
FROM station s, (VALUES
  ('pt-1', '压力变送器 #1（调压阀后出口）', '{"channel":1,"point":"p_outlet"}'),
  ('pt-2', '压力变送器 #2（储气罐，未接，待装三通）', '{"channel":2,"point":"p_tank","wired":false}')
) AS m(code, name, rated)
WHERE d.station_id = s.id AND s.code = 'st-lab-01' AND d.code = m.code
  AND (d.name IS DISTINCT FROM m.name OR NOT d.rated @> m.rated::jsonb);

COMMIT;
