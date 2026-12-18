#!/bin/sh
# 在开发机执行：同步代码到目标服务器 /opt/newco 并重建启动（不同步 .git、.env、node_modules）。
# 前端在 caddy 镜像构建时编译（deploy/caddy/Dockerfile），本地不用先 build。
#
# 目标机（12 月迁到 keduyun 账号的 ECS）：
#   sh scripts/deploy.sh            # 默认 prod = 杭州 ECS keduyun-prod（47.114.96.183，https://iot.cosyhome.com.cn + https://data.keduyun.cn + https://data.keducloud.com.cn），主
#   sh scripts/deploy.sh hk         # hk = 香港 newco-hk（47.82.96.199，https://iot.haoqianglyu.com），备用，2026-12-12 到期不续
#   TARGET=hk sh scripts/deploy.sh  # 同上；HOST / SITE_DOMAIN / SERVER_IP / ADMIN_DOMAIN / SITE_DOMAIN_ALT / ADMIN_DOMAIN_ALT / SITE_DOMAIN_ALT2 / ADMIN_DOMAIN_ALT2 也可单独用环境变量覆盖
#   cn = 旧杭州轻量 newco-cn（121.196.41.234）已退役：写入服务停了、留作回退到 2026-12-13 到期，拒绝部署
#        （部署会 up -d 把停掉的 ingest / api / 模拟网关重新拉起，旧库和新库同时写就分叉了）
#   DEPLOY_PRINT_TARGET=1 sh scripts/deploy.sh [目标]   # 只打印解析出的目标机（不检查分支、不连服务器），测试用
# 域名 / IP 写进服务器 .env（SITE_DOMAIN / SERVER_IP，Caddyfile 用）；prod 另写 PIP_INDEX_URL / NPM_REGISTRY（阿里云 PyPI、npmmirror）。
#
# 只从 main 部署（Fable 审查，11-15）：开头检查 ① 当前分支是 main（或 detached HEAD，例如快照 worktree）② 工作区干净
# （含未跟踪文件，rsync 会把它们一起传上去）③ git fetch 成功且 HEAD == origin/main。任一不满足就中止（fetch 失败也算）。紧急绕过：ALLOW_NON_MAIN=1 sh scripts/deploy.sh（会打醒目警告，
# 并在部署记录里标 override）。部署成功后往服务器 /opt/newco/DEPLOYED 追加一行「时间 SHA 分支 目标 [override]」，回滚时按它找版本。
#
# 模拟服务（审查 E9，11-12）：
# - 起哪些模拟由服务器 /opt/newco/.env 的 COMPOSE_PROFILES 决定（首次自动写 sim,lab-sim）：
#     sim     = 1、2 号模拟站（simulator / collector / simulator-02 / collector-02）
#     lab-sim = 实验台模拟（simulator-lab / collector-lab）；实验台接真网关后从 COMPOSE_PROFILES 去掉
# - 部署默认不重启正在跑的模拟器 / 模拟网关（--no-recreate），只补起没在跑的；模拟器代码改了要重启：RESTART_SIM=1 sh scripts/deploy.sh
# - 业务服务（默认 mosquitto ingest api agent caddy）每次按新镜像 / 配置重建（compose 只重建有变化的）；agent = 云端 AI 巡检，
#   镜像更新后要重建才会用上新代码。只想动其中几个：SERVICES="api agent" sh scripts/deploy.sh（例如不想重启采集链路 ingest / mosquitto）
# - 互斥检查：config/site-lab.yaml 的 data_source 不是 simulated 而 COMPOSE_PROFILES 里还有 lab-sim → 中止（防止模拟网关和真网关抢同一个 MQTT 身份）
set -eu
cd "$(dirname "$0")/.."
TARGET=${1:-${TARGET:-prod}}
case "$TARGET" in
  prod) D_HOST=keduyun-prod; D_DOMAIN=iot.cosyhome.com.cn; D_IP=47.114.96.183; D_ADMIN=controliot.cosyhome.com.cn
      D_SITE_ALT=data.keduyun.cn; D_ADMIN_ALT=control.keduyun.cn   # 第二套域名（12-04 备案通过），和老域名并行
      D_SITE_ALT2=data.keducloud.com.cn; D_ADMIN_ALT2=control.keducloud.com.cn   # 第三套域名（12-08），三套并行
      D_MIRRORS='PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ NPM_REGISTRY=https://registry.npmmirror.com/ CADDY_DOCKERFILE=deploy/caddy/Dockerfile.prebuilt'
      PREBUILT_WEB=1 ;;   # 国内机拉不到 node 镜像：前端在开发机 build，web/dist 随 rsync 上传
  cn) echo "目标 cn（旧杭州轻量 newco-cn，121.196.41.234）已退役：写入服务已停、只留作回退，不再部署。部署到新机：sh scripts/deploy.sh（= prod）" >&2; exit 2 ;;
  hk) D_HOST=newco-hk; D_DOMAIN=iot.haoqianglyu.com; D_IP=47.82.96.199; D_ADMIN=admin.localhost; D_SITE_ALT=data.localhost; D_ADMIN_ALT=control.localhost; D_SITE_ALT2=data2.localhost; D_ADMIN_ALT2=control2.localhost; D_MIRRORS='CADDY_DOCKERFILE=deploy/caddy/Dockerfile'; PREBUILT_WEB=0 ;;
  *) echo "未知目标 ${TARGET}（prod | hk）" >&2; exit 2 ;;
esac
HOST=${HOST:-$D_HOST}
SITE_DOMAIN=${SITE_DOMAIN:-$D_DOMAIN}
SERVER_IP=${SERVER_IP:-$D_IP}
# 管理平台子域（Caddy 第二个站点 + api 写请求 Origin 白名单）。hk 没有管理子域，用占位 admin.localhost
ADMIN_DOMAIN=${ADMIN_DOMAIN:-$D_ADMIN}
# 第二、三套域名（Caddy 第三到六个站点；同一套后端，互跳只在同一套域名之间）。hk 没有，用 *.localhost 占位
SITE_DOMAIN_ALT=${SITE_DOMAIN_ALT:-$D_SITE_ALT}
ADMIN_DOMAIN_ALT=${ADMIN_DOMAIN_ALT:-$D_ADMIN_ALT}
SITE_DOMAIN_ALT2=${SITE_DOMAIN_ALT2:-$D_SITE_ALT2}
ADMIN_DOMAIN_ALT2=${ADMIN_DOMAIN_ALT2:-$D_ADMIN_ALT2}
# 按主机也拦一次：HOST= 覆盖成旧机（别名 / IP / user@ / 带前导零的 IP / ~/.ssh/config 里指向旧 IP 的别名）同样拒绝
# （自审建议 1、Opus 第 1 轮建议 2）。ssh -G 只读本地配置、不连网络
ip4norm() { awk -F. 'NF == 4 && $0 ~ /^[0-9.]+$/ { printf "%d.%d.%d.%d\n", $1, $2, $3, $4; next } { print }'; }
H_NAME=$(printf '%s\n' "${HOST#*@}" | ip4norm)
H_RESOLVED=$(ssh -G "$HOST" 2>/dev/null | awk '/^hostname /{ print $2; exit }' | ip4norm) || H_RESOLVED=''
for h in "$H_NAME" "$H_RESOLVED"; do
  case "$h" in
    newco-cn|121.196.41.234)
      echo "HOST=${HOST} 是已退役的旧杭州轻量 newco-cn：不再部署。部署到新机：sh scripts/deploy.sh（= prod）" >&2; exit 2 ;;
  esac
done
if [ "${DEPLOY_PRINT_TARGET:-0}" = 1 ]; then
  echo "TARGET=$TARGET HOST=$HOST SITE_DOMAIN=$SITE_DOMAIN SERVER_IP=$SERVER_IP ADMIN_DOMAIN=$ADMIN_DOMAIN SITE_DOMAIN_ALT=$SITE_DOMAIN_ALT ADMIN_DOMAIN_ALT=$ADMIN_DOMAIN_ALT SITE_DOMAIN_ALT2=$SITE_DOMAIN_ALT2 ADMIN_DOMAIN_ALT2=$ADMIN_DOMAIN_ALT2 PREBUILT_WEB=$PREBUILT_WEB"
  echo "MIRRORS=$D_MIRRORS"
  echo "（DEPLOY_PRINT_TARGET=1：只打印目标，未部署）" >&2
  exit 0
fi
ALLOW_NON_MAIN=${ALLOW_NON_MAIN:-0}
GUARD_FAIL=''
# 显式 refspec：单分支克隆 / 自定义 remote.origin.fetch 时也一定更新 origin/main；fetch 失败记为检查不通过（Codex 审查 4、7）
if git fetch --quiet origin +refs/heads/main:refs/remotes/origin/main && ORIGIN_MAIN=$(git rev-parse --verify --quiet refs/remotes/origin/main); then :; else
  ORIGIN_MAIN=''
  GUARD_FAIL="${GUARD_FAIL}  - git fetch origin main 失败，无法确认 origin/main
"
fi
DEPLOY_SHA=$(git rev-parse HEAD)
# 分支名会拼进远端 shell 命令：只保留安全字符，防注入（Codex 审查 2）
DEPLOY_BRANCH=$(git rev-parse --abbrev-ref HEAD | tr -c 'A-Za-z0-9._/\n-' '_')
# detached HEAD（快照 worktree）也允许，只要 SHA 等于 origin/main（Codex 审查 8）
case "$DEPLOY_BRANCH" in main|HEAD) ;; *) GUARD_FAIL="${GUARD_FAIL}  - 当前分支是 ${DEPLOY_BRANCH}，不是 main
" ;; esac
# --untracked-files=all：不受 status.showUntrackedFiles 配置影响；status 本身失败也算不干净（Codex 审查 3）
DIRTY=$(git status --porcelain --untracked-files=all 2>&1) || DIRTY="git status 失败：${DIRTY}"
[ -z "$DIRTY" ] || GUARD_FAIL="${GUARD_FAIL}  - 工作区不干净（有未提交或未跟踪的文件，git status 查看）
"
if [ -n "$ORIGIN_MAIN" ] && [ "$DEPLOY_SHA" != "$ORIGIN_MAIN" ]; then
  GUARD_FAIL="${GUARD_FAIL}  - HEAD ${DEPLOY_SHA} 不等于 origin/main ${ORIGIN_MAIN}（先 git pull / 合并 PR）
"
fi
DEPLOY_NOTE=''
if [ -n "$GUARD_FAIL" ]; then
  if [ "$ALLOW_NON_MAIN" = 1 ]; then
    printf '\n!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n' >&2
    printf '!!! 警告：ALLOW_NON_MAIN=1，绕过 main 部署检查，部署的不是 origin/main：\n%s' "$GUARD_FAIL" >&2
    printf '!!! 只用于紧急修复；事后补 PR 合进 main 并从 main 重新部署。5 秒后继续，Ctrl-C 取消。\n' >&2
    printf '!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n\n' >&2
    sleep 5
    DEPLOY_NOTE=override
    [ -z "$DIRTY" ] || DEPLOY_NOTE=override,dirty
  else
    printf '中止：只允许从最新的 main 部署：\n%s紧急绕过：ALLOW_NON_MAIN=1 sh scripts/deploy.sh\n' "$GUARD_FAIL" >&2
    exit 1
  fi
fi
RESTART_SIM=${RESTART_SIM:-0}
SERVICES=${SERVICES:-mosquitto ingest api agent caddy}
case " $SERVICES " in *[!a-z0-9\ -]*) echo "SERVICES 只能是服务名" >&2; exit 2 ;; esac
# 这些值会拼进远端 shell 命令：只允许安全字符（Codex 审查 2）
case "$RESTART_SIM" in 0|1) ;; *) echo "RESTART_SIM 只能是 0 或 1" >&2; exit 2 ;; esac
for v in "$SITE_DOMAIN" "$SERVER_IP" "$ADMIN_DOMAIN" "$SITE_DOMAIN_ALT" "$ADMIN_DOMAIN_ALT" "$SITE_DOMAIN_ALT2" "$ADMIN_DOMAIN_ALT2"; do
  case "$v" in ''|*[!A-Za-z0-9.:-]*) echo "域名 / IP 含非法字符：$v" >&2; exit 2 ;; esac
done
echo "部署目标：${TARGET} → ${HOST}（https://${SITE_DOMAIN}，${SERVER_IP}） · ${DEPLOY_BRANCH}@${DEPLOY_SHA}"
if [ "$PREBUILT_WEB" = 1 ]; then
  (cd web && { [ -d node_modules ] || npm ci --no-audit --no-fund; } && npm run build)
  DIST_EXCLUDE=''
else
  DIST_EXCLUDE='--exclude web/dist'
fi
# shellcheck disable=SC2086
rsync -az --delete --exclude .git --exclude .env --exclude /secrets --exclude '__pycache__' --exclude runtime --exclude node_modules $DIST_EXCLUDE --exclude .venv --exclude /DEPLOYED --exclude /config-local ./ "$HOST":/opt/newco/
ssh "$HOST" "DEPLOY_SHA=$DEPLOY_SHA DEPLOY_BRANCH='$DEPLOY_BRANCH' DEPLOY_TARGET=$TARGET DEPLOY_NOTE=$DEPLOY_NOTE RESTART_SIM=$RESTART_SIM SERVICES='$SERVICES' ENV_SET='SITE_DOMAIN=$SITE_DOMAIN SERVER_IP=$SERVER_IP ADMIN_DOMAIN=$ADMIN_DOMAIN SITE_DOMAIN_ALT=$SITE_DOMAIN_ALT ADMIN_DOMAIN_ALT=$ADMIN_DOMAIN_ALT SITE_DOMAIN_ALT2=$SITE_DOMAIN_ALT2 ADMIN_DOMAIN_ALT2=$ADMIN_DOMAIN_ALT2 $D_MIRRORS' sh -s" <<'REMOTE'
set -eu
cd /opt/newco
# 主机配置叠加目录（compose 挂给 api / agent，rsync 已排除）：先以部署账号建好，免得 docker 建成 root 属主（之后非 sudo 写不进、旧版 rsync --delete 删不掉而中止）
[ -d config-local ] || install -d -m 755 config-local
sh scripts/init-secrets.sh
# 目标机相关配置写进 .env（有则改、无则加）
for kv in $ENV_SET; do
  k=${kv%%=*}
  if grep -q "^$k=" .env; then sed -i "s|^$k=.*|$kv|" .env; else echo "$kv" >> .env; fi
done
grep -q '^COMPOSE_PROFILES=' .env || echo 'COMPOSE_PROFILES=sim,lab-sim' >> .env
PROFILES=$(grep '^COMPOSE_PROFILES=' .env | tail -1 | cut -d= -f2- | tr -d "\"' ")   # 去掉引号 / 空格（Codex 12）
LAB_SRC=$(sed -n 's/^data_source: *\([a-z_]*\).*/\1/p' config/site-lab.yaml)
case ",$PROFILES," in
  *,lab-sim,*) if [ "$LAB_SRC" != "simulated" ]; then
      echo "中止：site-lab.yaml data_source=${LAB_SRC}（真机），但 .env COMPOSE_PROFILES 仍含 lab-sim。先从 COMPOSE_PROFILES 去掉 lab-sim。" >&2; exit 1; fi ;;
esac
echo "profiles: $PROFILES · 实验台数据源: $LAB_SRC · RESTART_SIM=$RESTART_SIM · 重建: $SERVICES"
docker compose build
# 先用新镜像校验 Caddy 配置（连同服务器本地 /opt/caddy-sites/ 里的独立站点）：不过就停在这里，库和正在跑的服务都还没动。
# 不管 SERVICES 里有没有 caddy 都查：RESTART_SIM=1 时最后的 docker compose up -d 也可能重建它。
# </dev/null：本脚本是从 stdin 喂给 sh 的，不能让 compose run 把后面的内容读走
docker compose run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile </dev/null ||
  { echo "中止：Caddy 配置校验不过（见上方输出；也可能是 /opt/caddy-sites/ 里的文件写错）。还没有改动库和运行中的服务。" >&2; exit 1; }
# db 不在 SERVICES 里时不重建：compose 里 db 段（如新增 initdb 挂载）一变，裸 up 就会 Recreate db，连带业务中断（关口 F 部署时出现过）。
# initdb 脚本只在空库首次初始化时跑，已有库的迁移走下面的 migrate.sh，所以不重建不丢东西；要换 db 镜像 / 配置时显式 SERVICES="db ..."。
case " $SERVICES " in *" db "*) docker compose up -d --wait db ;; *) docker compose up -d --wait --no-recreate db ;; esac
# 分成三行：set -e 不管 a && b 链里前面命令的失败，迁移失败时必须停在这里，不能带着缺约束的库重建业务服务（关口 A Codex 1）
sh scripts/migrate.sh
sh scripts/seed-admin.sh
sh scripts/seed-test-users.sh
# shellcheck disable=SC2086
docker compose up -d --no-deps $SERVICES
# 型号库：pointmap.yaml 模板 → 型号 + 点表版本（设备与告警管理计划 §2.6 第 2 步；幂等，内容没变不新增）。api 没在这次重建里也照样用运行中的容器
# 失败就停（关口 E Codex 必修 2）：不做回填（避免有模板的设备对不上型号被固化成占位型号），记 import-models-failed、非零退出
if ! docker compose exec -T api python -m newco.registry import-models; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET import-models-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：import-models 失败（见上方输出），型号库未更新、未做设备库回填；服务已按新版本运行；已记录到 /opt/newco/DEPLOYED（import-models-failed）" >&2
  exit 1
fi
# 设备库回填：现有设备 / 网关 → device_asset（§2.6 第 3 步；幂等）。要在 import-models 之后（有模板的设备要对上型号）；失败或仍有未登记的就停
# 失败时服务已按新版本在跑：先写部署记录（标 backfill-failed，回滚时知道这次上过线），再停
if ! docker compose exec -T api python -m newco.registry backfill-assets; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET backfill-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：backfill-assets 失败或仍有未登记的设备 / 网关（见上方输出）；已记录到 /opt/newco/DEPLOYED（backfill-failed）" >&2
  exit 1
fi
# 项目设备配置：site-*.yaml 的总线 / 设备 → 库（设备与告警管理计划 §2.6 第 4 步；幂等）。要在 backfill-assets 之后（设备要先有资产）
# 再做等价性检查（关口 F 硬条件：库拼包与 load_site() 差异为零）。任一失败：先写部署记录（import-site-failed / check-site-failed），再非零退出
if ! docker compose exec -T api python -m newco.siteconf import-site; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET import-site-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：import-site 失败（见上方输出），该站已整站回滚、库里配置未更新；服务已按新版本运行；已记录到 /opt/newco/DEPLOYED（import-site-failed）" >&2
  exit 1
fi
if ! docker compose exec -T api python -m newco.siteconf check-site; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET check-site-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：check-site 有差异（见上方输出），库拼出的配置包和 YAML 不一致；服务已按新版本运行（采集仍读 YAML）；已记录到 /opt/newco/DEPLOYED（check-site-failed）" >&2
  exit 1
fi
# 告警规则入库（第 15 段）：YAML → 库（ALARM_RULES_SOURCE = yaml 时全量同步），再逐站比对库与 YAML（yaml 模式必须零差异）。
# 评估仍读 YAML（开关缺省 yaml），所以失败不影响告警；照样先写部署记录再非零退出，免得库带着漂移的规则留到关口 H
if ! docker compose exec -T api python -m newco.alarm_rules seed; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET alarm-rules-seed-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：alarm_rules seed 失败（见上方输出）；告警评估仍读 YAML；已记录到 /opt/newco/DEPLOYED（alarm-rules-seed-failed）" >&2
  exit 1
fi
if ! docker compose exec -T api python -m newco.alarm_rules check; then
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET alarm-rules-check-failed $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
  echo "错误：alarm_rules check 有差异（见上方输出），库里的生效规则和 YAML 不一致；告警评估仍读 YAML；已记录到 /opt/newco/DEPLOYED（alarm-rules-check-failed）" >&2
  exit 1
fi
if [ "$RESTART_SIM" = 1 ]; then docker compose up -d; else docker compose up -d --no-recreate; fi
docker compose ps --format '{{.Name}} {{.Status}}'
# 部署记录（回滚用）：走到这里说明上面每一步都成功（set -e）。rsync 已排除 /DEPLOYED，不会被 --delete 删掉
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $DEPLOY_SHA $DEPLOY_BRANCH $DEPLOY_TARGET $DEPLOY_NOTE" >> /opt/newco/DEPLOYED
echo "已记录到 /opt/newco/DEPLOYED：$DEPLOY_SHA"
REMOTE
