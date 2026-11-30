#!/bin/sh
# 从 backup-db.sh 的备份恢复到一个**临时**库容器（恢复演练 / 灾备第一步），不碰正在跑的 db。
#   sh scripts/restore-db.sh <备份目录> <age 私钥文件> [--keep]
# <备份目录>：从 OSS 下载的 daily|weekly|monthly/<日期>/<时间戳>/ 下全部文件（manifest.txt、globals.sql.age、newco.dump.age.000 …）。
# 步骤：核对 sha256 → 起临时容器（与 compose.yaml 同一个 timescaledb 镜像，不接任何网络）→ 角色 → 建库、装扩展 →
#       timescaledb_pre_restore() → pg_restore → timescaledb_post_restore() → 打印核对结果（与 manifest 的数对比）。
# 默认结束后删掉临时容器和卷；--keep 保留（容器 newco-restore，卷 newco-restore-pgdata），真灾备时再把卷接到 compose 上。
# 私钥只在恢复的机器上用一下：解密走管道，不写明文文件。
set -eu
umask 077
DIR=${1:?用法：restore-db.sh <备份目录> <age 私钥文件> [--keep]}
KEY=${2:?缺 age 私钥文件}
KEEP=${3:-}
HERE=$(cd "$(dirname "$0")/.." && pwd)   # 先取仓库根目录再 cd（恢复演练发现：cd 之后相对路径的 $0 找不到 compose.yaml）
KEY=$(cd "$(dirname "$KEY")" && pwd)/$(basename "$KEY")
cd "$DIR"
IMAGE=${RESTORE_IMAGE:-$(sed -n 's/^ *image: *\(timescale\/timescaledb:[^ ]*\).*/\1/p' "$HERE/compose.yaml" | head -1)}
[ -n "$IMAGE" ] || { echo "从 $HERE/compose.yaml 读不到 timescaledb 镜像（可用 RESTORE_IMAGE= 指定）" >&2; exit 1; }
C=newco-restore; V=newco-restore-pgdata

[ -f manifest.txt ] || { echo "缺 manifest.txt" >&2; exit 1; }
# 分片清单：新格式 part 行；兼容 2026-11-30 第一版（sha256 行里的 newco.dump.age.NNN）。按清单顺序拼接，目录里多出 / 缺少分片都停
PARTS=$(awk '$1 == "part" || ($1 == "sha256" && $3 ~ /^newco\.dump\.age\.[0-9][0-9][0-9]$/) {print $3}' manifest.txt)
[ -n "$PARTS" ] || { echo "manifest 里没有分片" >&2; exit 1; }
HAVE=$(ls newco.dump.age.[0-9][0-9][0-9] 2>/dev/null | tr '\n' ' ')
[ "$HAVE" = "$(echo $PARTS | tr ' ' '\n' | sort | tr '\n' ' ')" ] || { echo "分片和 manifest 对不上：目录里 [$HAVE]，manifest [$(echo $PARTS)]" >&2; exit 1; }
awk '$1 == "sha256" || $1 == "part" {print $2, $3}' manifest.txt | while read -r h f; do
  [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$h" ] || { echo "sha256 不符：$f" >&2; exit 1; }
done
TSV=$(sed -n 's/^server=.* timescaledb \([0-9.]*\).*/\1/p' manifest.txt)
echo "sha256 全部一致；备份：$(sed -n 's/^stamp=//p' manifest.txt) · $(sed -n 's/^server=//p' manifest.txt) · 恢复用镜像 $IMAGE"
# 先在本机试解一下 globals：私钥不对在这里就停（不等起容器、不吞错）
age -d -i "$KEY" globals.sql.age > /dev/null || { echo "age 解密失败：私钥不对？" >&2; exit 1; }

# 上一次 --keep 保留的恢复库不自动删（灾备时它可能正要接回 compose；Codex 第 1 轮必修 2）
if docker container inspect "$C" >/dev/null 2>&1 || docker volume inspect "$V" >/dev/null 2>&1; then
  echo "已有恢复容器 $C 或卷 ${V}（上次 --keep 留下的？）。确认不要了再手动删：docker rm -f $C; docker volume rm $V" >&2; exit 1
fi
PW=$(openssl rand -hex 16)
docker run -d --name "$C" --network none -v "$V":/var/lib/postgresql/data -e POSTGRES_PASSWORD="$PW" -e NO_TS_TUNE=true \
  --shm-size 256m "$IMAGE" postgres -c timescaledb.telemetry_level=off -c max_wal_size=4GB > /dev/null
cleanup() { [ "$KEEP" = --keep ] || { docker rm -f "$C" >/dev/null 2>&1; docker volume rm "$V" >/dev/null 2>&1; }; }
trap cleanup EXIT
i=0; until docker exec "$C" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; do i=$((i+1)); [ $i -lt 60 ] || { echo "临时库起不来" >&2; exit 1; }; sleep 2; done
sleep 3   # 镜像初始化会先起一个只监听 socket 的临时实例再重启，TCP 通了再等一下
i=0; until docker exec "$C" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1; do i=$((i+1)); [ $i -lt 60 ] || { echo "临时库起不来" >&2; exit 1; }; sleep 2; done
PSQL="docker exec -i $C psql -q -v ON_ERROR_STOP=0 -U postgres"
# 角色：postgres 自己已存在，那一行报错可忽略（解密在上面已经试过）
age -d -i "$KEY" globals.sql.age | $PSQL -d postgres > /dev/null 2>&1 || true
# 用 template0 建库：镜像会往 template1 里预装它自带版本的扩展，那样 VERSION 指定不起作用（自审建议 2）
docker exec -i "$C" psql -v ON_ERROR_STOP=1 -U postgres -d postgres -c "CREATE DATABASE newco TEMPLATE template0" > /dev/null
docker exec -i "$C" psql -v ON_ERROR_STOP=1 -U postgres -d newco -c "CREATE EXTENSION timescaledb VERSION '$TSV'" > /dev/null \
  || { echo "装不了 timescaledb ${TSV}：镜像 $IMAGE 不带这个版本，用 RESTORE_IMAGE= 指定备份时的镜像" >&2; exit 1; }
GOT=$(docker exec -i "$C" psql -U postgres -d newco -Atc "select extversion from pg_extension where extname = 'timescaledb'")
[ "$GOT" = "$TSV" ] || { echo "timescaledb 版本不符：备份 ${TSV}，临时库 $GOT" >&2; exit 1; }
docker exec -i "$C" psql -v ON_ERROR_STOP=1 -U postgres -d newco -c "SELECT timescaledb_pre_restore()" > /dev/null
START=$(date +%s)
RC=$(mktemp)
{ for f in $PARTS; do cat "$f"; done | { set +e; age -d -i "$KEY"; echo $? > "$RC.age"; }; } \
  | { set +e; docker exec -i "$C" pg_restore -U postgres -d newco --no-password -j 1 2> restore.log; echo $? > "$RC"; }
docker exec -i "$C" psql -v ON_ERROR_STOP=1 -U postgres -d newco -c "SELECT timescaledb_post_restore()" > /dev/null
NERR=$(grep -ciE 'error|warning' restore.log || true)
echo "pg_restore 用时 $(( $(date +%s) - START )) 秒；退出码 $(cat "$RC")；错误 / 警告 $NERR 行（见 $DIR/restore.log）"
[ "$(cat "$RC.age")" = 0 ] || { echo "失败：解密分片出错（退出码 $(cat "$RC.age")）" >&2; exit 1; }
[ "$(cat "$RC")" = 0 ] && [ "$NERR" = 0 ] || { echo "失败：pg_restore 有错误，见 $DIR/restore.log" >&2; exit 1; }
rm -f "$RC" "$RC.age"
echo "manifest：$(sed -n 's/^counts=//p' manifest.txt)"
GOTC=$(docker exec -i "$C" psql -v ON_ERROR_STOP=1 -U postgres -d newco -AtF= <<'SQL'
select 'alarm', count(*) from alarm union all select 'alarm_event', count(*) from alarm_event
union all select 'audit_log', count(*) from audit_log union all select 'station', count(*) from station
union all select 'device', count(*) from device union all select 'gateway', count(*) from gateway
union all select 'telemetry_max_ts', extract(epoch from max(time))::bigint from telemetry;
select 'hypertables', count(*) from timescaledb_information.hypertables;
select 'caggs', string_agg(view_name, ',' order by view_name) from timescaledb_information.continuous_aggregates;
select 'jobs', count(*) from timescaledb_information.jobs;
SQL
)
echo "恢复后："; echo "$GOTC"
# 自动比对（Opus 建议 6）：清单里的每个数，恢复出来都要 ≥ 它（清单在 pg_dump 之前取）
BAD=''
for kv in $(sed -n 's/^counts=//p' manifest.txt); do
  k=${kv%%=*}; want=${kv#*=}
  got=$(echo "$GOTC" | sed -n "s/^${k}=//p")
  case "$want$got" in *[!0-9]*|'') BAD="$BAD ${k}(清单 ${want}，恢复 ${got:-无})"; continue ;; esac
  [ "$got" -ge "$want" ] || BAD="$BAD ${k}(清单 ${want}，恢复 ${got})"
done
[ -z "$BAD" ] || { echo "失败：恢复出来的数少于清单：$BAD" >&2; exit 1; }
echo "核对：清单里的数恢复后都 ≥ 清单"
if [ "$KEEP" = --keep ]; then echo "已保留临时容器 ${C}（卷 ${V}）；用完 docker rm -f $C && docker volume rm $V"; fi
