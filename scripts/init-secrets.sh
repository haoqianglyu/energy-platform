#!/bin/sh
# 在服务器 /opt/newco 下执行：若 .env 不存在，按 .env.example 生成随机密码，权限 600。
# .env 已存在时：已有的值不动，只把 .env.example 里新增的 *=CHANGE_ME 项补上随机值（例如新网关的 MQTT 密码）。
set -eu
cd "$(dirname "$0")/.."
umask 077
if [ -f .env ]; then
  grep '=CHANGE_ME$' .env.example | while IFS= read -r line; do
    k=${line%%=*}
    if ! grep -q "^$k=" .env; then echo "$k=$(openssl rand -hex 24)" >> .env; echo "init-secrets: added $k"; fi
  done
  chmod 600 .env
  echo ".env exists, keep existing values"; exit 0
fi
while IFS= read -r line; do
  case "$line" in
    *=CHANGE_ME) echo "${line%%=*}=$(openssl rand -hex 24)" ;;
    *) echo "$line" ;;
  esac
done < .env.example > .env
chmod 600 .env
echo "generated .env"
