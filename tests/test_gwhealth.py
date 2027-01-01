"""采集程序的健康文件、缓存库格式版本、只读看状态（网关远程升级 G1）。"""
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

from newco import buffer, collector, gateway, gwconfig, gwhealth
from newco.buffer import Buffer
from newco.drivers import DriverError, LoraUg65Driver, PollDriver, Reading


def dev(i, interval=1.0):
    return SimpleNamespace(id=i, params={"dev_eui": f"EUI{i}"}, template=SimpleNamespace(polls=[], points={}, params={}, interval_s=interval))


class Scripted(PollDriver):
    """每台设备按脚本给结果：ok / lost（可重试）/ refused（不可重试）/ 其他异常。"""
    retries, retry_gap_s = 1, 0.0

    def __init__(self, plan):
        self.plan = plan

    def min_attempt_s(self, poll):
        return 0.0

    def read(self, d, poll, timeout_s=None):
        r = self.plan[d.id].pop(0)
        if isinstance(r, Exception):
            raise r
        if r != "ok":
            raise DriverError(r, retryable=r == "lost")
        return [Reading(d.id, "v", 1.0, "GOOD", "")]


def worker(devs, drv, bus="b1"):
    return collector.BusWorker(bus, drv, devs, queue.Queue(), 1.0, {}, sleep=lambda s: None)


class CountsTest(unittest.TestCase):
    def test_classified(self):
        w = worker([dev("a"), dev("b"), dev("c"), dev("d", 60.0)],
                   Scripted({"a": ["ok", "ok"], "b": ["lost", "lost", "lost", "ok"], "c": ["refused", "lost", "refused"], "d": ["ok"]}))
        w.poll_once(60)     # 四台都读；b 两次都丢、c 打不开
        w.poll_once(61)     # d 不到期；b 重试成功（只算一次）、c 先丢后打不开
        self.assertEqual(w.counts, {"attempts": 7, "ok": 4, "fail_retry": 1, "fail_other": 2, "bad_config": 0, "bus_exc": 0})
        self.assertEqual({k: v[:2] for k, v in w.dev_counts.items()}, {"a": [2, 2], "b": [2, 1], "c": [2, 0], "d": [1, 1]})
        self.assertIsNone(w.dev_counts["c"][2])
        bad = worker([dev("x")], None, "b2")
        bad.poll_once(1)
        s = gwhealth.poll_section([w, bad], 9, 1.0)
        self.assertEqual((s["devices"], s["max_interval_s"], s["ticks"], s["attempts"], s["bad_config"]), (5, 60.0, 9, 7, 1))
        self.assertEqual((s["bus"]["b1"]["fail_other"], s["bus"]["b2"]["bad_config"], s["dev"]["x"]), (2, 1, [0, 0, None]))
        self.assertTrue(s["last_attempt_mono"] and s["last_ok_mono"])
        self.assertEqual(gwhealth.poll_section([], 0, 1.0)["last_ok_mono"], None)

    def test_unexpected_exception_keeps_thread(self):
        w = worker([dev("a")], Scripted({"a": [TypeError("解码出错"), "ok"]}))
        results = collector.start_workers([w])
        with self.assertLogs("collector", "ERROR"):
            w.trigger(1)
            self.assertEqual(results.get(timeout=5)[2], [])
        w.trigger(2)
        self.assertEqual(len(results.get(timeout=5)[2]), 1)
        collector.stop_drivers([w], [])
        self.assertEqual((w.counts["attempts"], w.counts["bus_exc"], w.counts["ok"]), (2, 1, 1))

    def test_ticks(self):
        core, end = SimpleNamespace(ticks=0, stats={}), time.monotonic() + 5
        collector.poll_loop(core, [], queue.Queue(), queue.Queue(), [], 0.05, lambda: core.ticks >= 3 or time.monotonic() > end)
        self.assertEqual(core.ticks, 3)

    def test_push(self):
        self.assertEqual(gwhealth.push_section([]), {"devices": 0, "connected": None, "msgs": 0, "last_mono": None})
        d = LoraUg65Driver({}, [dev("l1")])
        d.handle(b"junk")
        self.assertEqual(gwhealth.push_section([d]), {"devices": 1, "connected": False, "msgs": 0, "last_mono": None})
        with mock.patch("newco.drivers.uplink_readings", return_value=([], None)):
            d.handle(b'{"devEUI": "EUIl1", "fCnt": 1}')
            d.handle(b'{"devEUI": "EUIl1", "fCnt": 1}')     # 重复的不算
        s = gwhealth.push_section([d])
        self.assertEqual(s["msgs"], 1)
        d.cli = mock.Mock(**{"is_connected.return_value": True})
        self.assertIs(gwhealth.push_section([d])["connected"], True)
        self.assertLessEqual(s["last_mono"], time.monotonic())


class Dir(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.db = str(self.d / "buffer.db")


class HealthFileTest(Dir):
    def test_whole_snapshot(self):
        cfg = gateway.deep_merge(gateway.DEFAULTS, {"gateway_id": "gw-lab-01", "site": "st-lab-01", "site_config": "config/site-lab.yaml"})
        site = gateway.build_site(cfg)
        buf = Buffer(self.db, "gw-lab-01")
        self.addCleanup(buf.close)
        ts = SimpleNamespace(synced=lambda: True)
        core = gateway.GatewayCore(site, buf, ts)
        up = gateway.Uplink(cfg, site, buf, ts, client=mock.Mock())
        snap = lambda: gateway.health_snapshot(core, up, buf, [worker([dev("a")], Scripted({}))], [], 1.0, None, True)   # noqa: E731
        self.assertEqual(snap()["mqtt"], {"connected": False, "connects": 0, "connected_mono": None, "acked": 0, "rejected": 0, "last_ack_mono": None})
        up._on_connect(mock.Mock(), None, None, 0)
        for _ in range(3):
            core.emit([Reading("a", "v", 1.0, "GOOD", "")], time.time_ns(), time.monotonic_ns())
        buf.seal(60_000, 60)
        sf = [r[0] for r in buf.due(1000, 10)]
        ack = lambda n, st: up._on_message(None, None, SimpleNamespace(   # noqa: E731
            topic="x", retain=False, payload=json.dumps({"session": buf.session, "acked": [[sf[n], sf[n]]], "status": st})))
        ack(0, "ok")
        with self.assertLogs("gateway", "ERROR"):
            ack(1, "rejected")
        with mock.patch.dict(os.environ, {"NEWCO_SLOT_ROOT": "/opt/x/slots/a"}):
            self.assertTrue(gwhealth.HealthFile(snap, self.d).write())
        h = json.loads((self.d / "health.json").read_text())
        self.assertEqual((h["v"], h["pid"], h["slot"], h["version"]), (1, os.getpid(), "/opt/x/slots/a", gateway.VERSION))
        self.assertEqual((h["config_source"], h["cfg_version"], h["collecting"], h["cfg_busy"], h["time_synced"]), ("local", site.cfg_version, True, False, True))
        self.assertEqual((h["mqtt"]["connected"], h["mqtt"]["connects"], h["mqtt"]["acked"], h["mqtt"]["rejected"]), (True, 1, 1, 1))
        self.assertEqual((h["buffer"]["rows"], h["buffer"]["adds"]), (1, 3))
        self.assertTrue(h["started_mono"] - 60 < h["buffer"]["last_add_mono"] <= h["mono"])
        self.assertTrue(gateway.health_snapshot(core, up, buf, [], [], 1.0, SimpleNamespace(busy=True), True)["cfg_busy"])
        self.assertLessEqual(h["started_mono"], h["mono"])
        self.assertEqual(sorted(h["poll"]["dev"]), ["a"])
        self.assertFalse((self.d / "health.json.tmp").exists())

    def test_gateway_process_writes_health(self):
        """真起一次网关（串口、云端、本机 broker 都不通）：健康文件写出来了。"""
        c = self.d / "c.yaml"
        c.write_text(json.dumps({"gateway_id": "gw-lab-01", "site_config": "config/site-lab.yaml", "driver": "rtu", "rtu": {"port": "/dev/nope"},
                                 "mqtt": {"host": "127.0.0.1", "port": 1, "tls": False}, "local_broker": {"host": "127.0.0.1", "port": 1},
                                 "buffer": {"path": self.db}}))
        p = subprocess.Popen([sys.executable, "-m", "newco.gateway", str(c)], env={**os.environ, "NEWCO_RUN_DIR": str(self.d)},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait, 15)
        self.addCleanup(p.terminate)
        f, end = self.d / "health.json", time.monotonic() + 30
        while not f.exists() and p.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(json.loads(f.read_text())["pid"], p.pid)

    def test_no_dir_no_write(self):
        hf = gwhealth.HealthFile(lambda: self.fail("目录不存在时不该取数"), self.d / "none")
        self.assertFalse(hf.write())

    def test_failure_logged_once_and_thread_survives(self):
        n = []

        def snap():
            n.append(1)
            if len(n) < 4:
                raise RuntimeError("x")
            return {}
        hf = gwhealth.HealthFile(snap, self.d, period_s=0.01)
        with self.assertLogs("gwhealth", "ERROR") as cm:
            hf.start()
            for _ in range(500):
                if (self.d / "health.json").exists():
                    break
                time.sleep(0.01)
            hf.stop_ev.set()
            hf.join(5)
        self.assertTrue((self.d / "health.json").exists())
        self.assertEqual(len(cm.records), 1)

    def test_config_busy(self):
        rt = gwconfig.Runtime.__new__(gwconfig.Runtime)
        rt.ap, rt.inbox, rt.handling = SimpleNamespace(state={"watch": None, "switching": None, "rolling_back": None}), queue.Queue(), False
        self.assertFalse(rt.busy)
        for k in rt.ap.state:
            rt.ap.state[k] = {"x": 1}
            self.assertTrue(rt.busy)
            rt.ap.state[k] = None
        rt.inbox.put(b"x")
        self.assertTrue(rt.busy)

        seen, stop = [], threading.Event()

        class Ap:
            state = rt.ap.state
            tick = staticmethod(lambda: ([], False))

            @staticmethod
            def handle(m):
                seen.append(rt.busy)
                stop.set()
                return [], False
        rt.ap, rt.bus_lock = Ap(), None
        rt.loop(stop, threading.Event(), None, None)
        self.assertEqual((seen, rt.busy), ([True], False))     # 处理中算忙，处理完就不算


SAMPLE = {"ts": "2026-12-01T00:00:00.000Z", "mono_ns": 0, "boot_id": "b", "time_quality": "SYNCED", "points": []}


class BufferFormatTest(Dir):
    def put(self, **meta):
        db = sqlite3.connect(self.db)
        for k, v in meta.items():
            if v is None:
                db.execute("DELETE FROM meta WHERE k = ?", (k,))
            else:
                db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))
        db.commit()
        db.close()

    def test_old_file_without_format_row(self):
        b = Buffer(self.db, "gw")
        b.add(SAMPLE, "c")
        session = b.session
        b.close()
        self.put(format=None)
        b = Buffer(self.db, "gw")
        self.addCleanup(b.close)
        self.assertEqual((b.session, b.count()["rows"], buffer.format_of(b.db)), (session, 1, 1))
        self.assertEqual(os.listdir(self.d).count("buffer.db"), 1)

    def test_newer_format_set_aside(self):
        for fmt, tag in (("2", "fmt2"), ("新", "fmt0")):
            b = Buffer(self.db, "gw")
            b.add(SAMPLE, "c")
            old = b.session
            b.close()
            self.put(format=fmt)
            with self.assertLogs("buffer", "ERROR"):
                b = Buffer(self.db, "gw")
            self.assertNotEqual(b.session, old)
            self.assertEqual((b.count()["rows"], b.recent_gaps(1)[0]["reason"]), (0, f"buffer_format_{tag[3:]}"))
            b.add(SAMPLE, "c")                                  # 接着采
            b.close()
            aside = [f for f in os.listdir(self.d) if f".{tag}." in f]
            self.assertEqual(len(aside), 1)
            db = sqlite3.connect(self.d / aside[0])             # 旧的原样留着
            self.assertEqual(db.execute("SELECT count(*) FROM sample").fetchone()[0], 1 if tag == "fmt2" else 2)
            db.close()

    def test_set_aside_refuses_when_lockless_holder(self):
        """不拿锁的（0.3.0、sqlite3 命令行）开着、提交还在 WAL 里：不挪。"""
        Buffer(self.db, "gw").close()
        self.put(format="2")
        other = sqlite3.connect(self.db)
        self.addCleanup(other.close)
        other.execute("INSERT INTO meta VALUES ('x', '1')")
        other.commit()
        with self.assertRaisesRegex(RuntimeError, "另一个进程"):
            Buffer(self.db, "gw")

    def test_set_aside_waits_for_other_process(self):
        """别的进程还开着新格式的库、提交还在 WAL 里：不挪，数据一条不少；等它关了再挪。"""
        Buffer(self.db, "gw").close()
        self.put(format="2")
        with mock.patch.object(buffer, "READS", (1, 2)):
            other = Buffer(self.db, "gw")
        other.add(SAMPLE, "c")
        before = sorted(os.listdir(self.d))
        with self.assertRaisesRegex(RuntimeError, "另一个进程"):
            Buffer(self.db, "gw")
        self.assertEqual(sorted(os.listdir(self.d)), before)
        other.close()
        with self.assertLogs("buffer", "ERROR"):
            Buffer(self.db, "gw").close()
        aside = [f for f in os.listdir(self.d) if ".fmt2." in f]
        self.assertEqual(len(aside), 1)
        db = sqlite3.connect(self.d / aside[0])
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM sample").fetchone()[0], 1)

    def test_writer_cannot_open_while_moving(self):
        """检查完、改名之前有进程来开库：它等挪完才开，开的是新库，不会写进正在挪的那个。"""
        Buffer(self.db, "gw").close()
        self.put(format="2")
        replace, opened, rows = os.replace, threading.Event(), []

        def writer():
            with mock.patch.object(buffer, "READS", (1, 2)):
                b = Buffer(self.db, "gw")
            opened.set()
            b.add(SAMPLE, "c")
            rows.append(b.count()["rows"])
            b.close()
        t = threading.Thread(target=writer)

        def slow(src, dst):
            t.start()
            self.assertFalse(opened.wait(0.3))
            replace(src, dst)
        with mock.patch.object(buffer.os, "replace", side_effect=slow), self.assertLogs("buffer", "ERROR"):
            b = Buffer(self.db, "gw")
        t.join(10)
        self.assertEqual((rows, b.count()["rows"]), ([1], 1))            # 两边开的是同一个新库
        b.close()
        self.assertEqual(sorted(f for f in os.listdir(self.d) if f.endswith(("-wal", "-shm"))), [])

    def test_waits_while_other_creates(self):
        """另一个进程正在往刚建的库里写表：切 WAL 等它写完，不直接报 locked 退出。"""
        other = sqlite3.connect(self.db, isolation_level=None, check_same_thread=False)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        late = sqlite3.connect(self.db)
        self.addCleanup(late.close)
        with self.assertRaises(sqlite3.OperationalError):
            buffer._use_wal(late, wait_s=0.05)            # 一直等不到才报错
        t = threading.Timer(0.3, other.execute, ("COMMIT",))
        t.start()
        self.addCleanup(t.join)
        with self.assertLogs("buffer", "INFO"):
            b = Buffer(self.db, "gw")
        self.addCleanup(b.close)
        self.assertEqual(b.db.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_other_writes_session_first(self):
        """看到空库之后、写会话之前，另一个进程先写好并存了数据：用它的会话，序号不从头来。"""
        real, other = buffer.uuid.uuid4, []

        def first():
            with mock.patch.object(buffer.uuid, "uuid4", real):
                other.append(Buffer(self.db, "gw"))
                other[0].add(SAMPLE, "c")
            return real()
        with mock.patch.object(buffer.uuid, "uuid4", first):
            b = Buffer(self.db, "gw")
        self.addCleanup(b.close)
        self.addCleanup(other[0].close)
        self.assertEqual((b.session, b.next_seq), (other[0].session, 2))

    def test_already_moved_by_other(self):
        """读到不认识的格式、拿到独占锁之前别人已经挪好并建了新库：不再挪。"""
        Buffer(self.db, "gw").close()
        with mock.patch.object(buffer, "_read_format", side_effect=[2, 1]), open(self.db + ".lock", "a") as held:
            self.assertIsNone(buffer.set_aside_unknown(self.db, 1, held))
        self.assertTrue(os.path.exists(self.db))

    def test_format_row_written(self):
        Buffer(self.db, "gw").close()
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT v FROM meta WHERE k = 'format'").fetchone(), ("1",))

    def test_readable_newer_format_kept(self):
        Buffer(self.db, "gw").close()
        with mock.patch.object(buffer, "READS", (1, 2)):
            self.put(format="2")
            Buffer(self.db, "gw").close()
        self.assertEqual(sorted(f for f in os.listdir(self.d) if "fmt" in f), [])

    def test_backlog(self):
        b = Buffer(self.db, "gw")
        self.addCleanup(b.close)
        self.assertEqual(b.backlog(), 0)
        for _ in range(3):
            b.add(SAMPLE, "c")
        self.assertEqual(b.backlog(), 3)
        b.seal(60_000, 60)
        b.ack(b.session, [[1, 1]])
        self.assertEqual((b.backlog(), b.count()["rows"], b.adds), (2, 2, 3))

    def test_status_is_readonly(self):
        cfg = {"gateway_id": "gw", "buffer": {"path": self.db}, "time": {"mode": "auto"}}
        with self.assertRaises(SystemExit):
            gateway.cmd_status(cfg)
        self.assertEqual(os.listdir(self.d), [])                # 以前会建一个空库
        b = Buffer(self.db, "gw")
        self.addCleanup(b.close)
        b.add(SAMPLE, "c")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):                   # 网关还开着库
            gateway.cmd_status(cfg)
        j = json.loads(out.getvalue())
        self.assertEqual((j["session"], j["next_seq"], j["buffer"]["rows"], j["buffer_format"]), (b.session, 2, 1, 1))
        with self.assertRaises(sqlite3.OperationalError):
            Buffer.readonly(self.db).db.execute("DELETE FROM sample")


if __name__ == "__main__":
    unittest.main()
