"""边缘网关：本地缓存（断网补传）、封批 / 重发 / ACK、容量清理、对时校正、配置预设、发送调度、ingest 混跑保护。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from newco import gateway, ingest
from newco.buffer import Buffer, iso_ms

T0 = 1_763_000_000_000   # ms


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def sample(ts_ms, tq="SYNCED", mono_ns=0, boot="b1", v=1.0):
    return {"ts": iso_ms(ts_ms), "mono_ns": mono_ns, "boot_id": boot, "time_quality": tq, "time_source": "gateway",
            "points": [{"d": "meter-c1", "k": "p_total", "v": v, "q": "GOOD", "u": "kW"}]}


class BufferTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "buf.db")
        self.clk = Clock()
        self.b = Buffer(self.path, "gw-lab-01", now_ms=self.clk)

    def tearDown(self):
        self.b.close()
        self.dir.cleanup()

    def add_n(self, n, step_ms=1000, **kw):
        seqs = []
        for _ in range(n):
            seqs.append(self.b.add(sample(self.clk.t, **kw), "cfg1"))
            self.clk.t += step_ms
        return seqs

    def test_seq_persists_and_session_reused(self):
        self.assertEqual(self.add_n(3), [1, 2, 3])
        sess = self.b.session
        self.b.close()
        b2 = Buffer(self.path, "gw-lab-01", now_ms=self.clk)
        self.assertEqual(b2.session, sess)
        self.assertEqual(b2.add(sample(self.clk.t), "cfg1"), 4)
        self.b = b2

    def test_other_gateway_refused(self):
        with self.assertRaises(RuntimeError):
            Buffer(self.path, "gw-other", now_ms=self.clk)

    def test_new_db_new_session(self):
        other = Buffer(os.path.join(self.dir.name, "b2.db"), "gw-lab-01", now_ms=self.clk)
        self.assertNotEqual(other.session, self.b.session)
        other.close()

    def test_live_vs_backlog_sealing(self):
        self.add_n(130)                         # 断网 130 s 积压
        self.clk.t += 20_000
        live = self.b.add(sample(self.clk.t), "cfg1")   # 恢复后的实时采样
        self.b.seal(live_window_ms=10_000, batch_max=60)
        rows = self.b.db.execute("SELECT seq_from, seq_to, n, kind FROM batch ORDER BY seq_from").fetchall()
        self.assertEqual(rows, [(1, 60, 60, "backfill"), (61, 120, 60, "backfill"), (121, 130, 10, "backfill"),
                                (live, live, 1, "live")])
        due = self.b.due(30_000, 10)
        self.assertEqual(due[0][0], live)                # 实时优先
        self.assertEqual([d[0] for d in due[1:]], [1, 61, 121])   # 补传按时间顺序
        p = json.loads(due[1][4])
        self.assertEqual((p["seq_from"], p["seq_to"], len(p["samples"])), (1, 60, 60))
        self.assertEqual([s["seq"] for s in p["samples"]], list(range(1, 61)))
        self.assertEqual(p["session"], self.b.session)

    def test_batch_immutable_and_resend_same_payload(self):
        self.add_n(5)
        self.clk.t += 60_000
        self.b.seal(10_000, 60)
        (sf, st, n, kind, payload, tries), = self.b.due(30_000, 10)
        self.b.mark_sent(sf)
        self.assertEqual(self.b.due(30_000, 10), [])     # 等 ACK 期间不重发
        self.clk.t += 31_000
        again = self.b.due(30_000, 10)
        self.assertEqual(again[0][4], payload)           # 超时重发：内容原样
        self.assertEqual(again[0][5], 1)
        self.assertEqual(self.b.ack(self.b.session, [[sf, st]]), 1)
        self.assertEqual(self.b.count()["rows"], 0)

    def test_ack_wrong_session_ignored(self):
        self.add_n(2)
        self.clk.t += 60_000
        self.b.seal(10_000, 60)
        self.assertEqual(self.b.ack("00000000-0000-0000-0000-000000000000", [[1, 2]]), 0)
        self.assertEqual(self.b.count()["batches"], 1)

    def test_rejected_ack_records_gap(self):
        self.add_n(2)
        self.clk.t += 60_000
        self.b.seal(10_000, 60)
        self.b.ack(self.b.session, [[1, 2]], "rejected")
        self.assertEqual(self.b.count()["gaps"], 1)
        self.assertEqual(self.b.recent_gaps()[0]["reason"], "rejected")

    def test_cfg_change_splits_batch(self):
        for cfg in ("a", "a", "b", "b"):
            self.b.add(sample(self.clk.t), cfg)
            self.clk.t += 1000
        self.clk.t += 60_000
        self.b.seal(10_000, 60)
        rows = self.b.db.execute("SELECT seq_from, seq_to, payload FROM batch ORDER BY seq_from").fetchall()
        self.assertEqual([(r[0], r[1], json.loads(r[2])["cfg_version"]) for r in rows], [(1, 2, "a"), (3, 4, "b")])

    def test_seq_hole_splits_batch(self):
        self.add_n(4)
        self.b.db.execute("DELETE FROM sample WHERE seq = 2")
        self.clk.t += 60_000
        self.b.seal(10_000, 60)
        rows = self.b.db.execute("SELECT seq_from, seq_to FROM batch ORDER BY seq_from").fetchall()
        self.assertEqual(rows, [(1, 1), (3, 4)])        # ingest 要求批内 seq 连续

    def test_live_suppressed_when_unacked(self):
        self.add_n(3)
        self.b.seal(10 ** 9, 60, allow_live=False)       # 云端迟迟不确认：实时也攒批
        self.assertEqual(self.b.db.execute("SELECT seq_from, seq_to, kind FROM batch").fetchall(), [(1, 3, "backfill")])

    def test_unsynced_held_then_corrected(self):
        # 对时前：墙钟错（比真实时间早 1 天），单调时钟正确
        wrong = T0 - 86_400_000
        for i in range(3):
            self.b.add(sample(wrong + i * 1000, tq="UNSYNCED", mono_ns=(100 + i) * 10 ** 9), "cfg1")
        self.b.add(sample(T0, tq="UNSYNCED", mono_ns=10 ** 9, boot="old-boot"), "cfg1")   # 上一次开机的，无法校正
        self.clk.t += 60_000
        self.assertEqual(self.b.seal(10_000, 60), 0)     # 未同步：不封、不发
        # 同步了：此刻真实墙钟 = T0 + 200 s，单调时钟 = 300 s
        n = self.b.correct_unsynced("b1", (T0 + 200_000) * 10 ** 6, 300 * 10 ** 9)
        self.assertEqual(n, 3)
        rows = self.b.db.execute("SELECT seq, ts_ms, tq FROM sample ORDER BY seq").fetchall()
        self.assertEqual(rows[:3], [(1, T0, "CORRECTED"), (2, T0 + 1000, "CORRECTED"), (3, T0 + 2000, "CORRECTED")])
        self.assertEqual(rows[3][2], "UNSYNCED")
        self.b.seal(10_000, 60)                          # 第 4 条仍 UNSYNCED → 停在它前面
        self.assertEqual(self.b.db.execute("SELECT seq_from, seq_to FROM batch").fetchall(), [(1, 3)])
        self.b.release_unsynced = True
        self.b.seal(10_000, 60)
        p = json.loads(self.b.db.execute("SELECT payload FROM batch WHERE seq_from = 4").fetchone()[0])
        self.assertEqual(p["samples"][0]["time_quality"], "UNSYNCED")

    def test_max_age_drops_oldest_with_gap(self):
        self.b.max_age_s = 100
        self.add_n(150)
        self.clk.t += 1000
        self.b.seal(10_000, 60)
        out = self.b.enforce_limits()
        self.assertGreaterEqual(out["max_age"], 50)
        c = self.b.count()
        self.assertGreaterEqual(c["gaps"], 1)
        # 剩下的都在 100 s 以内（按整批丢，可能多丢一点）
        self.assertLessEqual(c["oldest_age_s"], 100)

    def test_max_bytes(self):
        self.b.max_bytes = 64 * 1024
        for i in range(400):
            s = sample(self.clk.t)
            s["points"] = s["points"] * 20
            self.b.add(s, "cfg1")
            self.clk.t += 1000
        out = self.b.enforce_limits()
        self.assertIn("max_bytes", out)
        self.assertLessEqual(self.b.size_bytes(), 64 * 1024)
        self.assertGreater(self.b.count()["rows"], 0)    # 只丢最旧的，不清空


class FakeInfo:
    def __init__(self, mid, rc=0):
        self.mid, self.rc = mid, rc


class FakeClient:
    def __init__(self):
        self.pubs = []
        self.mid = 0
        self.fail = False

    def publish(self, topic, payload, qos=0, retain=False):
        self.mid += 1
        if self.fail:
            return FakeInfo(self.mid, 4)
        self.pubs.append((topic, payload))
        return FakeInfo(self.mid)


class SyncedTS:
    ok = True

    def synced(self):
        return self.ok


def lab_cfg(tmp, **over):
    cfg = gateway.deep_merge(gateway.DEFAULTS, {"gateway_id": "gw-lab-01", "site": "st-lab-01",
                                                "site_config": "config/site-lab.yaml",
                                                "buffer": {"path": os.path.join(tmp, "b.db")}})
    cfg = gateway.deep_merge(cfg, over)
    cfg["mqtt"]["username"] = cfg["mqtt"]["username"] or "gw-lab-01"
    cfg["mqtt"]["client_id"] = "gw-lab-01-edge"
    return cfg


class GatewayConfigTest(unittest.TestCase):
    def test_sim_preset(self):
        with tempfile.TemporaryDirectory() as d:
            site = gateway.build_site(lab_cfg(d))
        self.assertEqual(site.buses["rs485-a"]["host"], "127.0.0.1")
        self.assertEqual(site.buses["rs485-a"]["port"], 5021)
        self.assertEqual(site.buses["rs485-a"]["link"], "tcp")
        self.assertNotIn("miot", site.buses)            # 小米插座暂不接入（11-22）
        self.assertEqual(site.buses["lora"]["host"], "127.0.0.1")
        self.assertEqual(site.buses["lora"]["password_env"], "LOCAL_MQTT_PASSWORD")
        self.assertEqual(site.data_source, "simulated")
        self.assertEqual(len(site.devices), 5)

    def test_rtu_preset(self):
        with tempfile.TemporaryDirectory() as d:
            site = gateway.build_site(lab_cfg(d, driver="rtu", rtu={"port": "/dev/ttyUSB0"}))
        b = site.buses["rs485-a"]
        self.assertEqual((b["link"], b["port"], b["baudrate"]), ("serial", "/dev/ttyUSB0", 9600))
        self.assertNotIn("host", b)
        self.assertNotIn("miot", site.buses)
        self.assertNotIn("plug-c1", [x.id for x in site.devices])
        self.assertEqual(site.data_source, "field")

    def test_cfg_version_differs_by_driver(self):
        with tempfile.TemporaryDirectory() as d:
            a = gateway.build_site(lab_cfg(d)).cfg_version
            b = gateway.build_site(lab_cfg(d, driver="rtu")).cfg_version
        self.assertNotEqual(a, b)

    def test_wrong_gateway_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                gateway.build_site(lab_cfg(d, gateway_id="gw-sim-01"))

    def test_example_config_loads(self):
        cfg = gateway.load_config("deploy/gateway/config.example.yaml")
        self.assertEqual(cfg["gateway_id"], "gw-lab-01")
        self.assertEqual(cfg["mqtt"]["port"], 8883)
        self.assertTrue(cfg["mqtt"]["tls"])


class UplinkTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cfg = lab_cfg(self.dir.name, uplink={"backfill_rate": 120, "batch_max": 60, "max_inflight": 2})
        self.site = gateway.build_site(self.cfg)
        self.clk = Clock()
        self.buf = Buffer(self.cfg["buffer"]["path"], "gw-lab-01", now_ms=self.clk)
        self.cli = FakeClient()
        self.ts = SyncedTS()
        self.up = gateway.Uplink(self.cfg, self.site, self.buf, self.ts, client=self.cli)
        self.up.connected.set()

    def tearDown(self):
        self.buf.close()
        self.dir.cleanup()

    def test_backfill_rate_inflight_and_ack(self):
        for _ in range(300):
            self.buf.add(sample(self.clk.t), "c")
            self.clk.t += 1000
        self.clk.t += 20_000
        self.buf.add(sample(self.clk.t), "c")         # 实时
        tokens = self.up.step(120.0)
        topics = [t for t, _ in self.cli.pubs]
        self.assertEqual(topics[0], "v1/t-demo/st-lab-01/gw-lab-01/telemetry")
        self.assertEqual(topics[1:], ["v1/t-demo/st-lab-01/gw-lab-01/telemetry/backfill"] * 2)   # 令牌 120 = 2 批
        self.assertLessEqual(tokens, 0)
        # 在途达到上限：令牌再多也不发
        self.up.step(1000.0)
        self.assertEqual(len(self.cli.pubs), 3)
        # ingest ACK 前两批 → 继续发
        for _, payload in self.cli.pubs[1:]:
            p = json.loads(payload)
            msg = type("M", (), {"payload": json.dumps({"session": p["session"], "acked": [[p["seq_from"], p["seq_to"]]],
                                                        "status": "ok"}).encode(), "retain": False})
            self.up._on_message(None, None, msg)
        self.up.step(1000.0)
        self.assertEqual(len(self.cli.pubs), 5)
        firsts = [json.loads(p)["seq_from"] for _, p in self.cli.pubs[1:]]
        self.assertEqual(firsts, [1, 61, 121, 181])   # 时间顺序补发

    def test_retained_ack_ignored(self):
        self.buf.add(sample(self.clk.t), "c")
        self.up.step(100.0)
        p = json.loads(self.cli.pubs[0][1])
        msg = type("M", (), {"payload": json.dumps({"session": p["session"], "acked": [[1, 1]]}).encode(), "retain": True})
        self.up._on_message(None, None, msg)
        self.assertEqual(self.buf.count()["batches"], 1)

    def test_publish_failure_keeps_batch(self):
        self.buf.add(sample(self.clk.t), "c")
        self.cli.fail = True
        self.up.step(100.0)
        self.assertEqual(self.buf.due(30_000, 10)[0][5], 0)   # 没标记已发送，下次重试

    def test_unsynced_hold_then_release(self):
        self.ts.ok = False
        self.buf.add(sample(self.clk.t, tq="UNSYNCED", boot=self.up.boot), "c")
        self.up.connected_since = None
        self.up.time_policy()
        self.up.step(100.0)
        self.assertEqual(self.cli.pubs, [])               # 未对时：不发
        self.ts.ok = True
        self.up.time_policy()                             # 对时 → 校正本次开机的采样
        self.up.step(100.0)
        p = json.loads(self.cli.pubs[0][1])
        self.assertEqual(p["samples"][0]["time_quality"], "CORRECTED")

    def test_puback_mode(self):
        self.up.ack_mode = "puback"
        self.buf.add(sample(self.clk.t), "c")
        self.up.step(100.0)
        self.up._on_publish(None, None, self.cli.mid)
        self.up._drain_puback()
        self.assertEqual(self.buf.count()["rows"], 0)


class IngestSessionGuardTest(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.s = ingest.Store("", clock=lambda: self.t[0])

    def test_conflict_and_takeover(self):
        self.s.check_session("gw-lab-01", "A", live=True)
        self.t[0] += 5
        with self.assertRaises(ingest.Conflict):
            self.s.check_session("gw-lab-01", "B", live=True)      # A 还在发：B 不能写
        with self.assertRaises(ingest.Conflict):
            self.s.check_session("gw-lab-01", "B", live=False)     # 补传也不行
        self.s.check_session("gw-lab-01", "A", live=False)          # A 自己的补传照常
        self.t[0] += ingest.SESSION_LOCK_S + 1
        self.s.check_session("gw-lab-01", "B", live=True)           # A 停发 30 s 后 B 接管
        self.t[0] += 1
        with self.assertRaises(ingest.Conflict):
            self.s.check_session("gw-lab-01", "A", live=True)

    def test_other_gateways_independent(self):
        self.s.check_session("gw-lab-01", "A", live=True)
        self.s.check_session("gw-sim-01", "B", live=True)

    def test_backfill_does_not_refresh_lock(self):
        self.s.check_session("gw-lab-01", "A", live=True)
        self.t[0] += ingest.SESSION_LOCK_S + 1
        self.s.check_session("gw-lab-01", "B", live=False)          # A 已静默：B 的补传可以写
        self.s.check_session("gw-lab-01", "C", live=True)           # 但 B 没发实时，不占锁


class ExampleFilesTest(unittest.TestCase):
    def test_acl_has_lab_gateway_topics(self):
        acl = Path("deploy/mosquitto/acl").read_text()
        self.assertIn("topic write v1/t-demo/st-lab-01/gw-lab-01/telemetry/backfill", acl)
        self.assertIn("topic read v1/t-demo/st-lab-01/gw-lab-01/ack", acl)
        self.assertIn("topic write v1/+/+/+/ack", acl)
