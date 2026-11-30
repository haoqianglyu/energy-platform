#!/bin/sh
# 在生产服务器上以 root 执行一次：装 age、写配置、装 systemd 定时器。幂等。
#   sh /opt/newco/deploy/backup/install.sh <age 公钥（age1…）>
# 私钥（AGE-SECRET-KEY-…）不要放到服务器上：开发机钥匙串 + 离线一份。
set -eu
PUB=${1:?用法：install.sh <age 公钥>}
case "$PUB" in age1*) ;; *) echo "不像 age 公钥：$PUB" >&2; exit 2 ;; esac
command -v age >/dev/null || { apt-get update -qq && apt-get install -y -qq age; }
umask 077
mkdir -p /etc/newco-backup /var/backups/newco /var/lib/newco-backup
touch /etc/newco-backup/age-recipients.txt
grep -qxF "$PUB" /etc/newco-backup/age-recipients.txt || echo "$PUB" >> /etc/newco-backup/age-recipients.txt   # 追加，不覆盖手工加的其他接收方
[ -f /etc/newco-backup.env ] || cat > /etc/newco-backup.env <<CONF
BACKUP_BUCKET=keduyun-newco-backup-hz
BACKUP_ENDPOINT=oss-cn-hangzhou-internal.aliyuncs.com
BACKUP_AGE_RECIPIENTS=/etc/newco-backup/age-recipients.txt
BACKUP_WORK=/var/backups/newco
NEWCO_DIR=/opt/newco
CONF
install -m 644 "$(dirname "$0")/newco-backup.service" "$(dirname "$0")/newco-backup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now newco-backup.timer
systemctl list-timers newco-backup.timer --no-pager
