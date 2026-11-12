#!/bin/sh
# 在服务器 /opt/newco 执行：预灌 / 清除模拟历史（newco/backfill.py）。用 postgres 账号（需要写和删）。
#   sh scripts/sim-history.sh fill st-demo-01 st-demo-02 st-lab-01          # 预灌 14 天（已灌过的站自动跳过）
#   sh scripts/sim-history.sh purge st-lab-01 --backfill-only --yes         # 只删预灌的（time_quality = SIM_BACKFILL）
#   sh scripts/sim-history.sh purge st-lab-01 --before 2026-11-20T09:00+08:00 --yes   # 接真设备前：删切换时刻之前的全部模拟数据
set -eu
cd "$(dirname "$0")/.."
. ./.env
docker compose run --rm --no-deps -e DB_USER=postgres -e DB_PASSWORD="$POSTGRES_PASSWORD" -e DIAG_WORKER=0 \
  api python -m newco.backfill "$@"
# 诊断任务在 api 进程里缓存了泄漏时间槽：清除 / 重灌后重启 api，避免旧槽写回诊断结果（Codex 11）
[ "$1" = purge ] || [ "$1" = fill ] && docker compose restart api
