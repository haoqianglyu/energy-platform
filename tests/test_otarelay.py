"""采集程序替升级器传话：转指令、发状态、试运行期间先不收配置包、--selftest（网关远程升级 G7）。"""
import contextlib
import io
import json
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from newco import buffer, gateway, gwconfig, otarelay
from newco.buffer import Buffer
from newco.ota.state import Layout

CMD = json.dumps({"kid": "k", "sig": "s", "payload": json.dumps({"seq": 7})}).encode()


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.lay = Layout(self.d / "opt", self.d / "var")
        self.lay.var.mkdir()
        (self.lay.var / "base").write_text("1\n")
        self.run = self.d / "run"
        self.run.mkdir()
        self.sent, self.ok, self.up = [], True, threading.Event()
        self.up.set()

    def relay(self, enabled=True):
        def send(tail, raw):
            self.sent.append((tail, json.loads(raw)["n"]))
            return self.ok
        return otarelay.Relay({"ota": {"enabled": enabled}}, send, self.up, self.lay, str(self.run))


class RelayTest(Base):
    def test_enabled_only_when_configured_and_installed(self):
        self.assertTrue(self.relay().enabled)
        for v in (False, "yes", None, 1):
            self.assertFalse(self.relay(v).enabled)
        self.run.rmdir()
        self.assertFalse(self.relay().enabled)
        self.run.mkdir()
        (self.lay.var / "base").unlink()
        self.assertFalse(self.relay().enabled)

    def test_command_written_as_is(self):
        r = self.relay()
        r.on_command(b"")                                       # 保留消息清空
        with self.assertLogs("otarelay", "WARNING"):
            r.on_command(b"x" * (16 * 1024 + 1))
        self.assertEqual((os.listdir(self.run), r.health()["cmd_seq"]), ([], None))
        r.on_command(CMD)
        self.assertEqual(os.listdir(self.run), ["ota-cmd.json"])
        self.assertEqual((self.run / "ota-cmd.json").read_bytes(), CMD)
        self.assertEqual(r.health()["cmd_seq"], 7)
        self.assertLessEqual(r.health()["cmd_mono"], time.monotonic())
        for junk in (b"junk", b"[]", b'{"payload": "{}"}', b'{"payload": "{\\"seq\\": \\"x\\"}"}', b"\xff"):      # 照转，验不验得过是升级器的事
            r.on_command(junk)
            self.assertEqual(((self.run / "ota-cmd.json").read_bytes(), r.health()["cmd_seq"]), (junk, None))
        self.run.joinpath("ota-cmd.json").unlink()
        self.run.rmdir()
        with self.assertLogs("otarelay", "ERROR"):
            r.on_command(CMD)

    def put(self, n):
        tmp = self.lay.var / "s"
        tmp.write_text(json.dumps({"n": n}))
        os.utime(tmp, ns=(n, n))
        tmp.rename(self.lay.var / "status.json")

    def test_latest_status_until_acknowledged(self):
        r = self.relay()
        r.step()                                                # 还没有状态
        self.put(1)
        r.step()
        r.step()
        self.assertEqual((self.sent, r.health()["pub_n"]), ([("ota/ack", 1)], 1))
        self.put(2)
        self.ok = False
        r.step()
        self.assertEqual(r.health()["pub_n"], 1)                # 没收到确认不算送到
        self.put(3)                                             # 中间那份不补发，只要最新的
        self.ok = True
        r.step()
        self.assertEqual((self.sent[1:], r.health()["pub_n"]), ([("ota/ack", 2), ("ota/ack", 3)], 3))
        self.up.clear()
        self.put(4)
        r.step()
        self.assertEqual(len(self.sent), 3)                     # 断着就等
        self.up.set()
        r.step()
        r.again = True                                          # 重新连上：同一份再发一次
        r.step()
        self.assertEqual(self.sent[3:], [("ota/ack", 4), ("ota/ack", 4)])
        self.put(5)
        (self.lay.var / "status.json").write_text("{")
        r.step()
        self.assertEqual(len(self.sent), 5)

    def test_loop_survives(self):
        r, stop, n = self.relay(), threading.Event(), []

        def step():
            n.append(1)
            if len(n) > 2:
                stop.set()
            raise RuntimeError("x")
        with mock.patch.object(otarelay, "PERIOD_S", 0.01), mock.patch.object(r, "step", step), self.assertLogs("otarelay", "ERROR"):
            r.loop(stop)
        self.assertEqual(len(n), 3)

    def test_status_section(self):
        for s, v in (("a", "0.4.0"), ("b", "0.4.1")):
            (self.lay.slot(s) / "META").mkdir(parents=True)
            (self.lay.slot(s) / "bin").mkdir()
            (self.lay.slot(s) / "bin/gateway").touch()
            (self.lay.slot(s) / "META/package.json").write_text(json.dumps({"version": v}))
            (self.lay.slot(s) / ".complete").touch()
        with mock.patch.dict(os.environ, {"NEWCO_SLOT_ROOT": str(self.lay.slot("b"))}):
            s = self.relay().status_section()
            self.assertEqual((s["base"], s["slot"], s["prev"], s["floor"]), (1, "b", "0.4.0", None))
            (self.lay.slot("a") / ".complete").unlink()         # 作废的槽位退不回去
            self.lay.trust.write_text('{"floor": "0.4.0"}')
            s = self.relay().status_section()
            self.assertEqual((s["prev"], s["floor"]), (None, "0.4.0"))
        self.assertIsNone(self.relay().status_section()["prev"])


class UplinkTest(Base):
    def uplink(self, enabled):
        cfg = gateway.deep_merge(gateway.DEFAULTS, {"gateway_id": "gw-lab-01", "site": "st-lab-01", "site_config": "config/site-lab.yaml",
                                                    "ota": {"enabled": enabled}})
        site = gateway.build_site(cfg)
        buf = Buffer(str(self.d / f"b{enabled}.db"), "gw-lab-01")
        self.addCleanup(buf.close)
        with mock.patch.object(otarelay, "Layout", lambda: self.lay), mock.patch.dict(os.environ, {"NEWCO_RUN_DIR": str(self.run)}):
            return gateway.Uplink(cfg, site, buf, SimpleNamespace(synced=lambda: True), client=mock.Mock())

    def connect(self, up):
        c = mock.Mock()
        up._on_connect(c, None, None, 0)
        return [a.args[0] for a in c.subscribe.call_args_list], json.loads(c.publish.call_args.args[1])

    def test_off_changes_nothing(self):
        up = self.uplink(False)
        topics, st = self.connect(up)
        self.assertEqual(topics, [f"{up.prefix}/ack"])
        self.assertEqual({"caps", "ota"} & set(st), set())
        up._on_message(None, None, SimpleNamespace(topic=f"{up.prefix}/ota", retain=True, payload=CMD))
        self.assertEqual(os.listdir(self.run), [])

    def test_on(self):
        up = self.uplink(True)
        topics, st = self.connect(up)
        self.assertEqual(topics, [f"{up.prefix}/ack", f"{up.prefix}/ota"])
        self.assertEqual((st["caps"], st["ota"]["base"]), (["ota.v1"], 1))
        self.assertTrue(up.ota.again)
        up._on_message(None, None, SimpleNamespace(topic=f"{up.prefix}/ota", retain=True, payload=CMD))
        self.assertEqual(os.listdir(self.run), ["ota-cmd.json"])
        up.gc = SimpleNamespace(status_extra=lambda: {"cfg_seq": 1, "caps": ["config.v1"]})
        self.assertEqual(up.status_extra(), {"cfg_seq": 1, "caps": ["config.v1", "ota.v1"]})
        up.cli.publish.return_value = SimpleNamespace(rc=0, wait_for_publish=lambda t: None, is_published=lambda: True)
        (self.lay.var / "status.json").write_text('{"n": 3}')
        up.ota.step()
        self.assertEqual(up.cli.publish.call_args.args, (f"{up.prefix}/ota/ack", b'{"n": 3}'))
        snap = gateway.health_snapshot(gateway.GatewayCore(up.site, up.buf, up.ts), up, up.buf, [], [], 1.0, None, True)
        self.assertEqual((snap["ota"]["cmd_seq"], snap["ota"]["pub_n"]), (7, 3))


class HoldTest(unittest.TestCase):
    def test_config_waits_for_trial(self):
        rt, seen, stop, held = gwconfig.Runtime.__new__(gwconfig.Runtime), [], threading.Event(), [True, True, False]

        class Ap:
            state = {}
            tick = staticmethod(lambda: ([], False))

            @staticmethod
            def handle(m):
                seen.append((m, len(held)))
                stop.set()
                return [], False
        rt.ap, rt.inbox, rt.bus_lock, rt.handling = Ap(), queue.Queue(), None, False
        rt.hold = lambda: held.pop(0)
        rt.inbox.put(b"pkg")
        rt.loop(stop, threading.Event(), None, None)
        self.assertEqual(seen, [(b"pkg", 0)])                   # 放行之后才处理，包没丢


    def test_newest_package_survives_overflow(self):
        rt = gwconfig.Runtime.__new__(gwconfig.Runtime)
        rt.inbox = queue.Queue(4)
        with self.assertLogs("gwconfig", "WARNING"):
            for m in (b"5", b"5", b"5", b"5", b"6"):
                rt.submit(m)
        self.assertEqual([rt.inbox.get_nowait() for _ in range(4)], [b"5", b"5", b"5", b"6"])


class WiringTest(Base):
    def test_in_trial(self):
        r = self.relay()
        self.assertFalse(r.in_trial())
        self.lay.trial.mkdir()
        self.assertTrue(r.in_trial())

    def test_run_connects_relay_and_hold(self):
        for enabled in (True, False):
            with self.subTest(enabled):
                started, holds = threading.Event(), []
                ota = SimpleNamespace(enabled=enabled, loop=lambda stop: started.set(), in_trial=object())
                gc = SimpleNamespace(site=None, watch=None)

                def loop(stop, *a):
                    try:
                        holds.append(gc.hold)
                        started.wait(5 if enabled else 0.2)
                    finally:
                        stop.set()
                gc.loop = loop
                cfg = gateway.deep_merge(gateway.DEFAULTS, {"gateway_id": "gw-lab-01", "site": "st-lab-01", "config_source": "cloud", "tenant": "t",
                                                            "buffer": {"path": str(self.d / "r.db")}, "local_broker": {"password_file": str(self.d / "none")}})
                with (mock.patch.object(gateway.gwconfig, "Runtime", lambda *a: gc), mock.patch.object(gateway, "Uplink", lambda *a, **k: mock.Mock(ota=ota)),
                      mock.patch.object(gateway.gwhealth, "HealthFile"), mock.patch.object(gateway.signal, "signal"), self.assertLogs()):
                    gateway.run(cfg)
                self.assertEqual((started.is_set(), holds), (enabled, [ota.in_trial]))


class SelftestTest(Base):
    def cfg(self, **kw):
        c = {"gateway_id": "gw-lab-01", "site_config": "config/site-lab.yaml", "driver": "rtu", "buffer": {"path": str(self.d / "b.db")}, **kw}
        (self.d / "c.yaml").write_text(json.dumps(c))
        return str(self.d / "c.yaml")

    def selftest(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return gateway.main(["--selftest", self.cfg(**kw)])

    def test_ok_and_readonly(self):
        Buffer(str(self.d / "b.db"), "gw-lab-01").close()
        before = (self.d / "b.db").read_bytes()
        r = subprocess.run([sys.executable, "-m", "newco.gateway", "--selftest", self.cfg()], capture_output=True, text=True)
        self.assertEqual((r.returncode, (self.d / "b.db").read_bytes()), (0, before), r.stderr)
        (self.d / "b.db").unlink()
        self.assertEqual(self.selftest(), 0)                    # 还没有缓存库
        self.assertFalse((self.d / "b.db").exists())

    def test_refuses(self):
        with self.assertRaises(Exception):
            self.selftest(site_config="/none.yaml")
        Buffer(str(self.d / "b.db"), "gw-lab-01").close()
        db = sqlite3.connect(self.d / "b.db")
        db.execute("UPDATE meta SET v = '9' WHERE k = 'format'")
        db.commit()
        db.close()
        with self.assertRaisesRegex(SystemExit, "格式 9"):
            self.selftest()
        self.assertEqual(buffer.READS, (1,))

    def test_refuses_buffer_of_another_gateway(self):
        Buffer(str(self.d / "b.db"), "gw-old").close()          # 换了网关编号，缓存库还是原来的：启动时不认，要在切换前说
        with self.assertRaisesRegex(SystemExit, "gw-old.*gw-lab-01.*改名"):
            self.selftest()

    def test_cloud_config(self):
        cloud = {"config_source": "cloud", "tenant": "t", "site": "s", "cloud": {"dir": str(self.d / "cfg"), "public_key_file": str(self.d / "pub")}}
        self.assertEqual(self.selftest(**cloud), 0)             # 还没下发过配置
        (self.d / "cfg").mkdir()
        os.symlink("3.json", self.d / "cfg/current")
        with self.assertRaisesRegex(SystemExit, "云端配置"):
            self.selftest(**cloud)


if __name__ == "__main__":
    unittest.main()
