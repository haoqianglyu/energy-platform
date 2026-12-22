#!/bin/sh
# 生产库每日备份（服务器上 root 跑，systemd 定时器 deploy/backup/newco-backup.timer 每天 04:10 触发）：
#   pg_dump（自定义格式）+ 角色（pg_dumpall --globals-only）→ age 公钥加密 → 切成 ≤ 1000 MB 的分片 → 经 OSS 内网 PUT 上传。
#   明文不落盘：pg_dump 直接管道进 age。私钥（age identity）不在服务器上，服务器只有公钥（只能加密、不能解密）。
#
# 保留（OSS 生命周期规则按前缀删，脚本自己不删 OSS 上的东西）：
#   daily/<日期>/<时间戳>/    每天一份，保留 7 天   → 7 份
#   weekly/<日期>/<时间戳>/   周日那份再传一份，保留 28 天 → 4 份
#   monthly/<日期>/<时间戳>/  每月 1 号那份再传一份，保留 183 天 → 6 份
#   每次运行一个时间戳子目录：同一天重跑不覆盖已有的那份（Codex / Opus 第 1 轮）；子目录里有 manifest.txt = 这一份传全了
#   keys/           configd 签名私钥、.env + secrets/ 打包（都 age 加密），内容或接收方变了才传新的一份，不过期
#                   文件名：configd-signing.<私钥 sha256 前 12 位>.r<接收方集合摘要 8 位>.key.age、
#                   secrets.<路径 + 内容摘要 12 位（不是 tar 字节的 sha256）>.r<8 位>.tar.age
#
# 上传不带 AccessKey：桶策略只允许来自服务器所在 VPC 的匿名 PutObject（不能读、不能列、不能删）。桶开了版本控制，
# 被覆盖的旧版本在 OSS 上再留 7 天（keys/ 留 365 天）——服务器被入侵后可在这段时间内找回；要防更久需 OSS 合规保留（WORM）。
#
# 配置：/etc/newco-backup.env（BACKUP_ENV_FILE 可改）
#   BACKUP_BUCKET=keduyun-newco-backup-hz
#   BACKUP_ENDPOINT=oss-cn-hangzhou-internal.aliyuncs.com
#   BACKUP_AGE_RECIPIENTS=/etc/newco-backup/age-recipients.txt   # age 公钥，一行一个
#   BACKUP_WORK=/var/backups/newco                               # 本机临时目录，只留最近一份
#   NEWCO_DIR=/opt/newco
# 用法：
#   sh scripts/backup-db.sh                 # 正常备份
#   sh scripts/backup-db.sh --plan 2026-12-06   # 只打印这一天会传到哪些前缀（测试 / 核对保留策略）
# 恢复：scripts/restore-db.sh
set -eu
umask 077

# ISO 星期几（1 = 周一 … 7 = 周日），不依赖 GNU date -d
dow() { echo "$1" | awk -F- '{y=$1+0; m=$2+0; d=$3+0; split("0 3 2 5 0 3 5 1 4 6 2 4", t, " "); if (m < 3) y--;
  w = (y + int(y/4) - int(y/100) + int(y/400) + t[m] + d) % 7; print (w == 0 ? 7 : w)}'; }
tiers() {   # $1 = YYYY-MM-DD
  case "$1" in [0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]) ;; *) echo "日期格式应为 YYYY-MM-DD：$1" >&2; return 2 ;; esac
  t=daily
  [ "$(dow "$1")" = 7 ] && t="$t weekly"
  [ "${1#*-*-}" = 01 ] && t="$t monthly"
  echo "$t"
}

if [ "${1:-}" = --plan ]; then
  tiers "${2:?用法：backup-db.sh --plan YYYY-MM-DD}"
  exit 0
fi

ENV_FILE=${BACKUP_ENV_FILE:-/etc/newco-backup.env}
# shellcheck disable=SC1090
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
: "${BACKUP_BUCKET:?BACKUP_BUCKET 未设置（${ENV_FILE}）}"
: "${BACKUP_ENDPOINT:?BACKUP_ENDPOINT 未设置}"
: "${BACKUP_AGE_RECIPIENTS:?BACKUP_AGE_RECIPIENTS 未设置}"
BACKUP_WORK=${BACKUP_WORK:-/var/backups/newco}
NEWCO_DIR=${NEWCO_DIR:-/opt/newco}
STATE_DIR=${BACKUP_STATE_DIR:-/var/lib/newco-backup}
PART_SIZE=${BACKUP_PART_SIZE:-1000m}
[ -s "$BACKUP_AGE_RECIPIENTS" ] || { echo "age 公钥文件不存在或为空：$BACKUP_AGE_RECIPIENTS" >&2; exit 1; }

D=${BACKUP_DATE:-$(TZ=Asia/Shanghai date +%F)}   # 与定时器同一时区判日期 / 周日 / 1 号
STAMP=${BACKUP_STAMP:-$(TZ=Asia/Shanghai date +%Y%m%dT%H%M%S)}
TIERS=$(tiers "$D")
OUT="$BACKUP_WORK/$D"
mkdir -p "$BACKUP_WORK" "$STATE_DIR"
rm -rf "$BACKUP_WORK"/*.tmp; mkdir -p "$OUT.tmp"   # 以前失败留下的 .tmp 一并清掉（Opus 建议 2）

dc() { docker compose --project-directory "$NEWCO_DIR" -f "$NEWCO_DIR/compose.yaml" "$@"; }
# POSIX sh 没有 pipefail：管道里前面命令的退出码写进文件再查（子 shell 里 set +e，失败时也能把退出码写出来）
RCF="$BACKUP_WORK/.rc"
rc_check() {   # rc_check <rc 文件> <说明>
  [ "$(cat "$1" 2>/dev/null)" = 0 ] || { echo "失败：$2（退出码 $(cat "$1" 2>/dev/null || echo ?)）" >&2; return 1; }
  rm -f "$1"
}
run_enc() {   # run_enc <输出文件> <命令…>：命令 stdout → age 加密 → 文件
  out=$1; shift
  { set +e; "$@"; echo $? > "$RCF.src"; } | age -R "$BACKUP_AGE_RECIPIENTS" -o "$out"
  rc_check "$RCF.src" "$*"
}
run_enc_split() {   # run_enc_split <分片前缀> <命令…>：命令 stdout → age → split 成 PART_SIZE 分片（不先落整份文件）
  pre=$1; shift
  { { set +e; "$@"; echo $? > "$RCF.src"; } | { set +e; age -R "$BACKUP_AGE_RECIPIENTS"; echo $? > "$RCF.age"; }; } \
    | split -b "$PART_SIZE" -d -a 3 - "$pre"
  rc_check "$RCF.src" "$*"; rc_check "$RCF.age" "age 加密"
}
run_hash() {   # run_hash <命令…>：命令 stdout 的 sha256 前 12 位（不落盘）
  h=$( { set +e; "$@"; echo $? > "$RCF.h"; } | sha256sum | cut -c1-12 )
  rc_check "$RCF.h" "$*"
  echo "$h"
}
sha() { sha256sum "$1" | cut -d' ' -f1; }
put() {   # put <本地文件> <对象名>：带 Content-MD5，OSS 校验不一致会拒收
  md5=$(openssl dgst -md5 -binary "$1" | openssl base64)
  curl -fsS --retry 3 --retry-delay 5 -X PUT -T "$1" -H "Content-MD5: $md5" -H "Content-Type: application/octet-stream" \
    "http://$BACKUP_BUCKET.$BACKUP_ENDPOINT/$2" -o /dev/null
}

echo "$(date '+%F %T') 备份开始：${D}（前缀 ${TIERS}）"
# 1. 清单（不含敏感内容）：版本、核对用的数（在 pg_dump 之前取：恢复出来的数应 ≥ 这里的数）。查询失败整次失败
VERS=$(dc exec -T db psql -U postgres -d newco -Atc "select current_setting('server_version') || ' timescaledb ' || extversion from pg_extension where extname = 'timescaledb'")
RAW=$(dc exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d newco -AtF= -c "
  select 'alarm', count(*) from alarm union all select 'alarm_event', count(*) from alarm_event
  union all select 'audit_log', count(*) from audit_log union all select 'station', count(*) from station
  union all select 'device', count(*) from device union all select 'gateway', count(*) from gateway
  union all select 'telemetry_max_ts', extract(epoch from max(time))::bigint from telemetry")
COUNTS=$(printf '%s\n' "$RAW" | tr '\n' ' ')
[ -n "$VERS" ] && [ -n "$RAW" ] || { echo "失败：读不到版本 / 核对数" >&2; exit 1; }
# 2. 库：自定义格式（-Fc 自带压缩），只读事务快照；加密后直接切片
# nice 放进容器里：pg_dump 是 dockerd 在 db 容器里起的进程，不归本 systemd unit 管（Opus 建议 4）
# 问 AI 的附件只留 7 天，内容不进备份（备份最长留 183 天）；恢复出来的问答照常，只是不再列出附件
run_enc_split "$OUT.tmp/newco.dump.age." dc exec -T db nice -n 10 pg_dump -U postgres -d newco -Fc -Z 6 --exclude-table-data=agent_chat_file
run_enc "$OUT.tmp/globals.sql.age" dc exec -T db pg_dumpall -U postgres --globals-only
{
  echo "date=$D"; echo "stamp=$STAMP"; echo "server=$VERS"; echo "counts=$COUNTS"
  echo "sha256 $(sha "$OUT.tmp/globals.sql.age") globals.sql.age"
  for f in "$OUT.tmp"/newco.dump.age.[0-9][0-9][0-9]; do echo "part $(sha "$f") $(basename "$f")"; done
} > "$OUT.tmp/manifest.txt"
grep -q '^part ' "$OUT.tmp/manifest.txt" || { echo "失败：没有生成分片" >&2; exit 1; }
rm -rf "$OUT"; mv "$OUT.tmp" "$OUT"

# 3. 上传：每个前缀各传一份，写到这次运行自己的子目录；manifest 最后传，子目录里有 manifest = 这一份传全了
for tier in $TIERS; do
  for f in "$OUT"/globals.sql.age "$OUT"/newco.dump.age.[0-9][0-9][0-9] "$OUT"/manifest.txt; do put "$f" "$tier/$D/$STAMP/$(basename "$f")"; done
  echo "已上传 $tier/$D/$STAMP/（$(ls "$OUT" | wc -l | tr -d ' ') 个文件）"
done

# 4. 密钥：configd 签名私钥单独一份；.env + secrets/ + 模拟网关 gw-sim-03 的开通包打包一份。内容变了才传。
#    都是从原文件 / tar 管道直接加密，不落明文副本（自审必须修 1）。已传记录按桶分（换桶会重传，Opus 建议 3）
KEYTMP="$BACKUP_WORK/.keys"; rm -rf "$KEYTMP"; mkdir -p "$KEYTMP"
# 接收方（公钥）集合也算进「已传」的键里：加了新接收方要重新加密上传，新私钥才解得开 keys/（Codex 第 2 轮建议 2）
RH=$(grep '^age1' "$BACKUP_AGE_RECIPIENTS" | LC_ALL=C sort -u | sha256sum | cut -c1-8)   # 按接收方集合算（注释 / 空行 / 行序不算）
if [ -f "$NEWCO_DIR/secrets/configd-signing.key" ]; then
  h=$(sha "$NEWCO_DIR/secrets/configd-signing.key" | cut -c1-12)
  if ! grep -qx "$BACKUP_BUCKET r$RH configd-$h" "$STATE_DIR/keys-uploaded" 2>/dev/null; then
    run_enc "$KEYTMP/k" cat "$NEWCO_DIR/secrets/configd-signing.key"
    put "$KEYTMP/k" "keys/configd-signing.$h.r$RH.key.age"; echo "$BACKUP_BUCKET r$RH configd-$h" >> "$STATE_DIR/keys-uploaded"; echo "已上传 keys/configd-signing.$h.r$RH.key.age"
  fi
fi
SIM03_ETC=${BACKUP_SIM03_ETC:-/opt/newco-sim03/etc}
set -- "${NEWCO_DIR#/}/.env" "${NEWCO_DIR#/}/secrets"
[ -d "$SIM03_ETC" ] && set -- "$@" "${SIM03_ETC#/}"
secrets_tar() { tar -C / -cf - "$@"; }
# 「内容变没变」按文件路径 + 内容算，不按 tar 字节（tar 头带 mtime，deploy.sh 每次 sed -i 改写 .env 都会变）
secrets_digest() {
  for p in "$@"; do [ -e "/$p" ] || { echo "缺少 /$p" >&2; return 1; }; done
  # 普通文件算内容，符号链接算指向（自审建议：-type f 会漏掉链接）
  (cd / && find "$@" \( -type f -o -type l \) | LC_ALL=C sort | while IFS= read -r f; do
    if [ -L "$f" ]; then printf '%s -> %s\n' "$f" "$(readlink "$f")"; else printf '%s ' "$f"; sha256sum < "$f"; fi
  done)
}
h=$(run_hash secrets_digest "$@")
if ! grep -qx "$BACKUP_BUCKET r$RH secrets-$h" "$STATE_DIR/keys-uploaded" 2>/dev/null; then
  run_enc "$KEYTMP/s" secrets_tar "$@"
  put "$KEYTMP/s" "keys/secrets.$h.r$RH.tar.age"; echo "$BACKUP_BUCKET r$RH secrets-$h" >> "$STATE_DIR/keys-uploaded"; echo "已上传 keys/secrets.$h.r$RH.tar.age"
fi
rm -rf "$KEYTMP"

# 5. 本机只留这一份；记成功时间（巡检看这个文件 / OSS 上的 status/last-success.txt）
for old in "$BACKUP_WORK"/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]; do [ "$old" = "$OUT" ] || rm -rf "$old"; done
printf '%s %s/%s %s\n' "$(date '+%F %T %z')" "$D" "$STAMP" "$TIERS" > "$STATE_DIR/last-success"
put "$STATE_DIR/last-success" "status/last-success.txt"
echo "$(date '+%F %T') 备份完成：$(du -sh "$OUT" | cut -f1)"
