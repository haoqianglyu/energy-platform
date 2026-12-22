#!/bin/sh
# 在生产服务器上以 root 执行一次：写配置、装 systemd 定时器。幂等，不覆盖已有配置。
#   sh /opt/newco/deploy/ops/install.sh
# 装完默认只检查、不发通知；要发就在 /etc/newco-ops.env 里填 OPS_NOTIFY_URL（是密钥，不进仓库；留着单引号），再跑一次 ops-check.sh --test-notify。
# 卸载：systemctl disable --now newco-ops.timer；rm /etc/systemd/system/newco-ops.service /etc/systemd/system/newco-ops.timer /etc/newco-ops.env；systemctl daemon-reload；rm /var/lib/newco-ops/*（目录留着：api 容器挂着它，删了要重建 api）
set -eu
R=${OPS_INSTALL_ROOT:-}   # 只给测试用：把下面的 /etc、/var 换到一个临时目录下；生产不设
mkdir -p "$R/var/lib/newco-ops" "$R/etc/systemd/system"
chmod 755 "$R/var/lib/newco-ops"
[ -f "$R/etc/newco-ops.env" ] || (umask 077; cat > "$R/etc/newco-ops.env" <<'CONF'
OPS_HOST_ALIAS=platform
OPS_NOTIFY_URL=''
OPS_NOTIFY_FORMAT=json
OPS_SERVICES="db mosquitto ingest api agent caddy"
OPS_SIM_STATIONS=''
NEWCO_DIR=/opt/newco
CONF
)
chmod 600 "$R/etc/newco-ops.env"
install -m 644 "$(dirname "$0")/newco-ops.service" "$(dirname "$0")/newco-ops.timer" "$R/etc/systemd/system/"
systemctl daemon-reload
systemctl enable --now newco-ops.timer
systemctl start newco-ops.service
systemctl list-timers newco-ops.timer --no-pager
