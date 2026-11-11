#!/bin/sh
# 在服务器 /opt/newco 下执行：若 .env 不存在，按 .env.example 生成随机密码，权限 600。
set -eu
cd "$(dirname "$0")/.."
if [ -f .env ]; then echo ".env exists, keep it"; exit 0; fi
umask 077
while IFS= read -r line; do
  case "$line" in
    *=CHANGE_ME) echo "${line%%=*}=$(openssl rand -hex 24)" ;;
    *) echo "$line" ;;
  esac
done < .env.example > .env
chmod 600 .env
echo "generated .env"
