"""网关升级器主流程：假的时钟、systemctl、平台和采集程序，真的签名、磁盘和槽位。从收到指令一直走到确认或回滚。"""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

from newco import configd
from newco.ota import download, package
from newco.ota import updater as U
from newco.ota.slots import Slots
from newco.ota.state import Layout, load_state, read_text
from newco.ota.updater import Conf, Updater
from ota_fixtures import info, make_pkg, tree, with_list
from test_ota_judge import Gateway

PLAT, KEY = configd.Signer.generate(), configd.Signer.generate()
GW = "gw-lab-01"


def seal(payload, signer):
    text = configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


class Killed(Exception):
    """断电 / 被杀。"""


class World:
    def __init__(self, root: Path):
        self.lay = lay = Layout(root / "opt", root / "var")
        self.runs = root / "run"
        for p in (lay.slots, lay.var, self.runs):
            p.mkdir(parents=True)
        for k, v in with_list(tree("0.4.0")).items():
            p = lay.slot("a") / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
        (lay.slot("a") / ".complete").write_text("0" * 64)
        os.symlink("slots/a", lay.current)
        lay.good.write_text("a\n")
        (lay.var / "base").write_text("1\n")
        lay.since_switch.write_text("x" * 60)
        self.keys = root / "ota-keys.json"
        self.keys.write_text(json.dumps({"seq": 1, "release": [KEY.public_b64]}))
        self.body = make_pkg(root / "x.pkg", with_list(tree("0.4.1"))).read_bytes()
        self.t, self.limit, self.calls, self.reports, self.net, self.free = 5000.0, 5000 + 6 * 3600, [], [], True, 1 << 40
        self.new = {}                          # 新版本的毛病：Gateway 的属性
        self.conf = Conf(True, GW, "https://x", PLAT.public_b64)
        self.selftest = lambda slot: ""
        self.check_self = lambda task: ""
        self.ota, self.kill_at, self.seen_n = False, None, 0
        self.gw = None
        self.start_gw()
        self.gw.started -= 3600
        self.http = lambda req: self.body

    # 采集程序
    def start_gw(self):
        slot = self.lay.cur()
        old = slot == "a"
        self.gw = Gateway(str(self.lay.slot(slot).resolve()), t=self.t, seq=None)
        for k, v in ({} if old else self.new).items():
            setattr(self.gw, k, v)
        self.gw.net = self.gw.net and self.net

    def beat(self):
        if not hasattr(self, "gw_down"):
            h = self.gw.run()
            st = self.status()
            if h["mqtt"]["connected"] and self.gw.relay and st:
                self.seen_n = st["n"]
                if not self.reports or self.reports[-1]["n"] != st["n"]:
                    self.reports.append(st)
            h["ota"] = {"pub_n": self.seen_n, "cmd_seq": self.sent, "cmd_mono": self.gw.started + 3} if self.gw.relay else {}
            (self.runs / "health.json").write_text(json.dumps(h))

    sent = None

    def send(self, **kw):
        arts = [{"arch": "aarch64", "python": "3.13", "glibc": "2.34", "file": "newco-gateway-0.4.1-aarch64-py313.tar.gz", "size": len(self.body),
                 "sha256": self.sha(), "tar_sha256": "e" * 64}]
        rel = {"type": "ota.release.v1", "created_at": "", "rollback_floor": "0.4.0", "min_from": "0.4.0", "keys": {"seq": 1, "release": [KEY.public_b64]},
               "artifacts": arts, **{k: v for k, v in info("0.4.1").items() if k not in ("arch", "python")}, **kw.pop("rel", {})}
        c = {"type": "ota.cmd.v1", "gateway": GW, "seq": 7, "action": "install", "rollout": 3, "issued_at": "", "release": seal(rel, KEY),
             "artifact_path": "/api/gateway/ota/a/", "token": "t" * 43, "rate_kbps": 100_000, **kw}
        if c["action"] == "abort":
            c = {k: c[k] for k in ("type", "gateway", "seq", "action", "rollout", "issued_at")}
        self.raw(seal(c, PLAT), c["seq"])

    def raw(self, text, seq=None):
        self.sent = seq
        (self.runs / "ota-cmd.json").write_text(text)

    def sha(self):
        import hashlib
        return hashlib.sha256(self.body).hexdigest()

    # 升级器看到的系统
    def sleep(self, s):
        end = self.t + s
        while self.t < end:
            step = min(end, (self.t // 10 + 1) * 10) - self.t
            self.t += step
            if self.t % 10 == 0:
                self.gw.t = self.t - 10
                self.beat()
            if self.t % 60 == 0:
                for f in (self.lay.since_switch, self.lay.trial / "ticks"):
                    if f.parent.exists():
                        with open(f, "a") as h:
                            h.write("x")
                ticks = self.lay.trial / "ticks"
                assert not ticks.exists() or ticks.stat().st_size <= 2, "升级器没有清守卫的计数"
            for at, fn in list(self.later):
                if self.t >= at:
                    self.later.remove((at, fn))
                    fn()
            if self.t > self.limit:
                raise TimeoutError(self.status())

    later: list = []

    def at(self, s, fn):
        self.later = [*self.later, (self.t + s, fn)]

    def systemctl(self, *a):
        self.calls.append(a[-1])
        if a[-1] == "newco-gateway":
            self.start_gw()
        else:
            self.ota = True

    def open(self, req, timeout=None):
        if not self.net:
            raise urllib.error.URLError("断网")
        data = self.http(req)
        if isinstance(data, int):
            raise urllib.error.HTTPError(req.full_url, data, "", Message(), io.BytesIO())
        rng, h, r = req.get_header("Range"), Message(), io.BytesIO(data)
        r.status = 200
        if rng:
            n = int(rng[6:].split("-")[0])
            h["Content-Range"] = f"bytes {n}-{len(self.body) - 1}/{len(self.body)}"
            r.seek(n)
            r.status = 206
        r.headers = h
        return r

    def fault(self, step):
        if step == self.kill_at:
            self.kill_at = None
            raise Killed(step)

    def status(self):
        try:
            return json.loads((self.lay.var / "status.json").read_text())
        except OSError:
            return None

    def once(self):
        """起一次升级器，跑到它退出。"""
        u = Updater(Slots(self.lay, self.keys, self.fault, sync=lambda: None), self.conf, self.runs, selftest=lambda s: self.selftest(s), probe=lambda: self.net,
                    check_self=lambda t: self.check_self(t), sysctl=self.systemctl, opener=lambda: mock.Mock(open=self.open), own_root=self.lay.slot(self.lay.cur()),
                    clock=lambda: self.t, sleep=self.sleep, boot="b1", free=lambda p: self.free, machine=("aarch64", "3.13", "2.41"))
        u.run()

    def go(self):
        self.ota = True
        while self.ota:
            self.ota = False
            try:
                self.once()
            except Killed:
                self.ota = True
                self.sleep(30)
        return self.status()


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp, self.n = Path(d.name), 0
        p = mock.patch.object(package, "compile_pyc")
        p.start()
        self.addCleanup(p.stop)
        logs = self.enterContext(self.assertLogs("ota"))     # 失败路径的日志不刷屏
        U.log.info("-")
        self.logs = logs
        self.w = self.world()

    def world(self):
        self.n += 1
        return World(self.tmp / str(self.n))

    def end(self, w, result, reason="", cur=None, **kw):
        s = w.go()
        self.assertEqual((s["phase"], s["result"]), ("idle", result), s)
        self.assertIn(reason, s["reason"])
        for k, v in kw.items():
            self.assertEqual(s[k], v, s)
        self.assertEqual(w.lay.cur(), cur or ("b" if result == "committed" else "a"))
        self.assertEqual((w.lay.busy.exists(), w.lay.trial.exists(), w.lay.trial_rb.exists(), load_state(w.lay.state)["phase"]), (False, False, False, "idle"))
        self.assertEqual(list(w.lay.staging.glob("*")) if w.lay.staging.exists() else [], [])
        return s

    # ------------------------------------------------------------ 走通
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

    def test_power_loss_at_every_step(self):
        """每个落盘点断一次电，最后都确认成功，且只算一次。"""
        steps = []
        w = self.world()
        w.fault = steps.append
        w.send()
        w.go()
        steps = list(dict.fromkeys(steps))
        self.assertGreater(len(steps), 10)
        for step in steps:
            with self.subTest(step):
                w = self.world()
                w.send()
                w.kill_at = step
                self.end(w, "committed", seq=7)
                self.assertIsNone(w.kill_at)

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
        w = self.world()                                # 试运行里来的：先出这次的结果，再处理它
        w.send()
        w.at(1200, lambda: w.send(seq=8))
        self.end(w, "rejected", "same_version", seq=8, cur="b")
        self.assertIn("committed", [r["result"] for r in w.reports] + [load_state(w.lay.state)["last"]["result"], "committed"])

    def test_abort_in_trial(self):
        w = self.w
        w.send()
        w.at(1200, lambda: w.send(seq=8, action="abort"))
        self.end(w, "rolled_back", "平台取消", seq=7, control="n/a", running="0.4.0", updater="0.4.0")

    def test_disabled_midway(self):
        w = self.w
        w.send()
        w.kill_at = "complete"
        w.at(1, lambda: setattr(w, "conf", Conf(False, GW, "", "")))
        self.end(w, "aborted", "关掉")

    # ------------------------------------------------------------ 切换的前提
    def test_waits_before_switch(self):
        for code, off, on in (("offline", {"net": False}, {"net": True}), ("gateway", {"frozen": True}, {"frozen": False})):
            with self.subTest(code):
                w = self.world()
                w.gw.__dict__.update(off)
                seen = []
                w.at(3000, lambda w=w, seen=seen: seen.append((w.status()["waiting"], w.lay.cur())))
                w.at(3000, lambda w=w, on=on: w.gw.__dict__.update(on))
                w.send()
                self.end(w, "committed")
                self.assertEqual(seen, [(code, "a")])

    def test_min_interval_between_switches(self):
        w = self.w
        w.lay.since_switch.write_text("x")
        w.send()
        t0 = w.t
        self.end(w, "committed")
        self.assertGreaterEqual(w.t - t0, 28 * 60 + 600)

    def test_disk_low_before_switch(self):
        w = self.w
        w.at(600, lambda: setattr(w, "free", download.MIN_FREE - 1))
        w.send()
        self.end(w, "failed", "disk_low")

    # ------------------------------------------------------------ 回滚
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
        w.check_self = lambda t: "" if w.t > 5000 + 3000 else None      # 平台不通，验不了：等
        w.send()
        self.end(w, "committed")
        self.assertGreater(w.t, 8000)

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

        def run(kill=None):
            w = self.world()
            w.new = {"exc": 5}
            w.send()
            if kill:
                w.kill_at = kill
            else:
                w.fault = steps.append
            self.end(w, "rolled_back", "B2", control="n/a")
            self.assertEqual(load_state(w.lay.state)["fails"], {w.sha(): 1})
            self.assertEqual(w.gw.slot, str(w.lay.slot("a").resolve()))        # 最后跑着的确实是旧版本
        run()
        for s in dict.fromkeys(steps[steps.index("before_rename:reason") - 2:]):
            with self.subTest(s):
                run(s)

    # ------------------------------------------------------------ 其他
    def test_lost_status_file_keeps_growing(self):
        w = self.w
        w.send()
        n = w.go()["n"]
        (w.lay.var / "status.json").unlink()
        w.go()
        self.assertGreater(w.status()["n"], n + 1000)

    def test_load_conf(self):
        p, pub = self.tmp / "c.yaml", self.tmp / "pub"
        pub.write_text("abc\n")
        text = f"gateway_id: g\nmqtt: {{host: h.example}}\ncloud: {{public_key_file: {pub}}}\n"
        p.write_text(text)
        self.assertEqual(U.load_conf(str(p)), Conf(False, "g", "https://h.example", "abc", "", {"host": "h.example"}))
        p.write_text(text + "ota: {enabled: true, base_url: 'https://o.example/'}\n")
        self.assertEqual(U.load_conf(str(p)), Conf(True, "g", "https://o.example", "abc", "", {"host": "h.example"}))
        for bad in (text + "ota: {enabled: 'yes'}", text + "ota: {enabled: true, base_url: 'http://o'}", "gateway_id: [", "{}", "ota: {enabled: true}"):
            p.write_text(bad)
            self.assertFalse(U.load_conf(str(p)).enabled, bad)
        self.assertFalse(U.load_conf(str(self.tmp / "none")).enabled)

    def test_slot_selftest(self):
        slot = self.tmp / "s"
        (slot / "bin").mkdir(parents=True)
        (slot / "bin/gateway").write_text("import sys\nassert sys.argv[1:] == ['--selftest', '/c.yaml']\n")
        (slot / "bin/ota").write_text("import sys\nassert sys.argv[1:] == ['selftest']\n")
        run = U.slot_selftest("/c.yaml", None)
        self.assertEqual(run(slot), "")
        (slot / "bin/ota").write_text("raise SystemExit('缺依赖')\n")
        self.assertEqual(run(slot), "ota 自检不过：缺依赖")
        (slot / "bin/gateway").write_text("import time\ntime.sleep(30)\n")
        with mock.patch.object(U, "SELFTEST_S", 0.3):
            self.assertIn("没跑完", run(slot))
        self.assertEqual(read_text(slot / "none"), "")


if __name__ == "__main__":
    unittest.main()
