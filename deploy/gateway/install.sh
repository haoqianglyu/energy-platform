#!/bin/sh
# 边缘网关一键安装（树莓派 5，Raspberry Pi OS Lite 64-bit，Bookworm / Trixie）。幂等：重复执行只补齐缺的、更新程序，
# 不覆盖已有的配置和密码（要改配置加 --reconfigure）。
#
# 用法（在树莓派上，从程序包目录执行；开发机上用 deploy/gateway/push.sh 一步完成「拷程序 + 执行本脚本」）：
#   sudo sh deploy/gateway/install.sh [选项]
#     --gateway-id ID        缺省 gw-lab-01（= MQTT 账号）
#     --site CODE            缺省 st-lab-01
#     --site-config FILE     缺省 config/site-lab.yaml（相对程序目录）
#     --driver sim|rtu       缺省 sim（本机跑实验台模拟器）；rtu = 读真串口
#     --rtu-port DEV         缺省 /dev/rs485-a（udev 固定名，见 --map-rs485）
#     --mqtt-host HOST       缺省 iot.cosyhome.com.cn
#     --mqtt-port PORT       缺省 8883
#     --ca-file FILE         MQTT 服务器 CA（缺省用系统 CA；测试用自签证书时才需要）
#     --mqtt-password-stdin  从标准输入读 MQTT 密码（push.sh 用这个，密码不进命令行 / shell 历史）
#     --pip-index URL        缺省 https://mirrors.aliyun.com/pypi/simple/
#     --bundle ZIP|DIR       用管理平台下载的开通包（zip 或解压目录）：config.yaml / site.yaml / mqtt-password 直接装，
#                            zip：解到临时目录（结束必清）；装成功后删掉 zip（含明文密码）。zip 不在 $HOME / /tmp / /var/tmp 下、
#                            不是本人的普通文件，或加了 --keep-bundle 时保留并警告。传解压目录：不删，只提醒手动删
#     --keep-bundle          装成功后保留开通包 zip
#                            忽略 --gateway-id / --site / --site-config / --driver / --mqtt-*（以包里为准）
#     --reconfigure          重新生成 /etc/newco-gateway/config.yaml（旧的备份为 .bak.<时间>）；开通包换网关 / 换模式必须加，site.yaml 保留
#     --map-rs485            只做一件事：把现在插着的 FT232 USB 转 485 按序列号固定成 /dev/rs485-a、/dev/rs485-b
#     --no-start             装好但不启动服务
#     --config-source local|cloud  缺省 local；cloud = 收云端签名配置（要 --tenant 和 --platform-pubkey，或开通包里有 platform-pubkey）
#     --tenant CODE          cloud 模式必填（身份锚点）
#     --platform-pubkey FILE 平台配置签名公钥，装到 /etc/newco-gateway/platform-pubkey
#     --dry-run-config DIR   只给测试用：把 DIR 当 /etc/newco-gateway，只跑开通包门槛 + 生成 config.yaml / site.yaml，不要 root
#     --dry-run-mosquitto DIR 只给测试用：把 DIR 当 /etc/mosquitto，只生成本机 mosquitto 的规则和账号文件，不要 root
#   开通包规则：同编号重装才沿用现场的 site.yaml / 采集配置；换编号一律用包里的。
#   local → cloud 时把本机 config.yaml 备份成 config.local.yaml.bak；cloud → local 时从它恢复除身份和 mqtt 外的全部配置项。
#
# 装了什么：
#   /opt/newco-gateway/app       程序（newco/ + config/），每次执行覆盖
#   /opt/newco-gateway/venv      Python 虚拟环境（requirements-gateway.txt 变了才重装）
#   /etc/newco-gateway/          config.yaml、mqtt-password（云端账号）、local-mqtt-password、sim.env（640 root:newco-gw）
#   /var/lib/newco-gateway/      buffer.db（断网补传缓存）、模拟器状态
#   systemd：newco-gateway.service（开机自启、崩溃 5 s 后重启）、newco-sim-lab.service（driver=sim 时）
#   本机 mosquitto：只听 127.0.0.1:1883（模拟 / 真 UG65 的 LoRa 上行 → 网关），账号 gw-local、ug65-lab-01；
#     现场自己加的规则在 /etc/mosquitto/newco-local.acl，自己加的账号和 conf.d 里别的文件，本脚本都不动
#   journald 上限 200 MB / 30 天（日志轮转）；timesyncd 用阿里云 / 腾讯 NTP；时区 Asia/Shanghai
set -eu

GW_ID=gw-lab-01; SITE=st-lab-01; SITE_CONFIG=config/site-lab.yaml; DRIVER=sim; RTU_PORT=/dev/rs485-a
MQTT_HOST=iot.cosyhome.com.cn; MQTT_PORT=8883; CA_FILE=""; PW_STDIN=0; BUNDLE=""
PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/; RECONFIGURE=0; MAP_ONLY=0; START=1
CONFIG_SOURCE=local; TENANT=""; PUBKEY=""; DRY=""; DRY_MOSQ=""; KEEP_BUNDLE=0; BUNDLE_ZIP=""; BUNDLE_TMP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --gateway-id) GW_ID=$2; shift ;;
    --site) SITE=$2; shift ;;
    --site-config) SITE_CONFIG=$2; shift ;;
    --driver) DRIVER=$2; shift ;;
    --rtu-port) RTU_PORT=$2; shift ;;
    --mqtt-host) MQTT_HOST=$2; shift ;;
    --mqtt-port) MQTT_PORT=$2; shift ;;
    --ca-file) CA_FILE=$2; shift ;;
    --mqtt-password-stdin) PW_STDIN=1 ;;
    --bundle) BUNDLE=$2; shift ;;
    --keep-bundle) KEEP_BUNDLE=1 ;;
    --pip-index) PIP_INDEX=$2; shift ;;
    --reconfigure) RECONFIGURE=1 ;;
    --map-rs485) MAP_ONLY=1 ;;
    --no-start) START=0 ;;
    --config-source) CONFIG_SOURCE=$2; shift ;;
    --tenant) TENANT=$2; shift ;;
    --platform-pubkey) PUBKEY=$2; shift ;;
    --dry-run-config) DRY=$2; shift ;;
    --dry-run-mosquitto) DRY_MOSQ=$2; shift ;;
    -h|--help) sed -n '2,34p' "$0"; exit 0 ;;
    *) echo "未知参数 $1（--help 看用法）" >&2; exit 2 ;;
  esac
  shift
done
PREFIX=/opt/newco-gateway; ETC=/etc/newco-gateway; VAR=/var/lib/newco-gateway; SVC_USER=newco-gw
if [ -n "$DRY" ]; then ETC=$DRY; fi
# config.yaml 的读取 / 比较 / 合并都交给 newco/gwinstall_cfg.py（PyYAML 解析，引号 / 注释 / 键顺序都对），不用 sed / awk 拆 YAML
CFGPY=$(cd "$(dirname "$0")/../.." && pwd)/newco/gwinstall_cfg.py
PY=""
pick_py() {   # 带 PyYAML 的 python：已装的 venv > 系统 python3；都没有就装 python3-yaml（装机前就要读开通包）
  [ -f "$CFGPY" ] || { echo "没找到 $CFGPY：请从程序包目录执行" >&2; exit 1; }
  for p in "$PREFIX/venv/bin/python" python3; do
    if "$p" -I -c 'import yaml' >/dev/null 2>&1; then PY=$p; return 0; fi
  done
  if [ -z "$DRY" ] && [ "$(id -u)" = 0 ] && command -v apt-get >/dev/null 2>&1; then
    echo "==> 安装 python3-yaml（读开通包 config.yaml 要用）" >&2
    { apt-get install -y -q python3-yaml || { apt-get update -q && apt-get install -y -q python3-yaml; }; } >/dev/null
    if python3 -I -c 'import yaml' >/dev/null 2>&1; then PY=python3; return 0; fi
  fi
  echo "读写 config.yaml 需要带 PyYAML 的 python3（sudo apt-get install python3-yaml）" >&2; exit 2
}
yget() { "$PY" -I "$CFGPY" get "$2" "$1"; }   # 顶层标量：yget KEY FILE（文件 / 键不存在为空，YAML 坏了报错退出）
cfgpy() { "$PY" -I "$CFGPY" "$@"; }
SAME_ID=0; LOCAL_BASE=""; OLD_SRC=""; LOCAL_BAK=$ETC/config.local.yaml.bak
if [ -n "$BUNDLE" ] && [ -f "$BUNDLE" ]; then   # 开通包 zip：只解出认识的文件（扁平、不跟路径）到 700 临时目录，退出时（成功失败都）清掉
  case "$BUNDLE" in *.zip|*.ZIP) ;; *) echo "--bundle 要给开通包 zip 或解压目录" >&2; exit 2 ;; esac
  pick_py
  BUNDLE_ZIP=$BUNDLE
  BUNDLE_TMP=$(mktemp -d "${TMPDIR:-/tmp}/newco-bundle.XXXXXX") && chmod 700 "$BUNDLE_TMP" || { echo "建临时目录失败" >&2; exit 1; }
  trap 'rm -rf "$BUNDLE_TMP"' EXIT
  trap 'exit 130' INT TERM HUP
  "$PY" -I - "$BUNDLE_ZIP" "$BUNDLE_TMP" <<'PYEOF' || { echo "开通包 zip 读不了（坏包？）" >&2; exit 2; }
import os, sys, zipfile
names = {"config.yaml", "site.yaml", "mqtt-password", "platform-pubkey", "README.txt"}
with zipfile.ZipFile(sys.argv[1]) as z:
    for i in z.infolist():
        n = os.path.basename(i.filename)
        if n in names and not i.is_dir() and i.file_size <= 1 << 20:
            fd = os.open(os.path.join(sys.argv[2], n), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(z.read(i))
PYEOF
  BUNDLE=$BUNDLE_TMP
fi
finish_bundle() {   # 装成功后调用：删开通包 zip（明文密码），不满足条件就保留并警告；解压目录只提醒
  [ -n "$BUNDLE" ] || return 0
  if [ -z "$BUNDLE_ZIP" ]; then
    printf '\033[1;33m[!]\033[0m %s\n' "开通包目录 $BUNDLE 含明文 MQTT 密码，装好了请手动删除（rm -r）" >&2; return 0
  fi
  if [ "$KEEP_BUNDLE" = 1 ]; then
    printf '\033[1;33m[!]\033[0m %s\n' "按 --keep-bundle 保留开通包 ${BUNDLE_ZIP}（含明文 MQTT 密码，用完请删除）" >&2; return 0
  fi
  why=$("$PY" -I - "$BUNDLE_ZIP" "${SUDO_USER:-$(id -un)}" "${HOME:-/root}" "${TMPDIR:-/tmp}" <<'PYEOF'
import os, pwd, stat, sys
p, user, roots = sys.argv[1], sys.argv[2], sys.argv[3:]
try:
    uid = pwd.getpwnam(user).pw_uid
    if user != "root":
        roots.append(pwd.getpwnam(user).pw_dir)
except KeyError:
    uid = os.getuid()
roots = [os.path.realpath(r) for r in roots + ["/tmp", "/var/tmp"]]
st = os.lstat(p)
real = os.path.realpath(p)
if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
    print("不是普通文件")
elif st.st_uid != uid:
    print(f"属主不是 {user}")
elif not any(real.startswith(r.rstrip("/") + "/") for r in roots if r != "/"):
    print("不在默认可写位置（$HOME / /tmp / /var/tmp）")
PYEOF
) || why="检查失败"
  if [ -n "$why" ]; then
    printf '\033[1;33m[!]\033[0m %s\n' "开通包 ${BUNDLE_ZIP} ${why}，保留不删；含明文 MQTT 密码，请手动删除" >&2; return 0
  fi
  printf '\033[1;34m==>\033[0m %s\n' "安装成功，删除开通包 ${BUNDLE_ZIP}（含明文 MQTT 密码；要留着下次加 --keep-bundle）"
  rm -f "$BUNDLE_ZIP"
}
if [ -n "$BUNDLE" ]; then   # 开通包：以包里的 config.yaml 为准
  BUNDLE=$(cd "$BUNDLE" 2>/dev/null && pwd) || { echo "开通包目录不存在" >&2; exit 2; }
  for f in config.yaml site.yaml mqtt-password; do [ -s "$BUNDLE/$f" ] || { echo "开通包 $BUNDLE 缺 $f" >&2; exit 2; }; done
  pick_py
  GW_ID=$(yget gateway_id "$BUNDLE/config.yaml"); SITE=$(yget site "$BUNDLE/config.yaml")
  DRIVER=$(yget driver "$BUNDLE/config.yaml"); [ -n "$DRIVER" ] || DRIVER=rtu
  [ -n "$GW_ID" ] && [ -n "$SITE" ] || { echo "开通包 config.yaml 缺 gateway_id / site" >&2; exit 2; }
  NEW_SRC=$(yget config_source "$BUNDLE/config.yaml")
  case "${NEW_SRC:-local}" in local|cloud) ;; *) echo "开通包 config_source 只能是 local / cloud" >&2; exit 2 ;; esac
  if [ "$NEW_SRC" = cloud ]; then CONFIG_SOURCE=cloud; fi   # 平台管理（db）的开通包：要平台公钥（包里的 platform-pubkey 或 --platform-pubkey）
  [ "$PW_STDIN" = 0 ] || { echo "--bundle 和 --mqtt-password-stdin 不能同时用（密码在包里）" >&2; exit 2; }
  # 已装过别的网关：不带 --reconfigure 会保留旧 config.yaml，此时再换密码 = 旧编号配新密码、网关掉线。动密码前就拦下。
  OLD_CFG=$ETC/config.yaml
  OLD_GW=$(yget gateway_id "$OLD_CFG")
  if [ -n "$OLD_GW" ] && [ "$OLD_GW" != "$GW_ID" ] && [ "$RECONFIGURE" = 0 ]; then
    echo "本机已装网关 ${OLD_GW}，开通包是 ${GW_ID}；换网关要加 --reconfigure（旧配置和密码会备份）" >&2; exit 2
  fi
  # 换模式（local ⇄ cloud）也要显式 --reconfigure：不加会保留旧 config.yaml，平台已切换、网关仍跑旧模式（Codex 第 13 段必修 2）
  OLD_SRC=$(yget config_source "$OLD_CFG")
  if [ -f "$OLD_CFG" ] && [ "${OLD_SRC:-local}" != "${NEW_SRC:-local}" ] && [ "$RECONFIGURE" = 0 ]; then
    echo "本机网关是 ${OLD_SRC:-local} 模式，开通包是 ${NEW_SRC:-local} 模式；换模式要加 --reconfigure（只换 config.yaml / 密码 / 公钥，site.yaml 保留）" >&2; exit 2
  fi
  # 同编号重装才沿用现场配置；换编号用包里的（旧站点身份对不上新编号，网关起不来，Codex 第 13 段第 2 轮必修 2）
  if [ -n "$OLD_GW" ] && [ "$OLD_GW" = "$GW_ID" ]; then SAME_ID=1; fi
  # 回本机模式 / 本机模式同编号重装：底稿是现场采集配置（driver / rtu / bus_overrides / site_config…），只换身份和 mqtt（第 2 轮必修 1）
  if [ "$CONFIG_SOURCE" = local ] && [ "$SAME_ID" = 1 ]; then
    if [ "${OLD_SRC:-local}" != cloud ]; then LOCAL_BASE=$OLD_CFG
    elif [ -f "${LOCAL_BAK}" ] && BAK_GW=$(yget gateway_id "${LOCAL_BAK}") && [ "$BAK_GW" = "$GW_ID" ]; then LOCAL_BASE=${LOCAL_BAK}
    else
      echo "本机是 cloud 模式，没有 $GW_ID 的本机采集配置备份 ${LOCAL_BAK}，切回 local 会丢掉现场的 driver / 串口 / 总线覆盖 / site_config。" >&2
      echo "请拿原来的本机配置（或按现场手工补好上述各项）写成 ${LOCAL_BAK} 后再执行本命令。" >&2; exit 2
    fi
  fi
fi
case "$DRIVER" in sim|rtu) ;; *) echo "--driver 只能是 sim 或 rtu" >&2; exit 2 ;; esac
case "$CONFIG_SOURCE" in local|cloud) ;; *) echo "--config-source 只能是 local / cloud" >&2; exit 2 ;; esac

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
# 本机 mosquitto 的规则和账号：只管 gw-local、ug65-lab-01 两个账号和它们的规则，现场另加的（接真 UG65 等）原样留着。
#   newco-local.acl  现场规则，本脚本只往里补、不删不改
#   newco.acl        生成的 = 现场规则 + 本脚本的规则（mosquitto 的 acl_file 只能是一个文件；同一个 user 写几段是累加的）
# 现场直接改过 newco.acl：和上次生成的那份（$STATE/.local-acl-last）比，多出来的规则先收进 newco-local.acl 再生成；
# 没有上次那份（老版本装的），或现场文件不见了，就和本脚本自己的规则比。
# 现场规则放前面：它开头可以有不属于任何 user 的匿名规则，放后面会被算到 ug65-lab-01 头上。
mosq_own() { if [ -z "$DRY_MOSQ" ]; then chown "$1" "$2"; fi; }
put600() { install -m 600 "$1" "$2.new"; mosq_own "$3" "$2.new"; mv "$2.new" "$2"; }   # 源 目标 属主：同目录改名，断电不留半个文件
mosq_check() {   # 现场规则写错一行，mosquitto 就整个起不来：动任何东西之前先拦下
  if [ -f "$MOSQ/newco-local.acl" ]; then cfgpy acl-check "$MOSQ/newco-local.acl" || { echo "改好这个文件再重跑" >&2; exit 1; }; fi
}
mosq_files() {   # 要 $MOSQ $STATE $LOCAL_PW $UG65_PW $tmpd；有变化置 mchanged=1，换掉的旧文件在 $tmpd/prev
  acl=$MOSQ/newco.acl; lacl=$MOSQ/newco-local.acl; pwf=$MOSQ/newco.passwd; last=$STATE/.local-acl-last; stamp=$(date +%Y%m%d%H%M%S)
  mosq_check; mkdir "$tmpd/prev"
  cat > "$tmpd/base.acl" <<EOF
user gw-local
topic read lora/+/uplink
user ug65-lab-01
topic write lora/ug65-lab-01/uplink
EOF
  known=$tmpd/base.acl
  if [ -f "$lacl" ]; then
    cp "$lacl" "$tmpd/local.acl"; if [ -f "$last" ]; then known=$last; fi
  else echo "# 现场自己加的 mosquitto 规则，install.sh 不删不改；改完重跑 install.sh 生效" > "$tmpd/local.acl"; fi
  if [ -f "$acl" ] && ! cmp -s "$acl" "$known"; then
    n=$(cfgpy acl-split "$acl" "$tmpd/local.acl" "$known") || { echo "$acl 处理失败，没有改动" >&2; exit 1; }
    cp -p "$acl" "$acl.bak.$stamp"
    if [ "$n" != 0 ]; then warn "$acl 里有 $n 条现场加的规则，已收进 ${lacl}；不要的从那里删掉再重跑（原文件备份为 $acl.bak.${stamp}）"; fi
  fi
  if ! cmp -s "$tmpd/local.acl" "$lacl"; then put600 "$tmpd/local.acl" "$lacl" root:root; fi
  { echo "# install.sh 生成。现场规则写在 newco-local.acl（要删规则也在那里删）"; echo; cat "$tmpd/local.acl"; echo; cat "$tmpd/base.acl"; } > "$tmpd/newco.acl"
  if ! cmp -s "$tmpd/newco.acl" "$acl"; then
    if [ -f "$acl" ]; then cp -p "$acl" "$tmpd/prev/"; fi
    put600 "$tmpd/newco.acl" "$acl" mosquitto:mosquitto; mchanged=1
  fi
  if ! cmp -s "$acl" "$last"; then
    if [ -f "$last" ]; then cp -p "$last" "$tmpd/prev/"; fi
    put600 "$acl" "$last" root:root
  fi

  # 密码文件每次生成的哈希加盐不同，不能直接比文件：按「账号 + 明文」的摘要判断要不要换
  pwh=$(printf 'gw-local:%s ug65-lab-01:%s' "$LOCAL_PW" "$UG65_PW" | sha256sum | cut -c1-16)
  if [ ! -f "$pwf" ] || [ "$(cat "$STATE/.local-pw-hash" 2>/dev/null)" != "$pwh" ] || ! grep -q '^gw-local:' "$pwf" || ! grep -q '^ug65-lab-01:' "$pwf"; then
    if [ ! -f "$pwf" ] && [ -f "$STATE/.local-pw-hash" ]; then
      warn "$pwf 不见了，重新生成；现场另加过的账号（如真 UG65 的）要重新添加：sudo mosquitto_passwd $pwf 账号名"
    fi
    # 自己的两行单独生成，现场的行原样抄过来：mosquitto_passwd 遇到注释 / 空行就不往下读，直接让它改现场文件会丢账号
    : > "$tmpd/own.passwd"; chmod 600 "$tmpd/own.passwd"
    mosquitto_passwd -b "$tmpd/own.passwd" gw-local "$LOCAL_PW" 2> "$tmpd/err" && mosquitto_passwd -b "$tmpd/own.passwd" ug65-lab-01 "$UG65_PW" 2> "$tmpd/err" \
      || { echo "生成本机 mosquitto 账号失败，$pwf 没有改动：$(cat "$tmpd/err")" >&2; exit 1; }
    if [ -f "$pwf" ]; then
      cp -p "$pwf" "$tmpd/prev/"
      { grep -a -v -e '^gw-local:' -e '^ug65-lab-01:' "$pwf" || true; } > "$tmpd/newco.passwd"
    fi
    cat "$tmpd/own.passwd" >> "$tmpd/newco.passwd"
    put600 "$tmpd/newco.passwd" "$pwf" mosquitto:mosquitto; mchanged=1
    echo "$pwh" > "$STATE/.local-pw-hash"
  fi
}
gen_config() {   # 生成并落盘 $ETC/config.yaml（+ 开通包的 site.yaml）；--dry-run-config 只跑这一步
CFG=$ETC/config.yaml
cat > "$CFG.new" <<EOF
# 边缘网关配置（install.sh 生成；字段说明见程序包 deploy/gateway/config.example.yaml）
# 改完：sudo systemctl restart newco-gateway
gateway_id: $GW_ID
site: $SITE
site_config: $PREFIX/app/$SITE_CONFIG
driver: $DRIVER                  # sim = 本机实验台模拟器；rtu = 真串口
rtu:
  port: $RTU_PORT
mqtt:
  host: $MQTT_HOST
  port: $MQTT_PORT
  tls: true
  ca_file: "$CA_FILE"
  username: $GW_ID
  password_file: $ETC/mqtt-password
  client_id: $GW_ID-edge
local_broker:
  host: 127.0.0.1
  port: 1883
  username: gw-local
  password_file: $ETC/local-mqtt-password
buffer:
  path: $VAR/buffer.db
  max_age_days: 7
  max_mb: 1024
  min_free_mb: 500
uplink:
  ack: app
  ack_timeout_s: 30
  backfill_rate: 200
  batch_max: 60
  max_inflight: 10
time:
  mode: auto
  unsynced_hold_max_s: 900
EOF
# cloud 才追加（local 生成的文件和以前逐字节相同，升级不触发「配置有变」）
[ "$CONFIG_SOURCE" = cloud ] && printf 'config_source: cloud              # 收云端签名配置\ntenant: %s\n' "$TENANT" >> "$CFG.new"
if [ -n "$BUNDLE" ]; then   # 开通包：config.yaml 以包为准（保留 / --reconfigure 规则同下）
  # 底稿是现场采集配置时：除身份（gateway_id / site）和 mqtt 外全保留（按 YAML 映射合并）
  if [ -n "$LOCAL_BASE" ]; then cfgpy merge "$BUNDLE/config.yaml" "$LOCAL_BASE" "$CFG.new"
  else cp "$BUNDLE/config.yaml" "$CFG.new"; fi
  if [ "$SAME_ID" = 1 ] && [ "$CONFIG_SOURCE" = cloud ]; then   # 同编号 cloud 包：包里写了 driver / site_config 才换成现场值
    cfgpy keep "$CFG.new" "$CFG" "$CFG.new" driver site_config
  fi
  # local → cloud：先把本机采集配置存成固定名备份（每次覆盖成最新），切回 local 时恢复
  if [ "$SAME_ID" = 1 ] && [ "$CONFIG_SOURCE" = cloud ] && [ "${OLD_SRC:-local}" != cloud ] && [ "$RECONFIGURE" = 1 ]; then
    cp -p "$CFG" "${LOCAL_BAK}"; say "本机采集配置已备份到 ${LOCAL_BAK}（切回 local 时恢复）"
  fi
  # site.yaml：同编号已有就保留（包里是零总线零设备的骨架）；换编号 / 没有时装包里的，旧的备份
  if [ ! -f "$ETC/site.yaml" ] || [ "$SAME_ID" = 0 ]; then
    if [ -f "$ETC/site.yaml" ]; then cp -p "$ETC/site.yaml" "$ETC/site.yaml.bak.$(date +%Y%m%d%H%M%S)"; fi
    if [ -n "$DRY" ]; then cp "$BUNDLE/site.yaml" "$ETC/site.yaml"; else install -m 640 -g "$SVC_USER" "$BUNDLE/site.yaml" "$ETC/site.yaml"; fi
    say "已写 $ETC/site.yaml"
  fi
fi
if [ ! -f "$CFG" ]; then
  mv "$CFG.new" "$CFG"; say "已写 $CFG"
elif [ "$RECONFIGURE" = 1 ]; then
  if ! cmp -s "$CFG" "$CFG.new" >/dev/null 2>&1; then
    cp "$CFG" "$CFG.bak.$(date +%Y%m%d%H%M%S)"; mv "$CFG.new" "$CFG"; say "已重写 ${CFG}（旧的已备份）"
  else rm -f "$CFG.new"; fi
else
  if ! cmp -s "$CFG" "$CFG.new" >/dev/null 2>&1; then
    warn "$CFG 已存在且与本次参数不同，保留原文件（要按参数重写加 --reconfigure）："
    diff "$CFG" "$CFG.new" | sed 's/^/    /' || true
  fi
  rm -f "$CFG.new"
fi
if [ -z "$DRY" ]; then chown root:"$SVC_USER" "$CFG"; chmod 640 "$CFG"; fi
}
if [ -n "$DRY_MOSQ" ]; then
  pick_py; MOSQ=$DRY_MOSQ; STATE=$DRY_MOSQ/state; mkdir -p "$STATE"; tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  LOCAL_PW=${TEST_LOCAL_PW:-a}; UG65_PW=${TEST_UG65_PW:-b}; mchanged=0; mosq_files; echo "mchanged=$mchanged"; exit 0
fi
if [ -n "$DRY" ]; then gen_config; finish_bundle; exit 0; fi
[ "$(id -u)" = 0 ] || { echo "要用 root 执行：sudo sh $0 ..." >&2; exit 1; }
MOSQ=/etc/mosquitto
if [ -f "$MOSQ/newco-local.acl" ]; then [ -n "$PY" ] || pick_py; mosq_check; fi

# 克隆镜像常见问题：machine-id 空 / 占位（uninitialized）/ 全 0 → 多台网关同一个 id（hw_serial 兜底会撞号）
mid=$(cat /etc/machine-id 2>/dev/null || true)
case "$mid" in
  ""|uninitialized|00000000000000000000000000000000|*[!0-9a-f]*)
    warn "/etc/machine-id 为空或是镜像占位值（${mid:-空}）：请重新生成后重启：sudo rm -f /etc/machine-id && sudo systemd-machine-id-setup（见 deploy/gateway/IMAGE.md）" ;;
esac

SRC=$(cd "$(dirname "$0")/../.." && pwd)

# ---------------------------------------------------------------- RS485 固定设备名
map_rs485() {
  rules=/etc/udev/rules.d/99-newco-rs485.rules
  n=0; tmp=$(mktemp)
  echo "# newco：FT232 USB 转 RS485 按序列号固定名字（install.sh --map-rs485 生成；改了插口不影响）" > "$tmp"
  for dev in /dev/ttyUSB*; do
    [ -e "$dev" ] || continue
    serial=$(udevadm info -q property -n "$dev" | sed -n 's/^ID_SERIAL_SHORT=//p')
    vid=$(udevadm info -q property -n "$dev" | sed -n 's/^ID_VENDOR_ID=//p')
    pid=$(udevadm info -q property -n "$dev" | sed -n 's/^ID_MODEL_ID=//p')
    [ -n "$serial" ] || { warn "$dev 没有序列号，跳过"; continue; }
    name=rs485-$(echo abcdefgh | cut -c$((n + 1)))
    echo "SUBSYSTEM==\"tty\", ATTRS{idVendor}==\"$vid\", ATTRS{idProduct}==\"$pid\", ATTRS{serial}==\"$serial\", SYMLINK+=\"$name\", GROUP=\"dialout\", MODE=\"0660\"" >> "$tmp"
    say "${dev}（$vid:$pid 序列号 ${serial}）→ /dev/$name"
    n=$((n + 1))
  done
  if [ "$n" = 0 ]; then warn "没有发现 /dev/ttyUSB*（USB 转 485 没插？dmesg | tail 看看）"; rm -f "$tmp"; return 0; fi
  install -m 644 "$tmp" "$rules"; rm -f "$tmp"
  udevadm control --reload-rules && udevadm trigger --subsystem-match=tty
  sleep 1; ls -l /dev/rs485-* 2>/dev/null || true
  say "已写 ${rules}。请在两只转换器上贴标签（rs485-a / rs485-b，按上面的序列号）"
}
if [ "$MAP_ONLY" = 1 ]; then map_rs485; exit 0; fi

# ---------------------------------------------------------------- 系统检查
. /etc/os-release
say "系统：${PRETTY_NAME}，$(uname -m)，内核 $(uname -r)"
[ "$(uname -m)" = aarch64 ] || warn "不是 64 位系统（$(uname -m)），建议用 Raspberry Pi OS Lite 64-bit"
case "${VERSION_CODENAME:-}" in bookworm|trixie|forky) ;; *) warn "未验证的系统版本 ${VERSION_CODENAME:-?}（按 Bookworm 处理）" ;; esac
[ -f "$SRC/newco/gateway.py" ] || { echo "在 $SRC 下没找到 newco/gateway.py：请从程序包目录执行" >&2; exit 1; }

# ---------------------------------------------------------------- apt
PKGS="python3 python3-venv python3-pip python3-yaml sqlite3 mosquitto mosquitto-clients ca-certificates"
missing=""
for p in $PKGS; do dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"; done
if [ -n "$missing" ]; then
  say "安装系统包：$missing"
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q $missing
else
  say "系统包已齐"
fi

# ---------------------------------------------------------------- 时区 / 对时
if [ "$(timedatectl show -p Timezone --value 2>/dev/null)" != Asia/Shanghai ]; then
  timedatectl set-timezone Asia/Shanghai && say "时区设为 Asia/Shanghai"
fi
setup_ntp() {
# config.yaml 的 ntp_servers（可选，本机配置）：有就只用它们；没有 = 保持原来的缺省（阿里云 / 腾讯）
[ -n "$PY" ] || pick_py
NTP_SRC=$CFG   # 读最终落盘的 config.yaml（gen_config 之后调用；同编号重装保留现场 ntp_servers，与系统对时一致）
NTP_LIST=$(cfgpy ntp "$NTP_SRC") || { warn "config.yaml 的 ntp_servers 格式不对，按缺省对时服务器"; NTP_LIST=""; }
NTP_LIST=$(echo $NTP_LIST)   # 一行一个 → 空格分隔
if systemctl list-unit-files chrony.service >/dev/null 2>&1 && systemctl is-enabled chrony >/dev/null 2>&1; then
  mkdir -p /etc/chrony/sources.d
  if [ -n "$NTP_LIST" ]; then for h in $NTP_LIST; do printf 'server %s iburst\n' "$h"; done > /etc/chrony/sources.d/newco.sources
  else printf 'server ntp.aliyun.com iburst\nserver ntp.tencent.com iburst\npool cn.pool.ntp.org iburst\n' > /etc/chrony/sources.d/newco.sources; fi
  chronyc reload sources >/dev/null 2>&1 || systemctl restart chrony
  say "chrony 加了阿里云 / 腾讯 NTP"
else
  mkdir -p /etc/systemd/timesyncd.conf.d
  conf=/etc/systemd/timesyncd.conf.d/newco.conf
  want='[Time]
NTP=ntp.aliyun.com ntp.tencent.com ntp1.aliyun.com
FallbackNTP=cn.pool.ntp.org 0.debian.pool.ntp.org'
  [ -z "$NTP_LIST" ] || want="[Time]
NTP=$NTP_LIST"
  if [ "$(cat "$conf" 2>/dev/null)" != "$want" ]; then
    echo "$want" > "$conf"
    systemctl restart systemd-timesyncd || true
    say "timesyncd 对时服务器：${NTP_LIST:-阿里云 / 腾讯 NTP}"
  fi
  timedatectl set-ntp true || true
fi
}

# ---------------------------------------------------------------- 日志轮转（journald）
mkdir -p /etc/systemd/journald.conf.d
jconf=/etc/systemd/journald.conf.d/newco.conf
jwant='[Journal]
SystemMaxUse=200M
SystemMaxFileSize=20M
MaxRetentionSec=30day'
if [ "$(cat "$jconf" 2>/dev/null)" != "$jwant" ]; then
  echo "$jwant" > "$jconf"; systemctl restart systemd-journald; say "journald：最多 200 MB / 30 天"
fi

# ---------------------------------------------------------------- 用户 / 目录
if ! id "$SVC_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$VAR" --no-create-home --shell /usr/sbin/nologin "$SVC_USER"
  say "建系统用户 $SVC_USER"
fi
usermod -a -G dialout "$SVC_USER"     # 读 /dev/ttyUSB*
install -d -m 755 "$PREFIX"
install -d -m 750 -o root -g "$SVC_USER" "$ETC"
install -d -m 750 -o "$SVC_USER" -g "$SVC_USER" "$VAR"

# ---------------------------------------------------------------- 程序
say "安装程序到 $PREFIX/app"
rm -rf "$PREFIX/app.new"
mkdir -p "$PREFIX/app.new"
cp -R "$SRC/newco" "$SRC/config" "$PREFIX/app.new/"
cp "$SRC/requirements-gateway.txt" "$PREFIX/app.new/"
find "$PREFIX/app.new" -name __pycache__ -type d -prune -exec rm -rf {} +
OLD_HASH=$(cd "$PREFIX/app" 2>/dev/null && find newco config -type f | sort | xargs cat 2>/dev/null | sha256sum | cut -c1-12 || echo none)
rm -rf "$PREFIX/app.old"; [ -d "$PREFIX/app" ] && mv "$PREFIX/app" "$PREFIX/app.old"
mv "$PREFIX/app.new" "$PREFIX/app"
NEW_HASH=$(cd "$PREFIX/app" && find newco config -type f | sort | xargs cat | sha256sum | cut -c1-12)
[ "$OLD_HASH" = "$NEW_HASH" ] && CODE_CHANGED=0 || CODE_CHANGED=1
say "程序版本 ${NEW_HASH}（$([ $CODE_CHANGED = 1 ] && echo 已更新 || echo 未变)）"

REQ_HASH=$(sha256sum "$PREFIX/app/requirements-gateway.txt" | cut -c1-16)
if [ ! -x "$PREFIX/venv/bin/python" ] || [ "$(cat "$PREFIX/venv/.req-hash" 2>/dev/null)" != "$REQ_HASH" ]; then
  say "建 Python 虚拟环境并安装依赖（${PIP_INDEX}）"
  [ -x "$PREFIX/venv/bin/python" ] || python3 -m venv "$PREFIX/venv"
  # PIP_CONFIG_FILE=/dev/null：不用 Raspberry Pi OS 自带的 piwheels 额外源（国内慢）
  PIP_CONFIG_FILE=/dev/null "$PREFIX/venv/bin/pip" install -q --disable-pip-version-check -i "$PIP_INDEX" \
    -r "$PREFIX/app/requirements-gateway.txt"
  echo "$REQ_HASH" > "$PREFIX/venv/.req-hash"
else
  say "Python 依赖已是最新"
fi
"$PREFIX/venv/bin/python" -c "import paho.mqtt, pymodbus, yaml, serial" || { echo "依赖导入失败" >&2; exit 1; }
"$PREFIX/venv/bin/python" -m compileall -q "$PREFIX/app/newco" >/dev/null   # 服务以只读文件系统运行，先编译好

# ---------------------------------------------------------------- 密码
umask 027
rand() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
if [ -n "$BUNDLE" ]; then
  [ -s "$ETC/mqtt-password" ] && ! cmp -s "$BUNDLE/mqtt-password" "$ETC/mqtt-password" && cp -p "$ETC/mqtt-password" "$ETC/mqtt-password.bak.$(date +%Y%m%d%H%M%S)"
  install -m 640 "$BUNDLE/mqtt-password" "$ETC/mqtt-password.tmp"; mv "$ETC/mqtt-password.tmp" "$ETC/mqtt-password"
  say "已写云端 MQTT 密码（开通包 → $ETC/mqtt-password）"
elif [ "$PW_STDIN" = 1 ]; then
  IFS= read -r pw || true
  [ -n "$pw" ] || { echo "--mqtt-password-stdin：标准输入为空" >&2; exit 1; }
  printf '%s' "$pw" > "$ETC/mqtt-password.tmp"; mv "$ETC/mqtt-password.tmp" "$ETC/mqtt-password"
  say "已写云端 MQTT 密码（$ETC/mqtt-password）"
elif [ ! -s "$ETC/mqtt-password" ]; then
  if [ -t 0 ]; then
    printf '云端 MQTT 密码（%s，服务器 .env 的 MQTT_GW_LAB_01_PASSWORD）：' "$GW_ID"; stty -echo; IFS= read -r pw; stty echo; echo
    printf '%s' "$pw" > "$ETC/mqtt-password"
  else
    warn "还没有云端 MQTT 密码：写到 $ETC/mqtt-password 后 systemctl restart newco-gateway"
    : > "$ETC/mqtt-password"
  fi
fi
[ -s "$ETC/local-mqtt-password" ] || rand > "$ETC/local-mqtt-password"
[ -s "$ETC/sim.env" ] || echo "UG65_MQTT_PASSWORD=$(rand)" > "$ETC/sim.env"
chown root:"$SVC_USER" "$ETC/mqtt-password" "$ETC/local-mqtt-password" "$ETC/sim.env"
chmod 640 "$ETC/mqtt-password" "$ETC/local-mqtt-password" "$ETC/sim.env"
umask 022

# ---------------------------------------------------------------- 本机 mosquitto（只听 127.0.0.1）
say "配置本机 mosquitto（127.0.0.1:1883）"
LOCAL_PW=$(cat "$ETC/local-mqtt-password")
UG65_PW=$(sed -n 's/^UG65_MQTT_PASSWORD=//p' "$ETC/sim.env")
tmpd=$(mktemp -d)
cat > "$tmpd/newco.conf" <<EOF
# newco 边缘网关（install.sh 生成）：LoRa 上行（UG65 / 模拟 UG65）→ 网关。只听本机；接真 UG65 时再加局域网 listener。
listener 1883 127.0.0.1
allow_anonymous false
password_file /etc/mosquitto/newco.passwd
acl_file /etc/mosquitto/newco.acl
EOF
[ -n "$PY" ] || pick_py
mchanged=0; STATE=$PREFIX; mosq_files
if ! cmp -s "$tmpd/newco.conf" /etc/mosquitto/conf.d/newco.conf; then install -m 644 "$tmpd/newco.conf" /etc/mosquitto/conf.d/newco.conf; mchanged=1; fi
systemctl enable mosquitto >/dev/null 2>&1
if [ "$mchanged" = 1 ] || ! systemctl is-active --quiet mosquitto; then systemctl restart mosquitto || true; fi
if ! systemctl is-active --quiet mosquitto; then
  journalctl -u mosquitto -n 20 --no-pager || true
  for f in newco.acl newco.passwd; do   # 换上的规则 / 账号它不认：放回原来的，先让 LoRa 数据接着走
    if [ -f "$tmpd/prev/$f" ]; then cp -p "$tmpd/prev/$f" "/etc/mosquitto/$f"; fi
  done
  if [ -f "$tmpd/prev/.local-acl-last" ]; then cp -p "$tmpd/prev/.local-acl-last" "$PREFIX/"; fi
  rm -f "$PREFIX/.local-pw-hash"; rm -rf "$tmpd"
  systemctl reset-failed mosquitto || true   # 刚才连着起不来，别让启动次数限制把这次也挡了
  systemctl restart mosquitto || true
  if systemctl is-active --quiet mosquitto; then echo "本机 mosquitto 不认新的规则 / 账号文件，已换回原来的；看上面的日志" >&2
  else echo "本机 mosquitto 没起来" >&2; fi
  exit 1
fi
rm -rf "$tmpd"

# ---------------------------------------------------------------- 配置文件
[ -z "$PUBKEY" ] && [ -n "$BUNDLE" ] && [ -s "$BUNDLE/platform-pubkey" ] && PUBKEY=$BUNDLE/platform-pubkey
if [ -n "$PUBKEY" ]; then install -m 644 "$PUBKEY" "$ETC/platform-pubkey"; say "已装平台公钥 $ETC/platform-pubkey"; fi
install -d -m 750 -o "$SVC_USER" -g "$SVC_USER" "$VAR/config"
if [ "$CONFIG_SOURCE" = cloud ]; then
  [ -n "$TENANT" ] || [ -n "$BUNDLE" ] || { echo "--config-source cloud 需要 --tenant" >&2; exit 2; }
  [ -s "$ETC/platform-pubkey" ] || { echo "--config-source cloud 需要 --platform-pubkey（开通包没带 platform-pubkey 时要另外拷贝）" >&2; exit 2; }
  "$PREFIX/venv/bin/python" -c "import cryptography" || { echo "--config-source cloud 需要 cryptography（验配置签名），依赖安装不完整" >&2; exit 1; }
fi
gen_config
setup_ntp
PY=$PREFIX/venv/bin/python
CUR_DRIVER=$(yget driver "$CFG")
EFF_SITE_CONFIG=$(yget site_config "$CFG")   # 模拟器用生效配置里的站点（Codex 审 10）

# ---------------------------------------------------------------- systemd
unit_changed=0
write_unit() {  # $1 = 名字，内容从标准输入
  t=$(mktemp); cat > "$t"
  if ! cmp -s "$t" "/etc/systemd/system/$1"; then install -m 644 "$t" "/etc/systemd/system/$1"; unit_changed=1; fi
  rm -f "$t"
}
write_unit newco-gateway.service <<EOF
[Unit]
Description=newco 边缘网关（采集 → 本地缓存 → MQTT/TLS 上云）
Wants=network-online.target mosquitto.service
After=network-online.target mosquitto.service time-sync.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
SupplementaryGroups=dialout
WorkingDirectory=$PREFIX/app
Environment=PYTHONUNBUFFERED=1
ExecStart=$PREFIX/venv/bin/python -m newco.gateway $CFG
Restart=always
RestartSec=5
TimeoutStopSec=20
# 加固：只有缓存目录可写
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$VAR
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF
write_unit newco-sim-lab.service <<EOF
[Unit]
Description=newco 实验台模拟器（RS485 从站 / 插座 / UG65 上行，只听 127.0.0.1；driver=sim 时用）
After=network.target mosquitto.service
Wants=mosquitto.service
Before=newco-gateway.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$PREFIX/app
Environment=PYTHONUNBUFFERED=1 SIM_BIND=127.0.0.1 MQTT_HOST=127.0.0.1 MQTT_PORT=1883 UG65_MQTT_USER=ug65-lab-01
Environment=SIM_STATE_PATH=$VAR/sim-state.json SIM_FAULTS_PATH=$VAR/faults.json
EnvironmentFile=$ETC/sim.env
ExecStart=$PREFIX/venv/bin/python -m newco.sim_lab $EFF_SITE_CONFIG
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$VAR
MemoryMax=200M

[Install]
WantedBy=multi-user.target
EOF
# 便捷命令：newco-gw status | check | logs | fault ...
cat > /usr/local/bin/newco-gw <<EOF
#!/bin/sh
# newco 边缘网关便捷命令（install.sh 生成）
cd $PREFIX/app || exit 1
case "\${1:-status}" in
  status) sudo -u $SVC_USER $PREFIX/venv/bin/python -m newco.gateway status $CFG; systemctl --no-pager -o cat status newco-gateway | head -5 ;;
  check)  sudo -u $SVC_USER $PREFIX/venv/bin/python -m newco.gateway check $CFG ;;
  logs)   journalctl -u newco-gateway -u newco-sim-lab -f -n 50 ;;
  fault)  shift; cd $PREFIX/app && sudo -u $SVC_USER env SIM_FAULTS_PATH=$VAR/faults.json $PREFIX/venv/bin/python -m newco.sim_lab fault "\$@" ;;
  *) echo "用法：newco-gw status | check | logs | fault <k=v ...|clear|show>"; exit 2 ;;
esac
EOF
chmod 755 /usr/local/bin/newco-gw
[ "$unit_changed" = 1 ] && systemctl daemon-reload

if [ "$CUR_DRIVER" = sim ]; then systemctl enable newco-sim-lab >/dev/null 2>&1
else systemctl disable --now newco-sim-lab >/dev/null 2>&1 || true; fi
systemctl enable newco-gateway >/dev/null 2>&1

# 有 USB 转 485 且还没做固定名：顺手做
if ls /dev/ttyUSB* >/dev/null 2>&1 && [ ! -f /etc/udev/rules.d/99-newco-rs485.rules ]; then map_rs485; fi

# ---------------------------------------------------------------- 对时检查
synced=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo unknown)
say "当前时间 $(date '+%F %T %Z')，NTP 已同步：$synced"
[ "$synced" = yes ] || warn "还没对上时：网关照常采集、先不上报（本地缓存），对上后按单调时钟校正时间再补传；树莓派无 RTC 电池，开机先用上次关机时间"

# ---------------------------------------------------------------- 启动
if [ "$START" = 1 ]; then
  if [ "$CUR_DRIVER" = sim ]; then
    if [ "$CODE_CHANGED" = 1 ] || [ "$unit_changed" = 1 ] || ! systemctl is-active --quiet newco-sim-lab; then systemctl restart newco-sim-lab; fi
  fi
  if [ "$CODE_CHANGED" = 1 ] || [ "$unit_changed" = 1 ] || [ "$PW_STDIN" = 1 ] || [ -n "$BUNDLE" ] || [ "$RECONFIGURE" = 1 ] || ! systemctl is-active --quiet newco-gateway; then
    systemctl restart newco-gateway
  fi
  sleep 3
  systemctl --no-pager -l status newco-gateway | head -12 || true
  say "连通性自检："
  /usr/local/bin/newco-gw check || warn "MQTT 连不上：看上面的错误（密码？8883 端口？服务器还没部署 TLS？）"
else
  say "已安装，未启动（--no-start）"
fi
say "完成。常用：newco-gw status（缓存积压）· newco-gw logs · sudo systemctl restart newco-gateway"
finish_bundle
