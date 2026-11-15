#!/bin/sh
# 在服务器 /opt/newco 执行：建临时测试库 newco_test（10/30/40–95 初始化脚本），跑数据库集成测试和全部单测，然后删库。
# 不碰业务库 newco。用法：sh scripts/test-db.sh（也可在旁路目录的副本里跑：只要同机有 db 容器和 newco-app:dev 镜像）
set -eu
cd "$(dirname "$0")/.."
. ./.env
PSQL="docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres"
$PSQL -d postgres -c "DROP DATABASE IF EXISTS newco_test" -c "CREATE DATABASE newco_test"
for f in deploy/db/init/10-schema.sql deploy/db/init/30-seed.sql deploy/db/init/[4-9]*.sql; do
  $PSQL -d newco_test < "$f" > /dev/null
done
docker run --rm --network newco_default -e TEST_DB_DSN="postgresql://postgres:${POSTGRES_PASSWORD}@db/newco_test" \
  -v "$PWD/tests:/app/tests:ro" -v "$PWD/newco:/app/newco:ro" -v "$PWD/config:/app/config:ro" -v "$PWD/deploy:/app/deploy:ro" -w /app newco-app:dev \
  python -m unittest discover -s tests || { $PSQL -d postgres -c "DROP DATABASE newco_test"; exit 1; }
$PSQL -d postgres -c "DROP DATABASE newco_test"
