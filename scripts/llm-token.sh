#!/bin/sh
# 在服务器 /opt/newco 执行：管理大模型中转的网关令牌（表 gateway_token，库里只存 SHA-256）。
#   sh scripts/llm-token.sh issue <gateway_id> [备注]    签发；令牌明文只打印这一次（stdout 只有令牌一行，说明在 stderr）
#   sh scripts/llm-token.sh list [gateway_id]            列出（不含明文）
#   sh scripts/llm-token.sh revoke <token_id|gateway_id> 吊销（对新请求立即生效）
# 发到网关：在开发机上 ssh keduyun-prod 'cd /opt/newco && sh scripts/llm-token.sh issue gw-lab-01' | ssh newco-gw01 'sudo …写文件'
# （明文不落开发机磁盘、不进命令行参数）。每网关最多 2 个有效令牌（轮换用：签新 → 推到网关 → 吊销旧）。
set -eu
cd "$(dirname "$0")/.."
PSQL="docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U postgres -d newco"
cmd=${1:-}; [ $# -gt 0 ] && shift
case "$cmd" in
  issue)
    gw=${1:?用法：issue <gateway_id> [备注]}; note=${2:-}
    case "$gw$note" in *"'"*) echo "参数不能含单引号" >&2; exit 2 ;; esac
    n=$($PSQL -tA -c "SELECT count(*) FROM gateway WHERE id = '$gw'")
    [ "$n" = 1 ] || { echo "网关 $gw 未登记" >&2; exit 1; }
    act=$($PSQL -tA -c "SELECT count(*) FROM gateway_token WHERE gateway_id = '$gw' AND revoked_at IS NULL")
    [ "$act" -lt 2 ] || { echo "网关 $gw 已有 $act 个有效令牌（最多 2 个），先吊销旧的" >&2; exit 1; }
    id="gwt_$(openssl rand -hex 6)"
    secret=$(openssl rand -base64 33 | tr '+/' '-_' | tr -d '=\n')
    token="${id}_${secret}"
    hash=$(printf '%s' "$token" | sha256sum | cut -d' ' -f1)
    $PSQL -c "INSERT INTO gateway_token (token_id, secret_hash, gateway_id, tenant_id, station_id, note)
              SELECT '$id', decode('$hash', 'hex'), g.id, g.tenant_id, g.station_id, '$note' FROM gateway g WHERE g.id = '$gw'" >/dev/null
    echo "llm-token: 已签发 $id → $gw（明文只输出这一次）" >&2
    logger -t llm-token "issued $id for $gw" 2>/dev/null || true
    printf '%s\n' "$token" ;;
  list)
    w=""; [ -n "${1:-}" ] && w="WHERE t.gateway_id = '$1'"
    $PSQL -c "SELECT t.token_id, t.gateway_id, s.code AS station, t.created_at::timestamp(0) AS created,
              t.revoked_at::timestamp(0) AS revoked, t.last_used_at::timestamp(0) AS last_used, t.last_ip, t.note
              FROM gateway_token t JOIN station s ON s.id = t.station_id $w ORDER BY t.created_at" ;;
  revoke)
    x=${1:?用法：revoke <token_id|gateway_id>}
    case "$x" in *"'"*) exit 2 ;; esac
    $PSQL -c "UPDATE gateway_token SET revoked_at = now() WHERE revoked_at IS NULL AND (token_id = '$x' OR gateway_id = '$x')
              RETURNING token_id, gateway_id"
    logger -t llm-token "revoked $x" 2>/dev/null || true ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac
