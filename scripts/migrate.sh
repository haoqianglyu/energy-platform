#!/bin/sh
# 在服务器 /opt/newco 执行：对已有数据卷补跑幂等的表结构脚本（新数据卷由 initdb 自动执行，不需要这一步）。
# 只补跑 40 以后（含 50-auth、60-lab-station、70-org-tree）的脚本（10/20/30 含 CREATE ROLE / 演示数据，不幂等）。
set -eu
cd "$(dirname "$0")/.."
# 大模型中转（98-llm.sql）暂缓（11-14 决定 agent 先在云端跑）：COMPOSE_PROFILES 不含 llm-relay 时不补跑它
PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' .env 2>/dev/null | tail -n 1 | tr -d "\"' ")
for f in deploy/db/init/[4-9]*.sql; do
  case "$f:,$PROFILES," in
    *98-llm.sql:*,llm-relay,*) ;;
    *98-llm.sql:*) echo "migrate: skip $f（llm-relay 未启用）"; continue ;;
  esac
  echo "migrate: $f"
  docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco < "$f"
done
# 后加的库账号（98-llm.sql / 99-agent.sql 建无密码角色）：密码从 .env 设置，每次都设（幂等；改了 .env 后重跑即生效）。
# 经标准输入传给 psql，不出现在命令行参数里。
for pair in newco_llm:LLM_DB_PASSWORD newco_agent:AGENT_DB_PASSWORD; do
  role=${pair%%:*}; var=${pair#*:}
  exists=$(docker compose exec -T db psql -qtA -U postgres -d newco -c "SELECT count(*) FROM pg_roles WHERE rolname = '$role'")
  if [ "$exists" = "0" ]; then echo "migrate: 角色 $role 不存在，跳过"; continue; fi
  pw=$(sed -n "s/^$var=//p" .env | tail -n 1)
  if [ -z "$pw" ]; then echo "migrate: .env 没有 $var，跳过 $role 密码（先跑 scripts/init-secrets.sh）" >&2; continue; fi
  case "$pw" in *"'"*) echo "migrate: $var 含单引号，拒绝" >&2; exit 1 ;; esac
  printf "ALTER ROLE %s LOGIN PASSWORD '%s';\n" "$role" "$pw" | docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco
  echo "migrate: $role password set"
done
