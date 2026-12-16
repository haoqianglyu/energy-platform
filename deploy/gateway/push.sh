#!/bin/sh
# 开发机上执行：给一台网关打包、拷过去、执行 install.sh（幂等，提交了代码再跑一次就是升级）。
# 包从已提交的代码打（HEAD，没提交的改动不进包），是没签名的开发包；正式网关用发布页下载的包和清单（PACKAGE / MANIFEST）。
# 云端 MQTT 密码从生产服务器（keduyun-prod）/opt/newco/.env 取（MQTT_GW_LAB_01_PASSWORD 这类，按网关 id 换算），经管道传给
# install.sh --mqtt-password-stdin，不落开发机磁盘、不进命令行参数。
#
#   sh deploy/gateway/push.sh                          # 树莓派 newco-gw01（~/.ssh/config），gw-lab-01，driver sim
#   sh deploy/gateway/push.sh newco-gw01 --driver rtu --reconfigure
#   NO_PASSWORD=1 sh deploy/gateway/push.sh ...        # 只更新程序，不动网关上已有的密码
#   PACKAGE=包 MANIFEST=清单 sh deploy/gateway/push.sh ...    # 不现打，用这个包；不给 MANIFEST 就当开发包
#   SERVER=keduyun-prod GW_ID=gw-lab-01                  # 取密码的服务器 / 网关 id（缺省如左）
set -eu
PI=${1:-newco-gw01}; [ $# -gt 0 ] && shift
SERVER=${SERVER:-keduyun-prod}; GW_ID=${GW_ID:-gw-lab-01}; PACKAGE=${PACKAGE:-}; MANIFEST=${MANIFEST:-}
case "$PACKAGE" in ""|/*) ;; *) PACKAGE=$PWD/$PACKAGE ;; esac
case "$MANIFEST" in ""|/*) ;; *) MANIFEST=$PWD/$MANIFEST ;; esac
cd "$(dirname "$0")/../.."
KIT=$(mktemp -d); trap 'rm -rf "$KIT"' EXIT; trap 'exit 130' INT TERM HUP
if [ -z "$PACKAGE" ]; then
  T=$(ssh "$PI" 'echo "$(uname -m):$(/usr/bin/python3 -c "import sys; print(\"%d.%d\" % sys.version_info[:2])")"')
  echo "==> 打包 $(git rev-parse --short HEAD)（$T）"
  [ -z "$(git status --porcelain -- newco config deploy/gateway requirements-gateway.lock)" ] || echo "    有没提交的改动，不会进包" >&2
  python3 -I scripts/ota-build.py --target "$T" --wheels "${XDG_CACHE_HOME:-$HOME/.cache}/newco-ota-wheels" --out "$KIT/pkg"
  PACKAGE=$(ls "$KIT"/pkg/*.tar.gz)
fi
set -- --package "$(basename "$PACKAGE")" "$@"
if [ -n "$MANIFEST" ]; then set -- --manifest release.json "$@"; cp "$MANIFEST" "$KIT/release.json"; else set -- --dev "$@"; fi
cp "$PACKAGE" deploy/gateway/install.sh deploy/gateway/guard.sh newco/gwinstall_cfg.py config/ota-release-keys.json "$KIT/"
rm -rf "$KIT/pkg"
DEST=/tmp/newco-gw-kit
echo "==> 拷到 $PI:$DEST"
rsync -az --delete "$KIT/" "$PI:$DEST/"
if [ "${NO_PASSWORD:-0}" = 1 ]; then
  ssh -t "$PI" "cd $DEST && sudo sh install.sh --gateway-id $GW_ID $*"
else
  VAR=MQTT_$(echo "$GW_ID" | tr 'a-z-' 'A-Z_')_PASSWORD
  echo "==> 从 $SERVER 取 $VAR"
  ssh "$SERVER" "sed -n 's/^$VAR=//p' /opt/newco/.env" | ssh "$PI" "cd $DEST && sudo sh install.sh --gateway-id $GW_ID --mqtt-password-stdin $*"
fi
