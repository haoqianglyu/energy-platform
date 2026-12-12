#!/bin/sh
# 在服务器 /opt/newco 执行（deploy.sh 自动跑，幂等）：给测试账号设密码。
# 账号和管辖范围由 deploy/db/init/60-lab-station.sql、70-org-tree.sql 建（无密码）；密码取 .env 的 <LOGIN 大写>_PASSWORD，
# .env 里没有就生成随机值追加进去（.env 保持 600）。只在账号还没有密码时写哈希：之后改过的密码不会被覆盖。
set -eu
cd "$(dirname "$0")/.."
umask 077
# agent_demo = 示例代理商管理员（99b-agent-org.sql 建，agent_admin @ 示例代理商（无锡））
# ai-agent = AI 巡检的只读平台账号（99-agent.sql 建，viewer @ 实验台），密码 AGENT_API_PASSWORD 只注入 agent 容器
for pair in lab:LAB_PASSWORD viewer:VIEWER_PASSWORD east:EAST_PASSWORD ai-agent:AGENT_API_PASSWORD agent_demo:AGENT_DEMO_PASSWORD; do
  login=${pair%%:*}; var=${pair#*:}
  PW=$(sed -n "s/^$var=//p" .env | tail -n 1)
  if [ -z "$PW" ] || [ "$PW" = "CHANGE_ME" ]; then
    PW=$(openssl rand -hex 12)
    printf '%s=%s\n' "$var" "$PW" >> .env
    echo "seed-test-users: generated $var in .env"
  fi
  HAS=$(docker compose exec -T db psql -qtA -U postgres -d newco \
    -c "SELECT count(*) FROM users WHERE login = '$login' AND password_hash IS NOT NULL")
  if [ "$HAS" != "0" ]; then echo "seed-test-users: $login already has a password, keep it"; continue; fi
  HASH=$(printf '%s' "$PW" | docker compose run --rm --no-deps -T api python -m newco.auth hash)
  docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco -v hash="$HASH" -v login="$login" <<'SQL'
UPDATE users SET password_hash = :'hash' WHERE login = :'login' AND password_hash IS NULL;
SQL
  echo "seed-test-users: $login seeded"
done
# ai-chat = 看板问答的全站只读账号（99zt 登记），密码 AGENT_CHAT_API_PASSWORD 只注入 agent 容器。和上面不同：.env 没配就不生成、
# 不写哈希，账号登不上（没密码 = 关，规划 P2-12c）。同样只在账号还没有密码时写，不覆盖。
PW=$(sed -n "s/^AGENT_CHAT_API_PASSWORD=//p" .env | tail -n 1)
if [ -z "$PW" ] || [ "$PW" = "CHANGE_ME" ]; then
  echo "seed-test-users: AGENT_CHAT_API_PASSWORD not set, ai-chat stays without password"
else
  HAS=$(docker compose exec -T db psql -qtA -U postgres -d newco \
    -c "SELECT count(*) FROM users WHERE login = 'ai-chat' AND password_hash IS NOT NULL")
  if [ "$HAS" != "0" ]; then echo "seed-test-users: ai-chat already has a password, keep it"; else
    HASH=$(printf '%s' "$PW" | docker compose run --rm --no-deps -T api python -m newco.auth hash)
    docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco -v hash="$HASH" <<'SQL'
UPDATE users SET password_hash = :'hash' WHERE login = 'ai-chat' AND password_hash IS NULL;
SQL
    echo "seed-test-users: ai-chat seeded"
  fi
fi
chmod 600 .env
