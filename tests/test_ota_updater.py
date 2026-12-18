"""网关升级器主流程的前半：收指令、下载、安装、切换的前提。也顺带走到确认，每个落盘点断一次电。"""
import os
import unittest
from unittest import mock

from newco.ota import download, updater
from newco.ota.env import Conf
from newco.ota.slots import Slots
from newco.ota.state import load_state
from ota_world import GW, KEY, PLAT, Killed, Quick, WorldTest, seal


class UpdaterTest(WorldTest):
    # ------------------------------------------------------------ 走通
    def test_power_loss_at_every_step(self):
        self.power_loss()

    # ------------------------------------------------------------ 拒收
    def test_rejected(self):
        bad_sig = seal({"type": "ota.cmd.v1"}, KEY)
        for reason, prep in (("disabled", lambda w: setattr(w, "conf", Conf(False, GW, "https://x", PLAT.public_b64))),
                             ("bad_kid", lambda w: w.raw(bad_sig)), ("too_large", lambda w: w.raw("x" * 20000)),
                             ("disk_low", lambda w: setattr(w, "free", (1 << 30) - 1)),
                             ("same_version", lambda w: w.send(rel={"version": "0.4.0", "artifacts": [
                                 {"arch": "aarch64", "python": "3.13", "glibc": "2.34", "file": "newco-gateway-0.4.0-aarch64-py313.tar.gz", "size": 1,
                                  "sha256": "a" * 64, "tar_sha256": "b" * 64}]})),
                             ("base_layout", lambda w: w.send(rel={"base_layout": 2})),
                             ("trust_broken", lambda w: w.lay.trust.write_text("{"))):
            with self.subTest(reason):
                w = self.world()
                w.send()
                prep(w)
                s = self.end(w, "rejected", reason)
                self.assertEqual((w.calls, (w.runs / "ota-cmd.json").exists()), ([], False))
                self.assertTrue(s["detail"])
                self.assertEqual(s["seq"], None if reason in ("disabled", "bad_kid", "too_large") else 7)    # 没验过签的不带序号

    def test_resend_and_stale(self):
        w = self.w
        w.free = 0
        w.send()
        n = self.end(w, "rejected", "disk_low")["n"]
        w.free = 1 << 40
        w.send()                                        # 原样重发：回当时的结果，不重做
        self.assertEqual(self.end(w, "rejected", "disk_low", seq=7)["n"], n + 1)
        w.send(rollout=4)                               # 同序号换了内容
        self.end(w, "rejected", "stale", watermark=7, rollout=4)
        w.send(seq=8)
        self.end(w, "committed", seq=8)

    # ------------------------------------------------------------ 下载和安装
    def test_offline_then_resumes(self):
        w = self.w
        w.net = False
        w.gw.net = False
        w.send()

        def up():
            w.net = w.gw.net = True
        w.at(2000, up)
        self.end(w, "committed")

    def test_download_gives_up(self):
        w = self.w
        w.limit = w.t + 26 * 3600
        w.http = lambda req: 503
        w.send()
        t0 = w.t
        self.end(w, "failed", "download_timeout")
        self.assertTrue(24 * 3600 <= w.t - t0 <= 24 * 3600 + 700)
        w = self.world()
        w.http = lambda req: 404
        w.send()
        self.end(w, "failed", "download_denied")

    def test_bad_package_downloaded_twice(self):
        for fixed in (True, False):
            w, n = self.world(), []

            def http(req, n=n, w=w, fixed=fixed):
                n.append(1)
                return w.body if fixed and len(n) > 1 else w.body[:-1] + b"?"
            w.http = http
            w.send()
            self.end(w, *(("committed",) if fixed else ("failed", "bad_package")))
            self.assertEqual(len(n), 2)

    def test_selftest_fails_then_blocked(self):
        w = self.w
        w.selftest = lambda slot: "gateway 自检不过：不认现有配置"
        for seq in (7, 8):
            w.send(seq=seq)
            s = self.end(w, "failed", "selftest")
            self.assertIn("不认现有配置", s["detail"])
        w.send(seq=9)
        self.end(w, "rejected", "blocked")
        self.assertEqual(w.calls, [])                   # 采集一秒没停

    # ------------------------------------------------------------ 取消、换新
    def test_abort_before_switch(self):
        w = self.w
        w.send()
        w.at(300, lambda: w.send(seq=8, action="abort"))
        s = self.end(w, "aborted", "平台取消", watermark=8)
        self.assertEqual((s["seq"], w.calls), (7, []))

    def test_newer_install_replaces(self):
        w = self.w
        w.send()
        w.at(300, lambda: w.send(seq=8))
        self.end(w, "committed", seq=8)

    def test_power_loss_while_taking_commands(self):
        """收到指令后的头几次存状态，每次都断一回电：指令不能丢。取消和换版本也一样。"""
        for then, result, seq in ((None, "committed", 7), ({"seq": 8}, "committed", 8), ({"seq": 8, "action": "abort"}, "aborted", 7)):
            for n in range(1, 7):
                with self.subTest(then=then, n=n):
                    w = self.world()
                    w.send()
                    if then:
                        w.at(300, lambda w=w, then=then, n=n: (w.send(**then), vars(w).update(kill_at="before_rename:state.json", kill_n=n)))
                    else:
                        w.kill_at, w.kill_n = "before_rename:state.json", n
                    self.end(w, result, seq=seq, watermark=seq if not then else 8)

    def test_command_arriving_while_taking_another(self):
        """正在收一条的时候又来一条：后来的那条不能跟着删掉。"""
        w, accept = self.w, Quick.accept

        def slow(me, cmd):
            do = accept(me, cmd)
            w.send(seq=8, action="abort")
            return do
        w.send()
        with mock.patch.object(Quick, "accept", slow):
            self.end(w, "aborted", "平台取消", seq=7, watermark=8)

    def test_disabled_midway(self):
        w = self.w
        w.send()
        w.kill_at = "complete"
        w.at(1, lambda: setattr(w, "conf", Conf(False, GW, "", "")))
        self.end(w, "aborted", "关掉")

    def test_disabled_while_running(self):
        """升级器一直在跑，现场关掉开关：下载中、干等中、量旧版本中都马上停，采集不重启。"""
        def slow(w):
            w.http = lambda req: 503
        for prep in (lambda w: None, slow, lambda w: w.gw.__dict__.update(net=False)):
            w = self.world()
            prep(w)
            w.send()
            w.at(300, lambda w=w: setattr(w, "conf", Conf(False, GW, "https://x", PLAT.public_b64)))
            t0 = w.t
            self.end(w, "aborted", "关掉")
            self.assertLessEqual(w.t - t0, 320)
            self.assertEqual(w.calls, [])

    def test_disabled_after_failed_switch(self):
        """断在「要切换了、还没建 trial/」，起来时开关已经关了：不切。"""
        w = self.w
        w.send()
        fault = w.fault

        def off(step):
            if step == "rename:trial" and w.conf.enabled:
                w.conf = Conf(False, GW, "https://x", PLAT.public_b64)
                w.kill_at = step
            fault(step)
        w.fault = off
        self.end(w, "aborted", "关掉")
        self.assertEqual(w.calls, [])

    # ------------------------------------------------------------ 切换的前提
    def test_waits_before_switch(self):
        for code, off, on, s in (("offline", {"net": False}, {"net": True}, 3000), ("gateway", {"frozen": True}, {"frozen": False}, updater.UNSTABLE_S - 60)):
            with self.subTest(code):
                w = self.world()
                w.gw.__dict__.update(off)
                seen = []
                w.at(s, lambda w=w, seen=seen: seen.append((w.status()["waiting"], w.lay.cur())))
                w.at(s, lambda w=w, on=on: w.gw.__dict__.update(on))
                w.send()
                self.end(w, "committed")
                self.assertEqual(seen, [(code, "a")])

    def test_unstable_gateway(self):
        """在用的采集程序一直站不稳（反复崩）：10 分钟后放弃。装包前放弃的不碰另一个槽位，守卫的应急退路还在。"""
        w = self.w
        w.lay.slot("b").mkdir()
        (w.lay.slot("b") / "old").write_text("旧版本")
        (w.lay.slot("b") / "bin").mkdir()
        (w.lay.slot("b") / "bin/gateway").write_text("")
        (w.lay.slot("b") / ".complete").write_text("1" * 64)
        w.lay.fallback_ok.write_text("b\n")
        w.gw.frozen = True
        w.send()
        t0 = w.t
        s = self.end(w, "failed", "gateway_unstable")
        self.assertIn("应急退路还在", s["detail"])
        self.assertLess(w.t - t0, updater.UNSTABLE_S + 300)
        self.assertEqual(((w.lay.slot("b") / "old").read_text(), w.lay.fallback_ok.read_text()), ("旧版本", "b\n"))
        self.assertEqual(w.calls, [])

    def test_unstable_after_install(self):
        """装完包、要切换时才开始站不稳：同样放弃，原因里写明退路已经没了。"""
        w = self.w
        install = Slots.install

        def then_freeze(me, *a, **kw):
            r = install(me, *a, **kw)
            w.gw.frozen = True
            w.sleep(120)                     # 装包这段时间里健康文件就停了
            return r
        with mock.patch.object(Slots, "install", then_freeze):
            w.send()
            s = self.end(w, "failed", "gateway_unstable")
        self.assertIn("没有应急退路", s["detail"])

    def test_unstable_after_interrupted_install(self):
        """装包时断电，重启后采集程序一直站不稳：退路其实已经删了，原因里不能说「还在」。"""
        w = self.w
        w.lay.slot("b").mkdir()
        (w.lay.slot("b") / "old").write_text("旧版本")
        (w.lay.slot("b") / "bin").mkdir()
        (w.lay.slot("b") / "bin/gateway").write_text("")
        (w.lay.slot("b") / ".complete").write_text("1" * 64)
        w.lay.fallback_ok.write_text("b\n")
        fault = w.fault

        def f(step):
            if step == "unpack" and not getattr(w, "done", False):
                w.done = True
                w.gw.frozen = True
                w.gw.started = w.t         # 断电重启：采集程序也重新起，此后一直站不稳
                raise Killed(step)
            fault(step)
        w.fault = f
        w.send()
        s = self.end(w, "failed", "gateway_unstable")
        self.assertFalse(w.lay.fallback_ok.exists())
        self.assertIn("没有应急退路", s["detail"])

    def test_reinstalls_same_package_after_power_loss(self):
        """另一个槽位碰巧就是要装的包（降级回上一版），在装包前的等待里断电：重来时照样装一遍（验签、自检用这次的），不直接切。"""
        w = self.w
        w.lay.slot("b").mkdir()
        (w.lay.slot("b") / "bin").mkdir()
        (w.lay.slot("b") / "bin/gateway").write_text("")
        (w.lay.slot("b") / ".complete").write_text(w.sha())
        n = []
        install = Slots.install

        def counted(me, *a, **kw):
            n.append(1)
            return install(me, *a, **kw)
        w.gw.frozen = True
        w.at(200, lambda: setattr(w.gw, "frozen", False))

        def cut():
            if w.status() and w.status()["phase"] == "baseline" and not n:
                raise Killed("baseline")
        w.at(100, cut)
        with mock.patch.object(Slots, "install", counted):
            w.send()
            self.end(w, "committed")
        self.assertEqual(len(n), 1)

    def test_waits_before_install(self):
        """量完基线、能切换了才装包：等的时候另一个槽位没被碰过。"""
        w = self.w
        w.gw.frozen = True
        seen = []
        w.at(300, lambda: seen.append((w.status()["phase"], w.status()["waiting"], w.lay.slot("b").exists())))
        w.at(400, lambda: setattr(w.gw, "frozen", False))
        w.send()
        self.end(w, "committed")
        self.assertEqual(seen, [("baseline", "gateway", False)])

    def test_min_interval_between_switches(self):
        w = self.w
        w.lay.since_switch.write_text("x")
        w.send()
        t0 = w.t
        self.end(w, "committed")
        self.assertGreaterEqual(w.t - t0, 28 * 60)

    def test_guard_moved_slots_before_switch(self):
        """要切换时发现槽位被守卫动过：不切，按磁盘上的样子收尾。"""
        w, switch = self.w, Slots.switch

        def broken(me, resume=False):
            os.unlink(w.lay.current)
            os.symlink("slots/b", w.lay.current)
            return switch(me, resume)
        w.send()
        with mock.patch.object(Slots, "switch", broken):
            self.end(w, "failed", "slot_changed", cur="b")
        self.assertEqual(w.calls, [])

    def test_disk_low_before_switch(self):
        w = self.w
        w.at(600, lambda: setattr(w, "free", download.MIN_FREE - 1))
        w.send()
        self.end(w, "failed", "disk_low")

    # ------------------------------------------------------------ 其他
    def test_second_task_starts_its_own_clock(self):
        """同一个进程接着做下一个任务：前面花的时间不算进它的 24 小时。"""
        w = self.w
        w.send()
        w.limit = w.t + 60 * 3600
        real = Quick.download

        def long_first(me):
            if me.slots.st["task"]["seq"] == 7:
                w.sleep(25 * 3600)
                left = [503, w.body]           # 第一次下载碰上平台忙，等一会儿再来
                w.http = lambda req: left.pop(0) if len(left) > 1 else left[0]
                w.send(seq=8)
            return real(me)
        with mock.patch.object(Quick, "download", long_first):
            self.end(w, "committed", seq=8)

    def test_lost_status_file_keeps_growing(self):
        w = self.w
        w.send()
        n = w.go()["n"]
        (w.lay.var / "status.json").unlink()
        w.go()
        self.assertGreater(w.status()["n"], n + 1000)


if __name__ == "__main__":
    unittest.main()
