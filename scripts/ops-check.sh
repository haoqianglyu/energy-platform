#!/bin/sh
# 平台自身的定时检查（服务器上 root 跑，systemd 定时器 deploy/ops/newco-ops.timer 每 5 分钟一次）。给我们自己人看，和设备告警无关。
# 查：磁盘、内存、数据库、多久没进数、最近一次备份、容器（在不在跑、有没有反复重启）。
# 结果写 /var/lib/newco-ops/status.json（先写临时文件再改名），api 只读挂这个目录，给管理平台的「系统状态」用。
# 文件和通知里只有固定的检查项名、级别、数字、compose 服务名；不放客户 / 项目 / 网关名称、域名、IP、报错原文。
#
# 级别：ok 正常 / warn 要看一下 / crit 马上处理 / unknown 查不出来（按 warn 算）
#   disk        根分区和 docker 数据分区里用得多的那个：≥ 80% warn，≥ 90% crit；inode ≥ 90% crit
#   memory      可用内存：< 15% warn，< 8% 连续两次 crit
#   db          连不上 crit；连接数 ≥ 上限 80% warn；库大小超过磁盘剩余的一半 crit
#   ingest      在用网关（24 小时前到 10 分钟前之间有过入库的）最近 10 分钟一台都没入库 = crit，一直到重新有入库；
#               只断了一部分不变色，只给台数（单个网关离线归设备告警管）；一台在用的都没有 = 不判
#   backup      距上次成功 > 26 小时或没有记录 warn；> 50 小时，或备份服务是失败状态 crit
#   containers  15 分钟内有容器自动重启过 warn，同一个重启 ≥ 3 次 crit；必需的服务没在跑、不健康，或有容器卡在重启中，连续两次 crit
#
# 通知：OPS_NOTIFY_URL 留空就不发（缺省）。填了的话，级别连续两次检查都变了才发一条，恢复也发一条；没发出去下次再发。
# 配置：/etc/newco-ops.env（OPS_ENV_FILE 可改；里面的通知地址是密钥，文件权限 600）
#   OPS_HOST_ALIAS=platform          # 通知里的主机代号，只收字母数字和 _ -
#   OPS_NOTIFY_URL=                  # POST 地址，空 = 不发
#   OPS_NOTIFY_FORMAT=json           # json = {"text": "…"}；robot = {"msgtype": "text", "text": {"content": "…"}}（企业微信、钉钉群机器人）
#   OPS_SERVICES="db mosquitto ingest api caddy"   # 必需的 compose 服务；开了下发、规则、AI 的机器再加 configd automation agent
#   NEWCO_DIR=/opt/newco
# 用法：
#   sh scripts/ops-check.sh          # 查一次，写结果，需要就通知
#   sh scripts/ops-check.sh --dry    # 只查和打印，不写文件、不通知
set -u
umask 022

ENV_FILE=${OPS_ENV_FILE:-/etc/newco-ops.env}
# shellcheck disable=SC1090
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
NEWCO_DIR=${NEWCO_DIR:-/opt/newco}
STATE_DIR=${OPS_STATE_DIR:-/var/lib/newco-ops}
BACKUP_OK=${OPS_BACKUP_FILE:-/var/lib/newco-backup/last-success}
MEMINFO=${OPS_MEMINFO:-/proc/meminfo}
SERVICES=${OPS_SERVICES:-db mosquitto ingest api caddy}
NOTIFY_URL=${OPS_NOTIFY_URL:-}
FORMAT=${OPS_NOTIFY_FORMAT:-json}
ALIAS=$(printf '%s' "${OPS_HOST_ALIAS:-platform}" | tr -cd 'A-Za-z0-9_-')
DRY=0; [ "${1:-}" = --dry ] && DRY=1
NOW=$(date +%s)

[ "$DRY" = 1 ] || mkdir -p "$STATE_DIR" || exit 1
TMP=$(mktemp -d) || exit 1
trap 'rm -rf "$TMP"' EXIT
# 上一次的状态：state（检查项 级别 连续次数 已确认 已通知）、memo（键 值）、counts（容器 重启数）、restarts（时间 容器 次数）
for f in state memo counts restarts; do cp "$STATE_DIR/$f" "$TMP/$f.old" 2>/dev/null || : > "$TMP/$f.old"; : > "$TMP/$f"; done
: > "$TMP/checks"

isnum() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; }
memo() { awk -v k="$1" '$1 == k { print $2; exit }' "$TMP/memo.old"; }
keep() { echo "$1 $2" >> "$TMP/memo"; }
# 连续两次才算：streak <键> <这次有没有 0/1> → 连着几次了
streak() { if [ "$2" = 1 ]; then n=$(memo "$1"); isnum "$n" || n=0; n=$((n + 1)); else n=0; fi; keep "$1" "$n"; echo "$n"; }
add() { printf '%s|%s|%s\n' "$1" "$2" "$3" >> "$TMP/checks"; }   # 检查项|级别|"键": 数字, …（JSON 片段）
dc() { timeout 30 docker compose --project-directory "$NEWCO_DIR" -f "$NEWCO_DIR/compose.yaml" "$@"; }

# ---- 磁盘 ----
ROOTDIR=$(timeout 20 docker info -f '{{.DockerRootDir}}' 2>/dev/null) || ROOTDIR=''
[ -d "$ROOTDIR" ] || ROOTDIR=/
pct() { df "$1" / "$ROOTDIR" 2>/dev/null | awk 'NR > 1 { v = $5; sub(/%/, "", v); if (v ~ /^[0-9]+$/ && v + 0 > m) m = v + 0; n++ } END { if (n) print m + 0 }'; }
DISK=$(pct -Pk); INODE=$(pct -Pi)
FREE_KB=$(df -Pk "$ROOTDIR" 2>/dev/null | awk 'NR == 2 { print $4 }')
if ! isnum "$DISK"; then add disk unknown ''
else
  isnum "$INODE" || INODE=0
  L=ok; [ "$DISK" -ge 80 ] && L=warn; { [ "$DISK" -ge 90 ] || [ "$INODE" -ge 90 ]; } && L=crit
  add disk $L "\"used_pct\": $DISK, \"inode_pct\": $INODE"
fi

# ---- 内存 ----
MEM=$(awk '/^MemTotal:/ { t = $2 } /^MemAvailable:/ { a = $2 } END { if (t > 0 && a != "") printf "%d", a * 100 / t }' "$MEMINFO" 2>/dev/null)
if ! isnum "$MEM"; then add memory unknown ''
else
  LOW=0; [ "$MEM" -lt 8 ] && LOW=1
  N=$(streak mem_low $LOW)
  L=ok; [ "$MEM" -lt 15 ] && L=warn; [ "$N" -ge 2 ] && L=crit
  add memory $L "\"available_pct\": $MEM"
fi
[ -s "$TMP/memo" ] || keep mem_low "$(memo mem_low)"

# ---- 数据库和进数：一次查完。网关按 (gateway_id, ts_recv) 索引各探一次，不扫表 ----
ROW=$(dc exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d newco -AtF' ' -c "
  SET statement_timeout = '20s';
  SELECT (SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'), current_setting('max_connections'),
         pg_database_size(current_database()) / 1048576, count(*) FILTER (WHERE a.old), count(*) FILTER (WHERE a.old AND a.now),
         coalesce(floor(extract(epoch FROM now() - max(a.last)) / 60)::bigint, -1), count(*) FILTER (WHERE a.now)
  FROM gateway g CROSS JOIN LATERAL (SELECT
    EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > now() - interval '24 hours' AND b.ts_recv <= now() - interval '10 minutes') AS old,
    EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > now() - interval '10 minutes') AS now,
    (SELECT max(b.ts_recv) FROM ingest_batch b WHERE b.gateway_id = g.id) AS last) a" 2>/dev/null | tail -n 1)
# shellcheck disable=SC2086
set -- $ROW
STUCK=$(memo ingest_stuck)
if [ $# -ne 7 ] || ! isnum "$1" || ! isnum "$2" || ! isnum "$3" || ! isnum "$4" || ! isnum "$5"; then
  add db crit '"up": 0'
  add ingest unknown ''
  keep ingest_stuck "${STUCK:-0}"
else
  L=ok; [ $(($1 * 100)) -ge $(($2 * 80)) ] && L=warn
  isnum "$FREE_KB" && [ $(($3 * 1024 * 2)) -gt "$FREE_KB" ] && L=crit
  add db $L "\"up\": 1, \"connections\": $1, \"max_connections\": $2, \"size_mb\": $3"
  if [ "$7" -gt 0 ]; then STUCK=0; elif [ "$4" -gt 0 ]; then STUCK=1; fi
  L=ok; [ "${STUCK:-0}" = 1 ] && L=crit
  add ingest $L "\"gateways\": $4, \"silent\": $(($4 - $5)), \"last_min\": $6"
  keep ingest_stuck "${STUCK:-0}"
fi

# ---- 备份 ----
AT=$(stat -c %Y "$BACKUP_OK" 2>/dev/null || stat -f %m "$BACKUP_OK" 2>/dev/null)
FAILED=0; [ "$(timeout 10 systemctl is-failed newco-backup.service 2>/dev/null)" = failed ] && FAILED=1
if isnum "$AT"; then
  H=$(((NOW - AT) / 3600)); L=ok; [ $((NOW - AT)) -gt 93600 ] && L=warn; [ $((NOW - AT)) -gt 180000 ] && L=crit
  X="\"hours\": $H, "
else L=warn; X=''; fi
[ $FAILED = 1 ] && L=crit
add backup $L "$X\"failed\": $FAILED"

# ---- 容器 ----
IDS=$(timeout 20 docker ps -aq --no-trunc --filter label=com.docker.compose.project=newco 2>/dev/null)
# shellcheck disable=SC2086
if [ -z "$IDS" ] || ! timeout 30 docker inspect -f '{{.Id}} {{index .Config.Labels "com.docker.compose.service"}} {{.RestartCount}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' $IDS > "$TMP/ps" 2>/dev/null; then
  add containers unknown ''
  cp "$TMP/counts.old" "$TMP/counts"; cp "$TMP/restarts.old" "$TMP/restarts"; keep down "$(memo down)"
else
  awk '{ print $1, $3 }' "$TMP/ps" > "$TMP/counts"
  # 同一个容器（按 id）比上次多出来的重启数；重新部署换了 id，从头算
  awk -v now="$NOW" 'FILENAME == ARGV[1] { was[$1] = $2; next } FILENAME == ARGV[2] { if (now - $1 < 900) print; next }
    ($1 in was) && $3 > was[$1] { print now, $1, $3 - was[$1] }' "$TMP/counts.old" "$TMP/restarts.old" "$TMP/ps" > "$TMP/restarts"
  MAX=$(awk '{ n[$2] += $3 } END { for (k in n) if (n[k] > m) m = n[k]; print m + 0 }' "$TMP/restarts")
  WHO=$(awk 'FILENAME == ARGV[1] { hit[$2] = 1; next } ($1 in hit) { print $2 }' "$TMP/restarts" "$TMP/ps" | sort -u)
  DOWN=''
  for s in $SERVICES; do awk -v s="$s" '$2 == s && $4 == "running" && $5 != "unhealthy" { ok = 1 } END { exit !ok }' "$TMP/ps" || DOWN="$DOWN $s"; done
  DOWN="$DOWN $(awk '$4 == "restarting" { print $2 }' "$TMP/ps" | tr '\n' ' ')"
  DOWN=$(printf '%s\n' $DOWN | sort -u)
  B=0; [ -n "$DOWN" ] && B=1
  N=$(streak down $B)
  L=ok; { [ "$MAX" -ge 1 ] || [ $B = 1 ]; } && L=warn; { [ "$MAX" -ge 3 ] || [ "$N" -ge 2 ]; } && L=crit
  # 服务名来自 compose，仍只留安全字符再拼进 JSON
  list() { printf '%s\n' $1 | tr -cd 'a-z0-9_\n-' | awk 'NF { printf "%s\"%s\"", (n++ ? ", " : ""), $0 }'; }
  add containers $L "\"running\": $(awk '$4 == "running"' "$TMP/ps" | wc -l | tr -d ' '), \"restarts_15m\": $MAX, \"down\": [$(list "$DOWN")], \"restarted\": [$(list "$WHO")]"
fi

# ---- 汇总 ----
LEVEL=$(awk -F'|' '{ v = $2 == "crit" ? 2 : $2 == "ok" ? 0 : 1; if (v > m) m = v } END { print (m == 2 ? "crit" : (m == 1 ? "warn" : "ok")) }' "$TMP/checks")
{
  printf '{"version": 1, "at": %s, "level": "%s", "checks": [' "$NOW" "$LEVEL"
  awk -F'|' '{ printf "%s{\"id\": \"%s\", \"level\": \"%s\"%s%s}", (NR > 1 ? ", " : ""), $1, $2, ($3 == "" ? "" : ", "), $3 }' "$TMP/checks"
  printf ']}\n'
} > "$TMP/status.json"
if [ "$DRY" = 1 ]; then cat "$TMP/status.json"; exit 0; fi

# ---- 通知：每项记「这次级别、连着几次、已确认、已通知」，连续两次一样才确认；已确认的和已通知的不同就发 ----
awk 'FILENAME == ARGV[1] { lv[$1] = $2; n[$1] = $3; ok[$1] = $4; sent[$1] = $5; next }
  { split($0, a, "|"); k = a[1]; l = a[2] == "unknown" ? "warn" : a[2]
    c = lv[k] == l ? n[k] + 1 : 1; if (c > 9) c = 9
    o = c >= 2 ? l : (k in ok ? ok[k] : "ok"); print k, l, c, o, (k in sent ? sent[k] : "ok") }' "$TMP/state.old" "$TMP/checks" > "$TMP/state"
if [ -n "$NOTIFY_URL" ]; then
  TEXT=$(awk 'BEGIN { nm["disk"] = "磁盘"; nm["memory"] = "内存"; nm["db"] = "数据库"; nm["ingest"] = "进数"; nm["backup"] = "备份"; nm["containers"] = "容器"
      lv["ok"] = "恢复正常"; lv["warn"] = "要看一下"; lv["crit"] = "马上处理"
      split("used_pct 已用% inode_pct inode已用% available_pct 可用% connections 连接 max_connections 上限 size_mb 库MB gateways 在用网关 silent 断流 last_min 距上次分钟 hours 距上次小时 failed 失败 running 在跑 restarts_15m 15分钟重启 down 没在跑 restarted 重启过 up 连得上", w, " ") }
    FILENAME == ARGV[1] { split($0, a, "|"); d = a[3]; gsub(/[^a-z0-9_: ,-]/, "", d)
      for (i = 1; i in w; i += 2) gsub("(^|, )" w[i] ": ", "&\001" w[i + 1] " ", d)
      gsub(/[a-z_0-9]+: \001/, "", d); info[a[1]] = d; next }
    $4 != $5 { printf "%s%s：%s%s", (n++ ? "；" : ""), nm[$1], lv[$4], ($4 == "ok" || info[$1] == "" ? "" : "（" info[$1] "）") }' "$TMP/checks" "$TMP/state")
  if [ -n "$TEXT" ]; then
    TEXT="平台自检 ${ALIAS} · ${TEXT} · $(TZ=Asia/Shanghai date '+%m-%d %H:%M')"
    if [ "$FORMAT" = robot ]; then BODY="{\"msgtype\": \"text\", \"text\": {\"content\": \"$TEXT\"}}"; else BODY="{\"text\": \"$TEXT\"}"; fi
    # 地址从标准输入给 curl，不进命令行（ps 看得到命令行）
    if printf 'url = "%s"\n' "$NOTIFY_URL" | curl -fsS -m 10 -o /dev/null -X POST -H 'Content-Type: application/json' --data-binary "$BODY" -K - 2>/dev/null; then
      awk '{ $5 = $4; print }' "$TMP/state" > "$TMP/state.new" && mv "$TMP/state.new" "$TMP/state"
    else echo "通知没发出去，下次再发" >&2; fi
  fi
fi

for f in state memo counts restarts status.json; do cp "$TMP/$f" "$STATE_DIR/.$f.tmp" && mv "$STATE_DIR/.$f.tmp" "$STATE_DIR/$f" || exit 1; done
echo "平台自检：$LEVEL"
