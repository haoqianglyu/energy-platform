#!/bin/sh
# 平台自身的定时检查（服务器上 root 跑，systemd 定时器 deploy/ops/newco-ops.timer 每 5 分钟一次）。给我们自己人看，和设备告警无关。
# 查：磁盘、内存、数据库、多久没进数、最近一次备份、容器（在不在跑、有没有反复重启）。
# 结果写 /var/lib/newco-ops/status.json（先写临时文件再改名），api 只读挂这个目录，给管理平台的「系统状态」用。
# 文件和通知里只有固定的检查项名、级别、数字、compose 服务名；不放客户 / 项目 / 网关名称、域名、IP、报错原文。
#
# 级别：ok 正常 / warn 要看一下 / crit 马上处理 / unknown 查不出来（按 warn 算）
#   disk        根分区和 docker 数据分区里用得多的那个：≥ 80% warn，≥ 90% crit；inode ≥ 90% crit
#   memory      可用内存：< 15% warn，< 8% 连续两次 crit；交换分区用了 ≥ 80% warn
#   db          连不上 crit；连接数 ≥ 上限 80% warn，≥ 90% crit（剩下的是给超级用户留的，平台自己已经连不上）
#   ingest      在用网关（24 小时前到 10 分钟前之间有过入库的）最近 10 分钟一台都没入库 = crit，一直到重新有入库。
#               真网关走外网、模拟站走本机，所以真网关另算：全断了 crit，只有一台真网关时 warn（分不清是它自己断了还是平台的事），也是到重新有入库才解除。
#               真网关全部退役、不会再有数据时，等最后一次数据过了 24 小时，手动清掉：rm /run/newco-ops/memo
#               只断了一部分不变色，只给台数（单个网关离线归设备告警管）；一台在用的都没有 = 不判
#   backup      距上次成功 > 26 小时或没有记录 warn；> 50 小时，或备份服务是失败状态 crit
#   containers  15 分钟内有容器自动重启过 warn，同一个重启 ≥ 3 次 crit；必需的服务没在跑、不健康，或有容器卡在重启中，连续两次 crit
#
# 通知：OPS_NOTIFY_URL 留空就不发（缺省）。填了的话，最近 4 次检查里有 2 次不正常才发（时好时坏的也发），连续 4 次正常才算恢复、也发一条；
#       crit 一直没好，每 24 小时再发一次；没发出去下次再发。上次的状态放 /run（内存盘），磁盘写满也不影响判断和通知；重启机器后从头算。
# 配置：/etc/newco-ops.env（OPS_ENV_FILE 可改；里面的通知地址是密钥，文件权限 600）
#   OPS_HOST_ALIAS=platform          # 通知里的主机代号，只收字母数字和 _ -
#   OPS_NOTIFY_URL=''                # POST 地址，空 = 不发。地址里常有 & 和 ?，一定要留着单引号
#   OPS_NOTIFY_FORMAT=json           # json = {"text": "…"}；robot = {"msgtype": "text", "text": {"content": "…"}}（企业微信、钉钉群机器人，回的 errcode 是 0 才算发出去）
#   OPS_SERVICES="db mosquitto ingest api agent caddy"   # 必需的 compose 服务；开了下发、规则的机器再加 configd automation
#   OPS_SIM_STATIONS=''              # 另外还有哪些站是模拟的（站码，逗号隔开）；库里标了模拟的和 config/stations.yaml 里列的不用写
#   NEWCO_DIR=/opt/newco
# 用法：
#   sh scripts/ops-check.sh          # 查一次，写结果，需要就通知
#   sh scripts/ops-check.sh --dry    # 只查和打印，不写文件、不通知
#   sh scripts/ops-check.sh --test-notify   # 发一条测试通知，看通不通
set -u
umask 022

ENV_FILE=${OPS_ENV_FILE:-/etc/newco-ops.env}
# shellcheck disable=SC1090
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
NEWCO_DIR=${NEWCO_DIR:-/opt/newco}
STATE_DIR=${OPS_STATE_DIR:-/var/lib/newco-ops}   # 只放 status.json
RUN_DIR=${OPS_RUN_DIR:-/run/newco-ops}            # 上一次的状态和临时文件
BACKUP_OK=${OPS_BACKUP_FILE:-/var/lib/newco-backup/last-success}
MEMINFO=${OPS_MEMINFO:-/proc/meminfo}
SERVICES=${OPS_SERVICES:-db mosquitto ingest api agent caddy}
NOTIFY_URL=${OPS_NOTIFY_URL:-}
FORMAT=${OPS_NOTIFY_FORMAT:-json}
ALIAS=$(printf '%s' "${OPS_HOST_ALIAS:-platform}" | tr -cd 'A-Za-z0-9_-')
DRY=0; [ "${1:-}" = --dry ] && DRY=1
case "${1:-}" in ''|--dry|--test-notify) ;; *) echo "用法：ops-check.sh [--dry | --test-notify]" >&2; exit 2 ;; esac

send() {   # send <文字>：文字里只有固定的字和数字，不用转义。地址从标准输入给 curl，不进命令行（ps 看得到命令行）
  if [ "$FORMAT" = robot ]; then BODY="{\"msgtype\": \"text\", \"text\": {\"content\": \"$1\"}}"; else BODY="{\"text\": \"$1\"}"; fi
  ANS=$(printf 'url = "%s"\n' "$NOTIFY_URL" | curl -fsS -m 10 -X POST -H 'Content-Type: application/json' --data-binary "$BODY" -K - 2>/dev/null) || return 1
  # 机器人拒收（密钥错、限流、关键词不符）也回 200，要看 errcode
  [ "$FORMAT" != robot ] || printf '%s' "$ANS" | grep -Eq '"errcode" *: *0([^0-9]|$)'
}
if [ "${1:-}" = --test-notify ]; then
  [ -n "$NOTIFY_URL" ] || { echo "OPS_NOTIFY_URL 是空的（${ENV_FILE}）" >&2; exit 1; }
  send "平台自检 ${ALIAS} · 测试通知，收到说明能发出来" && echo "发出去了" && exit 0
  echo "没发出去：地址、格式（OPS_NOTIFY_FORMAT）或机器人的关键词设置不对" >&2; exit 1
fi
NOW=$(date +%s)

if [ "$DRY" = 1 ]; then TMP=$(mktemp -d) || exit 1
else mkdir -p "$RUN_DIR" && chmod 700 "$RUN_DIR" && TMP=$(mktemp -d "$RUN_DIR/tmp.XXXXXX") || exit 1; fi
trap 'rm -rf "$TMP"' EXIT
# 上一次的状态：state（检查项 最近几次 已确认 已通知 什么时候发的）、memo（键 值）、counts（容器 重启数）、restarts（时间 容器 次数）
for f in state memo counts restarts; do cp "$RUN_DIR/$f" "$TMP/$f.old" 2>/dev/null || : > "$TMP/$f.old"; : > "$TMP/$f"; done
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
  SWAP=$(awk '/^SwapTotal:/ { t = $2 } /^SwapFree:/ { f = $2 } END { printf "%d", (t > 0 ? (t - f) * 100 / t : 0) }' "$MEMINFO")
  L=ok; { [ "$MEM" -lt 15 ] || [ "$SWAP" -ge 80 ]; } && L=warn; [ "$N" -ge 2 ] && L=crit
  add memory $L "\"available_pct\": $MEM, \"swap_pct\": $SWAP"
fi
[ -s "$TMP/memo" ] || keep mem_low "$(memo mem_low)"

# ---- 数据库和进数：一次查完。网关按 (gateway_id, ts_recv) 索引各探一次，不扫表。标准输入接空：docker exec 在终端里会去读它而卡住 ----
SIMS=$(sed -n 's/^simulated: *\[\(.*\)\].*/\1/p' "$NEWCO_DIR/config/stations.yaml" 2>/dev/null)
SIMS=$(printf '%s,%s' "$SIMS" "${OPS_SIM_STATIONS:-}" | tr -cd 'A-Za-z0-9_,-')
ROW=$(dc exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d newco -AtF' ' -c "
  SET statement_timeout = '20s';
  SELECT (SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'), current_setting('max_connections'),
         pg_database_size(current_database()) / 1048576, count(*) FILTER (WHERE a.old), count(*) FILTER (WHERE a.old AND a.now),
         coalesce(floor(extract(epoch FROM now() - max(a.last)) / 60)::bigint, -1), count(*) FILTER (WHERE a.now),
         count(*) FILTER (WHERE a.old AND NOT a.sim), count(*) FILTER (WHERE a.old AND a.now AND NOT a.sim),
         count(*) FILTER (WHERE a.now AND NOT a.sim)
  FROM gateway g JOIN station s ON s.id = g.station_id CROSS JOIN LATERAL (SELECT
    EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > now() - interval '24 hours' AND b.ts_recv <= now() - interval '10 minutes') AS old,
    EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > now() - interval '10 minutes') AS now,
    (SELECT max(b.ts_recv) FROM ingest_batch b WHERE b.gateway_id = g.id) AS last,
    coalesce(s.simulated, s.code = ANY (string_to_array('$SIMS', ','))) AS sim) a" 2>/dev/null </dev/null | tail -n 1)
# shellcheck disable=SC2086
set -- $ROW
STUCK=$(memo ingest_stuck); REAL=$(memo real_stuck)   # 断着的不看 24 小时窗口，锁到重新有入库为止：全部网关一个锁，真网关一个锁（1 = warn，2 = crit）
BAD=0; [ $# -eq 10 ] || BAD=1
for v in "$@"; do [ "$v" = -1 ] || isnum "$v" || BAD=1; done
if [ $BAD = 1 ]; then
  add db crit '"up": 0'
  add ingest unknown ''
  keep ingest_stuck "${STUCK:-0}"; keep real_stuck "${REAL:-0}"
else
  L=ok; [ $(($1 * 100)) -ge $(($2 * 80)) ] && L=warn; [ $(($1 * 100)) -ge $(($2 * 90)) ] && L=crit
  add db $L "\"up\": 1, \"connections\": $1, \"max_connections\": $2, \"size_mb\": $3"
  if [ "$7" -gt 0 ]; then STUCK=0; elif [ "$4" -gt 0 ]; then STUCK=1; fi
  NOW_REAL=${ROW##* }
  if [ "$NOW_REAL" -gt 0 ]; then REAL=0
  elif [ "$8" -ge 2 ]; then REAL=2
  elif [ "$8" -eq 1 ] && [ "${REAL:-0}" != 2 ]; then REAL=1; fi
  L=ok; [ "${REAL:-0}" = 1 ] && L=warn; { [ "${REAL:-0}" = 2 ] || [ "${STUCK:-0}" = 1 ]; } && L=crit
  add ingest $L "\"gateways\": $4, \"silent\": $(($4 - $5)), \"last_min\": $6, \"real\": $8, \"real_silent\": $(($8 - $9)), \"real_stuck\": ${REAL:-0}"
  keep ingest_stuck "${STUCK:-0}"; keep real_stuck "${REAL:-0}"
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
# 有 {{.Id}} 时 docker 总是改用原始 JSON 渲染；没有健康检查的容器那里没有 Health 这个键，写 .State.Health 会整条报错，所以用 index 取
IDS=$(timeout 20 docker ps -aq --no-trunc --filter label=com.docker.compose.project=newco 2>/dev/null)
# shellcheck disable=SC2086
if [ -z "$IDS" ] || ! timeout 30 docker inspect -f '{{.Id}} {{index .Config.Labels "com.docker.compose.service"}} {{.RestartCount}} {{.State.Status}} {{with index .State "Health"}}{{.Status}}{{else}}-{{end}}' $IDS > "$TMP/ps" 2>/dev/null; then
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

# ---- 存结果：先存判断用的状态（内存盘），再存给页面看的 status.json；磁盘写满时后一步失败，不挡通知 ----
RC=0
for f in memo counts restarts; do cp "$TMP/$f" "$RUN_DIR/$f" || RC=1; done
{ mkdir -p "$STATE_DIR" && cp "$TMP/status.json" "$STATE_DIR/.status.tmp" && mv "$STATE_DIR/.status.tmp" "$STATE_DIR/status.json"; } || { echo "结果写不进 $STATE_DIR" >&2; RC=1; }

# ---- 通知 ----
# 每项记最近 4 次（o / w / c）：4 次都正常 = 恢复；4 次里有 2 次不正常 = 有问题，其中 2 次是 crit 就算 crit；算了 crit 以后，4 次里一次 crit 都没有才降成 warn
awk -v now="$NOW" 'FILENAME == ARGV[1] { h[$1] = $2; ok[$1] = $3; sent[$1] = $4; at[$1] = $5; next }
  { split($0, a, "|"); k = a[1]; x = h[k] (a[2] == "ok" ? "o" : a[2] == "crit" ? "c" : "w"); if (length(x) > 4) x = substr(x, length(x) - 3)
    y = x; c = gsub(/c/, "", y); w = gsub(/w/, "", y); o = k in ok ? ok[k] : "ok"
    if (x == "oooo") o = "ok"; else if (c >= 2 || (o == "crit" && c)) o = "crit"; else if (c + w >= 2) o = "warn"
    s = k in sent ? sent[k] : "ok"; t = at[k] + 0
    print k, x, o, s, t, (o != s || (o == "crit" && now - t >= 86400) ? "send" : "-") }' "$TMP/state.old" "$TMP/checks" > "$TMP/state"
if [ -n "$NOTIFY_URL" ]; then
  TEXT=$(awk 'BEGIN { nm["disk"] = "磁盘"; nm["memory"] = "内存"; nm["db"] = "数据库"; nm["ingest"] = "数据进来"; nm["backup"] = "备份"; nm["containers"] = "服务"
      lv["ok"] = "恢复正常"; lv["warn"] = "要看一下"; lv["crit"] = "马上处理" }
    function num(k,   p) { p = d; if (!sub(".*\"" k "\": ", "", p)) return ""; sub(/[],}].*/, "", p); return p }
    function list(k,   p) { p = d; if (!sub(".*\"" k "\": \\[", "", p)) return ""; sub(/\].*/, "", p); gsub(/[" ]/, "", p); gsub(/,/, "、", p); return p }
    function say(k,   t) {
      if (l[k] == "unknown") return "这次查不出来"
      if (k == "disk") return "已用 " num("used_pct") "%" (num("inode_pct") >= 90 ? "，文件数 " num("inode_pct") "%" : "")
      if (k == "memory") return "可用 " num("available_pct") "%，交换分区已用 " num("swap_pct") "%"
      if (k == "db") return num("up") + 0 ? "连接数 " num("connections") " / " num("max_connections") : "连不上"
      if (k == "ingest") return "在用网关 " num("gateways") " 台，断了 " num("silent") " 台；其中真网关 " num("real") " 台，断了 " num("real_silent") " 台；最近一条是 " num("last_min") " 分钟前" (num("real_stuck") + 0 ? "；真网关一直没恢复" : "")
      if (k == "backup") return (num("hours") == "" ? "没有成功记录" : "上次成功是 " num("hours") " 小时前") (num("failed") + 0 ? "，最近一次失败了" : "")
      t = list("down") == "" ? "" : list("down") " 没在跑好"
      if (list("restarted") != "") t = t (t == "" ? "" : "，") list("restarted") " 15 分钟内重启了 " num("restarts_15m") " 次"
      return t }
    FILENAME == ARGV[1] { split($0, a, "|"); info[a[1]] = a[3]; l[a[1]] = a[2]; next }
    $6 == "send" { d = info[$1]; x = $3 == "ok" ? "" : say($1); printf "%s%s：%s%s%s", (n++ ? "；" : ""), nm[$1], ($3 == $4 ? "还没好，" : ""), lv[$3], (x == "" ? "" : "（" x "）") }' "$TMP/checks" "$TMP/state")
  if [ -n "$TEXT" ]; then
    if send "平台自检 ${ALIAS} · ${TEXT} · $(TZ=Asia/Shanghai date '+%m-%d %H:%M')"; then
      awk -v now="$NOW" '$6 == "send" { $4 = $3; $5 = now } { print }' "$TMP/state" > "$TMP/state.new" && mv "$TMP/state.new" "$TMP/state"
    else echo "通知没发出去，下次再发" >&2; fi
  fi
fi
cp "$TMP/state" "$RUN_DIR/state" || RC=1
echo "平台自检：$LEVEL"
exit $RC
