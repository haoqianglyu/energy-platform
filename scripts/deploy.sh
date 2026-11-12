#!/bin/sh
# 在开发机执行：同步代码到 newco-hk:/opt/newco 并重建启动（不同步 .git、.env、node_modules）。
# 前端在 caddy 镜像构建时编译（deploy/caddy/Dockerfile），本地不用先 build。
set -eu
HOST=${HOST:-newco-hk}
cd "$(dirname "$0")/.."
rsync -az --delete --exclude .git --exclude .env --exclude '__pycache__' --exclude runtime --exclude node_modules --exclude web/dist ./ "$HOST":/opt/newco/
# 先起数据库并补跑表结构（scripts/migrate.sh，幂等）、建初始管理员和测试账号密码（seed-admin.sh / seed-test-users.sh，幂等），再起其他服务
ssh "$HOST" 'cd /opt/newco && sh scripts/init-secrets.sh && docker compose --profile sim build \
  && docker compose up -d --wait db && sh scripts/migrate.sh && sh scripts/seed-admin.sh && sh scripts/seed-test-users.sh \
  && docker compose --profile sim up -d && docker compose ps'
