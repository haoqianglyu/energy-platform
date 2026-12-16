#!/bin/sh
# 刻度云演示站一键重置（12-05 老板会）：删掉现场演示建出来的全部东西，恢复到「什么都没有」的初始状态。
#   删：演示项目（站 / 组织 / 客户租户 / 服务期）、两张登记单、现场新建的水泵型号（MD520-4T7.5B）、虚拟网关登记和凭据、
#       配置版本 / 下发记录、演示设备和测点、时序数据、诊断结果、告警（含时间线 / 通知）、AI 巡检结果、现场登记的客户设备；
#       服务器上虚拟网关的开通包和状态（/opt/newco-demo/live/etc、state），模拟器故障开关清零。
#   不删：备用站「演示工厂 B」、演示服务商和账号、准备好的品牌 / 型号、审计日志（只追加）。
#   删完重跑 demo.py prep：设备库里重新放好演示服务商的 6 台设备（网关、空压机、电表、8CH、2 个压变）。
# 用法：sh reset.sh            （先列出要删的，再问一次）
#       sh reset.sh --yes      （不问）
#       sh reset.sh --dry      （试跑：库里照删一遍再整体回滚，只看会不会报错 / 删多少）
# 需要：本机能 ssh keduyun-prod；python3。
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SSH=keduyun-prod
PROJECT="恒拓精密 1 号空压站"
DUP_PROJECT="恒拓空压站节能改造"
PUMP_MODEL="MD520-4T7.5B"
SN_LIKE="%-A-000%"            # 演示站 A 的设备库 SN（VGW-A-0001 …）和现场登记的水泵 SN
PUMP_SN="${PUMP_MODEL}-LIVE-0001"

psql() { ssh "$SSH" "cd /opt/newco && docker compose exec -T db psql -U postgres -d newco -v ON_ERROR_STOP=1 -qAt -F ' | '"; }

echo "== 将要删除："
psql <<SQL
SELECT 'station', s.id, s.code, s.tenant_id FROM station s WHERE s.name = '$PROJECT';
SELECT 'application', p.id, p.project_name, p.status FROM project_application p WHERE p.project_name IN ('$PROJECT', '$DUP_PROJECT');
SELECT 'gateway', g.id, g.name FROM gateway g JOIN station s ON s.id = g.station_id WHERE s.name = '$PROJECT';
SELECT 'model', m.id, m.model_no FROM device_model m WHERE m.model_no = '$PUMP_MODEL';
SELECT 'asset', a.id, a.sn, a.status FROM device_asset a WHERE a.sn LIKE '$SN_LIKE' OR a.sn = '$PUMP_SN';
SQL
LIVE_CODE=$(echo "SELECT code FROM station WHERE name = '$PROJECT';" | psql | head -1)
DRY=
case "${1:-}" in
  --yes) ;;
  --dry) DRY=1; RESET_END=ROLLBACK; echo "== 试跑：库操作全部回滚，不动服务器上的网关、不跑 prep" ;;
  *) printf "确认重置演示站？(输入 yes) "; read -r ans; [ "$ans" = yes ] || { echo "已取消"; exit 1; } ;;
esac

if [ -z "$DRY" ]; then
echo "== 停虚拟网关、清开通包和状态"
ssh "$SSH" 'cd /opt/newco-demo && docker compose stop demo-gw >/dev/null 2>&1 || true; docker compose rm -f demo-gw >/dev/null 2>&1 || true;
  rm -rf live/etc live/state; install -d -o 10001 -g 10001 live/etc live/state live/sim;
  docker compose exec -T demo-sim python -m newco.sim_demo fault clear >/dev/null 2>&1 || true'
fi

echo "== 删库里的演示数据"
# 先把要删的 id 取成常量数组（psql \gset），后面的 DELETE 都按常量走索引：用子查询时规划器会对 telemetry / ingest_batch 全表扫，
# 而第二个事务关守卫触发器期间这 4 张表的写入会被挡住，必须快。第一个事务删大表（不碰守卫），第二个事务删其余并临时关守卫。
psql <<SQL
-- since：演示站建站时间往前 1 小时。telemetry 的老分块是压缩的，删除不带时间条件会把全部压缩分块过一遍（几分钟），带上只扫新分块
SELECT coalesce(min(created_at), now()) - interval '1 hour' AS since FROM station WHERE name = '$PROJECT' \\gset
SELECT coalesce(array_agg(id), '{}') AS st, coalesce(array_agg(DISTINCT tenant_id), '{}') AS tn,
       coalesce(array_agg(org_unit_id) FILTER (WHERE org_unit_id IS NOT NULL), '{}') AS ou
  FROM station WHERE name = '$PROJECT' \\gset
SELECT coalesce(array_agg(id), '{}') AS gw FROM gateway WHERE station_id = ANY(:'st'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS dev FROM device WHERE station_id = ANY(:'st'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS pt FROM point WHERE device_id = ANY(:'dev'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS asset FROM device_asset WHERE sn LIKE '$SN_LIKE' OR sn = '$PUMP_SN'
  OR device_id = ANY(:'dev'::bigint[]) OR gateway_id = ANY(:'gw'::text[]) OR station_id = ANY(:'st'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS mdl FROM device_model WHERE model_no = '$PUMP_MODEL' \\gset
-- 只删「只属于演示站」的租户（审批时新建的 t-xxxxxxxx）
SELECT coalesce(array_agg(t), '{}') AS rtn FROM unnest(:'tn'::text[]) t
  WHERE NOT EXISTS (SELECT 1 FROM station s2 WHERE s2.tenant_id = t AND NOT (s2.id = ANY(:'st'::bigint[]))) \\gset
\\echo station=:st gateway=:gw devices=:dev assets=:asset model=:mdl tenant=:rtn
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '90s';
DELETE FROM telemetry WHERE point_id = ANY(:'pt'::bigint[]) AND time > :'since'::timestamptz;
DELETE FROM ingest_batch WHERE gateway_id = ANY(:'gw'::text[]) AND ts_recv > :'since'::timestamptz;
DELETE FROM ingest_reject WHERE gateway_id = ANY(:'gw'::text[]);
${RESET_END:-COMMIT};
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '20s';
-- 只追加 / 不可删的守卫触发器：本事务内临时关掉（事务回滚则一并恢复）
ALTER TABLE device_asset_event DISABLE TRIGGER device_asset_event_guard;
ALTER TABLE gateway_credential DISABLE TRIGGER gateway_credential_guard;
ALTER TABLE gateway_config DISABLE TRIGGER gateway_config_guard;
ALTER TABLE model_profile DISABLE TRIGGER model_profile_guard;
ALTER TABLE device_asset DISABLE TRIGGER device_asset_guard;
-- 告警 / 诊断 / 巡检结果放在这个事务里删：两个事务之间诊断线程可能又写进新行
DELETE FROM alarm WHERE station_id = ANY(:'st'::bigint[]);          -- alarm_event / notification / notify_task 级联
DELETE FROM notify_task WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM notification WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM maintenance_window WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM agent_insight WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM diag_hourly WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM diag_result WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM user_scopes WHERE station_id = ANY(:'st'::bigint[]) OR tenant_id = ANY(:'rtn'::text[]);
UPDATE gateway SET desired_config_id = NULL, asset_id = NULL WHERE id = ANY(:'gw'::text[]);
UPDATE device SET measures_device_id = NULL, asset_id = NULL WHERE id = ANY(:'dev'::bigint[]);
DELETE FROM device_asset_event WHERE asset_id = ANY(:'asset'::bigint[]);
DELETE FROM device_asset WHERE id = ANY(:'asset'::bigint[]);
DELETE FROM point WHERE id = ANY(:'pt'::bigint[]);
DELETE FROM device WHERE id = ANY(:'dev'::bigint[]);
SELECT set_config('reset.gw', :'gw', true) \\gset
-- 网关远程升级（99zzi）：表存在才删
DO \$\$ BEGIN
  IF to_regclass('gateway_rollout_target') IS NOT NULL THEN
    DELETE FROM gateway_rollout_target WHERE gateway_id = ANY(current_setting('reset.gw')::text[]);
    DELETE FROM gateway_ota_state WHERE gateway_id = ANY(current_setting('reset.gw')::text[]);
  END IF;
END \$\$;
DELETE FROM gateway_config_push WHERE gateway_id = ANY(:'gw'::text[]);
DELETE FROM gateway_config_state WHERE gateway_id = ANY(:'gw'::text[]);
DELETE FROM gateway_config WHERE gateway_id = ANY(:'gw'::text[]);
DELETE FROM gateway_bus WHERE gateway_id = ANY(:'gw'::text[]);
DELETE FROM gateway_credential WHERE gateway_id = ANY(:'gw'::text[]);
DELETE FROM gateway WHERE id = ANY(:'gw'::text[]);
DELETE FROM project_application WHERE project_name IN ('$PROJECT', '$DUP_PROJECT');
DELETE FROM station_license WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM admin_daily_snapshot WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM alarm_rule_override WHERE station_id = ANY(:'st'::bigint[]);
-- 孪生图（PR-3 99zn 迁移，PR-4 接口上线后才会有行）：先删每站一行，再临时关版本表的只增不改触发器删版本。
-- 表还没建（99zn 没部署）时跳过；psql 变量进不了 DO 块，用 set_config 传站 id
SELECT set_config('reset.st', :'st', true);
DO \$\$ BEGIN
  IF to_regclass('twin_layout_version') IS NOT NULL THEN
    DELETE FROM twin_layout WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    ALTER TABLE twin_layout_version DISABLE TRIGGER twin_layout_version_guard;
    DELETE FROM twin_layout_version WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    ALTER TABLE twin_layout_version ENABLE TRIGGER twin_layout_version_guard;
  END IF;
  -- 规则（自动化 A 期 99zzd）：先删引用版本的几张表，规则行和版本行互相引用，删版本前先把规则退成没发布过（关着触发器）
  IF to_regclass('auto_rule') IS NOT NULL THEN
    DELETE FROM auto_job WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    DELETE FROM auto_rule_run WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    DELETE FROM auto_rule_state WHERE rule_id IN (SELECT id FROM auto_rule WHERE station_id = ANY(current_setting('reset.st')::bigint[]));
    ALTER TABLE auto_rule DISABLE TRIGGER auto_rule_lifecycle;
    ALTER TABLE auto_rule_version DISABLE TRIGGER auto_rule_version_guard;
    UPDATE auto_rule SET status = 'draft', published_id = NULL, draft = '{}', draft_base_id = NULL, disabled_reason = NULL, disabled_by = NULL, disabled_at = NULL
      WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    DELETE FROM auto_rule_version WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
    ALTER TABLE auto_rule_version ENABLE TRIGGER auto_rule_version_guard;
    ALTER TABLE auto_rule ENABLE TRIGGER auto_rule_lifecycle;
    DELETE FROM auto_rule WHERE station_id = ANY(current_setting('reset.st')::bigint[]);
  END IF;
END \$\$;
DELETE FROM station WHERE id = ANY(:'st'::bigint[]);
DELETE FROM org_unit WHERE id = ANY(:'ou'::bigint[]) OR tenant_id = ANY(:'rtn'::text[]);
DELETE FROM tenant WHERE id = ANY(:'rtn'::text[]);
DELETE FROM model_profile WHERE model_id = ANY(:'mdl'::bigint[]);
DELETE FROM model_variant WHERE model_id = ANY(:'mdl'::bigint[]);
DELETE FROM device_model WHERE id = ANY(:'mdl'::bigint[]);
ALTER TABLE device_asset_event ENABLE TRIGGER device_asset_event_guard;
ALTER TABLE gateway_credential ENABLE TRIGGER gateway_credential_guard;
ALTER TABLE gateway_config ENABLE TRIGGER gateway_config_guard;
ALTER TABLE model_profile ENABLE TRIGGER model_profile_guard;
ALTER TABLE device_asset ENABLE TRIGGER device_asset_guard;
${RESET_END:-COMMIT};
SQL

[ -n "$DRY" ] && { echo "试跑结束（已回滚）"; exit 0; }
echo "== 重写 MQTT 网关账号文件（删掉的网关账号随之失效）、清孪生图"
ssh "$SSH" 'cd /opt/newco && docker compose exec -T api python -m newco.mqttauth render >/dev/null;
  docker exec -u 0 newco-api-1 sh -c "for f in /app/config/twin/t-*/*.json; do grep -q \"恒拓精密\" \"\$f\" 2>/dev/null && rm -f \"\$f\"; done; true"'
# 「收尾」给演示站打开了 AI 界面：去掉 config-local/ai-sites.yaml 里那一条（旧做法改的 api 容器 agent.yaml 副本也顺手清掉）
[ -n "$LIVE_CODE" ] && ssh "$SSH" "f=/opt/newco/config-local/ai-sites.yaml; [ -f \$f ] && sed -i '/site: $LIVE_CODE[,}]/d' \$f;
  docker exec -u 0 newco-api-1 sed -i 's/, $LIVE_CODE//' /app/config/agent.yaml" || true

echo "== 重新放好设备库里的演示设备"
python3 "$HERE/demo.py" prep | tail -3
echo "重置完成。可以用 python3 $HERE/demo.py status 确认（应显示「还没有这个站」）。"
