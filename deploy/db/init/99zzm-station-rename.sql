-- 管理平台改项目名称（开关 ADMIN_STATION_ADDRESS_EDIT，和改地址同一个）：api 写 station.name，以及登记时按项目名建的同名组织节点
-- org_unit.name（newco/api_admin.project_name）。只放开这两列。幂等，只改权限、不动数据。
-- 回滚：deploy/db/rollback/99zzm-station-rename.sql。
GRANT UPDATE (name) ON station TO newco_api;
GRANT UPDATE (name) ON org_unit TO newco_api;
