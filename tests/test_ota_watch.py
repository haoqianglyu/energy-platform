"""网关升级器主流程的后半：试运行、确认、回滚、对照。"""
import errno
import os
import unittest
from unittest import mock

from newco.ota import trust
from newco.ota.download import Retry
from newco.ota.state import load_state
from newco.ota.watch import Updater
from ota_world import WorldTest


class WatchTest(WorldTest):
    updater = Updater

    def test_newer_install_waits_for_result(self):
        """试运行里来了新的安装指令：先出这次的结果，再处理它。"""
        w, results = self.w, []
        publish = Updater.publish
        with mock.patch.object(Updater, "publish", lambda me, **kw: (results.append(me.slots.st["last"]), publish(me, **kw))[1]):
            w.send()
            w.at(1200, lambda: w.send(seq=8))
            self.end(w, "rejected", "same_version", seq=8, cur="b")
        self.assertIn(("committed", 7), [(r["result"], r["seq"]) for r in results if r])

    def test_power_loss_until_commit(self):
        """从头到尾每个落盘点断一次电，最后都确认成功。"""
        self.power_loss()

    def test_commit(self):
        w = self.w
        w.send()
        t0 = w.t
        s = self.end(w, "committed", seq=7, rollout=3, running="0.4.1", slot="b", updater="0.4.1", prev="0.4.0", floor="0.4.0", watermark=7, to="0.4.1",
                     **{"from": "0.4.0"})
        self.assertEqual(w.calls, ["newco-gateway", "newco-ota"])                   # 采集只重启一次
        self.assertTrue(900 + 600 <= w.t - t0 <= 900 + 600 + 120, w.t - t0)
        self.assertGreaterEqual(s["stats"]["baseline"]["s"], 900)
        self.assertEqual((s["stats"]["trial"]["ratio"], s["stats"]["trial"]["devices_ok"]), (1.0, 2))
        ns = [r["n"] for r in w.reports]
        self.assertEqual(ns, sorted(set(ns)))
        phases = list(dict.fromkeys(r["phase"] for r in w.reports))
        self.assertEqual(phases, ["baseline", "trial"])
        self.assertNotIn("t" * 43, (w.lay.var / "status.json").read_text())         # 令牌不外带
        w.go()                                                                      # 再被拉起来一次：什么都不做，结果还在
        self.assertEqual((w.status()["result"], w.status()["seq"]), ("committed", 7))

    def test_rollback_with_disk_full(self):
        """新版本把磁盘写满：什么文件都写不进去，也要判得出来、换得回去。"""
        w = self.w
        w.new = {"link": lambda d, t: "none"}
        w.send()
        real, full = trust.write_atomic, []

        def write(path, data, **kw):
            if full and len(w.calls) < 4:
                raise OSError(errno.ENOSPC, "满了")
            return real(path, data, **kw)
        w.at(960, lambda: full.append(len(w.calls)))
        with mock.patch("newco.ota.trust.write_atomic", write), mock.patch("newco.ota.state.write_atomic", write), mock.patch("newco.ota.updater.write_atomic", write):
            self.end(w, "rolled_back", "没记下", running="0.4.0", updater="0.4.0")
        self.assertEqual((full, w.calls), ([2], ["newco-gateway", "newco-ota"] * 2))

    def test_state_lost_in_trial(self):
        """试运行中状态文件丢了又断电：按磁盘上的样子接着观察，照样能确认。"""
        w = self.w
        w.send()
        w.at(1200, lambda: (w.lay.state.unlink(), vars(w).update(kill_at="before_rename:state.json")))
        self.end(w, "committed", seq=7)

    def test_abort_in_trial(self):
        w = self.w
        w.send()
        w.at(1200, lambda: w.send(seq=8, action="abort"))
        self.end(w, "rolled_back", "平台取消", seq=7, control="n/a", running="0.4.0", updater="0.4.0")

    def test_abort_in_trial_survives_kill(self):
        """收下取消之后、链接换回去之前断电：起来接着退，不会又确认成新版本。"""
        steps, on = [], []
        w = self.world()
        w.fault = lambda s: steps.append(s) if on else None        # 启动前就要装好，中途换掉不生效
        w.send()
        w.at(1200, lambda: (w.send(seq=8, action="abort"), on.append(1)))
        self.end(w, "rolled_back", "平台取消")
        self.assertIn("flip:a", steps)
        for step in dict.fromkeys(steps):
            with self.subTest(step):
                w = self.world()
                w.send()
                w.at(1200, lambda w=w, step=step: (w.send(seq=8, action="abort"), vars(w).update(kill_at=step)))
                self.end(w, "rolled_back", "平台取消", watermark=8)
                self.assertIsNone(w.kill_at)

    def test_rollbacks(self):
        for code, new, control in (("B5", {"link": lambda d, t: "retry"}, "recovered"), ("B1", {"link": lambda d, t: "none"}, "n/a"), ("B2", {"exc": 5}, "n/a"),
                                   ("A3", {"frozen": True}, "n/a"), ("C1", {"net": False}, "recovered"), ("C3", {"relay": False}, "n/a")):
            with self.subTest(code):
                w = self.world()
                w.new = new
                w.send()
                s = self.end(w, "rolled_back", code if code != "A3" else "A", control=control, running="0.4.0", updater="0.4.0", floor="0.0.0")
                self.assertIn("trial", s["stats"])
                self.assertEqual(w.calls[-2:], ["newco-gateway", "newco-ota"])
                self.assertFalse((w.lay.slot("b") / ".complete").exists())
                self.assertEqual(load_state(w.lay.state)["fails"], {w.sha(): 1})

    def test_control_not_recovered(self):
        w = self.w
        w.new = {"link": lambda d, t: "retry"}
        start = w.start_gw

        def start_gw():
            start()
            w.gw.link = lambda d, t: "retry"            # 链路断了，换回旧版本也一样
        w.start_gw = start_gw
        w.send()
        self.end(w, "rolled_back", "B5", control="not_recovered")
        self.assertIn("pending", [r.get("control") for r in w.reports])

    def test_updater_selftest(self):
        w = self.w
        w.check_self = lambda t: "解包不对"
        w.send()
        self.end(w, "rolled_back", "updater_selftest: 解包不对", control="n/a")
        w = self.world()
        tries = []

        def check(t, denied=False, until=8000):
            tries.append(w.t)
            if w.t < until:
                raise Retry("HTTP 404" if denied else "断网", denied=denied)
            return ""
        w.check_self = check                                            # 平台不通，验不了：等，越等越久
        w.send()
        self.end(w, "committed")
        self.assertGreater(w.t, 8000)
        self.assertLess(len(tries), 12)
        for until, want in ((6700, "committed"), (1e9, "rolled_back")):  # 平台说没有这个包：开关刚被关过的会好，一直这样的才回滚
            w = self.world()
            w.check_self = lambda t, until=until: check(t, True, until)
            w.send()
            self.end(w, want, *(["updater_selftest: 平台一直说没有"] if want == "rolled_back" else []))

    def test_guard_rolled_back_first(self):
        w = self.w

        def guard():
            os.unlink(w.lay.current)
            os.symlink("slots/a", w.lay.current)
            (w.lay.trial / "reason").write_text("守卫：新版本连续 3 次启动后 120 秒内退出")
            os.rename(w.lay.trial, w.lay.trial_rb)
            w.start_gw()
        w.at(1200, guard)
        w.send()
        self.end(w, "rolled_back", "守卫", control="n/a")

    def test_power_loss_in_rollback(self):
        steps = []

        def run(kill=None, new=None, code="B2"):
            w = self.world()
            w.new = new or {"exc": 5}
            w.send()
            if kill:
                w.kill_at = kill
            else:
                w.fault = steps.append
            self.end(w, "rolled_back", code, control="n/a")
            self.assertEqual(load_state(w.lay.state)["fails"], {w.sha(): 1})
            self.assertEqual(w.gw.slot, str(w.lay.slot("a").resolve()))        # 最后跑着的确实是旧版本
        run()
        for s in dict.fromkeys(steps[steps.index("before_rename:reason") - 2:]):
            with self.subTest(s):
                run(s)
                run(s, {"frozen": True}, "A")        # 卡死的：不写健康文件，也不退出



if __name__ == "__main__":
    unittest.main()
