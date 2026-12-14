-- 管理平台改项目地址（开关 ADMIN_STATION_ADDRESS_EDIT）：api 写 station.address / city_code（newco/api_admin.project_address）。
-- 只放开这两列，客户（tenant）的地址不放开。幂等。排在 99zz 之后（migrate.sh 按 LC_ALL=C 字节序：'99zz-' < '99zza'）。
GRANT UPDATE (address, city_code) ON station TO newco_api;
