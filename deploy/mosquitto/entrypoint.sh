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
f=$MOSQ/passwd
rm -f "$f"
mosquitto_passwd -c -b "$f" ingest "$MQTT_INGEST_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-01 "$MQTT_GATEWAY_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-02 "$MQTT_GW_SIM_02_PASSWORD"
mosquitto_passwd -b "$f" gw-lab-01 "$MQTT_GW_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" ug65-lab-01 "$MQTT_UG65_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" gw-chiller-01 "$MQTT_GW_CHILLER_01_PASSWORD"
# ACL 也拷一份到容器内并收紧权限（挂载的文件属主是宿主机用户，mosquitto 2.x 会告警，以后版本会拒绝加载）
cp "$MOSQ/config/acl" "$MOSQ/acl"
chown mosquitto:mosquitto "$f" "$MOSQ/acl" 2>/dev/null || true
chmod 600 "$f" "$MOSQ/acl"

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
