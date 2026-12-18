"""「对不上的数」接口：SQL 真跑、五种条目、已经配好的拒收不再列、开关、权限、缓存和条数上限。

没设 TEST_DB_DSN 时跳过（CI 有临时库）。造数沿用用能分析的库测试：自己建站、用完删；接口走 newco_api 账号（同时验证库授权够用）。
"""
import os
import unittest
import uuid
from datetime import timedelta
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_energy as AE
from newco import energy as E
from newco import mismatch as M
from tests import test_energy_analysis_db as base
from tests.test_admin_rules_db import RulesApiBase

DSN, SH, DAY = base.DSN, base.SH, base.DAY
NOW = DAY + timedelta(days=1, hours=10)   # 「昨天」= DAY


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MismatchDbTest(unittest.TestCase):
    q, station, dev, feed, refresh, _finish = (base.EnergyAnalysisDbTest.__dict__[k] for k in ("q", "station", "dev", "feed", "refresh", "_finish"))
    get, fresh = base.EnergyAnalysisDbTest.get, base.EnergyAnalysisDbTest.fresh

    @classmethod
    def build_day_station(cls):
        """一个站：总表 100 kW、分表 60 kW（缺口 40 %）；一台设备缺两个测点；一台设备停了；整台网关没上报；拒收两条。"""
        st = cls.st = cls.station("测试站·对不上的数")
        cls.gws = [f"zz-mm-{uuid.uuid4().hex[:8]}" for _ in range(2)]
        for g in cls.gws:
            cls.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, %s)", (g, cls.tenant, st["id"], "测试网关"))
        cls.addClassCleanup(cls.clean)   # 比基类的清理先跑
        old = DAY - timedelta(days=3)

        def add(code, gw, points, kind="meter"):
            did = cls.dev(st, code, kind=kind)
            cls.su.execute("UPDATE device SET gateway_id = %s, created_at = %s WHERE id = %s", (gw, old, did))
            return did, [cls.q("INSERT INTO point (tenant_id, device_id, key, name, status, created_at) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                               cls.tenant, did, k, f"测点{k}", s, old)[0] for k, s in points]
        a, b = cls.gws
        for code, kw, total in (("main", 100, True), ("sub", 60, False)):
            did, (pid,) = add(code, a, [(E.E_KEY, "active")])
            cls.su.execute("INSERT INTO energy_meter (device_id, is_total) VALUES (%s, %s)", (did, total))
            cls.feed(pid, DAY - timedelta(hours=1), NOW, base.EnergyAnalysisDbTest.counter(kw))
        _, pids = add("part", a, [("t1", "active"), ("t2", "pending"), ("t3", "pending")], "sensor")
        cls.feed(pids[0], NOW - timedelta(hours=1), NOW, lambda t: 1.0)
        _, pids = add("dead", a, [("t1", "active")], "sensor")
        cls.feed(pids[0], DAY - timedelta(hours=2), DAY - timedelta(hours=1), lambda t: 1.0)
        add("off1", b, [("t1", "pending")], "sensor")
        add("off2", b, [("t1", "active")], "sensor")
        cls.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) VALUES (%s, %s, %s, 1, 1, 1, %s)",
                       (cls.tenant, a, uuid.uuid4(), NOW - timedelta(minutes=1)))
        rej = [(a, "ghost", "", "device_unknown", NOW), (a, "part", "t1", "point_unknown", NOW), (a, "part", "zz", "point_unknown", NOW),
               (a, "main", "", "device_unknown", NOW), (a, "long-ago", "", "device_unknown", NOW - timedelta(hours=25)),
               (a, "off1", "", "device_wrong_gateway", NOW)]
        for r in rej:
            cls.su.execute("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count, last_at) "
                           "VALUES (%s, %s, %s, %s, %s, 1, %s)", (cls.tenant, *r))
        cls.refresh(DAY - timedelta(hours=3), NOW + timedelta(hours=1))

    @classmethod
    def clean(cls):
        for sql in ("DELETE FROM ingest_reject WHERE gateway_id = ANY(%s)", "DELETE FROM ingest_batch WHERE gateway_id = ANY(%s)",
                    "UPDATE device SET gateway_id = NULL WHERE gateway_id = ANY(%s)", "DELETE FROM gateway WHERE id = ANY(%s)"):
            cls.su.execute(sql, (cls.gws,))

    @classmethod
    def setUpClass(cls):
        os.environ["DATA_MISMATCH"] = "1"
        cls.addClassCleanup(os.environ.pop, "DATA_MISMATCH", None)
        base.EnergyAnalysisDbTest.__dict__["setUpClass"].__func__(cls)

    def setUp(self):
        self.fresh()

    def collect(self, now=NOW, st=None):
        with self.pool.connection() as c:
            return M.collect(c, (st or self.st)["id"], SH, now)

    def test_five_kinds(self):
        d = self.collect()
        self.assertEqual((d["pending"], d["checks"], d["truncated"], d["total"]), (False, {"energy": "ok"}, False, len(d["items"])))
        a, b = self.gws
        self.assertEqual([(i["kind"], i["target"]["code"], i["target"]["gateway_id"]) for i in d["items"]],
                         [("reject", "ghost", a), ("reject", "off1", a), ("reject", "part", a), ("silent", "dead", a), ("silent", None, b),
                          ("energy_gap", "main", None), ("points", "part", a)])
        by = {(i["kind"], i["target"]["code"]): i["reason"] for i in d["items"]}
        self.assertIn("40%", by["energy_gap", "main"])
        self.assertIn("：zz", by["reject", "part"])          # t1 已经在点表里了，不再列
        self.assertNotIn("t1", by["reject", "part"])
        self.assertIn("2 个从来没报过", by["points", "part"])
        self.assertIn("2 台设备", by["silent", None])

    def test_incomplete_yesterday_not_compared(self):
        d = self.collect(now=NOW + timedelta(days=1))        # 「昨天」只有上午有数
        self.assertEqual(d["checks"]["energy"], "incomplete")
        self.assertNotIn("energy_gap", {i["kind"] for i in d["items"]})

    def test_pending_station_lists_nothing(self):
        st = self.station()
        did = self.dev(st, "new")
        self.su.execute("INSERT INTO point (tenant_id, device_id, key, status) VALUES (%s, %s, 't', 'pending')", (self.tenant, did))
        self.assertEqual((self.collect(st=st)["pending"], self.collect(st=st)["items"]), (True, []))

    def test_truncated(self):
        with mock.patch.object(M, "MAX_ITEMS", 3):
            d = self.collect()
        self.assertEqual((len(d["items"]), d["truncated"], d["total"]), (3, True, 7))

    def test_api_switch_and_cache(self):
        url = f"/api/stations/{self.st['code']}/mismatches"
        r = self.get(url)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["station_id"], self.st["id"])
        self.assertEqual(self.get(url).json()["computed_at"], r.json()["computed_at"])
        self.assertIs(self.get("/api/stations").json()["mismatch"], True)
        with mock.patch.dict(os.environ, {"DATA_MISMATCH": "0"}):
            r = self.get(url)
            self.assertEqual((r.status_code, r.json()["code"]), (404, "feature_disabled"))
            self.assertNotIn("mismatch", self.get("/api/stations").json())


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MismatchScopeTest(RulesApiBase):
    """6 个角色 + AI 只读账号：看得到的项目 200，别家的 403；没登录 401。"""
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"DATA_MISMATCH": "1"}))
        with AE._cache_lock:
            AE._cache.clear()

    def test_roles(self):
        def codes(sid):
            return {w: self.req(w, "GET", f"/api/stations/{sid}/mismatches").status_code for w in self.tok if w not in ("demo-admin", "ai-chat")}
        mine = {"platform": 200, "A": 200, "B": 403, "tenant": 200, "manager": 200, "operator": 200, "viewer": 200, "ai-agent": 200}
        self.assertEqual(codes(self.s1), mine)
        self.assertEqual(codes(self.s2), {w: 200 if w in ("platform", "B") else 403 for w in mine})
        self.assertEqual(self.req("ai-chat", "GET", f"/api/stations/{self.s1}/mismatches").status_code, 200)   # 全站只读
        from fastapi.testclient import TestClient
        self.assertEqual(TestClient(api.app).get(f"/api/stations/{self.s1}/mismatches").status_code, 401)


if __name__ == "__main__":
    unittest.main()
