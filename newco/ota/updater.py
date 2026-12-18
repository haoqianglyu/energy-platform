"""升级器主流程的前半：收指令 → 下载 → 装到空闲槽位 → 量旧版本 → 切换。后半（试运行、确认、回滚、对照）在 watch.py。

由守卫在有活时启动，做完退出。切换和回滚之后重启自己，起来的是另一个槽位的升级器，靠 slots.recover() 接着做。
指令从 <run>/ota-cmd.json 读（采集程序原样转进来，这里才验签），状态写到 status.json（采集程序转给平台）。
磁盘上的动作在 slots.py，判定在 judge.py；本文件只排顺序、管时间。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import sys
import time
from pathlib import Path

from . import download as dl
from .env import Conf, boot_id, systemctl
from .judge import BASELINE_S, Meter, read_health
from .package import Failed, package_info
from .slots import Slots
from .state import load_state, read_text, remove_tree
from .trust import record_failure, write_atomic
from .verify import MAX_CMD, Machine, Rejected, check_release, seq_state, verify_command, verify_release

log = logging.getLogger("ota")

TICK_S, SAVE_S = 10, 30
ACCEPT_FREE = 1 << 30            # 接受指令时要剩这么多；下载和切换时的底线见 download.MIN_FREE
DOWNLOAD_MAX_S = 24 * 3600
FRESH_S, SETTLED_S = 60, 120     # 切换前：健康文件要新；采集进程要跑满这么久（否则切换那次重启会被守卫算成短命启动）
MIN_INTERVAL_MIN = 30            # 两次切换至少隔这么多分钟（since-switch 每分钟一个字节）
UNSTABLE_S = 600                 # 切换前连续这么久等不到采集进程站稳（健康文件新、跑满 SETTLED_S）就放弃
BEFORE_SWITCH = ("accepted", "downloading", "installing", "baseline")
SHOWN = {"switching": "baseline", "committing": "trial", "rolling_back": "trial", "control": "idle"}    # 状态快照里只给平台看这几种


class Flow:
    """probe() → 平台通不通；check_self(任务) → 空串 = 新升级器自检过了，别的 = 原因；平台不通、现在验不了的抛 Retry。
    enabled() → 现场的开关现在开没开，每次现读：关掉它要马上管用，不能等升级器重启。"""

    def __init__(self, slots: Slots, conf: Conf, run_dir: Path, *, selftest, probe, check_self, enabled=None, sysctl=systemctl, opener=None, own_root: Path | None = None,
                 clock=time.monotonic, sleep=time.sleep, boot: str | None = None, free=dl.free_bytes, machine: tuple[str, str, str] | None = None):
        self.slots, self.lay, self.conf = slots, slots.lay, conf
        self.cmd, self.health = run_dir / "ota-cmd.json", run_dir / "health.json"
        self.selftest, self.probe, self.check_self, self.sysctl = selftest, probe, check_self, sysctl
        self.enabled = enabled or (lambda: conf.enabled)
        self.opener = opener or (lambda: dl.opener(conf.ca_file))
        self.own = package_info(own_root or Path(__file__).resolve().parents[3]).get("version")
        self.clock, self.sleep, self.free = clock, sleep, free
        self.boot = boot_id() if boot is None else boot
        self.arch, self.python, self.glibc = machine or (platform.machine(), "{}.{}".format(*sys.version_info[:2]), platform.libc_ver()[1] or "0.0")
        self.status_file = self.lay.var / "status.json"
        self.meter: Meter | None = None
        self.waiting, self.bytes = "", 0
        self.t_tick = self.t_save = self.t_report = self.t_conf = clock()

    # ------------------------------------------------------------ 状态快照
    def publish(self, **kw) -> int:
        """写一份新的快照，编号只增。kw 覆盖其中的字段。"""
        try:
            old = json.loads(self.status_file.read_bytes())["n"]
        except (OSError, ValueError, KeyError, TypeError):
            old = int(time.time()) if self.slots.st["watermark"] else 0      # 快照丢了：从一个肯定比以前大的数接着编
        st, cur = self.slots.st, self.lay.cur()
        t, phase = st["task"], st["phase"]
        job = t or st["last"] or {}
        try:
            floor = self.slots.trust().floor
        except Rejected:
            floor = None
        other = self.slots.spare()
        s = {"gateway": self.conf.gateway, "n": old + 1, "seq": job.get("seq"), "rollout": job.get("rollout"),
             "phase": SHOWN.get(phase, phase), "result": None if t else job.get("result"), "reason": job.get("reason", ""),
             "from": job.get("from"), "to": job.get("to"), "running": package_info(self.lay.slot(cur)).get("version"), "slot": cur, "updater": self.own,
             "waiting": self.waiting if t else "", "arch": self.arch, "python": self.python, "glibc": self.glibc, "floor": floor,
             "prev": package_info(self.lay.slot(other)).get("version") if self.lay.complete(other) else None, "watermark": st["watermark"]}
        s.update({k: job[k] for k in ("stats", "control", "detail") if job.get(k) and (k != "control" or not t)})
        if phase == "control":
            s.update(result="rolled_back", control="pending")
        if phase == "downloading":
            s["progress"] = {"bytes": self.bytes, "size": t["art"]["size"]}
        if phase == "trial" and self.meter:
            s["elapsed_s"] = round(self.meter["s"])
        try:
            write_atomic(self.status_file, json.dumps({**s, **kw}, ensure_ascii=False).encode())
        except OSError as e:                 # 磁盘满也不能挡住后面的事，尤其是回滚后的重启
            log.error("状态没写成：%s", e)
        self.t_report = self.clock()
        return old + 1

    def wait_for(self, waiting: str) -> None:
        if waiting != self.waiting:
            self.waiting = waiting
            self.publish()

    def task(self, **kw) -> None:
        self.slots.save(task={**self.slots.st["task"], **kw})

    # ------------------------------------------------------------ 指令
    def off(self) -> bool:
        """现场把开关关了：切换之前都算数，切换之后照样判完。"""
        self.t_conf = self.clock()
        if self.slots.st["phase"] not in (*BEFORE_SWITCH, "switching") or self.enabled():
            return False
        self.slots.finish("aborted", "本机关掉了远程升级")
        self.publish()
        return True

    def interrupted(self) -> bool:
        """下载和干等的时候问：有没有事要停下来看一眼。开关 10 秒看一次。"""
        if self.cmd.exists():
            return True
        if self.clock() - self.t_conf < TICK_S:
            return False
        self.t_conf = self.clock()
        return not self.enabled()

    def handled(self, raw: bytes) -> None:
        """这条看完了，删掉。期间采集程序可能又写来一条，那条留着。"""
        try:
            with open(self.cmd, "rb") as f:
                if f.read(MAX_CMD + 1) != raw:
                    return
        except OSError:
            return
        remove_tree(self.cmd)

    def command(self) -> str | None:
        """有新指令就处理，返回接下来做什么；None = 没有要改变的。试运行和对照期间新的安装指令先留着。"""
        if self.off():
            return "idle"
        try:
            with open(self.cmd, "rb") as f:
                raw = f.read(MAX_CMD + 1)
        except OSError:
            return None
        st = self.slots.st
        phase = st["phase"]
        try:
            if not self.enabled():
                raise Rejected("disabled", "本机没有开启远程升级")
            cmd = verify_command(raw, self.conf.platform_pub, self.conf.gateway)
        except Rejected as e:
            log.warning("升级指令不收：%s %s", e.reason, e)
            self.handled(raw)
            if phase == "idle":
                self.publish(seq=None, rollout=None, result="rejected", reason=e.reason, detail=str(e))
            return None
        seq = cmd["seq"]
        try:
            if seq_state(seq, cmd["digest"], st["watermark"], {int(k): v for k, v in st["seen"].items()}) == "same":
                self.handled(raw)
                if phase == "idle":
                    self.publish()
                return None
        except Rejected as e:
            self.handled(raw)
            if phase == "idle":
                self.publish(seq=seq, rollout=cmd["rollout"], result="rejected", reason=e.reason, detail=str(e))
            return None
        if cmd["action"] == "install" and phase not in ("idle", *BEFORE_SWITCH):
            return None                      # 文件留着，这次有了结果再看
        install = cmd["action"] == "install"
        if install and phase in BEFORE_SWITCH:
            self.slots.finish("aborted", "来了更新的指令")
            self.publish()
        # 「收过这条」只先记在内存里，跟它引起的第一次改动一起落盘：分两次写的话，断在中间，重发来的这条会被当成做过的丢掉
        seen = dict(sorted({**st["seen"], str(seq): cmd["digest"]}.items(), key=lambda kv: int(kv[0]))[-8:])
        self.slots.st = {**self.slots.st, "watermark": seq, "seen": seen}
        do = None
        if install:
            do = self.accept(cmd)
        elif phase in BEFORE_SWITCH:
            self.slots.finish("aborted", "平台取消")
            self.publish()
            do = "idle"
        elif phase == "trial":
            do = self.cancel()
        else:
            self.slots.save()
            self.publish()
        self.handled(raw)
        return do

    def accept(self, cmd: dict) -> str:
        base = {"seq": cmd["seq"], "rollout": cmd["rollout"]}
        cur = self.lay.cur()
        info = package_info(self.lay.slot(cur))
        try:
            tr = self.slots.trust()
            rel = verify_release(cmd["release"], tr.keys)
            base.update({"from": info.get("version"), "to": rel["version"]})
            if not info:
                raise Rejected("no_package_info", "当前槽位没有包信息，要到现场重装")
            b = read_text(self.lay.var / "base")
            m = Machine(info["version"], self.arch, self.python, self.glibc, int(b) if b.isdecimal() else 0,
                        info["buffer_format"]["writes"], tuple(info["buffer_format"]["reads"]))
            art = check_release(rel, m, tr.floor, self.slots.st["fails"])
            if self.free(self.lay.var) < ACCEPT_FREE:
                raise Rejected("disk_low", "磁盘剩余不足 1 GB")
        except Rejected as e:
            log.warning("升级指令 %s 不收：%s %s", cmd["seq"], e.reason, e)
            self.slots.save(last={**base, "result": "rejected", "reason": e.reason, "detail": str(e)})
            self.publish()
            return "idle"
        log.info("接受升级指令 %s：%s → %s", cmd["seq"], base["from"], base["to"])
        write_atomic(self.lay.busy, b"")
        self.meter, self.waiting, self.bytes, self.t_tick = None, "", 0, self.clock()
        self.slots.save(phase="accepted", task={**base, "sha256": art["sha256"], "slot_from": cur, "slot_to": self.slots.spare(), "art": art,
                                                "release": cmd["release"], "path": cmd["artifact_path"], "token": cmd["token"], "rate_kbps": cmd["rate_kbps"], "spent_s": 0})
        self.publish()
        return "download"

    # ------------------------------------------------------------ 时间
    def tick(self) -> None:
        """切换之前随时可以调：每 10 秒量一次旧版本，每 30 秒落盘。"""
        now = self.clock()
        if now - self.t_tick < TICK_S:
            return
        t = self.slots.st["task"]
        if self.meter is None:
            self.meter = Meter(data=t.get("base"))
        self.meter.sample(read_health(self.health), self.boot)
        spent = t["spent_s"] + now - self.t_tick if self.slots.st["phase"] == "downloading" else t["spent_s"]
        self.t_tick = now
        if now - self.t_save >= SAVE_S:
            self.t_save = now
            self.task(base=self.meter.d, spent_s=spent)
        else:
            t["spent_s"] = spent
        if self.slots.st["phase"] == "downloading" and now - self.t_report >= SAVE_S:
            self.publish()

    def nap(self, s: float) -> None:
        """等 s 秒，期间照常量；来了指令提前回来。"""
        end = self.clock() + s
        while (left := end - self.clock()) > 0 and not self.interrupted():
            self.sleep(min(left, TICK_S))
            self.tick()

    # ------------------------------------------------------------ 切换之前
    def fail(self, e: Failed) -> str:
        log.error("升级没做成：%s %s", e.reason, e)
        st = self.slots.st
        self.slots.finish("failed", e.reason, fails=record_failure(st["fails"], st["task"]["sha256"]) if e.reason == "selftest" else None, detail=str(e))
        self.publish()
        return "idle"

    def download(self) -> str:
        self.slots.save(phase="downloading")
        self.publish()
        op, back = self.opener(), dl.Backoff()

        def progress(n: int) -> None:
            self.bytes = n
            self.tick()
        while True:
            if do := self.command():
                return do
            t = self.slots.st["task"]
            if t["spent_s"] >= DOWNLOAD_MAX_S:
                raise Failed("download_timeout", "24 小时没有下完")
            before = self.bytes
            try:
                dl.fetch(op, f"{self.conf.base_url}{t['path']}{t['sha256']}", t["token"], t["art"], self.lay.staging, t["rate_kbps"],
                         progress, self.interrupted, self.free, self.clock, self.sleep)
                return "install"
            except dl.Retry as e:
                if self.bytes > before:
                    back.progressed()
                wait = back.next(e)
                log.warning("下载：%s，%d 秒后再试", e, wait)
                if wait:
                    self.wait_for("time_sync" if e.clock and (read_health(self.health) or {}).get("time_synced") is False else "network")
                self.nap(wait)
            except Failed as e:
                self.again(e)

    def again(self, e: Failed) -> None:
        """包坏了先重下一次，再坏才算失败。"""
        if e.reason != "bad_package" or self.slots.st["task"].get("again"):
            raise e
        log.warning("%s，重新下载一次", e)
        remove_tree(self.lay.staging)
        self.task(again=True)

    def install(self) -> str:
        t = self.slots.st["task"]
        pkg = self.lay.staging / f"{t['sha256']}.pkg"
        if not pkg.exists():
            return "download"
        if self.slots.st["phase"] != "baseline":
            self.slots.save(phase="baseline")      # 装包前先等切换的全部前提：装包会盖掉另一个槽位，也就是守卫的应急退路
            self.publish()
        if do := self.hold():
            return do
        self.waiting = ""
        self.slots.save(phase="installing")
        self.publish()
        try:
            rel = verify_release(t["release"], self.slots.trust().keys)
            self.slots.install(pkg, t["art"], rel, t["release"], self.selftest)
        except Rejected as e:
            raise Failed(e.reason, str(e)) from None
        except Failed as e:
            self.again(e)
            return "download"
        return "baseline"

    def hold(self) -> str | None:
        """等到能切换（not_yet() 为 None）才回 None；来了指令回要做的事。采集进程连续 UNSTABLE_S 秒站不稳就放弃：
        在用的版本在反复崩，再等下去守卫也换不回去（装包前）或已经没有退路（装包后）。"""
        since = None
        while True:
            if do := self.command():
                return do
            why = self.not_yet()
            if why is None:
                return None
            if why != "gateway":
                since = None
            elif since is None:
                since = self.clock()
            elif self.clock() - since >= UNSTABLE_S:
                raise Failed("gateway_unstable", "在用的采集程序反复重启或没有健康文件，" + (
                    "没动另一个槽位，守卫的应急退路还在" if self.fallback_left() else "本机已经没有应急退路（另一个槽位已被这次升级动过，或本来就没有），要人看"))
            self.wait_for(why)
            self.nap(TICK_S)

    def fallback_left(self) -> bool:
        """守卫的应急退路实际还在不在：看磁盘，不看走到了哪一步（装包断电重来、包坏重下时退路都已经删了）。"""
        to = read_text(self.lay.fallback_ok)
        return to in ("a", "b") and to != self.lay.cur() and self.lay.complete(to)

    def baseline(self) -> str:
        if self.slots.st["phase"] != "baseline":
            self.slots.save(phase="baseline")
        self.publish()
        if do := self.hold():
            return do
        h = read_health(self.health)
        self.waiting = ""
        self.task(base=self.meter.d, push_up=(h.get("push") or {}).get("connected") is True, stats={"baseline": self.meter.stats()})
        if not self.slots.switch():
            return self.look_again()         # 守卫抢先动过槽位
        return self.restarted()

    def not_yet(self) -> str | None:
        """现在能不能切换：None = 能；空串 = 还在量旧版本；否则是在等什么。"""
        if self.free(self.lay.var) < dl.MIN_FREE:
            raise Failed("disk_low", "磁盘剩余不足 700 MB，不切换")
        h = read_health(self.health)
        if h is None or not 0 <= self.clock() - h["mono"] < FRESH_S or h["mono"] - h["started_mono"] < SETTLED_S:
            return "gateway"
        if self.meter is None or self.meter["s"] < BASELINE_S:
            return ""
        if (h.get("mqtt") or {}).get("connected") is not True:
            return "offline"                 # 连着平台才开始：不然新版本连不连得上没法判
        if h.get("cfg_busy"):
            return "cfg_busy"
        try:
            since = self.lay.since_switch.stat().st_size
        except FileNotFoundError:
            since = MIN_INTERVAL_MIN
        return "min_interval" if since < MIN_INTERVAL_MIN else None

    def look_again(self) -> str:
        """和守卫撞上了：按磁盘上的样子重新决定做什么。"""
        do = self.slots.recover()
        if do == "idle":
            self.publish()
        return do

    # 下面三个在 watch.py：切换之后的事
    def trial(self) -> str | None:
        raise NotImplementedError

    def control(self) -> str:
        raise NotImplementedError

    def cancel(self) -> str | None:
        raise NotImplementedError

    def restarted(self) -> None:
        """链接刚换过：采集服务和自己都换到新指的槽位上去。"""
        self.publish()
        self.sysctl("restart", "newco-gateway")
        self.sysctl("restart", "--no-block", "newco-ota")

    # ------------------------------------------------------------ 主循环
    def run(self) -> None:
        lost = load_state(self.lay.state) is None
        do = self.slots.recover()
        st = self.slots.st
        if do in ("download", "install", "baseline"):
            if self.off():
                do = "idle"
            elif "base" in st["task"]:
                self.meter = Meter(data=st["task"]["base"])
        if do == "idle" and (lost or not self.cmd.exists()):
            self.publish()                   # 收尾收出了结果，或单纯被拉起来：给平台一份现状
        while do:
            if do == "restart":
                return self.restarted()
            if do == "idle":
                do = self.command()
                continue
            try:
                do = {"download": self.download, "install": self.install, "baseline": self.baseline, "trial": self.trial, "control": self.control}[do]()
            except Failed as e:
                do = self.fail(e)
