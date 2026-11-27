#!/bin/sh
# 在服务器 /opt/newco 执行：对已有数据卷补跑幂等的表结构脚本（新数据卷由 initdb 自动执行，不需要这一步）。
# 只补跑 40 以后（含 50-auth、60-lab-station、70-org-tree）的脚本（10/20/30 含 CREATE ROLE / 演示数据，不幂等）。
#
# 迁移台账（11-17，Fable 方案）：schema_migrations 记录每个文件的 sha256。已登记且哈希相同 → 跳过；
# 新文件 / 哈希变了（迁移文件常被原地改）→ 执行，成功后登记或更新（哈希变了只打印提示，不报错）。
# 表只由本脚本建，initdb 不写：新库 / 首次启用时表为空，第一次部署全量跑一遍并逐个登记。
# 跨文件有顺序依赖（如 99f 授权、99g 撤回，Fable 审查）：某个文件执行了，排在它后面的文件一律按序重跑。
# 级联开始前先把后面文件的台账哈希置为 pending-rerun：级联中途失败退出，下次部署仍会续跑这些文件（Fable 复审）。
# 有条件跳过的文件（98-llm）不登记。拿锁超时（SQLSTATE 55P03 / lock timeout）按 MIGRATE_RETRY_DELAYS 秒间隔重试，
# 其他错误立即失败。执行和登记是两个会话：执行成功但登记失败 / 中断时下次会重跑（至少一次），所以迁移文件仍须幂等。
# 测试用覆盖项：MIGRATE_PSQL（psql 命令前缀，含连接参数）、MIGRATE_RETRY_DELAYS。
set -eu
# 文件顺序 = 字节序（C）：glob 展开和下面 expr 的比较都受 locale 影响；en_US.UTF-8 会忽略标点，把 99za 排到 99z- 前面，
# 级联重跑时「排在后面」的判断就和执行顺序对不上（PR #51 Opus 审查）
export LC_ALL=C
# 迁移文件都是 UTF-8：显式指定客户端编码，防库 / 角色上设了别的 client_encoding 或 psql 跑在终端里按 LC_ALL=C 判成 SQL_ASCII
# （生产走 docker exec，不继承本变量）
export PGCLIENTENCODING="${PGCLIENTENCODING:-UTF8}"
cd "$(dirname "$0")/.."
PSQL=${MIGRATE_PSQL:-docker compose exec -T db psql -X -U postgres -d newco}
DELAYS=${MIGRATE_RETRY_DELAYS:-2 4 8 15}
ERR=$(mktemp)
trap 'rm -f "$ERR"' EXIT
sha256() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }
$PSQL -q -v ON_ERROR_STOP=1 -c "CREATE TABLE IF NOT EXISTS schema_migrations (
  filename   text PRIMARY KEY,
  sha256     text NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now(),
  run_count  integer NOT NULL DEFAULT 1
)" < /dev/null
# 大模型中转（98-llm.sql）暂缓（11-14 决定 agent 先在云端跑）：COMPOSE_PROFILES 不含 llm-relay 时不补跑它
PROFILES=$(sed -n 's/^COMPOSE_PROFILES=//p' .env 2>/dev/null | tail -n 1 | tr -d "\"' ")
CASCADE=''
for f in deploy/db/init/[4-9]*.sql; do
  case "$f:,$PROFILES," in
    *98-llm.sql:*,llm-relay,*) ;;
    *98-llm.sql:*) echo "migrate: skip ${f}（llm-relay 未启用）"; continue ;;
  esac
  name=${f##*/}
  # 文件名会拼进 SQL：只允许安全字符
  case "$name" in *[!A-Za-z0-9._-]*) echo "migrate: 文件名含非法字符，拒绝：$name" >&2; exit 1 ;; esac
  sum=$(sha256 "$f")
  # 管道里哈希命令失败 set -e 抓不到：校验摘要格式，空摘要会被误当成「未变」
  case "$sum" in *[!0-9a-f]*|'') echo "migrate: 算不出 $f 的 sha256" >&2; exit 1 ;; esac
  [ ${#sum} -eq 64 ] || { echo "migrate: $f 的 sha256 长度不对" >&2; exit 1; }
  old=$($PSQL -qtA -v ON_ERROR_STOP=1 -c "SELECT sha256 FROM schema_migrations WHERE filename = '$name'" < /dev/null)
  if [ "$old" = "$sum" ] && [ -z "$CASCADE" ]; then echo "migrate: 跳过 ${f}（已执行，内容未变）"; continue
  elif [ -n "$CASCADE" ] && { [ "$old" = "$sum" ] || [ "$old" = pending-rerun ]; }; then
    echo "migrate: ${f} 内容未变，但前面的 $CASCADE 重跑了，按序重跑"
  elif [ "$old" = pending-rerun ]; then echo "migrate: ${f} 上次级联重跑没完成，重跑"
  elif [ -n "$old" ]; then echo "migrate: $f 内容有变（$(echo "$old" | cut -c1-12) → $(echo "$sum" | cut -c1-12)），重跑"
  fi
  if [ -z "$CASCADE" ]; then
    CASCADE=$name
    later=''
    for g in deploy/db/init/[4-9]*.sql; do
      gn=${g##*/}
      case "$gn" in *[!A-Za-z0-9._-]*) continue ;; esac   # 非法文件名轮到它时会报错退出
      if expr "$gn" \> "$name" >/dev/null; then later="$later,'$gn'"; fi
    done
    if [ -n "$later" ]; then
      $PSQL -q -v ON_ERROR_STOP=1 -c "UPDATE schema_migrations SET sha256 = 'pending-rerun' WHERE filename IN (${later#,})" < /dev/null
    fi
  fi
  echo "migrate: $f"
  # shellcheck disable=SC2086  # 有意分词：DELAYS 是空格分隔的秒数列表
  set -- $DELAYS
  # VERBOSITY=verbose 让报错带 SQLSTATE（55P03）；LOCATION 行过滤掉，其余原样输出
  until $PSQL -q -v ON_ERROR_STOP=1 -v VERBOSITY=verbose < "$f" 2> "$ERR"; do
    grep -v '^LOCATION:  ' "$ERR" >&2 || true
    # 只认错误头里的 SQLSTATE（verbose 下形如「psql:<stdin>:7: ERROR:  55P03: canceling statement due to lock timeout」），
    # 不搜 SQL 原文 / CONTEXT，免得把别的错误当成可重试
    if [ $# -gt 0 ] && grep -qE '^(psql:[^ ]*: )?ERROR: +55P03:' "$ERR"; then
      echo "migrate: $f 拿锁超时，$1 秒后重试（还剩 $# 次）" >&2
      sleep "$1"; shift
    else
      echo "migrate: $f 失败" >&2; exit 1
    fi
  done
  grep -v '^LOCATION:  ' "$ERR" >&2 || true
  $PSQL -q -v ON_ERROR_STOP=1 -c "INSERT INTO schema_migrations (filename, sha256) VALUES ('$name', '$sum')
    ON CONFLICT (filename) DO UPDATE SET sha256 = EXCLUDED.sha256, applied_at = now(), run_count = schema_migrations.run_count + 1" < /dev/null
done
# 后加的库账号（98-llm.sql / 99-agent.sql 建无密码角色）：密码从 .env 设置，每次都设（幂等；改了 .env 后重跑即生效）。
# 经标准输入传给 psql，不出现在命令行参数里。
for pair in newco_llm:LLM_DB_PASSWORD newco_agent:AGENT_DB_PASSWORD; do
  role=${pair%%:*}; var=${pair#*:}
  exists=$($PSQL -qtA -c "SELECT count(*) FROM pg_roles WHERE rolname = '$role'" < /dev/null)
  if [ "$exists" = "0" ]; then echo "migrate: 角色 $role 不存在，跳过"; continue; fi
  pw=$(sed -n "s/^$var=//p" .env | tail -n 1)
  if [ -z "$pw" ]; then echo "migrate: .env 没有 $var，跳过 $role 密码（先跑 scripts/init-secrets.sh）" >&2; continue; fi
  case "$pw" in *"'"*) echo "migrate: $var 含单引号，拒绝" >&2; exit 1 ;; esac
  printf "ALTER ROLE %s LOGIN PASSWORD '%s';\n" "$role" "$pw" | $PSQL -q -v ON_ERROR_STOP=1
  echo "migrate: $role password set"
done
