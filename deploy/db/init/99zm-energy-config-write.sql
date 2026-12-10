-- P1-13b 用电分类写接口要的库权限（只授权，不改表结构、不动数据）。整文件一个事务，可重复执行（GRANT 重复执行不变）。
-- newco_api（只给写接口实际用到的，按列授权）：
--   energy_category：只改 name / std_code / sort / status / updated_at（平台管理员改字典、停用；不建不删：大类清单定死，停用用 status）
--   energy_subitem ：建、改 name / std_code、删（删只给项目自建且没被电表引用的，接口里判；平台预置细分接口里不删）
--   station_area   ：建、改 parent_id / name / kind、删（有下级或有设备挂着的接口里 409）
--   energy_meter   ：建、改，都不含 parent_meter_id（决策 #10：接口不写上级电表）；不给 DELETE（取消配置用 UPDATE，
--                    免得 99zl 级联重跑时回填把删掉的行补回来）
--   device         ：只加 area_id、measures_device_id 两列的 UPDATE
--   序列：energy_subitem_id_seq、station_area_id_seq
-- 锁：GRANT 只改目录里的权限，对这几张表拿的锁很短；SET LOCAL lock_timeout = '5s'，拿不到锁放弃，migrate.sh 按 55P03 重试。
--
-- 回滚（不放在 deploy/db/init/ 里；先按 DEPLOYED 回退代码，再用 psql -v ON_ERROR_STOP=1 执行。不删数据：13b 写进去的配置留在 99zl 的表里）：
--   BEGIN;
--   SET LOCAL lock_timeout = '5s';
--   REVOKE INSERT, UPDATE, DELETE ON energy_category, energy_subitem, station_area, energy_meter FROM newco_api;
--   REVOKE UPDATE (area_id, measures_device_id) ON device FROM newco_api;
--   REVOKE USAGE ON SEQUENCE energy_subitem_id_seq, station_area_id_seq FROM newco_api;
--   DELETE FROM schema_migrations WHERE filename = '99zm-energy-config-write.sql';
--   COMMIT;
BEGIN;
SET LOCAL lock_timeout = '5s';

GRANT UPDATE (name, std_code, sort, status, updated_at) ON energy_category TO newco_api;
GRANT INSERT (category_code, station_id, name, std_code), UPDATE (name, std_code), DELETE ON energy_subitem TO newco_api;
GRANT INSERT (station_id, parent_id, name, kind), UPDATE (parent_id, name, kind), DELETE ON station_area TO newco_api;
GRANT INSERT (device_id, station_id, is_total, category_code, subitem_id, max_kw, updated_by, updated_at),
      UPDATE (is_total, category_code, subitem_id, max_kw, updated_by, updated_at) ON energy_meter TO newco_api;
GRANT UPDATE (area_id, measures_device_id) ON device TO newco_api;
GRANT USAGE ON SEQUENCE energy_subitem_id_seq, station_area_id_seq TO newco_api;
COMMIT;
