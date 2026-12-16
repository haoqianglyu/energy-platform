#!/bin/sh
# 删掉备用站「演示工厂 B」（st-543724ea / 租户 t-16271596）：12-11 起由 C 站「华晟机械 1 号空压站」替代。照 reset.sh 的删库做法。
#   1. 先只读导出要删的全部行到服务器 /opt/newco-backup/demo-b-<时间>/（每张表一个 CSV；遥测 / 上报批次只记条数和起止时间）；
#   2. 停掉并删除 demo-sim-b / demo-gw-b 容器，清 /opt/newco-demo/b/etc、b/state（只在真删时做）；
#   3. 删库：站 / 组织 / 只属于本站的客户租户 / 服务期 / 登记单 / 网关（凭据、配置版本、下发记录、总线）/ 设备 / 测点 / 遥测 /
#      告警（时间线、通知）/ 诊断 / AI 巡检结果 / 孪生图 / 本站设备库资产（-B- 那 6 台 + 现场登记的水泵）；
#   4. 重写 MQTT 网关账号文件（B 网关账号随之失效），从 config-local/ai-sites.yaml 去掉 B 的条目。
#   不删：演示服务商 demo-hz 和账号、品牌 / 型号、审计日志（只追加）、llm_call（大模型调用日志）。
#   客户租户下如果有登录账号就不删租户（会报错整体回滚，先人工看）。
# 用法：sh delete-b.sh --dry   试跑：导出 + 库里照删一遍再整体回滚，打印删前 / 删后条数，不动容器
#       sh delete-b.sh         导出 → 列出要删的 → 问一次 → 删
#       sh delete-b.sh --yes   不问
# 遥测删不动时：KEEP_TELEMETRY=1 sh delete-b.sh --yes
# 本地演练：DEMO_SQL_LOCAL=1 STATION=<本地站码> NAME=<站名> SITE_DIR=c SN_LIKE='%-C-000%' sh delete-b.sh --dry
#   （本机 psql 连 127.0.0.1:55432，导出写到本机 BACKUP 目录，跳过一切服务器操作）
set -eu
SSH=keduyun-prod
STATION=${STATION:-st-543724ea}
NAME=${NAME:-演示工厂 B 空压站}
SITE_DIR=${SITE_DIR:-b}
SN_LIKE=${SN_LIKE:-%-B-000%}        # B 的设备库 SN（VGW-B-0001 …）和现场登记的水泵 SN（MD500-4T7.5B-B-0001）；只认演示服务商名下的
LOCAL=${DEMO_SQL_LOCAL:-}
STAMP=$(date +%Y%m%d-%H%M%S)
# q：在库所在的机器上跑 psql（SQL 从标准输入或 -c 来）。本地演练 = 本机 psql；否则 = 服务器上 db 容器里的 psql
if [ -n "$LOCAL" ]; then
  BACKUP=${BACKUP:-${TMPDIR:-/tmp}/backup-demo-$SITE_DIR-$STAMP}
  Q='q() { command psql -h 127.0.0.1 -p 55432 -U postgres -d newco -v ON_ERROR_STOP=1 -qAt -F " | " "$@"; }'
  on_host() { sh; }                                   # 标准输入里的脚本在「库所在的机器」上跑
  remote() { echo "（本地演练，跳过服务器操作）"; }
else
  BACKUP=${BACKUP:-/opt/newco-backup/demo-$SITE_DIR-$STAMP}
  Q='q() { (cd /opt/newco && docker compose exec -T db psql -U postgres -d newco -v ON_ERROR_STOP=1 -qAt -F " | " "$@"); }'
  on_host() { ssh "$SSH" sh; }
  remote() { ssh "$SSH" "$1"; }
fi
psql() { { echo "$Q"; echo "q <<'__SQL__'"; cat; echo "__SQL__"; } | on_host; }

DRY=
case "${1:-}" in
  --dry) DRY=1 ;;
  --yes|"") ;;
  *) echo "用法：sh $0 [--dry|--yes]"; exit 2 ;;
esac

# 要删的范围（子查询，导出和删前核对共用；删除时再取成常量数组）
S="(SELECT id FROM station WHERE code = '$STATION')"
T="(SELECT tenant_id FROM station WHERE code = '$STATION')"
G="(SELECT id FROM gateway WHERE station_id IN $S)"
D="(SELECT id FROM device WHERE station_id IN $S)"
P="(SELECT id FROM point WHERE device_id IN $D)"
A="(SELECT id FROM device_asset WHERE station_id IN $S OR device_id IN $D OR gateway_id IN $G OR (sn LIKE '$SN_LIKE' AND agent_id = (SELECT id FROM agent WHERE code = 'demo-hz')))"   # 一行（下面按行拼导出）
AL="(SELECT id FROM alarm WHERE station_id IN $S)"
SINCE="(SELECT created_at - interval '1 hour' FROM station WHERE code = '$STATION')"

echo "== 核对站：$STATION"
got=$(echo "SELECT name || ' / ' || tenant_id FROM station WHERE code = '$STATION';" | psql)
[ -n "$got" ] || { echo "没有站 $STATION（已经删过？）"; exit 1; }
echo "   $got"
case "$got" in "$NAME / "*) ;; *) echo "站名不是「$NAME」，不删"; exit 1 ;; esac
[ "$(echo "SELECT count(*) FROM station WHERE tenant_id IN $T AND code <> '$STATION';" | psql)" = 0 ] \
  || echo "   注意：租户下还有别的站，租户 / 组织不删，只删本站"

# ---------------------------------------------------------------- 1. 只读导出
echo "== 导出到 $BACKUP"
EXPORTS="
station|SELECT * FROM station WHERE id IN $S
tenant|SELECT * FROM tenant WHERE id IN $T
org_unit|SELECT * FROM org_unit WHERE tenant_id IN $T
users_in_tenant|SELECT id, tenant_id, login, display_name, status, created_at FROM users WHERE tenant_id IN $T
user_scopes|SELECT * FROM user_scopes WHERE station_id IN $S OR tenant_id IN $T
project_application|SELECT * FROM project_application WHERE station_id IN $S OR project_name = '$NAME'
station_license|SELECT * FROM station_license WHERE station_id IN $S
gateway|SELECT * FROM gateway WHERE id IN $G
gateway_credential|SELECT id, gateway_id, issued_by, issued_at, revoked_at, revoked_by FROM gateway_credential WHERE gateway_id IN $G
gateway_token|SELECT token_id, gateway_id, tenant_id, station_id, created_at, revoked_at, last_used_at, last_ip, note FROM gateway_token WHERE gateway_id IN $G OR station_id IN $S
gateway_bus|SELECT * FROM gateway_bus WHERE gateway_id IN $G
gateway_config|SELECT * FROM gateway_config WHERE gateway_id IN $G
gateway_rollout_target|SELECT id, rollout_id, gateway_id, stage, status, from_version, to_version, reason, finished_at FROM gateway_rollout_target WHERE gateway_id IN $G
gateway_config_push|SELECT * FROM gateway_config_push WHERE gateway_id IN $G
gateway_config_state|SELECT * FROM gateway_config_state WHERE gateway_id IN $G
gateway_seen_ip|SELECT * FROM gateway_seen_ip WHERE gateway_id IN $G
device|SELECT * FROM device WHERE id IN $D
point|SELECT * FROM point WHERE id IN $P
device_asset|SELECT * FROM device_asset WHERE id IN $A
device_asset_event|SELECT * FROM device_asset_event WHERE asset_id IN $A
alarm|SELECT * FROM alarm WHERE id IN $AL
alarm_event|SELECT * FROM alarm_event WHERE alarm_id IN $AL
notification|SELECT * FROM notification WHERE station_id IN $S OR alarm_id IN $AL
notify_task|SELECT * FROM notify_task WHERE station_id IN $S OR alarm_id IN $AL
maintenance_window|SELECT * FROM maintenance_window WHERE station_id IN $S
alarm_rule_override|SELECT * FROM alarm_rule_override WHERE station_id IN $S
agent_insight|SELECT * FROM agent_insight WHERE station_id IN $S
diag_result|SELECT * FROM diag_result WHERE station_id IN $S
diag_hourly|SELECT * FROM diag_hourly WHERE station_id IN $S
admin_daily_snapshot|SELECT * FROM admin_daily_snapshot WHERE station_id IN $S
energy_meter|SELECT * FROM energy_meter WHERE station_id IN $S
energy_subitem|SELECT * FROM energy_subitem WHERE station_id IN $S
station_area|SELECT * FROM station_area WHERE station_id IN $S
twin_layout|SELECT * FROM twin_layout WHERE station_id IN $S
twin_layout_version|SELECT * FROM twin_layout_version WHERE station_id IN $S
auto_rule|SELECT * FROM auto_rule WHERE station_id IN $S
auto_rule_version|SELECT * FROM auto_rule_version WHERE station_id IN $S
auto_rule_run|SELECT * FROM auto_rule_run WHERE station_id IN $S
auto_calendar_day|SELECT * FROM auto_calendar_day WHERE station_id IN $S
ingest_reject|SELECT * FROM ingest_reject WHERE gateway_id IN $G
ingest_batch_stats|SELECT count(*) AS n, min(ts_recv), max(ts_recv) FROM ingest_batch WHERE gateway_id IN $G AND ts_recv > $SINCE
"
# KEEP_TELEMETRY 时不数遥测（大站数一遍要十几分钟重 IO；12-11 s46）
[ -n "${KEEP_TELEMETRY:-}" ] || EXPORTS="$EXPORTS
telemetry_stats|SELECT count(*) AS n, min(time), max(time), count(DISTINCT point_id) AS points FROM telemetry WHERE point_id IN $P AND time > $SINCE"
# 生成一段 shell（经 ssh 的标准输入送到服务器跑，所以每条 q 都要 </dev/null，不然 docker compose exec 会吃掉后面的脚本）：
# 每张表一条 COPY … TO STDOUT 写成 CSV（只读；孪生图两张表 99zn 没部署时跳过），最后列出文件和行数
{
  echo "$Q"
  echo "set -e; mkdir -p '$BACKUP'; chmod 700 '$BACKUP'; cd '$BACKUP'"
  echo "$EXPORTS" | while IFS='|' read -r name q; do
    [ -n "$name" ] || continue
    q1=$(printf '%s' "$q" | tr '\n' ' ')
    echo "q -c \"SET statement_timeout = '600s'\" -c \"COPY ($q1) TO STDOUT WITH CSV HEADER\" </dev/null > $name.csv 2>$name.err ||
      { grep -q 'does not exist' $name.err && echo '  跳过 $name（表不存在）' || { cat $name.err; exit 1; }; }; rm -f $name.err"
  done
  echo "for f in *.csv; do echo \"  \$f \$((\$(wc -l < \$f) - 1)) 行\"; done; echo '  遥测：'; cat telemetry_stats.csv 2>/dev/null || echo '  （KEEP_TELEMETRY：没数遥测）'"
} | on_host

if [ -z "$DRY" ] && [ "${1:-}" != --yes ]; then
  printf "导出完成。确认删除「%s」（%s）？(输入 yes) " "$NAME" "$STATION"; read -r ans; [ "$ans" = yes ] || { echo "已取消（导出留着）"; exit 1; }
fi

# ---------------------------------------------------------------- 2. 停容器、清网关状态
if [ -z "$DRY" ]; then
  echo "== 停并删除 demo-sim-$SITE_DIR / demo-gw-$SITE_DIR，清 $SITE_DIR/etc、$SITE_DIR/state"
  # compose.yaml 已经换成不带 b 的新版时 compose 认不出这两个服务：再按容器名删一遍（项目名 newco-demo）
  remote "cd /opt/newco-demo && docker compose rm -sf demo-gw-$SITE_DIR demo-sim-$SITE_DIR 2>&1 | tail -2;
    docker rm -f newco-demo-demo-gw-$SITE_DIR-1 newco-demo-demo-sim-$SITE_DIR-1 2>/dev/null; docker ps -a --format '{{.Names}}' | grep -- '-$SITE_DIR-1\$' || echo '  容器已删';
    rm -rf $SITE_DIR/etc $SITE_DIR/state; ls -la $SITE_DIR"
fi

# ---------------------------------------------------------------- 3. 删库
END=COMMIT; [ -n "$DRY" ] && END=ROLLBACK
# 遥测删除报错（老版本 TimescaleDB 不支持改压缩分块）或太慢时：KEEP_TELEMETRY=1 跳过，留下的行没有外键、按保留策略到期自动清
TEL="DELETE FROM telemetry WHERE point_id = ANY(:'pt'::bigint[]) AND time > :'since'::timestamptz;"
[ -n "${KEEP_TELEMETRY:-}" ] && TEL="-- KEEP_TELEMETRY：不删遥测"
TELCOUNT="  || ' telemetry=' || (SELECT count(*) FROM telemetry WHERE point_id = ANY(:'pt'::bigint[]) AND time > :'since'::timestamptz)"
[ -n "${KEEP_TELEMETRY:-}" ] && TELCOUNT="  || ' telemetry=（不数）'"
echo "== 删库（$END）"
COUNT="SELECT 'station=' || (SELECT count(*) FROM station WHERE id = ANY(:'st'::bigint[]))
  || ' gateway=' || (SELECT count(*) FROM gateway WHERE id = ANY(:'gw'::text[]))
  || ' device=' || (SELECT count(*) FROM device WHERE id = ANY(:'dev'::bigint[]))
  || ' point=' || (SELECT count(*) FROM point WHERE id = ANY(:'pt'::bigint[]))
  || ' asset=' || (SELECT count(*) FROM device_asset WHERE id = ANY(:'asset'::bigint[]))
  || ' alarm=' || (SELECT count(*) FROM alarm WHERE station_id = ANY(:'st'::bigint[]))
  || ' application=' || (SELECT count(*) FROM project_application WHERE id = ANY(:'app'::bigint[]))
  || ' gateway_config=' || (SELECT count(*) FROM gateway_config WHERE gateway_id = ANY(:'gw'::text[]))
$TELCOUNT
  || ' tenant=' || (SELECT count(*) FROM tenant WHERE id = ANY(:'rtn'::text[]));"
psql <<SQL
SELECT coalesce(min(created_at), now()) - interval '1 hour' AS since FROM station WHERE code = '$STATION' \\gset
SELECT coalesce(array_agg(id), '{}') AS st, coalesce(array_agg(DISTINCT tenant_id), '{}') AS tn,
       coalesce(array_agg(org_unit_id) FILTER (WHERE org_unit_id IS NOT NULL), '{}') AS ou
  FROM station WHERE code = '$STATION' \\gset
SELECT coalesce(array_agg(id), '{}') AS gw FROM gateway WHERE station_id = ANY(:'st'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS dev FROM device WHERE station_id = ANY(:'st'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS pt FROM point WHERE device_id = ANY(:'dev'::bigint[]) \\gset
SELECT coalesce(array_agg(id), '{}') AS asset FROM device_asset WHERE station_id = ANY(:'st'::bigint[]) OR device_id = ANY(:'dev'::bigint[])
  OR gateway_id = ANY(:'gw'::text[]) OR (sn LIKE '$SN_LIKE' AND agent_id = (SELECT id FROM agent WHERE code = 'demo-hz')) \\gset
SELECT coalesce(array_agg(id), '{}') AS app FROM project_application WHERE station_id = ANY(:'st'::bigint[]) OR project_name = '$NAME' \\gset
-- 只删「只属于本站」的租户（审批时新建的 t-xxxxxxxx）
SELECT coalesce(array_agg(t), '{}') AS rtn FROM unnest(:'tn'::text[]) t
  WHERE NOT EXISTS (SELECT 1 FROM station s2 WHERE s2.tenant_id = t AND NOT (s2.id = ANY(:'st'::bigint[]))) \\gset
\\echo 删前：
$COUNT
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '600s';
-- 大表单独一个事务（不碰守卫触发器）：遥测老分块是压缩的，带时间条件只扫建站以来的分块，可能要几分钟
$TEL
DELETE FROM ingest_batch WHERE gateway_id = ANY(:'gw'::text[]) AND ts_recv > :'since'::timestamptz;
DELETE FROM ingest_reject WHERE gateway_id = ANY(:'gw'::text[]);
$END;
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
-- 只追加 / 不可删的守卫触发器：本事务内临时关掉（事务回滚则一并恢复）
ALTER TABLE device_asset_event DISABLE TRIGGER device_asset_event_guard;
ALTER TABLE gateway_credential DISABLE TRIGGER gateway_credential_guard;
ALTER TABLE gateway_config DISABLE TRIGGER gateway_config_guard;
ALTER TABLE device_asset DISABLE TRIGGER device_asset_guard;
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
UPDATE point SET measures_device_id = NULL WHERE id = ANY(:'pt'::bigint[]);
DELETE FROM device_asset_event WHERE asset_id = ANY(:'asset'::bigint[]);
DELETE FROM device_asset WHERE id = ANY(:'asset'::bigint[]);
DELETE FROM energy_meter WHERE station_id = ANY(:'st'::bigint[]) OR device_id = ANY(:'dev'::bigint[]);
DELETE FROM energy_subitem WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM station_area WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM alarm_rule_override WHERE station_id = ANY(:'st'::bigint[]) OR device_id = ANY(:'dev'::bigint[]);
DELETE FROM point WHERE id = ANY(:'pt'::bigint[]);
DELETE FROM device WHERE id = ANY(:'dev'::bigint[]);
-- gateway_token 只在 98-llm.sql（新建空库时才跑）里，生产库没有这张表：表存在才删（12-11 s46）
SELECT set_config('reset.gw', :'gw', true), set_config('reset.st0', :'st', true) \\gset
DO \$\$ BEGIN
  IF to_regclass('gateway_token') IS NOT NULL THEN
    EXECUTE 'DELETE FROM gateway_token WHERE gateway_id = ANY(\$1::text[]) OR station_id = ANY(\$2::bigint[])'
      USING current_setting('reset.gw')::text[], current_setting('reset.st0')::bigint[];
  END IF;
END \$\$;
DELETE FROM gateway_seen_ip WHERE gateway_id = ANY(:'gw'::text[]);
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
DELETE FROM project_application WHERE id = ANY(:'app'::bigint[]);
DELETE FROM station_license WHERE station_id = ANY(:'st'::bigint[]);
DELETE FROM admin_daily_snapshot WHERE station_id = ANY(:'st'::bigint[]);
-- 孪生图：先删每站一行，再临时关版本表的只增不改触发器删版本；表还没建（99zn 没部署）时跳过
SELECT set_config('reset.st', :'st', true) \\gset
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
DELETE FROM tenant WHERE id = ANY(:'rtn'::text[]);         -- 租户下有登录账号时这里报外键错、整体回滚
ALTER TABLE device_asset_event ENABLE TRIGGER device_asset_event_guard;
ALTER TABLE gateway_credential ENABLE TRIGGER gateway_credential_guard;
ALTER TABLE gateway_config ENABLE TRIGGER gateway_config_guard;
ALTER TABLE device_asset ENABLE TRIGGER device_asset_guard;
\\echo 删后（事务内）：
$COUNT
$END;
\\echo 结束后：
$COUNT
SQL

if [ -n "$DRY" ]; then echo "试跑结束（已回滚；导出在 $BACKUP）"; exit 0; fi

# ---------------------------------------------------------------- 4. 收尾
echo "== 重写 MQTT 网关账号文件、去掉 ai-sites.yaml 里 B 的条目"
remote "cd /opt/newco && docker compose exec -T api python -m newco.mqttauth render >/dev/null;
  f=/opt/newco/config-local/ai-sites.yaml; [ -f \$f ] && sed -i '/site: $STATION[,}]/d' \$f; cat \$f 2>/dev/null || true"
echo "完成。导出在服务器 $BACKUP（要恢复：按 tenant → org_unit → station → gateway → device → point → … 的外键顺序 \\copy 回去）。"
