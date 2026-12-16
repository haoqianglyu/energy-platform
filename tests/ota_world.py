"""升级器主流程测试共用的一台假网关：假的时钟、systemctl、平台和采集程序，真的签名、磁盘和槽位。"""
import hashlib
import io
import json
import logging
import os
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

from newco import configd
from newco.ota import package
from newco.ota.slots import Slots
from newco.ota.state import Layout, load_state
from newco.ota.env import Conf
from newco.ota.updater import Flow
from ota_fixtures import info, make_pkg, tree, with_list
from test_ota_judge import Gateway

PLAT, KEY = configd.Signer.generate(), configd.Signer.generate()
GW = "gw-lab-01"


def seal(payload, signer):
    text = configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


class Killed(Exception):
    """断电 / 被杀。"""


class Quick(Flow):
    """切换之后立刻确认：前半段的测试用，不依赖判定。"""

    def trial(self):
        self.slots.commit()
        self.publish()
        return "idle"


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
        self.ota, self.kill_at, self.kill_n, self.seen_n = False, None, 1, 0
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
        self.sent, self.retained = seq, text
        (self.runs / "ota-cmd.json").write_text(text)

    def sha(self):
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
            self.kill_n -= 1
            if self.kill_n:
                return
            self.kill_at = None
            raise Killed(step)

    def status(self):
        try:
            return json.loads((self.lay.var / "status.json").read_text())
        except OSError:
            return None

    def once(self):
        """起一次升级器，跑到它退出。"""
        u = self.updater(Slots(self.lay, self.keys, self.fault, sync=lambda: None), self.conf, self.runs, selftest=lambda s: self.selftest(s), probe=lambda: self.net,
                    check_self=lambda t: self.check_self(t), enabled=lambda: self.conf.enabled, sysctl=self.systemctl, opener=lambda: mock.Mock(open=self.open), own_root=self.lay.slot(self.lay.cur()),
                    clock=lambda: self.t, sleep=self.sleep, boot="b1", free=lambda p: self.free, machine=("aarch64", "3.13", "2.41"))
        u.run()

    def go(self):
        self.ota = True
        while self.ota:
            self.ota = False
            try:
                self.once()
            except Killed:                 # 断电：/run 清空；采集程序重新连上后，平台的保留消息又来一遍
                self.ota = True
                (self.runs / "ota-cmd.json").unlink(missing_ok=True)
                self.sleep(30)
                if self.conf.enabled:
                    (self.runs / "ota-cmd.json").write_text(self.retained)
        return self.status()


class WorldTest(unittest.TestCase):
    updater = Quick

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp, self.n = Path(d.name), 0
        p = mock.patch.object(package, "compile_pyc")
        p.start()
        self.addCleanup(p.stop)
        logs = self.enterContext(self.assertLogs("ota"))     # 失败路径的日志不刷屏
        logging.getLogger("ota").info("-")
        self.logs = logs
        self.w = self.world()

    def world(self):
        self.n += 1
        w = World(self.tmp / str(self.n))
        w.updater = self.updater
        return w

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

    def power_loss(self):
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
