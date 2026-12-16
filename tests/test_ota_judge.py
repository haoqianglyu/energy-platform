"""网关升级器：健康判定。用一个假采集程序按链路情况出健康文件，每 10 秒一步。"""
import json
import random
import tempfile
import unittest
from pathlib import Path

from newco.ota import judge as J
from newco.ota.judge import Control, Meter, Trial

OLD, NEW = "/opt/newco-gateway/slots/a", "/opt/newco-gateway/slots/b"


class Gateway:
    """link(设备, t) → ok / retry / other / none（不发请求）。每台设备 period 秒读一次。"""

    def __init__(self, slot=NEW, devs=("em-01", "em-02"), link=lambda d, t: "ok", period=5, t=1000.0, seq=7):
        self.slot, self.devs, self.link, self.period, self.t, self.seq = slot, devs, link, period, t, seq
        self.pid, self.net, self.push, self.relay, self.frozen, self.exc, self.bad, self.rejected, self.ack = 100, True, True, True, False, 0, 0, 0, True
        self.boot = "b1"
        self.start()

    def start(self):
        self.pid += 1
        self.started = self.up_since = self.t
        self.c = {"attempts": 0, "ok": 0, "fail_retry": 0, "fail_other": 0}
        self.dev = {d: [0, 0, None] for d in self.devs}
        self.acked = 0

    def run(self, s=10):
        if not self.frozen:
            for k in range(int(self.t), int(self.t + s)):
                if k % self.period:
                    continue
                for d in self.devs:
                    r = self.link(d, k)
                    if r == "none":
                        continue
                    self.c["attempts"] += 1
                    self.dev[d][0] += 1
                    self.c["ok" if r == "ok" else f"fail_{r}"] += 1
                    if r == "ok":
                        self.dev[d][1:] = [self.dev[d][1] + 1, k]
            self.acked += self.net and self.ack
        self.t += s
        self.mono = self.t if not self.frozen else getattr(self, "mono", self.t)
        return self.health()

    def health(self):
        t = {**self.c, "bad_config": self.bad, "bus_exc": self.exc}
        return {"v": 1, "pid": self.pid, "slot": self.slot, "started_mono": self.started, "mono": self.mono,
                "poll": {"devices": len(self.devs), "max_interval_s": self.period, **t, "bus": {"bus-1": t}, "dev": {k: list(v) for k, v in self.dev.items()}},
                "push": {"devices": 1, "connected": self.push},
                "mqtt": {"connected": self.net, "connected_mono": self.up_since, "acked": self.acked, "rejected": self.rejected},
                "ota": {"pub_n": 5 if self.relay and self.net else 0, "cmd_seq": self.seq if self.relay else None, "cmd_mono": self.started + 3}}


def baseline(link=lambda d, t: "ok", s=J.BASELINE_S, **kw):
    g, m = Gateway(OLD, link=link, **kw), Meter()
    g.run(3600)                                     # 已经跑了很久，之前的不算
    while m["s"] < s:
        m.sample(json.loads(json.dumps(g.run())), g.boot)
    return m


class JudgeTest(unittest.TestCase):
    def trial(self, g, base, hook=None, probe=lambda g: True, max_s=4 * 3600, data=None):
        """跑到有结果为止。返回 (结论, 墙上时间, Trial)。每步都存盘再读回来，等于升级器每步都重启一次。"""
        t0, self.waits = g.t, set()
        while g.t - t0 < max_s:
            if hook:
                hook(g, g.t - t0)
            h = g.run()
            tr = Trial(base, True, NEW, 7, json.loads(json.dumps(data)) if data else None)
            v = tr.step(h if not getattr(g, "gone", False) else None, 10, g.boot, 5, probe(g))
            data = tr.dump()
            if v.action == "restart":
                self.restarts = getattr(self, "restarts", 0) + 1
            elif v.action != "wait":
                return v, g.t - t0, tr
            self.waits.add(v.waiting)
        return v, None, tr

    def rolled(self, code, g, base, at_most, control=None, **kw):
        v, t, tr = self.trial(g, base, **kw)
        self.assertEqual((v.action, v.reason[:2]), ("rollback", code), v)
        self.assertLessEqual(t, at_most)
        self.assertEqual((v.control or {}).get("code"), control)
        return v, t, tr

    # ------------------------------------------------------------ 通过
    def test_healthy_passes_at_ten_minutes(self):
        v, t, tr = self.trial(Gateway(), baseline())
        self.assertEqual((v.action, t), ("pass", J.MIN_TRIAL_S))
        self.assertEqual((tr.m.stats()["devices_ok"], tr.m.stats()["ratio"], tr.m.stats()["restarts"]), (2, 1.0, 0))
        self.assertFalse(tr.want_probe())

    def test_baseline_counts_only_what_it_saw(self):
        m = baseline()
        self.assertEqual((round(m["s"]), m["attempts"], m.ratio), (900, 360, 1.0))

    def test_no_devices(self):
        v, t, _ = self.trial(Gateway(devs=()), baseline(devs=()))
        self.assertEqual((v.action, t), ("pass", J.MIN_TRIAL_S))

    def test_device_already_dead_does_not_block(self):
        def link(d, t):
            return "ok" if d == "em-01" else "retry"
        self.assertEqual(self.trial(Gateway(link=link), baseline(link))[0].action, "pass")

    # ------------------------------------------------------------ 瑞科实测的四种链路，都不许误回滚
    def test_lossy_links_never_roll_back(self):
        for p_base, p_trial in ((1.0, 1.0), (0.98, 0.83), (0.83, 0.69), (0.98, 0.46), (0.46, 0.46)):
            for seed in range(5):
                rnd = random.Random(seed)

                def lossy(p):
                    return lambda d, t: "ok" if t % 1200 > 215 and rnd.random() < p else "retry"     # 每 20 分钟还断 215 秒
                v, _, _ = self.trial(Gateway(link=lossy(p_trial)), baseline(lossy(p_base)))
                self.assertEqual(v.action, "pass", (p_base, p_trial, seed, v))

    # ------------------------------------------------------------ A 起不来
    def test_a2_never_starts(self):
        g = Gateway(OLD)                                                # 一直只有旧槽位的健康文件
        self.rolled("A2", g, baseline(), 2 * J.START_S)
        self.assertEqual(self.restarts, 1)
        g = Gateway()
        g.gone = True
        self.rolled("A2", g, baseline(), 2 * J.START_S)

    def test_a2_restart_helps(self):
        def hook(g, t):
            g.gone = t < 120
        v, _, _ = self.trial(Gateway(), baseline(), hook)
        self.assertEqual(v.action, "pass")

    def test_slow_start_after_reboot(self):
        """试运行到一半断电，开机后采集程序迟迟没起来：和刚切换时一样先重启一次，不直接回滚。"""
        def hook(g, t):
            if t == 300:
                g.boot, g.t = "b2", g.t
                g.start()
            g.gone = 300 <= t < up
        up = 300 + J.STALE_S + 30
        v, _, _ = self.trial(Gateway(), baseline(), hook)
        self.assertEqual((v.action, self.restarts), ("pass", 1))
        up = 9999
        self.rolled("A2", Gateway(), baseline(), 300 + 2 * J.START_S, hook=hook)

    def test_a3_hangs(self):
        def hook(g, t):
            g.frozen = t >= 300
        self.rolled("A3", Gateway(), baseline(), 300 + J.STALE_S + 10, hook=hook)

    def test_a4_restarts(self):
        def hook(g, t):
            if t and t % 180 == 0:
                g.start()
        self.rolled("A4", Gateway(), baseline(), 600, hook=hook)

    def test_reboots_do_not_count(self):
        def hook(g, t):
            if t and t % 200 == 0 and t < 1000:
                g.boot, g.t = f"b{t}", g.t          # 机器重启：进程换了，计数清零，时长续上
                g.start()
        v, t, tr = self.trial(Gateway(), baseline(), hook)
        self.assertEqual((v.action, t, tr.m["restarts"]), ("pass", J.MIN_TRIAL_S, 0))

    # ------------------------------------------------------------ B 采不到数
    def test_b1_stops_polling(self):
        self.rolled("B1", Gateway(link=lambda d, t: "ok" if t < 1200 else "none"), baseline(), 200 + J.IDLE_S + 10)
        self.rolled("B1", Gateway(devs=()), baseline(), J.IDLE_S + 10)                   # 新程序一台设备都没认出来

    def test_b1_waits_three_slow_periods(self):
        self.assertEqual(self.trial(Gateway(period=170), baseline(period=170, s=3600))[0].action, "pass")

    def test_dead_link_is_not_b1(self):
        """链路全断：请求照发，不是「采集停了」；15 分钟一台都不通才回滚，还要对照。"""
        v, t, _ = self.rolled("B5", Gateway(link=lambda d, t: "retry"), baseline(), J.MIN_GAP_S + 10, control="B5")
        self.assertGreaterEqual(t, J.MIN_GAP_S)

    def test_b2(self):
        for k in ("exc", "bad"):
            with self.subTest(k):
                g = Gateway()
                setattr(g, k, 3)
                self.rolled("B2", g, baseline(), 10)

    def test_b2_same_before(self):
        base = baseline()
        base.d["bus"]["bus-1"]["bad_config"] = base.d["sums"]["bus_exc"] = 1
        g = Gateway()
        g.exc = g.bad = 50
        self.assertEqual(self.trial(g, base)[0].action, "pass")

    def test_b3_port_gone(self):
        self.rolled("B3", Gateway(link=lambda d, t: "other"), baseline(), J.OTHER_S + 10, control="B3")
        # 中间有一次超时，说明口子是开着的：不算
        v, _, _ = self.trial(Gateway(link=lambda d, t: "retry" if t % 100 == 0 else "other"), baseline(), max_s=800)
        self.assertEqual(v.action, "wait")

    def test_b4_rejected(self):
        g = Gateway()
        g.rejected = 1
        self.rolled("B4", g, baseline(), 10)

    def test_b5_one_device(self):
        v, _, _ = self.rolled("B5", Gateway(link=lambda d, t: "ok" if d == "em-01" else "retry"), baseline(), J.MIN_GAP_S + 10, control="B5")
        self.assertEqual((v.control["key"], v.control["window"]), ("em-02", J.MIN_GAP_S))
        self.assertIn("data", self.waits)

    def test_b5_device_missing_from_new_program(self):
        self.rolled("B5", Gateway(devs=("em-01",)), baseline(), J.MIN_GAP_S + 10, control="B5")

    def test_b5_limit_follows_baseline(self):
        b = baseline(lambda d, t: "ok" if t % 450 < 10 else "retry", s=1800)
        self.assertTrue(1700 <= Trial(b, True, NEW, 7).limit("em-01") <= 1900)
        b.d["dev"]["em-01"]["gap_s"] = 5000
        self.assertEqual(Trial(b, True, NEW, 7).limit("em-01"), J.MAX_TRIAL_S)

    def test_b6_collapsed(self):
        def link(d, t):
            return "ok" if t % 50 == 0 else "retry"                                       # 10%
        v, t, _ = self.rolled("B6", Gateway(link=link), baseline(), J.MAX_TRIAL_S + 10, control="B6")
        self.assertGreaterEqual(t, J.MAX_TRIAL_S)
        self.assertEqual(self.trial(Gateway(link=link), baseline(link))[0].action, "pass")       # 本来就这样

    def test_b6_collapsed_with_backoff(self):
        """设备连着失败，采集程序会降到 30 秒一读：成功率越差请求越少，不能因为请求少就放行。"""
        devs = ("em-01", "em-02", "em-03")
        for period, devs in ((30, devs), (30, devs[:1])):
            g = Gateway(devs=devs, period=period, link=lambda d, t: "ok" if t % 300 == 0 else "retry")
            self.rolled("B6", g, baseline(devs=devs, period=1), J.MAX_TRIAL_S + 10, control="B6")

    def test_b1_one_of_two_buses_hangs(self):
        class Two(Gateway):
            hang = 9e9

            def health(self):
                h = super().health()
                n = int(min(self.t, self.hang) - self.started)
                h["poll"]["bus"]["bus-2"] = {"ok": n, "fail_retry": 0, "fail_other": 0, "bad_config": 0, "bus_exc": 0}
                return h
        base, g = Meter(), Two(OLD)
        while base["s"] < J.BASELINE_S:
            base.sample(g.run(), g.boot)
        self.assertEqual(self.trial(Two(), base)[0].action, "pass")
        g = Two()
        g.hang = g.t + 120
        v, _, _ = self.rolled("B1", g, base, 120 + J.IDLE_S + 10)
        self.assertIn("bus-2", v.reason)

    def test_b3_limit_follows_baseline(self):
        """串口服务器本来就每 15 分钟断 200 秒：升级后一样，不回滚；彻底打不开还是要回滚。"""
        def link(d, t):
            return "other" if t % 900 < 200 else "ok"
        base = baseline(link, s=1800)
        self.assertEqual(self.trial(Gateway(link=link, t=900.0), base)[0].action, "pass")
        v, _, _ = self.rolled("B3", Gateway(link=lambda d, t: "other"), base, 4 * 200 + 30, control="B3")
        self.assertGreaterEqual(v.control["window"], 4 * 200)

    def test_b3_waits_while_bus_is_down(self):
        base = baseline(lambda d, t: "other" if t % 900 < 200 else "ok", s=1800)
        g = Gateway(link=lambda d, t: "ok" if t < 1300 else "other")      # 好了 5 分钟，之后一直打不开
        v, t, _ = self.trial(g, base)
        self.assertEqual((v.action, v.reason[:2]), ("rollback", "B3"), t)
        g = Gateway(link=lambda d, t: "other" if 1300 <= t < 1700 else "ok")                 # 到期限之前恢复了
        v, t, _ = self.trial(g, base)
        self.assertEqual(v.action, "pass")
        self.assertGreater(t, 690)

    # ------------------------------------------------------------ C 连不上平台
    def test_c1_does_not_count_time_updater_was_down(self):
        g, base = Gateway(), baseline()
        g.net = False
        tr = Trial(base, True, NEW, 7)
        for _ in range(30):
            self.assertEqual(tr.step(g.run(), 10, g.boot, 5, False).action, "wait")
        self.assertEqual(tr.step(g.run(360), 10, g.boot, 5, True).action, "wait")                # 升级器停了 6 分钟，回来第一次探测刚好通

    def test_c1_new_program_cannot_connect(self):
        g = Gateway()
        g.net = False
        _, t, tr = self.rolled("C1", g, baseline(), J.REACH_S + 10, control="C1")
        self.assertTrue(tr.want_probe())

    def test_c2_platform_down_waits_then_passes(self):
        up_at = 3 * 3600

        def hook(g, t):
            if g.net != (t >= up_at + 50):                                                # 平台恢复后 50 秒才重连上
                g.net, g.up_since = t >= up_at + 50, g.t
        g = Gateway()
        t0 = g.t
        v, t, _ = self.trial(g, baseline(), hook, probe=lambda g: g.t - t0 >= up_at)
        self.assertEqual((v.action, up_at < t < up_at + 120), ("pass", True), (v, t))
        self.assertIn("network", self.waits)

    def test_c3_cannot_relay(self):
        g = Gateway()
        g.relay = False
        self.rolled("C3", g, baseline(), J.MAX_TRIAL_S + 10)
        self.assertIn("relay", self.waits)
        v, _, _ = self.trial(g, baseline(), probe=lambda g: False)
        self.assertEqual(v.action, "wait")

    def test_c4_no_ack_waits(self):
        g = Gateway()
        g.ack = False
        v, _, _ = self.trial(g, baseline())
        self.assertEqual((v.action, v.waiting), ("wait", "ack"))

    def test_local_broker(self):
        g = Gateway()
        g.push = False
        self.rolled("B7", g, baseline(), J.MAX_TRIAL_S + 10, control="B7")
        self.assertIn("push", self.waits)

    # ------------------------------------------------------------ 对照
    def control(self, spec, g, base=None):
        c, t0 = Control(base or baseline(), {"key": "", **spec}), g.t
        while (r := c.step(g.run(), 10, g.boot, OLD)) is None:
            c = Control(c.base, c.spec, json.loads(json.dumps(c.dump())))
        return r, g.t - t0

    def test_control(self):
        def dead(d, t):
            return "retry"
        b5 = {"code": "B5", "key": "em-02", "window": 900}
        self.assertEqual(self.control(b5, Gateway(OLD)), ("recovered", 10))
        self.assertEqual(self.control(b5, Gateway(OLD, link=dead)), ("not_recovered", 900))
        self.assertEqual(self.control({"code": "B3", "key": "bus-1", "window": 180}, Gateway(OLD, link=dead))[0], "not_recovered")
        b6 = {"code": "B6", "window": 2700}
        self.assertEqual(self.control(b6, Gateway(OLD)), ("recovered", 2700))
        self.assertEqual(self.control(b6, Gateway(OLD, link=lambda d, t: "ok" if t % 10 else "retry"))[0], "not_recovered")
        g = Gateway(OLD)
        g.net = g.push = False
        self.assertEqual(self.control({"code": "C1", "window": 300}, g)[0], "not_recovered")
        self.assertEqual(self.control({"code": "B7", "window": 600}, g)[0], "not_recovered")
        g = Gateway(NEW)                                                # 旧程序的健康文件一直不来：不会永远等
        self.assertEqual(self.control(b5, g), ("not_recovered", 900 + J.CONTROL_GRACE_S))

    # ------------------------------------------------------------ 读文件
    def test_read_health(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "h"
            self.assertIsNone(J.read_health(p))
            for bad in ("", "{", "[]", "{}", '{"pid": true, "mono": 1, "started_mono": 1}', '{"pid": 1, "mono": "x", "started_mono": 1}'):
                p.write_text(bad)
                self.assertIsNone(J.read_health(p), bad)
            p.write_text('{"pid": 1, "mono": 2, "started_mono": 1, "poll": 3, "mqtt": []}')       # 缺段、段不对：当作 0
            m = Meter(from_start=True)
            self.assertEqual(m.sample(J.read_health(p)), 1)
            self.assertEqual(m.stats()["attempts"], 0)


if __name__ == "__main__":
    unittest.main()
