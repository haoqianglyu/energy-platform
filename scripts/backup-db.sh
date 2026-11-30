#!/bin/sh
# 生产库每日备份（服务器上 root 跑，systemd 定时器 deploy/backup/newco-backup.timer 每天 04:10 触发）：
#   pg_dump（自定义格式）+ 角色（pg_dumpall --globals-only）→ age 公钥加密 → 切成 ≤ 1000 MB 的分片 → 经 OSS 内网 PUT 上传。
#   明文不落盘：pg_dump 直接管道进 age。私钥（age identity）不在服务器上，服务器只有公钥（只能加密、不能解密）。
#
# 保留（OSS 生命周期规则按前缀删，脚本自己不删 OSS 上的东西）：
#   daily/<日期>/    每天一份，保留 7 天   → 7 份
#   weekly/<日期>/   周日那份再传一份，保留 28 天 → 4 份
#   monthly/<日期>/  每月 1 号那份再传一份，保留 183 天 → 6 份
#   keys/           configd 签名私钥、.env + secrets/ 打包（都 age 加密），内容变了才传新的一份（文件名带 sha256 前 12 位），不过期
#
# 上传不带 AccessKey：桶策略只允许来自服务器所在 VPC 的匿名 PutObject（不能读、不能列、不能删），桶开了版本控制，覆盖也能找回。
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
: "${BACKUP_BUCKET:?BACKUP_BUCKET 未设置（$ENV_FILE）}"
: "${BACKUP_ENDPOINT:?BACKUP_ENDPOINT 未设置}"
: "${BACKUP_AGE_RECIPIENTS:?BACKUP_AGE_RECIPIENTS 未设置}"
BACKUP_WORK=${BACKUP_WORK:-/var/backups/newco}
NEWCO_DIR=${NEWCO_DIR:-/opt/newco}
STATE_DIR=${BACKUP_STATE_DIR:-/var/lib/newco-backup}
PART_SIZE=${BACKUP_PART_SIZE:-1000m}
[ -s "$BACKUP_AGE_RECIPIENTS" ] || { echo "age 公钥文件不存在或为空：$BACKUP_AGE_RECIPIENTS" >&2; exit 1; }

D=${BACKUP_DATE:-$(date +%F)}
STAMP=$(date +%Y%m%dT%H%M%S%z)
TIERS=$(tiers "$D")
OUT="$BACKUP_WORK/$D"
mkdir -p "$BACKUP_WORK" "$STATE_DIR"
rm -rf "$OUT.tmp"; mkdir -p "$OUT.tmp"

dc() { docker compose --project-directory "$NEWCO_DIR" -f "$NEWCO_DIR/compose.yaml" "$@"; }
enc() { age -R "$BACKUP_AGE_RECIPIENTS" -o "$1"; }   # stdin → 加密文件
# 管道里前一个命令的退出码：POSIX sh 没有 pipefail，写进文件再查
run_enc() {   # run_enc <输出文件> <命令…>
  out=$1; shift
  rcf="$OUT.tmp/.rc"
  { "$@"; echo $? > "$rcf"; } | enc "$out"
  [ "$(cat "$rcf")" = 0 ] || { echo "失败：$*（退出码 $(cat "$rcf")）" >&2; return 1; }
  rm -f "$rcf"
}
sha() { sha256sum "$1" | cut -d' ' -f1; }
put() {   # put <本地文件> <对象名>：带 Content-MD5，OSS 校验不一致会拒收
  md5=$(openssl dgst -md5 -binary "$1" | openssl base64)
  curl -fsS --retry 3 --retry-delay 5 -X PUT -T "$1" -H "Content-MD5: $md5" -H "Content-Type: application/octet-stream" \
    "http://$BACKUP_BUCKET.$BACKUP_ENDPOINT/$2" -o /dev/null
}

echo "$(date '+%F %T') 备份开始：$D（前缀 $TIERS）"
# 1. 清单（不含敏感内容）：版本、核对用的数（在 pg_dump 之前取：恢复出来的数应 ≥ 这里的数）
VERS=$(dc exec -T db psql -U postgres -d newco -Atc "select current_setting('server_version') || ' timescaledb ' || extversion from pg_extension where extname = 'timescaledb'")
COUNTS=$(dc exec -T db psql -U postgres -d newco -AtF= -c "
  select 'alarm', count(*) from alarm union all select 'alarm_event', count(*) from alarm_event
  union all select 'audit_log', count(*) from audit_log union all select 'station', count(*) from station
  union all select 'device', count(*) from device union all select 'gateway', count(*) from gateway
  union all select 'telemetry_max_ts', extract(epoch from max(time))::bigint from telemetry" | tr '\n' ' ')
# 2. 库：自定义格式（-Fc 自带压缩），只读事务快照
run_enc "$OUT.tmp/newco.dump.age" dc exec -T db pg_dump -U postgres -d newco -Fc -Z 6
run_enc "$OUT.tmp/globals.sql.age" dc exec -T db pg_dumpall -U postgres --globals-only
(cd "$OUT.tmp" && split -b "$PART_SIZE" -d -a 3 newco.dump.age newco.dump.age. && rm newco.dump.age)
{
  echo "date=$D"; echo "stamp=$STAMP"; echo "server=$VERS"; echo "counts=$COUNTS"
  for f in "$OUT.tmp"/*.age "$OUT.tmp"/*.age.[0-9][0-9][0-9]; do [ -f "$f" ] && echo "sha256 $(sha "$f") $(basename "$f")"; done
} > "$OUT.tmp/manifest.txt"
rm -rf "$OUT"; mv "$OUT.tmp" "$OUT"

# 3. 上传：每个前缀各传一份
for tier in $TIERS; do
  for f in "$OUT"/*; do put "$f" "$tier/$D/$(basename "$f")"; done
  echo "已上传 $tier/$D/（$(ls "$OUT" | wc -l | tr -d ' ') 个文件）"
done

# 4. 密钥：configd 签名私钥单独一份；.env + secrets/ + 模拟网关 gw-sim-03 的开通包打包一份。内容变了才传
KEYTMP="$BACKUP_WORK/.keys"; rm -rf "$KEYTMP"; mkdir -p "$KEYTMP"
if [ -f "$NEWCO_DIR/secrets/configd-signing.key" ]; then
  h=$(sha "$NEWCO_DIR/secrets/configd-signing.key" | cut -c1-12)
  if ! grep -qx "configd-$h" "$STATE_DIR/keys-uploaded" 2>/dev/null; then
    enc "$KEYTMP/k" < "$NEWCO_DIR/secrets/configd-signing.key"
    put "$KEYTMP/k" "keys/configd-signing.$h.key.age"; echo "configd-$h" >> "$STATE_DIR/keys-uploaded"; echo "已上传 keys/configd-signing.$h.key.age"
  fi
fi
set -- "$NEWCO_DIR/.env" "$NEWCO_DIR/secrets"
[ -d /opt/newco-sim03/etc ] && set -- "$@" /opt/newco-sim03/etc
tar -cf "$KEYTMP/s.tar" "$@" 2>/dev/null
h=$(sha "$KEYTMP/s.tar" | cut -c1-12)
if ! grep -qx "secrets-$h" "$STATE_DIR/keys-uploaded" 2>/dev/null; then
  enc "$KEYTMP/s" < "$KEYTMP/s.tar"
  put "$KEYTMP/s" "keys/secrets.$h.tar.age"; echo "secrets-$h" >> "$STATE_DIR/keys-uploaded"; echo "已上传 keys/secrets.$h.tar.age"
fi
rm -rf "$KEYTMP"

# 5. 本机只留这一份；记成功时间（巡检看这个文件 / OSS 上的 status/last-success.txt）
for old in "$BACKUP_WORK"/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]; do [ "$old" = "$OUT" ] || rm -rf "$old"; done
printf '%s %s %s\n' "$(date '+%F %T %z')" "$D" "$TIERS" > "$STATE_DIR/last-success"
put "$STATE_DIR/last-success" "status/last-success.txt"
echo "$(date '+%F %T') 备份完成：$(du -sh "$OUT" | cut -f1)"
