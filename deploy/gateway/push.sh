#!/bin/sh
# 开发机上执行：把网关程序拷到树莓派并执行 install.sh（幂等，改了代码再跑一次就是升级）。
# 云端 MQTT 密码从生产服务器（keduyun-prod）/opt/newco/.env 取（MQTT_GW_LAB_01_PASSWORD 这类，按网关 id 换算），经管道传给
# install.sh --mqtt-password-stdin，不落开发机磁盘、不进命令行参数。
#
#   sh deploy/gateway/push.sh                          # 树莓派 newco-gw01（~/.ssh/config），gw-lab-01，driver sim
#   sh deploy/gateway/push.sh newco-gw01 --driver rtu --reconfigure
#   NO_PASSWORD=1 sh deploy/gateway/push.sh ...        # 只更新程序，不动树莓派上已有的密码
#   SERVER=keduyun-prod GW_ID=gw-lab-01                  # 取密码的服务器 / 网关 id（缺省如左）
set -eu
PI=${1:-newco-gw01}; [ $# -gt 0 ] && shift
SERVER=${SERVER:-keduyun-prod}; GW_ID=${GW_ID:-gw-lab-01}
cd "$(dirname "$0")/../.."
DEST=/tmp/newco-gw-src
echo "==> 拷程序到 $PI:$DEST"
ssh "$PI" "mkdir -p $DEST"
rsync -az --delete --exclude __pycache__ --exclude '*.pyc' -R newco config deploy/gateway requirements-gateway.txt "$PI:$DEST/"
if [ "${NO_PASSWORD:-0}" = 1 ]; then
  ssh -t "$PI" "sudo sh $DEST/deploy/gateway/install.sh --gateway-id $GW_ID $*"
else
  VAR=MQTT_$(echo "$GW_ID" | tr 'a-z-' 'A-Z_')_PASSWORD
  echo "==> 从 $SERVER 取 $VAR"
  ssh "$SERVER" "sed -n 's/^$VAR=//p' /opt/newco/.env" | ssh "$PI" "sudo sh $DEST/deploy/gateway/install.sh --gateway-id $GW_ID --mqtt-password-stdin $*"
fi
