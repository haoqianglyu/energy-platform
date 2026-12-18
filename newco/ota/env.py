"""升级器用到的系统命令和本机配置：读 config.yaml、systemctl、在新槽位里跑自检、开机编号。"""
from __future__ import annotations

import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .state import read_text

log = logging.getLogger("ota")

SELFTEST_S = 60


@dataclass(frozen=True)
class Conf:
    enabled: bool
    gateway: str
    base_url: str
    platform_pub: str
    ca_file: str = ""
    mqtt: dict = field(default_factory=dict, repr=False)     # 原样的 mqtt 段，探测用


def load_conf(path: str) -> Conf:
    """读采集程序的 config.yaml。读不了就当没开；在途的试运行照样判、照样能回滚，只是确认不了（探测和下载都要用到它）。"""
    try:
        import yaml                          # 在依赖里；坏了也不能拦着回滚，所以用到才 import
        c = yaml.safe_load(Path(path).read_text()) or {}
        o, m = c.get("ota") or {}, c.get("mqtt") or {}
        pub = Path((c.get("cloud") or {}).get("public_key_file") or "/etc/newco-gateway/platform-pubkey")
        url = (o.get("base_url") or f"https://{m['host']}").rstrip("/")
        if not url.startswith("https://"):
            raise ValueError("ota.base_url 必须是 https")
        from ..cfgcheck import parse_public_key   # 开通包、configd pubkey 写的是「kid=… public=…」，也认纯 base64 和 PEM
        return Conf(o.get("enabled") is True, c["gateway_id"], url, parse_public_key(raw) if (raw := read_text(pub)) else "", m.get("ca_file") or "", m)
    except Exception as e:  # noqa: BLE001
        log.error("配置 %s 读不了，按没有开启远程升级处理：%s", path, e)
        return Conf(False, "", "", "")


def systemctl(*args: str) -> None:
    r = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=120)
    if r.returncode:
        log.error("systemctl %s：%s", " ".join(args), r.stderr.strip()[-300:])


def slot_selftest(conf_path: str | None, user: str = "newco-gw"):
    """在刚装好的槽位里用它自己的代码自检：依赖、现有配置、缓存库格式都认不认。没给配置就只查升级器自己。"""
    def run(slot: Path) -> str:
        cmds = [([str(slot / "bin/gateway"), "--selftest", conf_path], user)] if conf_path else []
        for cmd, who in (*cmds, ([str(slot / "bin/ota"), "selftest"], None)):
            try:
                r = subprocess.run([sys.executable, "-I", "-B", *cmd], capture_output=True, text=True, timeout=SELFTEST_S, cwd="/",
                                   **({"user": who, "group": who, "extra_groups": []} if who else {}))
            except (OSError, subprocess.SubprocessError) as e:
                return f"{Path(cmd[0]).name} 自检没跑完：{type(e).__name__}"
            if r.returncode:
                return f"{Path(cmd[0]).name} 自检不过：{(r.stderr or r.stdout).strip()[-300:]}"
        return ""
    return run


def boot_id() -> str:
    return read_text(Path("/proc/sys/kernel/random/boot_id"))
