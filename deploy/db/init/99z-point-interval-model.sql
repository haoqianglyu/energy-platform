-- 11-17 小修（幂等；新数据卷由 initdb 执行，已有数据卷由 scripts/migrate.sh 补跑）：
-- ① 平台配入设备的测点预期周期由 api 按点表写（siteconf.sync_point_intervals），只放开这一列；
--    已有测点的回填：部署后跑一次 `python -m newco.siteconf sync-intervals`（幂等）。
-- ② 平台配入（managed_by = db）的设备：型号文字为空时按 model_id 回填（台账 / 看板「型号」读 device.model）。
GRANT UPDATE (expected_interval_s) ON point TO newco_api;

UPDATE device d SET model = m.model_no
FROM device_model m
WHERE m.id = d.model_id AND d.managed_by = 'db' AND coalesce(d.model, '') = '';
