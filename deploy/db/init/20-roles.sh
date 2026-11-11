#!/bin/bash
# 业务账号都不是表的 owner（方案 4.3）：ingest 只能读写，api 只读。
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v ingest_pw="$INGEST_DB_PASSWORD" -v api_pw="$API_DB_PASSWORD" <<'SQL'
CREATE ROLE newco_ingest LOGIN PASSWORD :'ingest_pw';
CREATE ROLE newco_api    LOGIN PASSWORD :'api_pw';
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO newco_ingest, newco_api;
-- ingest：读组织/设备（核对网关、找设备），写测点登记、时序、去重表
GRANT SELECT ON tenant, station, gateway, device TO newco_ingest;
GRANT SELECT, INSERT ON point, telemetry, ingest_batch TO newco_ingest;
GRANT USAGE ON SEQUENCE point_id_seq TO newco_ingest;
-- api：只读（用户表暂不开放给 api，鉴权做的时候再授权）
GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api;
SQL
