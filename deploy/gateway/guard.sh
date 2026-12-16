#!/bin/sh
# newco 网关守卫，基础布局版本 1。装在 /usr/local/lib/newco-gateway/guard，只由 install.sh 安装，远程升级不更新本文件。
# 它是「升级不变砖」的最后一道：只靠 sh、ln、mv、flock、systemctl，不需要升级器或采集程序是好的。所以写得尽量笨，要改先看设计。
#   guard pre    采集服务每次启动前（root，单元里 ExecStartPre=-+）：数短命启动，够数就换回旧槽位，然后这次启动的就是旧版本
#   guard tick   定时器每分钟（root）：试运行期间数「升级器没动静」的分钟数；有活就把升级器拉起来
# 下面的 NEWCO_* 环境变量只给测试用。
set -u
P=${NEWCO_PREFIX:-/opt/newco-gateway}; S=${NEWCO_OTA_VAR:-/var/lib/newco-ota}; R=${NEWCO_OTA_RUN:-/run/newco-ota}
GR=${NEWCO_RUN_DIR:-/run/newco-gateway}; UPTIME=${NEWCO_UPTIME:-/proc/uptime}
SHORT_RUN_S=120          # 启动后不到这么久就退出，算一次「短命启动」
MAX_CRASH_TRIAL=3        # 试运行期间连续短命启动这么多次 → 换回旧槽位
MAX_CRASH_COMMITTED=20   # 已确认的版本连续短命启动这么多次 → 用掉唯一一次应急退路
MAX_TICKS=10             # 试运行期间升级器这么多分钟没清过计数 → 换回旧槽位
mkdir -p "$R"
# exec 和 : 的重定向失败，dash 会让整个脚本当场退出：锁文件先在子 shell 里试一下，清空文件一律用 printf
( : >> "$S/lock" ) 2>/dev/null || exit 0
exec 9>>"$S/lock"
flock -w "${NEWCO_LOCK_WAIT:-20}" 9 || exit 0

cur()   { readlink "$P/current" 2>/dev/null | sed 's#^slots/##'; }
ok()    { case "$1" in a|b) [ -f "$P/slots/$1/.complete" ] && [ -f "$P/slots/$1/bin/gateway" ] ;; *) return 1 ;; esac; }
size()  { if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi; }
flip()  { rm -f "$P/current.guard"; ln -s "slots/$1" "$P/current.guard" && mv -T "$P/current.guard" "$P/current" && sync; }
say()   { logger -t newco-guard "$1"; }

rollback_trial() {   # $1 = 原因。和升级器的回滚做同样的事，升级器随后看到 trial.rb 来收尾
  prev=$(cat "$S/trial/prev" 2>/dev/null)
  ok "$prev" || { say "要回滚但旧槽位 ${prev:-?} 不完整，没有动"; return 1; }
  echo "$1" > "$S/trial/reason"; sync         # 先落盘：断在下一步之后，升级器凭它知道是要回滚，不会再切过去
  flip "$prev" || return 1
  rm -rf "$S/trial.rb"; mv -T "$S/trial" "$S/trial.rb"; printf '' > "$S/crashes"; sync
  say "试运行回滚到槽位 ${prev}：$1"
  systemctl restart --no-block newco-ota || true   # 新槽位的升级器可能还活着或卡死，换成旧槽位的；重启不成也算回滚了
}

pre() {
  now=$(cut -d. -f1 "$UPTIME"); last=$(cat "$R/last-start" 2>/dev/null)
  case "$last" in
    ''|*[!0-9]*) ;;                    # 刚开机：既不加也不清（断电重启不算程序崩溃）
    *) if [ $((now - last)) -lt $SHORT_RUN_S ]; then printf x >> "$S/crashes"; else printf '' > "$S/crashes"; fi ;;
  esac
  echo "$now" > "$R/last-start"
  n=$(size "$S/crashes"); c=$(cur); e=$(sed -n 1p "$S/fallback-ok" 2>/dev/null)
  if [ -d "$S/trial" ]; then
    if [ "$c" = "$(cat "$S/trial/slot" 2>/dev/null)" ] && [ "$n" -ge $MAX_CRASH_TRIAL ]; then
      rollback_trial "守卫：新版本连续 $n 次启动后 ${SHORT_RUN_S} 秒内退出"
    fi
  elif [ "$n" -ge $MAX_CRASH_COMMITTED ] && [ "$e" != "$c" ] && ok "$e"; then
    # 标记的第一行是退到哪个槽位，升级器确认新版本时写好的。一次改名同时做两件事：收回标记（只许用一次，不在两个槽位之间来回跳）、
    # 记下要换到哪。不用写新内容，磁盘满也做得成（原因写不进去就算了）；断在后面哪一步，下次启动接着换
    printf '%s\n' "守卫：已确认的版本连续 $n 次短命启动，改用另一个槽位" >> "$S/fallback-ok"; sync
    mv -T "$S/fallback-ok" "$S/emergency"; printf '' > "$S/crashes"; sync
  fi
  e=$(sed -n 1p "$S/emergency" 2>/dev/null)
  if [ ! -d "$S/trial" ] && [ "$e" != "$c" ] && ok "$e" && flip "$e"; then say "已确认的版本反复崩溃，应急换到槽位 ${e}"; fi
  ok "$(cur)" && return 0
  for s in "$(cat "$S/good" 2>/dev/null)" a b; do      # current 不可用（正常不会发生）：找一个完整的槽位
    if ok "$s"; then flip "$s"; say "current 不可用，改指槽位 $s"; return 0; fi
  done
  say "没有一个完整的槽位"
}

link_app() {   # 旧开通包的 site.yaml 把点表写死在 $P/app/config/：install.sh 换这个链接时断电，开机补上
  if [ ! -e "$P/app" ] && [ ! -L "$P/app" ] && [ -d "$P/current/app" ]; then ln -s current/app "$P/app" && say "补上兼容链接 app"; fi
}

tick() {
  if [ "$(size "$S/since-switch")" -lt 1440 ]; then printf x >> "$S/since-switch"; fi
  if [ -d "$S/trial" ]; then
    printf x >> "$S/trial/ticks"
    if [ "$(size "$S/trial/ticks")" -gt $MAX_TICKS ] && rollback_trial "守卫：升级器 ${MAX_TICKS} 分钟没有动静"; then
      systemctl restart --no-block newco-gateway
    fi
  fi
  if [ -e "$GR/ota-cmd.json" ] || [ -e "$S/busy" ] || [ -d "$S/trial" ] || [ -d "$S/trial.rb" ] || [ -d "$S/trial.done" ] || [ -e "$S/emergency" ]; then
    systemctl is-active --quiet newco-ota || systemctl start --no-block newco-ota
  fi
}

case "${1:-}" in
  pre) pre; link_app ;;
  tick) tick ;;
  *) echo "用法：guard pre|tick" >&2; exit 2 ;;
esac
exit 0                                 # 守卫自己不顺利也不拦着采集程序启动
