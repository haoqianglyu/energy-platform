#!/bin/sh
# 启动时用环境变量（来自 /opt/newco/.env）生成密码文件，密码不落到 git 和配置目录。
set -eu
: "${MQTT_INGEST_PASSWORD:?}" "${MQTT_GATEWAY_PASSWORD:?}" "${MQTT_GW_SIM_02_PASSWORD:?}" "${MQTT_GW_LAB_01_PASSWORD:?}" "${MQTT_UG65_LAB_01_PASSWORD:?}" "${MQTT_GW_CHILLER_01_PASSWORD:?}"
umask 077
f=/mosquitto/passwd
rm -f "$f"
mosquitto_passwd -c -b "$f" ingest "$MQTT_INGEST_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-01 "$MQTT_GATEWAY_PASSWORD"
mosquitto_passwd -b "$f" gw-sim-02 "$MQTT_GW_SIM_02_PASSWORD"
mosquitto_passwd -b "$f" gw-lab-01 "$MQTT_GW_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" ug65-lab-01 "$MQTT_UG65_LAB_01_PASSWORD"
mosquitto_passwd -b "$f" gw-chiller-01 "$MQTT_GW_CHILLER_01_PASSWORD"
# ACL 也拷一份到容器内并收紧权限（挂载的文件属主是宿主机用户，mosquitto 2.x 会告警，以后版本会拒绝加载）
cp /mosquitto/config/acl /mosquitto/acl
chown mosquitto:mosquitto "$f" /mosquitto/acl
chmod 600 "$f" /mosquitto/acl
exec mosquitto -c /mosquitto/config/mosquitto.conf
