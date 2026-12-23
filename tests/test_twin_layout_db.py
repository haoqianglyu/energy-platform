"""孪生布局接口层（api._twin_layout / _twin_live，组态孪生图 PR-2）：TWIN_AUTO 开关、逐项降级、别站引用的隔离。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_twin_layout_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。自己建一个站（借演示站 st-demo-01 的租户和组织节点）：
一台空压机 C1 + 计量它的电表 M1；「别站」就是演示站本身（它的 c1 / meter-c1:p_total）。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"
STATION = "tst-twin-p2"
C1, M1, X1 = "tst-tp2-c1", "tst-tp2-m1", "tst-tp2-x1"
FOREIGN_DEV, FOREIGN_PT = "c1", "meter-c1:p_total"     # 演示站的设备 / 测点
MARK = 987.654                                         # 写给别站测点的读数，响应里不能出现


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class TwinLayoutDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import api
        cls.api = api
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True})
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._finish)
        cls.clean()
        cls.tenant, ou, cls.seed_sid = cls.c.execute(
            "SELECT tenant_id, org_unit_id, id FROM station WHERE code = %s", (SEED_STATION,)).fetchone()
        cls.sid, tz = cls.c.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·孪生 PR-2') "
                                    "RETURNING id, timezone", (cls.tenant, ou, STATION)).fetchone()
        cls.st = {"id": cls.sid, "code": STATION, "name": "测试站·孪生 PR-2", "tz": tz, "tenant_id": cls.tenant}
        cls.dev = {}
        for code, kind, dtype, rated in ((C1, "compressor", "compressor", '{"rated_kw": 11}'), (M1, "meter", "power_meter", "{}"),
                                         (X1, "other", "boiler", "{}")):
            cls.dev[code] = cls.c.execute(
                "INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb) RETURNING id",
                (cls.tenant, cls.sid, code, "测试 " + code, kind, dtype, rated)).fetchone()[0]
        cls.c.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (cls.dev[C1], cls.dev[M1]))
        cls.pt = cls.c.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) "
                               "VALUES (%s, %s, 'p_total', 'active', 5) RETURNING id", (cls.tenant, cls.dev[M1])).fetchone()[0]
        # 别站（演示站）的设备名、型号，和它测点上一条新鲜读数
        cls.foreign_name, cls.foreign_model = cls.c.execute(
            "SELECT name, model FROM device WHERE station_id = %s AND code = %s", (cls.seed_sid, FOREIGN_DEV)).fetchone()
        cls.foreign_pt = cls.c.execute(
            "SELECT p.id FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s AND d.code || ':' || p.key = %s",
            (cls.seed_sid, FOREIGN_PT)).fetchone()[0]
        cls.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                      "VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (cls.tenant, cls.foreign_pt, MARK))

    @classmethod
    def clean(cls):
        st = "(SELECT id FROM station WHERE code = %s)"
        dv = f"(SELECT id FROM device WHERE station_id IN {st})"
        cls.c.execute("DELETE FROM telemetry WHERE value = %s", (MARK,))
        cls.c.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {dv})", (STATION,))
        cls.c.execute(f"DELETE FROM point WHERE device_id IN {dv}", (STATION,))
        cls.c.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM device WHERE station_id IN {st}", (STATION,))
        cls.c.execute("DELETE FROM station WHERE code = %s", (STATION,))

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.c.close()

    def setUp(self):
        self.fresh()
        self.addCleanup(self.fresh)

    def fresh(self):
        with self.api._cache_lock:
            self.api._cache.clear()

    def layout(self, auto: str | None = None):
        env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"}
        if auto is not None:
            env["TWIN_AUTO"] = auto
        with mock.patch.dict(os.environ, env, clear=True):
            return self.api._twin_layout(self.st)

    def hand(self, raw):
        """假装这个站在主机 config-local 目录有一份手写布局：走真实的 load_layout（编译、逐项核对、结构坏退回）。"""
        from newco import cfglocal
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / f"{STATION}.json"
        f.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        return mock.patch.object(cfglocal, "twin_file", return_value=f)

    # ---- TWIN_AUTO ----
    def test_auto_off_is_old_default_layout(self):
        for auto in (None, "0", "", "false"):
            lay = self.layout(auto)
            self.assertNotIn("schema", lay)
            self.assertEqual((lay["version"], lay["generated"], lay["layout_warning"]), (1, True, None))
            self.assertEqual([d["id"] for d in lay["devices"]], [C1, "v1", "hdr", "ws"])   # 只认空压机（老规则）

    def test_auto_on_generates_schema2(self):
        lay = self.layout("1")
        self.assertEqual((lay["schema"], lay["generated"], lay["layout_warning"]), ("newco.twin.site/2", True, None))
        dv = {d["id"]: d for d in lay["devices"]}
        self.assertEqual(set(dv), {C1, X1, "v1", "hdr", "ws"})          # 不认识的类型也上图（通用卡片）；电表不单独出节点
        self.assertEqual((dv[C1]["template"], dv[X1]["template"]), ("compressor.screw", "generic.card"))
        self.assertEqual(dv[C1]["points"]["p_kw"], {"point": f"{M1}:p_total", "status": "active"})
        self.assertEqual(dv[C1]["name"], "测试 " + C1)
        self.assertEqual([i for i in lay["issues"] if i["level"] == "error"], [])

    def test_file_wins_over_auto(self):
        raw = {"version": 1, "station": STATION, "devices": [{"id": "n1", "type": "compressor", "device": C1}], "links": []}
        with self.hand(raw):
            self.assertEqual([d["id"] for d in self.layout("1")["devices"]], ["n1"])

    # ---- 逐项降级 + 隔离 ----
    def marks(self):
        """别站信息：库里的名称、型号，测点编码、读数；拷错的文件里节点本身也带着别站的编码 / 名称 / 型号 / 位号。"""
        return (self.foreign_name, FOREIGN_PT, str(MARK), FOREIGN_DEV + "-node", "别站·文件里的名称", "别站·文件里的型号", "OT-9") + \
            ((self.foreign_model,) if self.foreign_model else ())

    def check_clean(self, raw):
        with self.hand(raw), self.assertLogs("twin", "WARNING") as logs:
            lay = self.layout("1")
            self.fresh()
            live = self.api._twin_live(self.st)
        body = json.dumps([lay, live], ensure_ascii=False, default=str) + "\n".join(logs.output)
        for s in self.marks():
            self.assertNotIn(s, body)
        self.assertNotIn("generated", lay)                                # 没有换成自动图
        self.assertRegex(lay["layout_warning"], r"^手写布局有 \d+ 项与本站对不上")
        return {d["id"]: d for d in lay["devices"]}

    def test_foreign_refs_removed_item_by_item(self):
        """手写布局引用了别站的设备和测点：不再整份作废；引用别站设备的节点整个摘掉，别站测点的绑定去掉，本站的照常。"""
        raw = {"version": 1, "station": STATION, "devices": [
            {"id": "mine", "type": "compressor", "device": C1, "points": {"p_kw": f"{M1}:p_total"}},
            {"id": FOREIGN_DEV + "-node", "type": "compressor", "device": FOREIGN_DEV, "name": "别站·文件里的名称",
             "model": "别站·文件里的型号", "tag": "OT-9", "points": {"p_kw": FOREIGN_PT}},
            {"id": "v1", "type": "tank", "points": {"p": FOREIGN_PT}}],
            "links": [["mine", "v1"], [FOREIGN_DEV + "-node", "v1"]]}
        dv = self.check_clean(raw)
        self.assertEqual(list(dv), ["mine", "v1"])
        self.assertEqual(dv["v1"]["points"], {})
        self.assertEqual(dv["mine"]["points"]["p_kw"]["status"], "active")

    def test_flow_unit_from_point(self):
        """车间流量按测点自己的单位写：从库里的 point.unit 一直带到实时包。"""
        pid, old = self.c.execute("SELECT p.id, p.unit FROM point p JOIN device d ON d.id = p.device_id WHERE d.code = %s AND p.key = 'p_total'", (M1,)).fetchone()
        self.addCleanup(self.c.execute, "UPDATE point SET unit = %s WHERE id = %s", (old, pid))
        raw = {"schema": "newco.twin.site/2", "station": STATION, "assets": [{"id": "w", "template": "zone.workshop", "name": "A 车间"}], "bindings": {"w": {"flow": f"{M1}:p_total"}}, "topology": {"pipes": []}}
        with self.hand(raw):
            for own, want in (("m³/min", "m³/min"), ("m³/h", "m³/h"), ("", "m³/h")):
                self.c.execute("UPDATE point SET unit = %s WHERE id = %s", (own, pid))
                self.fresh()
                self.assertEqual([v["unit"] for v in self.api._twin_live(self.st)["devices"]["w"]["values"]], [want])

    def test_v2_foreign_refs_removed(self):
        """schema 2：先逐项核对、再编译（编译后不再核对一遍），同样钉住。"""
        raw = {"schema": "newco.twin.site/2", "station": STATION, "assets": [
            {"id": "mine", "template": "compressor.screw", "device": C1},
            {"id": FOREIGN_DEV + "-node", "template": "compressor.screw", "device": FOREIGN_DEV, "name": "别站·文件里的名称",
             "model": "别站·文件里的型号", "tag": "OT-9"},
            {"id": "v1", "template": "tank.vertical", "ports": ["in1", "in2", "out"]}],
            "bindings": {"mine": {"p_kw": f"{M1}:p_total"}, FOREIGN_DEV + "-node": {"p_kw": FOREIGN_PT}, "v1": {"p": {"point": FOREIGN_PT}}},
            "topology": {"pipes": [{"from": "mine:out", "to": "v1:in1"}, {"from": FOREIGN_DEV + "-node:out", "to": "v1:in2"}]},
            "views": {"2d": {"nodes": {FOREIGN_DEV + "-node": [100, 100]}}}}
        dv = self.check_clean(raw)
        self.assertEqual(list(dv), ["mine", "v1"])
        self.assertEqual(dv["v1"]["points"], {})
        self.assertEqual(dv["mine"]["points"]["p_kw"]["status"], "active")

    def test_v2_structure_error_still_falls_back(self):
        raw = {"schema": "newco.twin.site/2", "station": STATION, "assets": [{"id": "a", "template": "no.such"}]}
        with self.hand(raw):
            lay = self.layout()
        self.assertTrue(lay["generated"])
        self.assertIn("已改用自动布局", lay["layout_warning"])


if __name__ == "__main__":
    unittest.main()
