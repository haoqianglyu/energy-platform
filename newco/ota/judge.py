"""健康判定：新版本是不是在干活，要不要换回旧版本。纯计算，喂进来的是采集程序每 10 秒写的健康文件（newco/gwhealth.py）。

现场的 LoRa 链路本来就时好时坏，「数据少了」说明不了程序坏了，所以判据分两层：
  硬  程序有没有在干活：进程、请求数、异常类型。和信号好坏无关，一成立就回滚。
  软  有没有拿到有效数据：只在证据很强时成立，窗口长；回滚后让旧版本也跑一段做对照，旧版本也不行就不算新版本的错。
连不上平台时，只有「本机另外探测是通的、采集程序却连不上」才回滚；平台自己挂了一律等，免得所有网关一起回滚。

时长一律按「采集进程活着的时间」累计，存的都是相对量，升级器重启、机器重启后接着算。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

BASELINE_S = 900             # 切换前至少量这么久旧版本
MIN_TRIAL_S, MAX_TRIAL_S = 600, 2700
START_S = 90                 # A2：切换后这么久还没有新进程的健康文件 → 重启一次，再等这么久 → 回滚
STALE_S = 120                # A3：健康文件这么久不更新
MAX_RESTARTS = 3             # A4：试运行里进程换过这么多次
IDLE_S = 180                 # B1：一条总线这么久没发过请求（或 3 个最长轮询周期，取大）
EXC_N = 3                    # B2
OTHER_S = 180                # B3：一条总线这么久全是「打不开」一类的错；基线里就有过的，期限放宽到那一段的 4 倍
GAP_TIMES, MIN_GAP_S = 4, 900    # B5：期限 = 基线里最长无数据间隔的 4 倍，15–45 分钟
MIN_N, BASE_MIN = 200, 0.2       # B6：基线的请求数要够；本来就差的不比
TRIAL_N = 15                     # B6：试运行的门槛低得多，因为设备连着失败采集程序会降到 30 秒一读，成功率越差请求越少
REL, ABS = 0.5, 0.30             # B6：不到基线的一半，而且不到 30%
REACH_S = 300                # C1：探测一直通、采集程序却这么久连不上
CONTROL_OK = 0.7             # 对照：比例回到基线的这么多算恢复
CONTROL_GRACE_S = 600        # 对照时旧版本的健康文件迟迟不来，最多多等这么久

SUMS = (("poll", "attempts"), ("poll", "ok"), ("poll", "bus_exc"), ("mqtt", "acked"), ("mqtt", "rejected"))
BUS = ("ok", "fail_retry", "fail_other", "bad_config")


def _num(v) -> float:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _sec(h: dict, k: str) -> dict:
    v = h.get(k)
    return v if isinstance(v, dict) else {}


def read_health(path: Path) -> dict | None:
    """读不出来、不像样都当没有。新不新鲜由 Meter 看 mono 有没有往前走。"""
    try:
        h = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return h if isinstance(h, dict) and all(_num(h.get(k)) > 0 for k in ("pid", "mono", "started_mono")) else None


def _raw(h: dict) -> dict:
    """健康文件里要做差的那些累计值。"""
    p = _sec(h, "poll")
    return {"pid": h["pid"], "started": h["started_mono"], "mono": h["mono"], "boot": h.get("boot", ""),
            "sums": {k: _num(_sec(h, s).get(k)) for s, k in SUMS},
            "bus": {b: {k: _num(c.get(k)) for k in BUS} for b, c in _sec(p, "bus").items() if isinstance(c, dict)},
            "dev": {d: [_num(v[0]), _num(v[1])] for d, v in _sec(p, "dev").items() if isinstance(v, list) and len(v) >= 2}}


class Meter:
    """把一段时间里的健康文件累加起来。from_start：第一次见到的进程从它启动算起（试运行），否则从第一次见到算起（基线）。"""

    def __init__(self, from_start: bool = False, data: dict | None = None):
        self.from_start = from_start
        self.d = data or {"s": 0, "restarts": 0, "idle_s": 0, "max_interval_s": 0, "last": None, "sums": {k: 0 for _, k in SUMS}, "bus": {}, "dev": {}}

    def sample(self, h: dict | None, boot: str = "") -> float:
        """加一次读数，返回采集进程又活了多少秒；0 = 没有新的健康文件。boot = 本次开机的编号。"""
        d, old = self.d, self.d["last"]
        if h is None:
            return 0
        new = _raw({**h, "boot": boot})
        same = old is not None and (old["boot"], old["pid"], old["started"]) == (boot, new["pid"], new["started"])
        if same and new["mono"] <= old["mono"]:
            return 0
        d["last"] = new
        if old is None and not self.from_start:
            d["max_interval_s"] = _num(_sec(h, "poll").get("max_interval_s"))
            for x in new["dev"]:
                self._dev(x)
            return 0
        if old is not None and not same and old["boot"] == boot:
            d["restarts"] += 1               # 断电重启不算
        base = old if same else {"mono": new["started"], "sums": {}, "bus": {}, "dev": {}}
        dt = max(new["mono"] - base["mono"], 0.001)
        d["s"] += dt
        d["max_interval_s"] = _num(_sec(h, "poll").get("max_interval_s"))
        delta = {k: max(0, v - base["sums"].get(k, 0)) for k, v in new["sums"].items()}
        for k, v in delta.items():
            d["sums"][k] += v
        d["idle_s"] = 0 if delta["attempts"] else d["idle_s"] + dt
        for b, c in new["bus"].items():
            got = {k: max(0, v - base["bus"].get(b, {}).get(k, 0)) for k, v in c.items()}
            t = d["bus"].setdefault(b, {**dict.fromkeys(BUS, 0), "other_s": 0, "other_max": 0, "idle_s": 0})
            for k, v in got.items():
                t[k] += v
            t["idle_s"] = 0 if got["ok"] or got["fail_retry"] or got["fail_other"] else t["idle_s"] + dt
            if got["ok"] or got["fail_retry"]:
                t["other_s"] = 0
            elif got["fail_other"] or t["other_s"]:
                t["other_s"] += dt
                t["other_max"] = max(t["other_max"], t["other_s"])
        for x, (n, ok) in new["dev"].items():
            bn, bok = base["dev"].get(x, (0, 0))
            t = self._dev(x)
            t["n"] += max(0, n - bn)
            t["run_s"] += dt                 # 两次读数之间哪一刻成功的不细究，间隔按长的算：期限只会放宽
            t["gap_s"] = max(t["gap_s"], t["run_s"])
            if ok > bok:
                t["ok"] += ok - bok
                t["run_s"] = 0
        return dt

    def _dev(self, x: str) -> dict:
        return self.d["dev"].setdefault(x, {"n": 0, "ok": 0, "run_s": 0, "gap_s": 0})

    def __getitem__(self, k: str):
        return self.d["sums"][k] if k in self.d["sums"] else self.d[k]

    @property
    def ratio(self) -> float:
        return self["ok"] / self["attempts"] if self["attempts"] else 0.0

    def good_devices(self) -> list[str]:
        return [x for x, t in self.d["dev"].items() if t["ok"]]

    def stats(self) -> dict:
        """给平台看的摘要。"""
        return {"s": round(self["s"]), "attempts": self["attempts"], "ok": self["ok"], "ratio": round(self.ratio, 3), "devices_ok": len(self.good_devices()),
                "max_gap_s": round(max((t["gap_s"] for t in self.d["dev"].values()), default=0)), "restarts": self["restarts"]}


class Verdict(NamedTuple):
    action: str                  # wait / restart（重启一次采集服务）/ rollback / pass
    reason: str = ""             # 回滚原因，形如「B5: …」
    waiting: str = ""            # 在等什么：空 / network / relay（等转发证明）/ ack / data / push
    control: dict | None = None  # 回滚后怎么对照；None = 不用对照，就算新版本的问题


def _trouble(code: str, text: str, window: float = 0, key: str = "") -> Verdict:
    return Verdict("rollback", f"{code}: {text}", control={"code": code, "key": key, "window": window} if window else None)


class Trial:
    """试运行。base = 切换前量的旧版本；slot = 新槽位的真实路径；seq = 本任务的指令序号。"""

    def __init__(self, base: Meter, push_up: bool, slot: str, seq: int, data: dict | None = None):
        self.base, self.push_up, self.slot, self.seq = base, push_up, slot, seq
        d = data or {}
        self.m = Meter(from_start=True, data=d.get("meter"))
        self.d = {"boot": "", "down_s": 0, "restarted": False, "off_s": 0, "reach_s": 0, "push_off_s": 0, **{k: v for k, v in d.items() if k != "meter"}}

    def dump(self) -> dict:
        return {**self.d, "meter": self.m.d}

    @property
    def elapsed(self) -> float:
        return self.m["s"]

    def limit(self, dev: str) -> float:
        return min(max(GAP_TIMES * self.base["dev"][dev]["gap_s"], MIN_GAP_S), MAX_TRIAL_S)

    def ratio_bad(self) -> bool:
        b, m = self.base, self.m
        return (b["attempts"] >= MIN_N and m["attempts"] >= TRIAL_N and b.ratio >= BASE_MIN
                and m.ratio < REL * b.ratio and m.ratio < ABS)

    def step(self, h: dict | None, dt: float, boot: str, pub_n: int, probe_ok: bool | None) -> Verdict:
        """每 10 秒一次。dt = 距上次多久；pub_n = 试运行里写的第一份状态快照的编号；probe_ok = 最近一次探测的结果（没探过 None）。"""
        d, m, base = self.d, self.m, self.base
        if d["boot"] != boot:                # 机器重启过：等新进程起来重新计时
            d.update(boot=boot, down_s=0, off_s=0, reach_s=0, restarted=False)
        if h is not None and h.get("slot") != self.slot:
            h = None                         # 还是旧槽位的进程
        alive = m.sample(h, boot)
        d["down_s"] = 0 if alive else d["down_s"] + dt
        if not alive:
            seen = m["last"] is not None and m["last"]["boot"] == boot       # 开机后还没见过它：按起不来算，先重启一次
            if d["down_s"] < (STALE_S if seen else START_S):
                return Verdict("wait")
            if seen:
                return _trouble("A3", f"采集程序 {STALE_S} 秒没有动静")
            if d["restarted"]:
                return _trouble("A2", "新版本的采集程序重启过一次仍没有起来")
            d.update(restarted=True, down_s=0)
            return Verdict("restart")
        if m["restarts"] >= MAX_RESTARTS:
            return _trouble("A4", f"试运行里采集程序重启了 {m['restarts']} 次")
        return self._data(h) or self._link(h, min(alive, dt), pub_n, probe_ok)

    def _data(self, h: dict) -> Verdict | None:
        m, base = self.m, self.base
        idle = max(IDLE_S, 3 * m["max_interval_s"])
        if base["attempts"] and m["idle_s"] >= idle:
            return _trouble("B1", f"{round(m['idle_s'])} 秒没有发过读取请求")
        if m["bus_exc"] >= EXC_N and not base["bus_exc"]:
            return _trouble("B2", f"总线线程抛了 {m['bus_exc']} 次异常")
        for b, t in m["bus"].items():
            was = base["bus"].get(b)
            if t["bad_config"] >= EXC_N and not (was and was["bad_config"]):
                return _trouble("B2", f"总线 {b} 的驱动建不起来")
            if was and was["ok"] and t["idle_s"] >= idle:             # 别的总线照常，只有这一条的线程卡死了
                return _trouble("B1", f"总线 {b} 已经 {round(t['idle_s'])} 秒没有发过读取请求")
            if was and was["ok"] and t["other_s"] >= (limit := min(max(OTHER_S, GAP_TIMES * was["other_max"]), MAX_TRIAL_S)):
                return _trouble("B3", f"总线 {b} 连续 {round(t['other_s'])} 秒一律失败", limit, b)
        if m["rejected"] and not base["rejected"]:
            return _trouble("B4", f"平台拒收了 {m['rejected']} 批数据")
        for x in self.missing():
            if m["s"] >= self.limit(x):
                return _trouble("B5", f"设备 {x} 试运行 {round(m['s'])} 秒内没有一次成功", self.limit(x), x)
        if m["s"] >= MAX_TRIAL_S and self.ratio_bad():
            return _trouble("B6", f"成功率 {m.ratio:.0%}，升级前 {base.ratio:.0%}", MAX_TRIAL_S)
        return None

    def bus_down(self) -> bool:
        """升级前通的总线现在一直打不开，只是还没到 B3 跟着基线放宽的期限：先等，恢复了再确认，到期限由 B3 回滚。"""
        return any(t["other_s"] >= OTHER_S and self.base["bus"].get(b, {}).get("ok") for b, t in self.m["bus"].items())

    def missing(self) -> list[str]:
        """基线里通过、试运行里一次没通的设备。新程序里没有这台也算：试运行期间配置不会变，少了就是新程序没认出来。"""
        return [x for x in self.base.good_devices() if not self.m["dev"].get(x, {}).get("ok")]

    def _link(self, h: dict, seen: float, pub_n: int, probe_ok: bool | None) -> Verdict:
        """seen：这一步看着采集进程活了多久。升级器停过一阵的话，停掉的那段没看着，不算连不上的时间。"""
        d, m = self.d, self.m
        mq, ota = _sec(h, "mqtt"), _sec(h, "ota")
        up = mq.get("connected") is True
        push_bad = self.push_up and _sec(h, "push").get("connected") is not True
        d["off_s"] = 0 if up else d["off_s"] + seen
        d["push_off_s"] = d["push_off_s"] + seen if push_bad else 0
        proved = _num(ota.get("pub_n")) >= pub_n and _num(ota.get("cmd_seq")) >= self.seq and _num(ota.get("cmd_mono")) >= h["started_mono"]
        self.proved = up and proved
        # 只数「探测是通的」那段时间：平台刚恢复时采集程序还在等下一次重连，不能拿平台挂着的那段算它的账
        d["reach_s"] = d["reach_s"] + seen if probe_ok and not up else 0
        if d["reach_s"] >= REACH_S:
            return _trouble("C1", f"平台是通的，采集程序 {round(d['reach_s'])} 秒连不上", REACH_S)
        if d["push_off_s"] >= MAX_TRIAL_S:
            return _trouble("B7", "升级前连着的本机 broker 现在一直连不上", MIN_TRIAL_S)      # 连本机不用等信号，对照 10 分钟够了
        if up and not proved and m["s"] >= MAX_TRIAL_S and _num(mq.get("connected_mono")) + MIN_TRIAL_S <= h["mono"] and probe_ok:
            return _trouble("C3", "采集程序连着平台，但转发不了升级指令或状态")
        if m["s"] < MIN_TRIAL_S:
            return Verdict("wait")
        if not up:
            return Verdict("wait", waiting="network")
        if self.missing() or self.ratio_bad() or self.bus_down():
            return Verdict("wait", waiting="data")
        if push_bad:
            return Verdict("wait", waiting="push")
        if not proved:
            return Verdict("wait", waiting="relay")
        if self.base["acked"] and not m["acked"]:
            return Verdict("wait", waiting="ack")
        return Verdict("pass")

    def want_probe(self) -> bool:
        """要不要另外探测一次平台：采集程序没连上，或到了上限还没有转发证明。"""
        return self.d["off_s"] > 0 or (self.m["s"] >= MAX_TRIAL_S - 120 and not getattr(self, "proved", False))


class Control:
    """回滚之后旧版本跑同样久：也不行 = 链路、设备或平台的问题。spec = 触发回滚的 Verdict.control。"""

    def __init__(self, base: Meter, spec: dict, data: dict | None = None):
        self.base, self.spec = base, spec
        d = data or {}
        self.m, self.wall = Meter(from_start=True, data=d.get("meter")), d.get("wall", 0)

    def dump(self) -> dict:
        return {"meter": self.m.d, "wall": self.wall}

    def step(self, h: dict | None, dt: float, boot: str, slot: str) -> str | None:
        """None = 还没看完；否则 recovered / not_recovered。"""
        code, key, window = self.spec["code"], self.spec["key"], self.spec["window"]
        self.wall += dt
        if h is not None and h.get("slot") != slot:
            h = None
        self.m.sample(h, boot)
        over = self.m["s"] >= window or self.wall >= window + CONTROL_GRACE_S
        if code == "B6":
            return ("recovered" if self.m.ratio >= CONTROL_OK * self.base.ratio else "not_recovered") if over else None
        ok = {"B3": lambda: self.m["bus"].get(key, {}).get("ok"),
              "B5": lambda: self.m["dev"].get(key, {}).get("ok"),
              "B7": lambda: h and _sec(h, "push").get("connected") is True,
              "C1": lambda: h and _sec(h, "mqtt").get("connected") is True}.get(code, lambda: False)()
        return "recovered" if ok else "not_recovered" if over else None
