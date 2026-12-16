"""升级器主流程的后半，切换之后由新槽位的升级器接着跑：试运行 → 确认或回滚；回滚之后旧槽位的升级器做对照。

判定在 judge.py，这里管多久看一次、什么时候探测、什么时候落盘，以及告诉守卫「升级器还在转」。
"""
from __future__ import annotations

import logging
import os

from .download import Backoff, Retry
from .judge import Control, Meter, Trial, read_health
from .package import Failed
from .updater import FRESH_S, SAVE_S, TICK_S, Flow

log = logging.getLogger("ota")

REPORT_S, PROBE_S = 300, 60


class Updater(Flow):
    # ------------------------------------------------------------ 试运行
    def trial(self) -> str | None:
        t = self.slots.st["task"]
        tr = Trial(Meter(data=t.get("base")), bool(t.get("push_up")), str(self.lay.slot(self.lay.cur()).resolve()), t["seq"], t.get("trial"))
        self.meter, self.waiting = tr.m, ""
        if t.get("cancelled"):               # 上次收下了取消，没换回去就断了
            return self.cancel(tr)
        pub_n = self.publish()
        ticks = self.lay.trial / "ticks"
        last = saved = self.clock()
        probed, probe_ok = float("-inf"), None
        again, backoff = float("-inf"), Backoff()
        while True:
            if not self.lay.trial.exists():
                return self.look_again()  # 守卫抢先回滚了（随后会重启本进程）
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
                why = self.try_self(backoff) if now >= again else None
                if why == "":
                    return self.confirm(tr)
                if isinstance(why, str):
                    return self.roll_back(f"updater_selftest: {why}", tr)
                if why is not None:
                    again = now + why
                v = v._replace(waiting="network")
            elif v.action == "rollback":
                return self.roll_back(v.reason, tr, v.control)
            elif v.action == "restart":
                log.warning("新版本的采集程序没有起来，重启一次")
                self.sysctl("restart", "newco-gateway")
            if now - saved >= SAVE_S:
                saved = now
                self.try_task(trial=tr.dump())
                with self.lay.lock():        # 告诉守卫：升级器还在转
                    if ticks.exists():
                        os.truncate(ticks, 0)
            self.wait_for(v.waiting)
            if now - self.t_report >= REPORT_S:
                self.publish()
            self.sleep(TICK_S)

    def try_self(self, backoff: Backoff) -> str | float:
        """新升级器自检：空串 = 过了，别的字串 = 不行的原因，数 = 平台不通，过这么多秒再来（每次都要试解一遍包，不能一直试）。"""
        try:
            return self.check_self(self.slots.st["task"])
        except Retry as e:
            try:
                wait = backoff.next(e)
            except Failed as f:
                return str(f)
            log.info("升级器自检时平台不通，%d 秒后再来：%s", wait, e)
            return wait

    def try_task(self, **kw) -> None:
        """磁盘写满时少存一次进度，不耽误判定和回滚：新版本自己把磁盘写满，正是要回滚的时候。"""
        try:
            self.task(**kw)
        except OSError as e:
            log.error("试运行的进度没存上：%s", e)

    def confirm(self, tr: Trial) -> str:
        self.task(stats={**(self.slots.st["task"].get("stats") or {}), "trial": tr.m.stats()})
        if not self.slots.commit():
            return self.look_again()
        log.info("新版本确认")
        self.publish()
        return "idle"

    def cancel(self, tr: Trial | None = None) -> str | None:
        """平台叫停试运行。别的回滚原因断电后会重新判出来，这个不会，所以先记进任务里（和「收过这条」同一次落盘）。"""
        self.try_task(cancelled=True)
        return self.roll_back("平台取消", tr)

    def roll_back(self, reason: str, tr: Trial | None = None, control: dict | None = None) -> str | None:
        log.error("试运行不通过，换回旧版本：%s", reason)
        self.try_task(check=control, **({"stats": {**(self.slots.st["task"].get("stats") or {}), "trial": tr.m.stats()}} if tr else {}))
        if not self.slots.rollback(reason):
            if self.lay.trial.exists():      # 旧槽位不完整，换不回去（正常不会）：别空转
                self.sleep(60)
            return self.look_again()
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
        """换回链接之后、重启之前断过的话，跑着的还是坏槽位的那个，它可能卡死了不写健康文件。
        所以只有见到这个槽位的新鲜健康文件才算数，别的一律重启一次。"""
        t0 = self.clock()
        while (now := self.clock()) - t0 < FRESH_S:
            h = read_health(self.health)
            if h and 0 <= now - h["mono"] < FRESH_S:
                if h.get("slot") == slot:
                    return
                if h["mono"] > t0 + TICK_S:      # 换回去之后新写的，不是上个进程留下的
                    break
            self.sleep(TICK_S / 2)
        log.warning("没见到采集程序从 %s 跑起来，重启", slot)
        self.sysctl("restart", "newco-gateway")
