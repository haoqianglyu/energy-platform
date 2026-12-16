# 网关系统镜像制作要点

批量烧录用的镜像（树莓派 / 工控机）做之前、发出去之前，逐条确认：

1. **清空 machine-id**：`sudo truncate -s 0 /etc/machine-id && sudo rm -f /var/lib/dbus/machine-id`（保留空文件，首次开机由 systemd 重新生成）。
   不清的话克隆出来的每台都一样；没有 CPU 序列号 / 网卡 MAC 的机型 hw_serial 会撞号，平台会开「网关硬件序列号重复」告警。
   install.sh 检测到空值 / 占位值会提示重新生成：`sudo rm -f /etc/machine-id && sudo systemd-machine-id-setup`。
2. **删除 SSH host keys**：`sudo rm -f /etc/ssh/ssh_host_*`，并确保首次开机重新生成
   （Raspberry Pi OS 自带 `regenerate_ssh_host_keys`；Debian / Ubuntu 用 `dpkg-reconfigure openssh-server` 或 `ssh-keygen -A` 的一次性 unit）。
3. **没有默认密码**：不留 `pi/raspberry` 之类的账号密码；SSH 只允许密钥登录（`PasswordAuthentication no`），首次开机前没有可登录的口令账号。
4. **不带开通包 / 凭据**：`/etc/newco-gateway/` 里不能有 mqtt-password、config.yaml；开通包在现场装机时再给。
5. **程序和升级状态**：装好要发布的那个版本，槽位 b 留空；清掉 `/var/lib/newco-ota/` 里除 `base`、`good`、`units.sha256` 以外的东西
   （这台机器自己的升级记录和信任状态，不能带给别的网关），`/opt/newco-gateway/` 里不留 `venv`、`legacy-app`。远程升级保持关闭。
6. **版本号和 sha256**：镜像文件名带版本（如 `newco-gw-rpi5-2026.11.1.img.xz`），同目录放 `sha256sum` 结果；烧录前核对。
