#!/bin/sh
# 启动时用环境变量（来自 /opt/newco/.env）生成密码文件，密码不落到 git 和配置目录。
# 8883 TLS：从 Caddy 的证书卷（只读挂在 $CADDY_DATA）找 $SITE_DOMAIN 的证书，拷到 $MOSQ/certs（属主 mosquitto，600），
# 写 $MOSQ/conf.d/tls.conf；后台每小时比一次源证书，Caddy 续期后杀掉 broker（PID 1）让 docker 重启，重启时换上新证书。
# MOSQ / CADDY_DATA / MOSQ_CONF 可用环境变量覆盖（本机测试用），缺省为容器内路径。
set -eu
MOSQ=${MOSQ:-/mosquitto}
CADDY_DATA=${CADDY_DATA:-/caddydata}
MOSQ_CONF=${MOSQ_CONF:-$MOSQ/config/mosquitto.conf}
: "${MQTT_INGEST_PASSWORD:?}" "${MQTT_GATEWAY_PASSWORD:?}" "${MQTT_GW_SIM_02_PASSWORD:?}" "${MQTT_GW_LAB_01_PASSWORD:?}" "${MQTT_UG65_LAB_01_PASSWORD:?}" "${MQTT_GW_CHILLER_01_PASSWORD:?}"
umask 077
f=$MOSQ/passwd.static   # 静态段：.env 来的账号。MQTT_DB_AUTH=1 时再和库生成段合并成 $MOSQ/passwd（见下）
rm -f "$f"
mosquitto_passwd -c -b "$f" ingest "$MQTT_INGEST_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-01 "$MQTT_GATEWAY_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-02 "$MQTT_GW_SIM_02_PASSWORD"
mosquitto_passwd -b "$f" gw-lab-01 "$MQTT_GW_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" ug65-lab-01 "$MQTT_UG65_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" gw-chiller-01 "$MQTT_GW_CHILLER_01_PASSWORD"
# configd（第 11 段）：设了 MQTT_CONFIGD_PASSWORD 才建账号；缺省不设 = 没有这个账号，ACL 里的 configd 段不生效
if [ -n "${MQTT_CONFIGD_PASSWORD:-}" ]; then mosquitto_passwd -b "$f" configd "$MQTT_CONFIGD_PASSWORD"; fi
# ACL 也拷一份到容器内并收紧权限（挂载的文件属主是宿主机用户，mosquitto 2.x 会告警，以后版本会拒绝加载）
# 注意：函数常在 if / && 里调用，那里 set -e 不生效，所以每一步都显式 `|| return 1`（Codex 审 PR #33）。
put_file() {   # $1 = 源，$2 = 目标：拷成同目录临时文件 → 和源逐字节比对（防磁盘满截断）→ 权限 → 原子改名。失败删临时文件，目标不动
  t="$(dirname "$2")/.$(basename "$2").new"
  rm -f "$t"
  if cp "$1" "$t" && [ -s "$t" ] && cmp -s "$1" "$t" && chmod 600 "$t"; then
    chown mosquitto:mosquitto "$t" 2>/dev/null || true
    mv -f "$t" "$2" && return 0
  fi
  rm -f "$t"; echo "entrypoint: WARNING 写 $2 失败（拷贝 / 校验 / 改名），保留旧文件" >&2; return 1
}
install_auth() {   # $1 = passwd 源，$2 = acl 源：两份都先落成临时文件并校验，全部成功才依次改名，broker 不会读到半份
  for x in passwd acl; do rm -f "$MOSQ/.$x.new"; done
  for pair in "$1:passwd" "$2:acl"; do
    s=${pair%:*}; t="$MOSQ/.${pair##*:}.new"
    cp "$s" "$t" && [ -s "$t" ] && cmp -s "$s" "$t" && chmod 600 "$t" \
      || { rm -f "$MOSQ/.passwd.new" "$MOSQ/.acl.new"; echo "entrypoint: WARNING 拷贝 $s 失败或不完整，保留旧文件" >&2; return 1; }
    chown mosquitto:mosquitto "$t" 2>/dev/null || true
  done
  # 两次改名之间失败要回滚：先留一份旧 acl，passwd 改名失败就换回去，磁盘上不留「新 ACL + 旧 passwd」（Codex 审 PR #33 r2）
  rm -f "$MOSQ/.acl.old"
  if [ -f "$MOSQ/acl" ]; then cp -p "$MOSQ/acl" "$MOSQ/.acl.old" || { rm -f "$MOSQ/.passwd.new" "$MOSQ/.acl.new" "$MOSQ/.acl.old"; return 1; }; fi
  mv -f "$MOSQ/.acl.new" "$MOSQ/acl" || { rm -f "$MOSQ/.passwd.new" "$MOSQ/.acl.new" "$MOSQ/.acl.old"; return 1; }
  if ! mv -f "$MOSQ/.passwd.new" "$MOSQ/passwd"; then
    rm -f "$MOSQ/.passwd.new"
    if [ ! -f "$MOSQ/.acl.old" ] || mv -f "$MOSQ/.acl.old" "$MOSQ/acl"; then
      echo "entrypoint: WARNING 改名 passwd 失败，acl 已回滚到旧版" >&2
    else
      echo "entrypoint: ERROR 改名 passwd 失败且 acl 回滚失败，旧 acl 留在 $MOSQ/.acl.old，磁盘上是新 acl + 旧 passwd（不发 SIGHUP，内存里仍是旧版）" >&2
    fi
    return 1
  fi
  rm -f "$MOSQ/.acl.old"
}
install_auth "$f" "$MOSQ/config/acl"   # 缺省（MQTT_DB_AUTH=0）：和以前完全一样，静态账号 + 静态 acl

# ---- 库生成的网关账号（二期第 6 段，计划 §4.5）----
# api 把 passwd / acl 两份生成文件写到共享卷 $MQTT_AUTH_GEN（只读挂进来）。每 MQTT_AUTH_CHECK_S 秒看一次，变了就：
# 校验（头尾标记、条数、每行格式）→ 和静态段合并（静态 passwd + acl.static；同名账号静态优先，库段那行跳过）→
# 原子改名 → SIGHUP（mosquitto 重读密码和 ACL，不断开已有连接）。校验不过沿用上一份；最近一份合格的生成文件
# 留在 $MOSQ/data/authgen（持久卷），broker 重启时生成卷坏了也能用它；两份都不合格时拒绝启动（不回落整份静态 acl，见 boot_db_auth）。
GEN=${MQTT_AUTH_GEN:-/mosquitto/gen}
LASTGOOD=$MOSQ/data/authgen
gen_ok() {   # $1 = 目录，$2 = passwd | acl
  g="$1/$2"
  [ -s "$g" ] || return 1
  n=$(sed -n '1s/^# newco-mqttauth v1 n=\([0-9][0-9]*\)$/\1/p' "$g")
  [ -n "$n" ] && [ "$(tail -n 1 "$g")" = "# end" ] || return 1
  body=$(sed '1d;$d' "$g" | grep -v '^$' || true)
  if [ "$2" = passwd ]; then
    bad=$(printf '%s\n' "$body" | grep -v '^$' | grep -cvE '^[a-z0-9][a-z0-9._-]{0,63}:\$7\$[0-9]+\$[A-Za-z0-9+/]+=*\$[A-Za-z0-9+/]+=*$' || true)
    cnt=$(printf '%s\n' "$body" | grep -c ':' || true)
    dup=$(printf '%s\n' "$body" | grep ':' | cut -d: -f1 | sort | uniq -d | wc -l)
  else
    bad=$(printf '%s\n' "$body" | grep -v '^$' | grep -cvE '^(user [a-z0-9][a-z0-9._-]{0,63}|topic (read|write) [A-Za-z0-9._/+-]+)$' || true)
    cnt=$(printf '%s\n' "$body" | grep -c '^user ' || true)
    dup=$(printf '%s\n' "$body" | grep '^user ' | sort | uniq -d | wc -l)
  fi
  [ "$bad" -eq 0 ] && [ "$cnt" -eq "$n" ] && [ "$dup" -eq 0 ]
}
merge_auth() {   # $1 = 生成文件目录。成功 → 装上合并结果并存一份到 $LASTGOOD，返回 0；任一步失败 → 已装的文件不动，返回 1（调用方不发 SIGHUP）
  src=$1
  gen_ok "$src" passwd && gen_ok "$src" acl || return 1
  m=$MOSQ/.merge
  rm -rf "$m" && mkdir -p "$m" || return 1
  cp "$f" "$m/passwd" || { rm -rf "$m"; return 1; }
  cut -d: -f1 "$f" > "$m/static-users" || { rm -rf "$m"; return 1; }
  { sed '1d;$d' "$src/passwd" | grep ':' || true; } > "$m/gen-lines" || { rm -rf "$m"; return 1; }
  : > "$m/gen-kept" || { rm -rf "$m"; return 1; }
  while IFS= read -r line; do
    if grep -qxF "${line%%:*}" "$m/static-users"; then echo "entrypoint: 库段账号 ${line%%:*} 和静态账号同名，跳过库段" >&2
    else printf '%s\n' "$line" >> "$m/gen-kept" || { rm -rf "$m"; return 1; }; fi
  done < "$m/gen-lines"
  cat "$m/gen-kept" >> "$m/passwd" || { rm -rf "$m"; return 1; }
  { cat "$MOSQ/config/acl.static" && echo && sed '1d;$d' "$src/acl"; } > "$m/acl" || { rm -rf "$m"; return 1; }
  # 合并结果自检（防磁盘满 / 截断）：静态账号和保留的库段账号逐行都在，行数对得上；acl 的 user 段数 = 静态 + 生成
  ok=1
  while IFS= read -r u; do grep -q "^$u:" "$m/passwd" || ok=0; done < "$m/static-users"
  while IFS= read -r line; do grep -qxF "$line" "$m/passwd" || ok=0; done < "$m/gen-kept"
  [ "$(wc -l < "$m/passwd")" -eq $(( $(wc -l < "$f") + $(wc -l < "$m/gen-kept") )) ] || ok=0
  [ "$(grep -c '^user ' "$m/acl")" -eq $(( $(grep -c '^user ' "$MOSQ/config/acl.static") + $(grep -c '^user ' "$src/acl") )) ] || ok=0
  grep -qx 'user ingest' "$m/acl" || ok=0
  [ "$ok" = 1 ] || { echo "entrypoint: WARNING 合并结果自检不过（可能磁盘满），保留旧文件" >&2; rm -rf "$m"; return 1; }
  install_auth "$m/passwd" "$m/acl" || { rm -rf "$m"; return 1; }
  rm -rf "$m"
  if [ "$src" != "$LASTGOOD" ]; then   # 存档失败不影响已装上的结果（仍返回 0 让 broker 重载），只告警
    mkdir -p "$LASTGOOD" && put_file "$src/acl" "$LASTGOOD/acl" && put_file "$src/passwd" "$LASTGOOD/passwd" \
      || echo "entrypoint: WARNING 存档 $LASTGOOD 失败，下次重启可能用不上这一份" >&2
  fi
  return 0
}
gen_sig() { cat "$GEN/passwd" "$GEN/acl" 2>/dev/null | cksum; }
boot_db_auth() {   # 冷启动合并：生成卷 → 存档。两份都不合格返回 1，调用方拒绝启动（MQTT_DB_AUTH 打开前的硬门槛：不回落整份静态 acl）
  # 先取签名再合并：合并期间 api 又写了新文件 → 签名对不上，轮询第一轮就会再合并一次，不会漏（Codex 审 PR #33）
  last=$(gen_sig); badsig=""
  if merge_auth "$GEN"; then echo "entrypoint: 已合并库生成的网关账号（$GEN）"; return 0; fi
  badsig=$last; last=""   # 启动时没合并上：清空 last，让轮询继续重试（可能只是磁盘一时满），同一份的告警只报一次
  if merge_auth "$LASTGOOD"; then echo "entrypoint: WARNING 生成文件不合格，沿用上一份（$LASTGOOD）" >&2; return 0; fi
  echo "entrypoint: ERROR MQTT_DB_AUTH=1，但生成卷 $GEN 和存档 $LASTGOOD 都没有合格的账号文件（空、截断、格式不对或从没生成过）；" \
       "拒绝回落到整份静态 acl，broker 不启动。先让 api 重新生成账号文件，或临时设 MQTT_DB_AUTH=0 再重启" >&2
  return 1
}
if [ "${MQTT_DB_AUTH:-0}" = 1 ]; then
  boot_db_auth || exit 1
  (
    while sleep "${MQTT_AUTH_CHECK_S:-5}"; do
      now=$(gen_sig)
      [ "$now" = "$last" ] && continue
      if merge_auth "$GEN"; then
        last=$now; badsig=""
        echo "entrypoint: 网关账号文件有变化，已合并，通知 broker 重载（SIGHUP）"
        kill -HUP $$
      elif [ "$now" != "$badsig" ]; then
        badsig=$now   # 变量别叫 bad：gen_ok 里也用 bad，会被覆盖。不 SIGHUP，broker 继续用旧文件；last 不更新，下一轮还会重试；同一份只报一次
        echo "entrypoint: WARNING 生成文件不合格或合并失败（空、截断、格式不对、磁盘满），沿用上一份" >&2
      fi
    done
  ) &
fi

# ---- 8883 TLS ----
mkdir -p "$MOSQ/conf.d" "$MOSQ/certs"
# umask 077 下新建的目录是 root 0700：mosquitto 降权后要能进 certs（Codex 审 1）
chown mosquitto:mosquitto "$MOSQ/certs" 2>/dev/null || true
chmod 700 "$MOSQ/certs"; chmod 755 "$MOSQ/conf.d"
rm -f "$MOSQ/conf.d/tls.conf"
find_cert() {   # Caddy 证书路径：certificates/<签发方>/<域名>/<域名>.crt|.key（签发方可能是 Let's Encrypt 或 ZeroSSL）
  [ -n "${SITE_DOMAIN:-}" ] || return 1
  for c in "$CADDY_DATA"/caddy/certificates/*/"$SITE_DOMAIN"/"$SITE_DOMAIN".crt; do
    [ -f "$c" ] && [ -f "${c%.crt}.key" ] && { echo "$c"; return 0; }
  done
  return 1
}
if src=$(find_cert); then
  cp "$src" "$MOSQ/certs/server.crt"
  cp "${src%.crt}.key" "$MOSQ/certs/server.key"
  chown mosquitto:mosquitto "$MOSQ/certs/server.crt" "$MOSQ/certs/server.key" 2>/dev/null || true
  chmod 600 "$MOSQ/certs/server.key"
  chmod 644 "$MOSQ/certs/server.crt"
  cat > "$MOSQ/conf.d/tls.conf" <<CONF
listener ${MQTT_TLS_PORT:-8883}
certfile $MOSQ/certs/server.crt
keyfile $MOSQ/certs/server.key
tls_version tlsv1.2
max_connections 200
CONF
  chmod 644 "$MOSQ/conf.d/tls.conf"
  echo "entrypoint: 8883 TLS with $src ($(openssl x509 -noout -enddate -in "$src" 2>/dev/null || echo '?'))"
else
  echo "entrypoint: WARNING no certificate for '${SITE_DOMAIN:-}' under $CADDY_DATA — 8883 TLS listener disabled" >&2
fi
# 证书续期 / 首次出现：每小时检查一次，变了就让 broker 退出（docker restart: unless-stopped 会拉起，重新拷证书）
(
  while sleep "${CERT_CHECK_S:-3600}"; do
    now=$(find_cert || true)
    if [ -n "$now" ]; then
      if ! cmp -s "$now" "$MOSQ/certs/server.crt"; then
        echo "entrypoint: certificate changed ($now), restarting broker to reload" >&2
        kill -TERM $$; exit 0   # $$ = 外层 shell = exec 之后的 mosquitto（容器里是 PID 1）
      fi
    fi
  done
) &
# 连接日志文件（configd 解析网关来源 IP）：目录给 mosquitto 写；超 MQTT_LOG_MAX_KB（缺省 5 MB）就原地截断
# （mosquitto 以追加方式写，截断后接着写；configd 发现文件变小就从头读，重放是幂等的）
# 权限（Codex 审 PR #44 P1）：mosquitto 在降权前以 root + 本脚本的 umask 077 建文件 → root 0600，configd（app，uid/gid 10001）读不了。
# 所以这里预先建好：属主 mosquitto（uid 1883），属组 = configd 的 gid（MQTT_LOG_GID，缺省 10001，与 Dockerfile 的 app 一致），
# 目录 0750、文件 0640；之后 mosquitto 以追加方式打开已有文件，权限不变；截断（: >）也不改权限。
LOG_GID=${MQTT_LOG_GID:-10001}
lf="$MOSQ/log/mosquitto.log"
prep_log() {
  mkdir -p "$MOSQ/log" || return 1
  [ -f "$lf" ] || : > "$lf" || return 1
  chown "mosquitto:$LOG_GID" "$MOSQ/log" "$lf" 2>/dev/null || true
  chmod 750 "$MOSQ/log"; chmod 640 "$lf"
}
prep_log || echo "entrypoint: WARNING 预建连接日志 $lf 失败，configd 记不到来源 IP" >&2
(
  while sleep "${MQTT_LOG_CHECK_S:-300}"; do   # 超 MQTT_LOG_MAX_KB 就原地截断，不写满卷；文件被删了就补建（权限同上）
    if [ -f "$lf" ] && [ "$(wc -c < "$lf")" -gt $(( ${MQTT_LOG_MAX_KB:-5120} * 1024 )) ]; then : > "$lf"; fi
    [ -f "$lf" ] || prep_log || true
  done
) &
exec mosquitto -c "$MOSQ_CONF"
