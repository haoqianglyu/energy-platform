#!/bin/sh
# 在服务器 /opt/newco 执行：大模型中转用量汇总（llm_call，只有元数据）。
#   sh scripts/llm-usage.sh [--station st-lab-01] [--days 7]
set -eu
cd "$(dirname "$0")/.."
ST=""; DAYS=7
while [ $# -gt 0 ]; do
  case "$1" in --station) ST=$2; shift ;; --days) DAYS=$2; shift ;; *) echo "未知参数 $1" >&2; exit 2 ;; esac; shift
done
case "$ST$DAYS" in *"'"*) exit 2 ;; esac
W="c.ts >= now() - interval '$DAYS days'"; [ -n "$ST" ] && W="$W AND s.code = '$ST'"
PSQL="docker compose exec -T db psql -q -U postgres -d newco -P pager=off"
LIMIT=$(sed -n 's/^ *daily_cny: *\([0-9.]*\).*/\1/p' config/llm.yaml | head -1)
echo "== 每站今日 / 本月花费（估算，元；日上限 ${LIMIT:-?}，以阿里云账单为准）"
$PSQL -c "SELECT s.code AS station,
  round(sum(c.cost_cny) FILTER (WHERE c.ts >= date_trunc('day', now() AT TIME ZONE s.timezone) AT TIME ZONE s.timezone), 4) AS today_cny,
  round(sum(c.cost_cny) FILTER (WHERE c.ts >= date_trunc('month', now() AT TIME ZONE s.timezone) AT TIME ZONE s.timezone), 4) AS month_cny
  FROM llm_call c JOIN station s ON s.id = c.station_id GROUP BY s.code ORDER BY 1"
echo "== 近 $DAYS 天按站 / 网关 / 模型 / 状态"
$PSQL -c "SELECT s.code AS station, c.gateway_id, c.model, c.status, count(*) AS calls,
  sum(c.prompt_tokens) AS prompt_tok, sum(c.completion_tokens) AS compl_tok, round(sum(c.cost_cny), 4) AS cny,
  round(avg(c.latency_ms)) AS avg_ms FROM llm_call c JOIN station s ON s.id = c.station_id WHERE $W
  GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"
echo "== 最近 20 条失败"
$PSQL -c "SELECT c.ts::timestamp(0), s.code AS station, c.gateway_id, c.status, c.http_status, c.error_code, c.latency_ms, c.client_ip
  FROM llm_call c JOIN station s ON s.id = c.station_id WHERE $W AND c.status <> 'ok' ORDER BY c.ts DESC LIMIT 20"
