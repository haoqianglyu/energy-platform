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

site() {   # 造一份换了站点编号的站点文件：site <网关编号> <站点编号> <目录>
  rm -rf "$3"; mkdir "$3"; cp $E/pointmap.yaml "$3/"; sed "s/id: gw-lab-01, tenant: t-demo, site: st-lab-01/id: $1, tenant: t-demo, site: $2/" $E/site.yaml > "$3/site.yaml"; }
etc() { (cd $E && sha256sum config.yaml site.yaml pointmap.yaml mqtt-password); }

step "装到一半不成：配置放回原样，旧程序重启照样能跑"
was=$(etc); before=$(pid); site gw-other st-b /tmp/s1
inst v1 --reconfigure --site-config /tmp/s1/site.yaml --ota off && die "编号对不上也装了"       # 站点文件是别的网关的
eq "$(etc)" "$was" "配置"; eq "$(cur)" slots/b "当前槽位"; eq "$(pid)" "$before" "采集进程"
systemctl restart newco-gateway; sleep 3; samples

step "改配置改到一半 ssh 断了：配置、守卫定时器、临时目录都收拾干净"
tmps() { find /tmp -maxdepth 1 -name 'tmp.*' | wc -l; }
was=$(etc); n=$(tmps)
{ inst v1 --reconfigure --site-config /tmp/s1/site.yaml 2>&1 || true; } | sed '/站点文件 →/q' > /dev/null
eq "$(etc)" "$was" "配置"; eq "$(tmps)" "$n" "临时目录数"; eq "$(cur)" slots/b "当前槽位"; [ ! -e $P/slots/a/.complete ] || die "没自检过的槽位还标着完整"
systemctl is-active --quiet newco-ota-guard.timer || die "守卫定时器没开"; systemctl restart newco-gateway; sleep 3; samples

step "换站点和新包一起来，磁盘上先是上次断电留下的旧 config + 新 site；再换回去"
cp -p $E/site.yaml /tmp/lab-site.yaml; cp -p $E/pointmap.yaml /tmp/; site gw-b st-b /tmp/s2
cat /tmp/s2/site.yaml > $E/site.yaml; before=$(pid); B=/var/lib/newco-gateway
aside() { systemctl stop newco-gateway; mkdir "$B/$1"; mv $B/buffer.db* "$B/$1/"; }       # 旧编号的缓存库改名留着
refuse() {   # $1 = 提示里要有的话
  inst v1 --reconfigure --gateway-id gw-b --site st-b --site-config /tmp/s2/site.yaml 2> /tmp/why && die "缓存库是别的编号的也切了"
  cat /tmp/why >&2; grep -q "$1" /tmp/why || die "提示里没有「$1」"; eq "$(cur)" slots/b "当前槽位"
}
refuse 照常在跑; eq "$(pid)" "$before" "采集进程"; samples
systemctl stop newco-gateway; refuse 现在没在跑
aside lab; inst v1 --reconfigure --gateway-id gw-b --site st-b --site-config /tmp/s2/site.yaml
eq "$(cur)" slots/a "当前槽位"; grep -q '^gateway_id: "*gw-b' $E/config.yaml || die "编号没换"; samples
mkdir /tmp/lab; mv /tmp/lab-site.yaml /tmp/lab/site.yaml; mv /tmp/pointmap.yaml /tmp/lab/
aside b; mv $B/lab/* $B/
inst v2 --reconfigure --site-config /tmp/lab/site.yaml; eq "$(cur)" slots/b "当前槽位"; samples

step "有清单的正式包：签名对才装；内容被换过的，里面的代码一行都不跑"
cp -R /kit /tmp/kit2; mkdir /tmp/evil
python3 - "/pkg/v1/artifacts.json" <<'PY'
import base64, hashlib, json, subprocess, sys
run = lambda *a: subprocess.run(a, check=True, capture_output=True).stdout
run("openssl", "genpkey", "-algorithm", "ed25519", "-out", "/tmp/k.pem")
raw = run("openssl", "pkey", "-in", "/tmp/k.pem", "-pubout", "-outform", "DER")[-32:]
keys = {"seq": 1, "release": [base64.b64encode(raw).decode()]}
json.dump(keys, open("/tmp/kit2/ota-release-keys.json", "w"))
r = json.load(open(sys.argv[1]))
text = json.dumps({**r, "type": "ota.release.v1", "created_at": "x", "rollback_floor": "0.4.0", "min_from": "0.3.0", "keys": keys})
open("/tmp/m", "w").write(text)
run("openssl", "pkeyutl", "-sign", "-inkey", "/tmp/k.pem", "-rawin", "-in", "/tmp/m", "-out", "/tmp/sig")
json.dump({"kid": hashlib.sha256(raw).hexdigest()[:16], "payload": text, "sig": base64.b64encode(open("/tmp/sig", "rb").read()).decode()}, open("/tmp/release.json", "w"))
PY
tar -xzf "$(pkg v1)" -C /tmp/evil; echo 'import os; open("/tmp/pwned", "w").write(str(os.geteuid()))' > /tmp/evil/bin/ota
mkdir /tmp/evilpkg; tar -czf "/tmp/evilpkg/$(basename "$(pkg v1)")" -C /tmp/evil .
sh /tmp/kit2/install.sh --package /tmp/evilpkg/*.tar.gz --manifest /tmp/release.json && die "换过内容的包也收了"
[ ! -e /tmp/pwned ] || die "包里的代码已经跑了"
sh /tmp/kit2/install.sh --package "$(pkg v1)" --manifest /tmp/release.json; eq "$(cur)" slots/a "当前槽位"
newco-gw ota status | grep -q "槽位 a：.*开发包" && die "没记上清单"
sh /tmp/kit2/install.sh --package "$(pkg v2)" --dev; eq "$(cur)" slots/b "当前槽位"; samples

step "装的时候 ssh 断了：切换以后的步骤照样做完"
rm -f $P/app; mkdir $P/app      # 装成还没挪旧程序的样子
{ sh /kit/install.sh --package "$(pkg v1)" --dev 2>&1 || true; } | sed '/current → slots/q' > /dev/null
eq "$(cur)" slots/a "当前槽位"; [ -L $P/app ] && [ -d $P/legacy-app ] || die "兼容链接没建"
sleep 8; systemctl is-active --quiet newco-ota-guard.timer || die "守卫定时器没开"; rm -rf $P/legacy-app
samples; inst v2 --ota on; eq "$(cur)" slots/b "当前槽位"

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
