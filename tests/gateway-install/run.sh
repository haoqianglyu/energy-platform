#!/bin/bash
# 在带 systemd 的 Debian 13 容器里把 install.sh 从头到尾真跑一遍（CI 的 ota-package 调；会改系统，不要在别的机器上跑）。
#   /old  迁移前的源码（旧布局的 install.sh）      /kit  install.sh 和它旁边的文件
#   /pkg/{v1,v2,bad}  三个开发包：两个能跑的版本，一个自检能过、跑起来就崩的
set -eu
P=/opt/newco-gateway; V=/var/lib/newco-ota; E=/etc/newco-gateway; N=0
step() { N=$((N + 1)); echo; echo "######## $N. $*"; }
die()  { echo "不对：$*" >&2; journalctl _SYSTEMD_UNIT=newco-gateway.service + _SYSTEMD_UNIT=newco-ota-guard.service + _SYSTEMD_UNIT=newco-ota.service + SYSLOG_IDENTIFIER=newco-guard -n 80 --no-pager >&2; newco-gw ota status >&2 || true; exit 1; }
eq()   { [ "$1" = "$2" ] || die "$3：应为「$2」，实际「$1」"; }
pkg()  { ls /pkg/"$1"/*-"$(uname -m)"-*.tar.gz; }
inst() { v=$1; shift; echo lab-pw | sh /kit/install.sh --package "$(pkg "$v")" --dev --mqtt-host broker.invalid --mqtt-password-stdin "$@"; }
pid()  { systemctl show -p MainPID --value newco-gateway; }
cur()  { readlink $P/current; }
ver()  { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' $P/current/META/package.json; }
cfg()  { journalctl -u newco-gateway --no-pager -o cat | grep -o ' cfg=[^ ]*' | tail -1; }
samples() {   # 采集在往缓存里写
  a=$(newco-gw status | python3 -c 'import json,sys; print(json.JSONDecoder().raw_decode(sys.stdin.read())[0]["next_seq"])'); sleep 8
  b=$(newco-gw status | python3 -c 'import json,sys; print(json.JSONDecoder().raw_decode(sys.stdin.read())[0]["next_seq"])')
  [ "$b" -gt "$a" ] || die "没在采集（$a → $b）"
}

step "旧布局装一台，现场加几条 mosquitto 规则"
echo lab-pw | sh /old/deploy/gateway/install.sh --mqtt-host broker.invalid --mqtt-password-stdin --pip-index https://pypi.org/simple
printf 'user ug65\ntopic readwrite lab/lora/#\n' >> /etc/mosquitto/newco.acl
mosquitto_passwd -b /etc/mosquitto/newco.passwd ug65 x; systemctl restart mosquitto
samples; was=$(cfg); [ -n "$was" ] || die "日志里没有 cfg="

step "包不对路：什么都不动"
before=$(pid)
for f in /pkg/v1/*.tar.gz; do [ "$f" = "$(pkg v1)" ] || other=$f; done
sh /kit/install.sh --package "$other" --dev && die "别的架构的包也收了"
sh /kit/install.sh --package "$(pkg v1)" && die "没有清单也没加 --dev 也收了"
eq "$(pid)" "$before" "采集进程"; [ ! -e $P/slots ] || die "槽位目录不该有"

step "迁到新布局"
inst v1
eq "$(cur)" slots/a "当前槽位"; eq "$(cat $V/good)" a good; eq "$(cfg)" "$was" "站点配置版本"
[ -L $P/app ] && [ -d $P/legacy-app ] || die "旧程序没挪开"
grep -q '^site_config: "/etc/newco-gateway/site.yaml"' $E/config.yaml || die "站点文件没移出程序目录"
grep -q 'lab/lora/#' /etc/mosquitto/newco.acl && grep -q '^ug65:' /etc/mosquitto/newco.passwd || die "现场的规则或账号丢了"
systemctl is-active --quiet newco-ota-guard.timer || die "守卫定时器没开"
samples; [ -s /run/newco-gateway/health.json ] || die "没有健康文件"

step "再装一遍同一个包：不重启"
before=$(pid); sh /kit/install.sh --package "$(pkg v1)" --dev; eq "$(pid)" "$before" "采集进程"
eq "$(ls /etc/systemd/system/*.bak.* 2>/dev/null | wc -l)" 0 "单元文件备份数"

step "退回旧布局，再升上来，清掉旧的"
sh /kit/install.sh --restore-legacy
[ ! -L $P/app ] && grep -q venv/bin/python /etc/systemd/system/newco-gateway.service || die "没退回去"
samples; eq "$(cfg)" "$was" "站点配置版本"
inst v1; samples; sh /kit/install.sh --purge-legacy
[ ! -e $P/legacy-app ] && [ ! -e $P/venv ] || die "旧的没清掉"

step "升一个版本；单元文件手工改过要备份；开远程升级"
echo '# 手工改的' >> /etc/systemd/system/newco-gateway.service
inst v2 --ota on
eq "$(cur)" slots/b "当前槽位"; eq "$(cat $V/fallback-ok)" a "应急退路"; samples
ls /etc/systemd/system/newco-gateway.service.bak.* >/dev/null || die "手工改过的单元文件没备份"
grep -q 'enabled: true' $E/config.yaml || die "开关没写进去"
! journalctl _SYSTEMD_UNIT=newco-gateway.service --no-pager | grep -A40 Traceback || die "采集程序报过错"

step "有没走完的升级任务：不装；--force 才装"
systemctl stop newco-ota-guard.timer; touch $V/busy
inst v2 && die "没拦住"
inst v2 --force; [ ! -e $V/busy ] || die "busy 还在"

step "新版本反复起不来：守卫换回上一个"
good=$(ver)
mkdir -p /etc/systemd/system/newco-gateway.service.d; printf '[Service]\nRestartSec=1\n' > /etc/systemd/system/newco-gateway.service.d/local.conf; systemctl daemon-reload
inst bad
eq "$(cur)" slots/a "当前槽位"
for _ in $(seq 60); do sleep 3; [ "$(cur)" != slots/b ] || break; done
eq "$(cur)" slots/b "守卫换回的槽位"; eq "$(ver)" "$good" "版本"; sleep 5; samples

step "守卫叫醒升级器收尾"
for _ in $(seq 40); do sleep 3; [ -e $V/emergency ] || break; done
[ ! -e $V/emergency ] || die "升级器没来收尾"
python3 -c 'import json; s=json.load(open("/var/lib/newco-ota/status.json")); assert s["result"] == "emergency_fallback" and s["slot"] == "b", s'
newco-gw ota status
echo; echo "全部通过"
