#!/bin/sh
# 在服务器 /opt/newco 执行（deploy.sh 自动跑，幂等）：建初始平台管理员 admin（platform_admin，管辖范围 = 整个平台）。
# 密码取 .env 的 ADMIN_INITIAL_PASSWORD，在 api 镜像里算 argon2id 哈希（经 stdin 传，不出现在命令行），只把哈希写库。
# 只在 admin 还没有密码时写入：之后改过的密码不会被覆盖。未设置该变量则跳过。
set -eu
cd "$(dirname "$0")/.."
PW=$(sed -n 's/^ADMIN_INITIAL_PASSWORD=//p' .env | tail -n 1)
if [ -z "$PW" ] || [ "$PW" = "CHANGE_ME" ]; then echo "seed-admin: ADMIN_INITIAL_PASSWORD not set, skip"; exit 0; fi
HAS=$(docker compose exec -T db psql -qtA -U postgres -d newco -c \
  "SELECT count(*) FROM users WHERE login = 'admin' AND password_hash IS NOT NULL")
if [ "$HAS" != "0" ]; then echo "seed-admin: admin already has a password, keep it"; exit 0; fi
HASH=$(printf '%s' "$PW" | docker compose run --rm --no-deps -T api python -m newco.auth hash)
docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco -v hash="$HASH" <<'SQL'
INSERT INTO users (tenant_id, login, display_name, password_hash) VALUES (NULL, 'admin', '平台管理员', :'hash')
  ON CONFLICT (login) DO UPDATE SET password_hash = EXCLUDED.password_hash WHERE users.password_hash IS NULL;
INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id, station_id)
  SELECT id, NULL, 'platform_admin', NULL, NULL FROM users WHERE login = 'admin' ON CONFLICT DO NOTHING;
SQL
echo "seed-admin: admin seeded"
