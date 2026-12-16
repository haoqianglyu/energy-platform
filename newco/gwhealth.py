"""采集程序每 10 秒把自己的运行计数写成一个文件（/run/newco-gateway/health.json），给网关升级器判断「新版本有没有在干活」。

  - 计数都是本进程启动以来的累计值，看的人自己做差；时刻都是 CLOCK_MONOTONIC（同一台机器上各进程同一个钟），不用墙钟。
  - 目录不存在（没装成新布局、开发机直接跑）就不写，不报错；写不成只记一次日志，不影响采集。
  - fail_retry = 没回应 / 坏帧（信号差就是这一类），fail_other = 打不开、连接被拒、从站回异常码。例外：小米插座的超时不可重试，
    记在 fail_other；它返回缺值时记 ok。所以 fail_other 多只能当线索，不能直接断定是程序坏了。
  - 读的人见到不认识的 v 只用认识的字段：只许加字段，不许改已有字段的意思。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("gwhealth")

RUN_DIR = "/run/newco-gateway"
PERIOD_S = 10
FORMAT = 1


def _latest(xs) -> float | None:
    return max((x for x in xs if x is not None), default=None)


def poll_section(workers, ticks: int, base_s: float) -> dict:
    """轮询型总线合计，另给每条总线、每台设备各一份（总线：判「原来通的总线现在一律打不开」；设备：判「原来有数的设备现在没数」）。"""
    total = {"attempts": 0, "ok": 0, "fail_retry": 0, "fail_other": 0, "bad_config": 0, "bus_exc": 0}
    bus, dev, intervals = {}, {}, []
    for w in workers:
        c = dict(w.counts)
        bus[w.bus_id] = c
        for k in total:
            total[k] += c[k]
        for d in w.devices:
            dev[d.id] = list(w.dev_counts.get(d.id, (0, 0, None)))
            intervals += [pl.interval_s if pl else float(d.template.interval_s or base_s) for pl in d.template.polls or [None]]
    return {"devices": len(dev), "max_interval_s": max(intervals, default=0), "ticks": ticks, **total,
            "last_attempt_mono": _latest(w.last_attempt for w in workers), "last_ok_mono": _latest(v[2] for v in dev.values()),
            "bus": bus, "dev": dev}


def push_section(pushers) -> dict:
    return {"devices": sum(len(p.devices) for p in pushers), "connected": all(p.connected() for p in pushers) if pushers else None,
            "msgs": sum(p.msgs for p in pushers), "last_mono": _latest(p.last_msg for p in pushers)}


class HealthFile(threading.Thread):
    """snapshot() → dict，由 gateway 给；本线程只管定时写。"""

    def __init__(self, snapshot, directory: str | None = None, period_s: float = PERIOD_S):
        super().__init__(name="health-file", daemon=True)
        self.dir = Path(directory or os.environ.get("NEWCO_RUN_DIR") or RUN_DIR)
        self.snapshot, self.period_s = snapshot, period_s
        self.started = time.monotonic()
        self.stop_ev = threading.Event()
        self._warned = False

    def write(self) -> bool:
        if not self.dir.is_dir():
            return False
        try:
            data = {"v": FORMAT, "pid": os.getpid(), "slot": os.environ.get("NEWCO_SLOT_ROOT", ""), "started_mono": self.started,
                    **self.snapshot(), "mono": time.monotonic()}
            tmp = self.dir / "health.json.tmp"   # tmpfs，断电就没了：不 fsync，只要读的人看不到半个文件
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            os.replace(tmp, self.dir / "health.json")
            self._warned = False
            return True
        except Exception:  # noqa: BLE001  健康文件写不成不能影响采集
            if not self._warned:
                log.exception("健康文件写不成：%s", self.dir)
            self._warned = True
            return False

    def run(self) -> None:
        while True:
            self.write()
            if self.stop_ev.wait(self.period_s):
                return
