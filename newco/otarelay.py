"""采集程序替升级器传话（升级器不连 MQTT）：云端升级指令 → /run/newco-gateway/ota-cmd.json；升级器的 status.json → 云端 …/ota/ack。

  - 指令原样落文件，不解析不验签，验签是升级器（root）的事；这里读一下序号只为填健康文件，给升级器当「新程序能把指令转进来」的证明。
  - 状态按「最新一份」同步，不排队：编号变了或刚连上就发，收到 PUBACK 才算送到（健康文件的 ota.pub_n）。
  - 配置里 ota.enabled 缺省 false，或机器不是新布局（没有 /var/lib/newco-ota/base）：什么都不订阅、不发。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import sys
import threading
import time
from pathlib import Path

from .gwhealth import RUN_DIR
from .ota.package import package_info
from .ota.state import Layout, read_text
from .ota.verify import MAX_CMD, loads

log = logging.getLogger("otarelay")

CAP = "ota.v1"
PERIOD_S = 2


class Relay:
    """send(主题尾巴, 内容) → 是否收到 PUBACK；connected：云端连着的事件。"""

    def __init__(self, cfg: dict, send, connected: threading.Event, layout: Layout | None = None, run_dir: str | None = None):
        self.lay = layout or Layout()
        self.run_dir = Path(run_dir or os.environ.get("NEWCO_RUN_DIR") or RUN_DIR)
        self.base = read_text(self.lay.var / "base")
        self.enabled = (cfg.get("ota") or {}).get("enabled") is True and self.base.isdecimal() and self.run_dir.is_dir()
        self.send, self.connected = send, connected
        self.cmd_seq = self.cmd_mono = None
        self.pub_n = 0
        self.again = False              # 刚连上：不管编号变没变都发一次
        self._mtime = None

    # ------------------------------------------------------------ 告诉别人
    def health(self) -> dict:
        return {"cmd_seq": self.cmd_seq, "cmd_mono": self.cmd_mono, "pub_n": self.pub_n}

    def status_section(self) -> dict:
        """status 里的 ota 段：平台靠它挑包、算能退回哪个版本。"""
        slot = Path(os.environ.get("NEWCO_SLOT_ROOT", "")).name
        other = {"a": "b", "b": "a"}.get(slot, "")
        try:
            floor = json.loads(self.lay.trust.read_bytes())["floor"]
        except (OSError, ValueError, KeyError, TypeError):
            floor = None
        return {"base": int(self.base), "slot": slot, "arch": platform.machine(), "python": "{}.{}".format(*sys.version_info[:2]),
                "prev": package_info(self.lay.slot(other)).get("version") if self.lay.complete(other) else None, "floor": floor}

    def in_trial(self) -> bool:
        """正在试运行新版本：这期间不处理云端配置包，两边的观察窗不能混在一起。"""
        return self.lay.trial.exists()

    # ------------------------------------------------------------ 云端 → 升级器
    def on_command(self, payload: bytes) -> None:
        if not payload:
            return                      # 保留消息被清空
        if len(payload) > MAX_CMD:
            log.warning("升级指令 %d 字节，太大，不转", len(payload))
            return
        try:
            tmp = self.run_dir / "ota-cmd.json.tmp"
            tmp.write_bytes(payload)
            os.replace(tmp, self.run_dir / "ota-cmd.json")
        except OSError as e:
            log.error("升级指令写不成文件：%s", e)
            return
        try:
            seq = loads(loads(payload)["payload"])["seq"]
        except (ValueError, KeyError, TypeError):
            seq = None
        self.cmd_seq, self.cmd_mono = seq if isinstance(seq, int) else None, time.monotonic()
        log.info("收到升级指令 %s，已交给升级器", self.cmd_seq)

    # ------------------------------------------------------------ 升级器 → 云端
    def step(self) -> None:
        f = self.lay.var / "status.json"
        try:
            mtime = f.stat().st_mtime_ns
            if mtime == self._mtime and not self.again:
                return
            raw = f.read_bytes()
            n = json.loads(raw)["n"]
        except (OSError, ValueError, KeyError, TypeError):
            return                      # 还没有状态，或内容不对：等升级器写下一份
        if not self.connected.is_set():
            return
        self.again = False
        if self.send("ota/ack", raw):
            self._mtime, self.pub_n = mtime, n
        else:
            self.again = True

    def loop(self, stop: threading.Event) -> None:
        while not stop.wait(PERIOD_S):
            try:
                self.step()
            except Exception:  # noqa: BLE001  传话出错不能影响采集
                log.exception("升级状态没发成")
