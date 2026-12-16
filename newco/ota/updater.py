"""升级器主流程：收指令 → 下载 → 装到空闲槽位 → 量旧版本 → 切换 →（新版本的升级器）试运行 → 确认或回滚 →（旧版本的）对照。

由守卫在有活时启动，做完退出。切换和回滚之后重启自己，起来的是另一个槽位的升级器，靠 slots.recover() 接着做。
指令从 <run>/ota-cmd.json 读（采集程序原样转进来，这里才验签），状态写到 status.json（采集程序转给平台）。
磁盘上的动作在 slots.py，判定在 judge.py；本文件只排顺序、管时间。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import download as dl
from .judge import BASELINE_S, Control, Meter, Trial, read_health
from .package import Failed, package_info
from .slots import Slots
from .state import load_state, read_text, remove_tree
from .trust import record_failure, write_atomic
from .verify import MAX_CMD, Machine, Rejected, check_release, seq_state, verify_command, verify_release

log = logging.getLogger("ota")

TICK_S, SAVE_S, REPORT_S, PROBE_S = 10, 30, 300, 60
ACCEPT_FREE = 1 << 30            # 接受指令时要剩这么多；下载和切换时的底线见 download.MIN_FREE
DOWNLOAD_MAX_S = 24 * 3600
FRESH_S, SETTLED_S = 60, 120     # 切换前：健康文件要新；采集进程要跑满这么久（否则切换那次重启会被守卫算成短命启动）
MIN_INTERVAL_MIN = 30            # 两次切换至少隔这么多分钟（since-switch 每分钟一个字节）
SELFTEST_S = 60
BEFORE_SWITCH = ("accepted", "downloading", "installing", "baseline")
SHOWN = {"switching": "baseline", "committing": "trial", "rolling_back": "trial", "control": "idle"}    # 状态快照里只给平台看这几种


@dataclass(frozen=True)
class Conf:
    enabled: bool
    gateway: str
    base_url: str
    platform_pub: str
    ca_file: str = ""
    mqtt: dict = field(default_factory=dict, repr=False)     # 原样的 mqtt 段，探测用


def load_conf(path: str) -> Conf:
    """读采集程序的 config.yaml。读不了就当没开：在途的试运行和回滚不靠它。"""
    try:
        import yaml                          # 在依赖里；坏了也不能拦着回滚，所以用到才 import
        c = yaml.safe_load(Path(path).read_text()) or {}
        o, m = c.get("ota") or {}, c.get("mqtt") or {}
        pub = Path((c.get("cloud") or {}).get("public_key_file") or "/etc/newco-gateway/platform-pubkey")
        url = (o.get("base_url") or f"https://{m['host']}").rstrip("/")
        if not url.startswith("https://"):
            raise ValueError("ota.base_url 必须是 https")
        return Conf(o.get("enabled") is True, c["gateway_id"], url, read_text(pub), m.get("ca_file") or "", m)
    except Exception as e:  # noqa: BLE001
        log.error("配置 %s 读不了，按没有开启远程升级处理：%s", path, e)
        return Conf(False, "", "", "")


def systemctl(*args: str) -> None:
    r = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=120)
    if r.returncode:
        log.error("systemctl %s：%s", " ".join(args), r.stderr.strip()[-300:])


def slot_selftest(conf_path: str, user: str = "newco-gw"):
    """在刚装好的槽位里用它自己的代码自检：依赖、现有配置、缓存库格式都认不认。"""
    def run(slot: Path) -> str:
        for cmd, who in (([str(slot / "bin/gateway"), "--selftest", conf_path], user), ([str(slot / "bin/ota"), "selftest"], None)):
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


class Updater:
    """probe() → 平台通不通；check_self(任务) → 空串 = 新升级器自检过了，None = 现在验不了（平台不通），否则是原因。"""

    def __init__(self, slots: Slots, conf: Conf, run_dir: Path, *, selftest, probe, check_self, sysctl=systemctl, opener=None, own_root: Path | None = None,
                 clock=time.monotonic, sleep=time.sleep, boot: str | None = None, free=dl.free_bytes, machine: tuple[str, str, str] | None = None):
        self.slots, self.lay, self.conf = slots, slots.lay, conf
        self.cmd, self.health = run_dir / "ota-cmd.json", run_dir / "health.json"
        self.selftest, self.probe, self.check_self, self.sysctl = selftest, probe, check_self, sysctl
        self.opener = opener or (lambda: dl.opener(conf.ca_file))
        self.own = package_info(own_root or Path(__file__).resolve().parents[3]).get("version")
        self.clock, self.sleep, self.free = clock, sleep, free
        self.boot = boot_id() if boot is None else boot
        self.arch, self.python, self.glibc = machine or (platform.machine(), "{}.{}".format(*sys.version_info[:2]), platform.libc_ver()[1] or "0.0")
        self.status_file = self.lay.var / "status.json"
        self.meter: Meter | None = None
        self.waiting, self.bytes = "", 0
        self.t_tick = self.t_save = self.t_report = clock()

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
        write_atomic(self.status_file, json.dumps({**s, **kw}, ensure_ascii=False).encode())
        self.t_report = self.clock()
        return old + 1

    def wait_for(self, waiting: str) -> None:
        if waiting != self.waiting:
            self.waiting = waiting
            self.publish()

    def task(self, **kw) -> None:
        self.slots.save(task={**self.slots.st["task"], **kw})

    # ------------------------------------------------------------ 指令
    def command(self) -> str | None:
        """有新指令就处理，返回接下来做什么；None = 没有要改变的。试运行和对照期间新的安装指令先留着。"""
        try:
            with open(self.cmd, "rb") as f:
                raw = f.read(MAX_CMD + 1)
        except OSError:
            return None
        st = self.slots.st
        phase = st["phase"]
        try:
            if not self.conf.enabled:
                raise Rejected("disabled", "本机没有开启远程升级")
            cmd = verify_command(raw, self.conf.platform_pub, self.conf.gateway)
        except Rejected as e:
            log.warning("升级指令不收：%s %s", e.reason, e)
            remove_tree(self.cmd)
            if phase == "idle":
                self.publish(seq=None, rollout=None, result="rejected", reason=e.reason, detail=str(e))
            return None
        seq = cmd["seq"]
        try:
            if seq_state(seq, cmd["digest"], st["watermark"], {int(k): v for k, v in st["seen"].items()}) == "same":
                remove_tree(self.cmd)
                if phase == "idle":
                    self.publish()
                return None
        except Rejected as e:
            remove_tree(self.cmd)
            if phase == "idle":
                self.publish(seq=seq, rollout=cmd["rollout"], result="rejected", reason=e.reason, detail=str(e))
            return None
        if cmd["action"] == "install" and phase not in ("idle", *BEFORE_SWITCH):
            return None                      # 文件留着，这次有了结果再看
        seen = dict(sorted({**st["seen"], str(seq): cmd["digest"]}.items(), key=lambda kv: int(kv[0]))[-8:])
        self.slots.save(watermark=seq, seen=seen)
        remove_tree(self.cmd)
        if phase in BEFORE_SWITCH:
            self.slots.finish("aborted", "平台取消" if cmd["action"] == "abort" else "来了更新的指令")
            self.publish()
        if cmd["action"] == "install":
            return self.accept(cmd)
        if phase == "trial":
            return self.roll_back("平台取消")
        if phase == "idle":
            self.publish()
        return "idle" if phase in BEFORE_SWITCH else None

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
        self.meter, self.waiting, self.bytes = None, "", 0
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
        while (left := end - self.clock()) > 0 and not self.cmd.exists():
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
                         progress, self.cmd.exists, self.free, self.clock, self.sleep)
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

    def baseline(self) -> str:
        self.slots.save(phase="baseline")
        self.publish()
        while True:
            if do := self.command():
                return do
            why = self.not_yet()
            if why is None:
                break
            self.wait_for(why)
            self.nap(TICK_S)
        h = read_health(self.health)
        self.waiting = ""
        self.task(base=self.meter.d, push_up=(h.get("push") or {}).get("connected") is True, stats={"baseline": self.meter.stats()})
        self.slots.switch()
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

    def restarted(self) -> None:
        """链接刚换过：采集服务和自己都换到新指的槽位上去。"""
        self.publish()
        self.sysctl("restart", "newco-gateway")
        self.sysctl("restart", "--no-block", "newco-ota")

    # ------------------------------------------------------------ 试运行
    def trial(self) -> str | None:
        t = self.slots.st["task"]
        tr = Trial(Meter(data=t.get("base")), bool(t.get("push_up")), str(self.lay.slot(self.lay.cur()).resolve()), t["seq"], t.get("trial"))
        self.meter, self.waiting = tr.m, ""
        pub_n = self.publish()
        ticks = self.lay.trial / "ticks"
        last = saved = self.clock()
        probed, probe_ok = float("-inf"), None
        while True:
            if not self.lay.trial.exists():
                return self.slots.recover()  # 守卫抢先回滚了（随后会重启本进程）
            if do := self.command():
                return do
            now = self.clock()
            if not tr.want_probe():
                probe_ok = None
            elif now - probed >= PROBE_S:
                probe_ok, probed = self.probe(), now
            now = self.clock()
            v = tr.step(read_health(self.health), now - last, self.boot, pub_n, probe_ok)
            last = now
            if v.action == "pass":
                why = self.check_self(self.slots.st["task"])
                if why == "":
                    return self.confirm(tr)
                if why:
                    return self.roll_back(f"updater_selftest: {why}", tr)
                v = v._replace(waiting="network")
            elif v.action == "rollback":
                return self.roll_back(v.reason, tr, v.control)
            elif v.action == "restart":
                log.warning("新版本的采集程序没有起来，重启一次")
                self.sysctl("restart", "newco-gateway")
            if now - saved >= SAVE_S:
                saved = now
                self.task(trial=tr.dump())
                with self.lay.lock():        # 告诉守卫：升级器还在转
                    if ticks.exists():
                        os.truncate(ticks, 0)
            self.wait_for(v.waiting)
            if now - self.t_report >= REPORT_S:
                self.publish()
            self.sleep(TICK_S)

    def confirm(self, tr: Trial) -> str:
        self.task(stats={**(self.slots.st["task"].get("stats") or {}), "trial": tr.m.stats()})
        if not self.slots.commit():
            return self.slots.recover()
        log.info("新版本确认")
        self.publish()
        return "idle"

    def roll_back(self, reason: str, tr: Trial | None = None, control: dict | None = None) -> str | None:
        log.error("试运行不通过，换回旧版本：%s", reason)
        self.task(check=control, **({"stats": {**(self.slots.st["task"].get("stats") or {}), "trial": tr.m.stats()}} if tr else {}))
        if not self.slots.rollback(reason):
            return self.slots.recover()
        return self.restarted()

    # ------------------------------------------------------------ 回滚之后
    def control(self) -> str:
        t, slot = self.slots.st["task"], str(self.lay.slot(self.lay.cur()).resolve())
        self.publish()
        self.right_slot(slot)
        spec, result = t.get("check"), "n/a"
        if spec and t.get("base") and t.get("reason", "").startswith(f"{spec['code']}:"):      # 守卫抢先回滚的，原因对不上，不对照
            c, last = Control(Meter(data=t["base"]), spec, t.get("control")), self.clock()
            while True:
                now = self.clock()
                if r := c.step(read_health(self.health), now - last, self.boot, slot):
                    result = r
                    break
                last = now
                self.command()               # 取消的指令收下；新的安装指令留着
                if now - self.t_save >= SAVE_S:
                    self.t_save = now
                    self.task(control=c.dump())
                self.sleep(TICK_S)
        self.slots.finish_rollback(result)
        self.publish()
        return "idle"

    def right_slot(self, slot: str) -> None:
        """链接换回去了、还没来得及重启就断了：采集程序还是坏槽位的那个，换掉它。健康文件可能是上个进程留下的，等到新的再下结论。"""
        t0 = self.clock()
        while (now := self.clock()) - t0 < FRESH_S:
            h = read_health(self.health)
            if h and now - h["mono"] < FRESH_S:
                if h.get("slot") == slot:
                    return
                if h["mono"] > t0 + TICK_S:
                    log.warning("采集程序还是从 %s 跑的，重启", h.get("slot"))
                    return self.sysctl("restart", "newco-gateway")
            self.sleep(TICK_S / 2)

    # ------------------------------------------------------------ 主循环
    def run(self) -> None:
        lost = load_state(self.lay.state) is None
        do = self.slots.recover()
        st = self.slots.st
        if do == "restart":
            return self.restarted()
        if st["phase"] in BEFORE_SWITCH:
            if not self.conf.enabled:        # 现场把远程升级关了
                self.slots.finish("aborted", "本机关掉了远程升级")
                do = "idle"
            elif "base" in st["task"]:
                self.meter = Meter(data=st["task"]["base"])
        if do == "idle" and (lost or not self.cmd.exists()):
            self.publish()                   # 收尾收出了结果，或单纯被拉起来：给平台一份现状
        while do:
            if do == "idle":
                do = self.command()
                continue
            try:
                do = {"download": self.download, "install": self.install, "baseline": self.baseline, "trial": self.trial, "control": self.control}[do]()
            except Failed as e:
                do = self.fail(e)
