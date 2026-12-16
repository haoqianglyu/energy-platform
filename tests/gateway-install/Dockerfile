# 带 systemd 的 Debian 13，当一台刚装好系统的网关用（tests/gateway-install/run.sh）
FROM debian:13
RUN apt-get update -q && apt-get install -y -q --no-install-recommends systemd systemd-timesyncd dbus udev python3 python3-venv python3-pip python3-yaml \
    sqlite3 mosquitto mosquitto-clients ca-certificates bsdutils sudo && rm -rf /var/lib/apt/lists/*
CMD ["/usr/lib/systemd/systemd"]
