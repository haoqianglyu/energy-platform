#!/bin/sh
# 在服务器 /opt/newco 执行：对已有数据卷补跑幂等的表结构脚本（新数据卷由 initdb 自动执行，不需要这一步）。
# 只补跑 40 以后（含 50-auth、60-lab-station、70-org-tree）的脚本（10/20/30 含 CREATE ROLE / 演示数据，不幂等）。
set -eu
cd "$(dirname "$0")/.."
for f in deploy/db/init/[4-9]*.sql; do
  echo "migrate: $f"
  docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco < "$f"
done
