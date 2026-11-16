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
# ACL 也拷一份到容器内并收紧权限（挂载的文件属主是宿主机用户，mosquitto 2.x 会告警，以后版本会拒绝加载）
install_auth() {   # $1 = passwd 源，$2 = acl 源：先拷成临时文件再原子改名，broker 不会读到半份
  cp "$1" "$MOSQ/.passwd.new"; cp "$2" "$MOSQ/.acl.new"
  chown mosquitto:mosquitto "$MOSQ/.passwd.new" "$MOSQ/.acl.new" 2>/dev/null || true
  chmod 600 "$MOSQ/.passwd.new" "$MOSQ/.acl.new"
  mv -f "$MOSQ/.acl.new" "$MOSQ/acl"; mv -f "$MOSQ/.passwd.new" "$MOSQ/passwd"
}
install_auth "$f" "$MOSQ/config/acl"   # 缺省（MQTT_DB_AUTH=0）：和以前完全一样，静态账号 + 静态 acl

# ---- 库生成的网关账号（二期第 6 段，计划 §4.5）----
# api 把 passwd / acl 两份生成文件写到共享卷 $MQTT_AUTH_GEN（只读挂进来）。每 MQTT_AUTH_CHECK_S 秒看一次，变了就：
# 校验（头尾标记、条数、每行格式）→ 和静态段合并（静态 passwd + acl.static；同名账号静态优先，库段那行跳过）→
# 原子改名 → SIGHUP（mosquitto 重读密码和 ACL，不断开已有连接）。校验不过沿用上一份；最近一份合格的生成文件
# 留在 $MOSQ/data/authgen（持久卷），broker 重启时生成卷坏了也能用它；都没有时退回静态 acl（= 旧行为）。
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
merge_auth() {   # $1 = 生成文件目录。成功 → 装上合并结果并存一份到 $LASTGOOD；失败 → 什么都不动，返回 1
  src=$1
  gen_ok "$src" passwd && gen_ok "$src" acl || return 1
  m=$MOSQ/.merge; rm -rf "$m"; mkdir -p "$m"
  cp "$f" "$m/passwd"
  cut -d: -f1 "$f" > "$m/static-users"
  sed '1d;$d' "$src/passwd" | grep ':' | while IFS= read -r line; do
    if grep -qxF "${line%%:*}" "$m/static-users"; then echo "entrypoint: 库段账号 ${line%%:*} 和静态账号同名，跳过库段" >&2
    else printf '%s\n' "$line"; fi
  done >> "$m/passwd"
  { cat "$MOSQ/config/acl.static"; echo; sed '1d;$d' "$src/acl"; } > "$m/acl"
  # 静态账号一个都不能少（防止合并出错把 ingest 弄丢）
  while IFS= read -r u; do grep -q "^$u:" "$m/passwd" || return 1; done < "$m/static-users"
  grep -qx 'user ingest' "$m/acl" || return 1
  install_auth "$m/passwd" "$m/acl"
  if [ "$src" != "$LASTGOOD" ]; then
    mkdir -p "$LASTGOOD"; cp "$src/passwd" "$LASTGOOD/.passwd.new"; cp "$src/acl" "$LASTGOOD/.acl.new"
    chmod 600 "$LASTGOOD/.passwd.new" "$LASTGOOD/.acl.new"
    mv -f "$LASTGOOD/.acl.new" "$LASTGOOD/acl"; mv -f "$LASTGOOD/.passwd.new" "$LASTGOOD/passwd"
  fi
  rm -rf "$m"
}
gen_sig() { cat "$GEN/passwd" "$GEN/acl" 2>/dev/null | cksum; }
if [ "${MQTT_DB_AUTH:-0}" = 1 ]; then
  if merge_auth "$GEN"; then echo "entrypoint: 已合并库生成的网关账号（$GEN）"
  elif merge_auth "$LASTGOOD"; then echo "entrypoint: WARNING 生成文件不合格，沿用上一份（$LASTGOOD）" >&2
  else echo "entrypoint: WARNING 没有合格的库生成文件，只用静态账号和静态 acl" >&2; fi
  (
    last=$(gen_sig); bad=""
    while sleep "${MQTT_AUTH_CHECK_S:-5}"; do
      now=$(gen_sig)
      [ "$now" = "$last" ] && continue
      if merge_auth "$GEN"; then
        last=$now; bad=""
        echo "entrypoint: 网关账号文件有变化，已合并，通知 broker 重载（SIGHUP）"
        kill -HUP $$
      elif [ "$now" != "$bad" ]; then
        bad=$now   # 同一份坏文件只报一次
        echo "entrypoint: WARNING 生成文件不合格（空、截断或格式不对），沿用上一份" >&2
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
exec mosquitto -c "$MOSQ_CONF"
