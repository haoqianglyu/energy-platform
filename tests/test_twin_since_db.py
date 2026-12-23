"""孪生图 T3b：停机停了多久、断数断了多久和上次读数（newco/twin_since.py）。纯函数部分总跑；查库部分要 TEST_DB_DSN（CI 有）。"""
import os
import unittest

from newco import twin, twin_since as S

DSN = os.environ.get("TEST_DB_DSN")
P = lambda ref, status="active": {"point": ref, "status": status}
LAY = {"devices": [
    {"id": "c1", "type": "compressor", "rated_kw": 40, "points": {"p_kw": P("zz-m1:p")}},
    {"id": "c2", "type": "compressor", "rated_kw": 40, "points": {"p_kw": P("zz-m2:p")}},
    {"id": "pu", "type": "pump", "points": {"run": P("zz-pu:run"), "f": P("zz-pu:f")}},
    {"id": "v1", "type": "tank", "points": {"p": P("zz-ai:p")}},
    {"id": "f1", "type": "filter", "points": {}},
    {"id": "nw", "type": "tank", "points": {"p": P("zz-ai:p2", "pending")}}]}


def val(key, ref, q="STALE"):
    return {"key": key, "point": ref, "value": None, "quality": q}


def live():
    return {"devices": {
        "c1": {"state": "STOP", "values": [{"key": "p_kw", "point": "zz-m1:p", "value": 0.1, "quality": "GOOD"}]},
        "c2": {"state": "OFFLINE", "values": [val("p_kw", "zz-m2:p"), {"key": "airflow", "value": "断", "point": None, "quality": None}]},
        "pu": {"state": "STOP", "values": [val("f", "zz-pu:f")]},
        "v1": {"state": "OFFLINE", "values": [val("p", "zz-ai:p")]},
        "f1": {"state": "NO_POINT", "values": []},
        "nw": {"state": "OFFLINE", "values": [val("p", "zz-ai:p2", "PENDING")]}}}


class Pure(unittest.TestCase):
    def test_wanted(self):
        stop, lost = S.wanted(LAY, live())
        self.assertEqual(stop, {"c1": ("zz-m1:p", S.STOP_RATIO * 40), "pu": ("zz-pu:run", 0.5)})
        self.assertEqual(lost, {"c2": {"p_kw": "zz-m2:p"}, "v1": {"p": "zz-ai:p"}})   # 还没接入的不查
        lv = live()
        lv["devices"]["pu"].update(state="NO_POINT")   # 没绑运行点的泵：读数超时了一样查上次读数
        self.assertEqual(S.wanted(LAY, lv)[1]["pu"], {"f": "zz-pu:f"})

    def test_last_uses_live_conversion(self):
        """上次读数和实时值走同样的换算：采集模块反算成 mA，插座写通电 / 断电。"""
        lay = twin.resolve_layout({"devices": [{"id": "m", "type": "module", "points": {"ch1": "zz-ai:a"}, "values_meta": {"ch1": {"label": "CH1", "unit": "mA", "ma": [0, 1.6]}}},
                                               {"id": "pl", "type": "plug", "points": {"on": "zz-pl:on"}}], "links": []}, [], {"zz-ai:a": "active", "zz-pl:on": "active"})
        at = lambda age: twin.build_live(lay, {"zz-ai:a": (0.8, "GOOD", age, "active", 1), "zz-pl:on": (1.0, "GOOD", age, "active", 1)}, gateway_online=True, gateway_age_s=1, diag_1h=None, alarms=[])   # noqa: E731
        lv = at(100)
        S.attach(lv, *S.wanted(lay, lv), {}, {"zz-ai:a": (0.8, 100), "zz-pl:on": (1.0, 100)}, devs={d["id"]: d for d in lay["devices"]})
        for dev in ("m", "pl"):
            now, old = at(1)["devices"][dev]["values"][0], lv["devices"][dev]["values"][0]
            self.assertIsNone(old["value"])
            self.assertEqual(old["last"]["value"], now["value"])

    def test_run_signal_counts(self):
        """泵的运行信号断了 60 秒、频率早断了 3 小时：断数写 1 分钟，不写 3 小时。"""
        lv = live()
        lv["devices"]["pu"]["state"] = "OFFLINE"
        stop, lost = S.wanted(LAY, lv)
        self.assertEqual(lost["pu"], {"f": "zz-pu:f", "run": "zz-pu:run"})
        S.attach(lv, stop, lost, {}, {"zz-pu:f": (42.0, 10800), "zz-pu:run": (1, 60)})
        self.assertEqual(lv["devices"]["pu"]["since_s"], 60)

    def test_attach_keeps_value_null(self):
        lv = live()
        S.attach(lv, *S.wanted(LAY, lv), {"zz-m1:p": 12000.4}, {"zz-m2:p": (36.2049, 740.2)})
        D = lv["devices"]
        self.assertEqual(D["c1"]["since_s"], 12000)
        self.assertEqual((D["c2"]["since_s"], D["c2"]["values"][0]["last"]), (740, {"value": 36.205, "age_s": 740}))
        self.assertIsNone(D["c2"]["values"][0]["value"])          # 旧数不当新数
        self.assertNotIn("since_s", D["pu"])                       # 查不到就不给
        self.assertNotIn("since_s", D["v1"])

    def test_failure_does_not_break_live(self):
        def boom(*_a):
            raise RuntimeError("库挂了")
        lv = live()
        with self.assertLogs("twin", "ERROR"):
            self.assertIs(S.add(None, 1, LAY, lv, boom), lv)
        self.assertEqual(lv, live())

    def test_state_change_requeries(self):
        calls, box = [], {}

        def cached(key, ttl, fn):
            if key in box and ttl > 0:
                return box[key]
            calls.append(ttl)
            box[key] = fn()
            return box[key]

        class Pool:
            def connection(self):
                class C:
                    def __enter__(s): return s
                    def __exit__(s, *a): return False
                    def transaction(s): return s
                    def execute(s, *a): return s
                return C()
        orig, S.fetch = S.fetch, lambda c, sid, stop, lost: ({r: 60.0 for r, _ in stop.values()}, {})
        try:
            lv = live()
            S.add(Pool(), 1, LAY, lv, cached)
            S.add(Pool(), 1, LAY, live(), cached)
            self.assertEqual(calls, [30])                          # 没变：用缓存
            lv = live()
            lv["devices"]["c1"]["state"] = "LOAD"
            S.add(Pool(), 1, LAY, lv, cached)
            self.assertEqual(calls, [30, 0])                       # 变了：马上重查
            self.assertNotIn("since_s", lv["devices"]["c1"])

            def boom(*a):
                raise RuntimeError("超时")
            S.fetch, calls[:] = boom, []
            box.clear()
            with self.assertLogs("twin", "ERROR") as logs:
                for _ in range(3):
                    lv = S.add(Pool(), 1, LAY, live(), cached)
            self.assertEqual((calls, len(logs.records)), ([30], 1))   # 查不了也记 30 秒，不反复查、不刷日志
            self.assertNotIn("since_s", lv["devices"]["c1"])
        finally:
            S.fetch = orig


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class Db(unittest.TestCase):
    """钉住 SQL：分钟聚合 → 小时聚合、只认 GOOD、别站的测点不查。聚合要刷新才看得到旧数据，刷新不能在事务里，所以真写进去、跑完删掉。"""

    def setUp(self):
        import psycopg
        self.c = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.c.close)
        c = self.c
        self.a, self.b = [c.execute("SELECT id FROM station WHERE code = %s", (s,)).fetchone()[0] for s in ("st-demo-01", "st-demo-02")]

    def refresh(self):
        for v in ("telemetry_1m", "telemetry_1h"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', now() - interval '4 days', now() - interval '1 minute')")

    def clean(self):
        ids = [r[0] for r in self.c.execute("SELECT p.id FROM point p JOIN device d ON d.id = p.device_id WHERE d.code LIKE 'zz-since-%%'").fetchall()]
        self.c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (ids,))
        self.c.execute("DELETE FROM point WHERE id = ANY(%s)", (ids,))
        self.c.execute("DELETE FROM device WHERE code LIKE 'zz-since-%%'")
        self.refresh()

    def point(self, station, code, key):
        t = self.c.execute("SELECT tenant_id FROM station WHERE id = %s", (station,)).fetchone()[0]
        d = self.c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, %s, 'meter') RETURNING id", (t, station, code, code)).fetchone()[0]
        return t, self.c.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, %s, 'kW') RETURNING id", (t, d, key)).fetchone()[0]

    def put(self, tp, ago, value, quality="GOOD"):
        self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES (now() - %s::interval, %s, %s, %s, %s, 'SYNCED')", (ago, tp[0], tp[1], value, quality))

    def test_fetch(self):
        self.addCleanup(self.clean)
        run, off, old = self.point(self.a, "zz-since-1", "p"), self.point(self.a, "zz-since-2", "p"), self.point(self.a, "zz-since-3", "p")
        for ago, v in (("3 hours 20 minutes", 30), ("3 hours", 0.2), ("5 seconds", 0.1)):
            self.put(run, ago, v)
        self.put(off, "12 minutes", 36.2)
        self.put(off, "11 minutes", 99, "BAD_COMM")
        self.put(old, "3 days", 7.5)
        foreign = self.point(self.b, "zz-since-4", "p")
        self.put(foreign, "10 minutes", 5)
        self.refresh()
        far = self.point(self.a, "zz-since-5", "p")
        self.put(far, "3 days", 30)
        self.refresh()
        stop = {"z": ("zz-since-5:p", 4.0), "x": ("zz-since-1:p", 4.0), "y": ("zz-since-3:p", 1e6)}
        ran, last = S.fetch(self.c, self.a, stop, {"o": {"p": "zz-since-2:p"}, "d": {"p": "zz-since-3:p"}, "f": {"p": "zz-since-4:p"}})
        self.assertAlmostEqual(ran["zz-since-1:p"], 12000, delta=70)
        self.assertNotIn("zz-since-3:p", ran)                           # 从没到过阈值：不给，不能变成 0 秒
        self.assertAlmostEqual(ran["zz-since-5:p"], 3 * 86400, delta=3700)   # 停了一天以上：小时聚合
        v, age = last["zz-since-2:p"]
        self.assertEqual(v, 36.2)
        self.assertAlmostEqual(age, 720, delta=5)
        self.assertEqual(last["zz-since-3:p"][0], 7.5)
        self.assertAlmostEqual(last["zz-since-3:p"][1], 3 * 86400, delta=3700)
        self.assertNotIn("zz-since-4:p", last)                          # 别站的测点


if __name__ == "__main__":
    unittest.main()
