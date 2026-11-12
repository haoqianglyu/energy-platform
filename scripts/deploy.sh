#!/bin/sh
# 在开发机执行：同步代码到 newco-hk:/opt/newco 并重建启动（不同步 .git、.env、node_modules）。
# 前端在 caddy 镜像构建时编译（deploy/caddy/Dockerfile），本地不用先 build。
#
# 模拟服务（审查 E9，11-12）：
# - 起哪些模拟由服务器 /opt/newco/.env 的 COMPOSE_PROFILES 决定（首次自动写 sim,lab-sim）：
#     sim     = 1、2 号模拟站（simulator / collector / simulator-02 / collector-02）
#     lab-sim = 实验台模拟（simulator-lab / collector-lab）；实验台接真网关后从 COMPOSE_PROFILES 去掉
# - 部署默认不重启正在跑的模拟器 / 模拟网关（--no-recreate），只补起没在跑的；模拟器代码改了要重启：RESTART_SIM=1 sh scripts/deploy.sh
# - 互斥检查：config/site-lab.yaml 的 data_source 不是 simulated 而 COMPOSE_PROFILES 里还有 lab-sim → 中止（防止模拟网关和真网关抢同一个 MQTT 身份）
set -eu
HOST=${HOST:-newco-hk}
RESTART_SIM=${RESTART_SIM:-0}
cd "$(dirname "$0")/.."
rsync -az --delete --exclude .git --exclude .env --exclude '__pycache__' --exclude runtime --exclude node_modules --exclude web/dist --exclude .venv ./ "$HOST":/opt/newco/
ssh "$HOST" "RESTART_SIM=$RESTART_SIM sh -s" <<'REMOTE'
set -eu
cd /opt/newco
sh scripts/init-secrets.sh
grep -q '^COMPOSE_PROFILES=' .env || echo 'COMPOSE_PROFILES=sim,lab-sim' >> .env
PROFILES=$(grep '^COMPOSE_PROFILES=' .env | tail -1 | cut -d= -f2- | tr -d "\"' ")   # 去掉引号 / 空格（Codex 12）
LAB_SRC=$(sed -n 's/^data_source: *\([a-z_]*\).*/\1/p' config/site-lab.yaml)
case ",$PROFILES," in
  *,lab-sim,*) if [ "$LAB_SRC" != "simulated" ]; then
      echo "中止：site-lab.yaml data_source=$LAB_SRC（真机），但 .env COMPOSE_PROFILES 仍含 lab-sim。先从 COMPOSE_PROFILES 去掉 lab-sim。" >&2; exit 1; fi ;;
esac
echo "profiles: $PROFILES · 实验台数据源: $LAB_SRC · RESTART_SIM=$RESTART_SIM"
docker compose build
docker compose up -d --wait db
sh scripts/migrate.sh && sh scripts/seed-admin.sh && sh scripts/seed-test-users.sh
docker compose up -d --no-deps mosquitto ingest api caddy
if [ "$RESTART_SIM" = 1 ]; then docker compose up -d; else docker compose up -d --no-recreate; fi
docker compose ps --format '{{.Name}} {{.Status}}'
REMOTE
