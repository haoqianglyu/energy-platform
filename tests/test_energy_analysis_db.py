"""P1-15 用能分析：小时聚合 SQL 真跑、两个看板接口、权限（客户侧可见范围、越权、开关、产品模块、年费许可）、总览今日电量口径。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_energy_analysis_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有 TimescaleDB 临时库）。自己建站（借演示站的租户和组织节点）、用完删掉；
接口走 newco_api 账号的连接池（同时验证库授权够用）。往过去的时间写的数据，要补算一次 telemetry_1h 连续聚合才看得到。
"""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_energy as AE
from newco import energy as E

DSN = os.environ.get("TEST_DB_DSN")
SH = ZoneInfo("Asia/Shanghai")
DAY = datetime(2026, 1, 5, tzinfo=SH)            # 统计的那一天（北京时间）
CUSTOMER = ("demo-admin", "east", "demo-operator", "viewer", "lab")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class EnergyAnalysisDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._env = {k: os.environ.get(k) for k in ("ENERGY_CONFIG", "PRODUCT_ENFORCE", "LICENSE_ENFORCE")}
        os.environ.update({"ENERGY_CONFIG": "1", "PRODUCT_ENFORCE": "0", "LICENSE_ENFORCE": "0"})
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=3, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.stations, cls.tokens = [], {}
        cls.addClassCleanup(cls._finish)
        for login in ("platform-admin", *CUSTOMER):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.tenant, cls.ou = cls.su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'").fetchone()
        cls.sub = dict(cls.su.execute("SELECT name, id FROM energy_subitem WHERE station_id IS NULL").fetchall())
        cls.build_day_station()

    @classmethod
    def _finish(cls):
        try:
            sids = cls.stations
            if sids:
                cls.su.execute("DELETE FROM telemetry WHERE point_id IN (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
                               "WHERE d.station_id = ANY(%s))", (sids,))
                cls.su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = ANY(%s))", (sids,))
                cls.su.execute("UPDATE device SET measures_device_id = NULL, area_id = NULL WHERE station_id = ANY(%s)", (sids,))
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            for k, v in cls._env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    # ---------- 造数据 ----------
    @classmethod
    def q(cls, sql, *a):
        return cls.su.execute(sql, a).fetchone()

    @classmethod
    def station(cls, name="测试站·用能分析"):
        code = f"zz-ea-{uuid.uuid4().hex[:8]}"
        sid = cls.q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, %s) RETURNING id",
                    cls.tenant, cls.ou, code, name)[0]
        cls.stations.append(sid)
        return {"id": sid, "code": code, "tz": "Asia/Shanghai"}

    @classmethod
    def dev(cls, st, code, kind="meter", rated="{}", measures=None):
        return cls.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated, measures_device_id) "
                     "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING id", cls.tenant, st["id"], code, "测试 " + code, kind, rated, measures)[0]

    @classmethod
    def point(cls, did, key):
        return cls.q("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, %s, 'active', 60) "
                     "RETURNING id", cls.tenant, did, key)[0]

    @classmethod
    def cfg(cls, did, **cols):
        keys = ", ".join(cols)
        cls.su.execute(f"INSERT INTO energy_meter (device_id, {keys}) VALUES (%s, {', '.join(['%s'] * len(cols))})",
                       (did, *cols.values()))

    @classmethod
    def feed(cls, pid, t0, t1, value_at, step=timedelta(minutes=5), skip=lambda t: False):
        with cls.su.cursor().copy("COPY telemetry (time, tenant_id, point_id, value, quality, time_quality) FROM STDIN") as cp:
            t = t0
            while t < t1:
                if not skip(t):
                    cp.write_row((t, cls.tenant, pid, value_at(t), "GOOD", "SYNCED"))
                t += step

    @classmethod
    def counter(cls, kw, start=10000.0, base=None, drop_after=None):
        base = base or DAY - timedelta(hours=1)
        return lambda t: start + kw * (t - base) / timedelta(hours=1) - (5000.0 if drop_after and t >= drop_after else 0.0)

    @classmethod
    def refresh(cls, t0, t1):
        # 参数要显式写类型：t1 = None（刷到最新）时 TimescaleDB 推不出 $2 的类型（IndeterminateDatatype）
        cls.su.execute("CALL refresh_continuous_aggregate('telemetry_1h', %s::timestamptz, %s::timestamptz)", (t0, t1))

    @classmethod
    def build_day_station(cls):
        """2026-01-05 一整天（北京时间），从前一小时开始写，5 分钟一条：
        两块总表 100 + 50 kW；分表 ch（暖通 / 主机，计量 1# 冷机，在一车间）40 kW；hv2（暖通，没细分）10 kW、缺 06 点那小时；
        pw（动力 / 空压，max_kw 50）30 kW、10 点读数回退 5000；unc（没有配置行）5 kW；est（其他，只有功率）20 kW。"""
        st = cls.st = cls.station()
        a0, a1 = DAY - timedelta(hours=1), DAY + timedelta(days=1)
        cls.area = cls.q("INSERT INTO station_area (station_id, name, kind) VALUES (%s, '一车间', 'workshop') RETURNING id", st["id"])[0]
        chiller = cls.dev(st, "zz-ch-1", kind="other", rated='{"rated_kw": 200}')
        cls.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (cls.area, chiller))
        spec = [("main-1", 100, dict(is_total=True)), ("main-2", 50, dict(is_total=True)),
                ("m-ch", 40, dict(category_code="hvac", subitem_id=cls.sub["主机"])), ("m-hv2", 10, dict(category_code="hvac")),
                ("m-pw", 30, dict(category_code="power", subitem_id=cls.sub["空压"], max_kw=50)), ("m-unc", 5, None)]
        cls.ids = {}
        for code, kw, conf in spec:
            did = cls.ids[code] = cls.dev(st, code, measures=chiller if code == "m-ch" else None)
            if conf is not None:
                cls.cfg(did, **conf)
            kwargs = {}
            if code == "m-hv2":
                kwargs["skip"] = lambda t: DAY + timedelta(hours=6) <= t < DAY + timedelta(hours=7)
            cls.feed(cls.point(did, E.E_KEY), a0, a1, cls.counter(kw, drop_after=DAY + timedelta(hours=10, minutes=30) if code == "m-pw" else None),
                     **kwargs)
        est = cls.ids["m-est"] = cls.dev(st, "m-est")
        cls.cfg(est, category_code="other")
        cls.feed(cls.point(est, E.P_KEY), a0, a1, lambda t: 20.0)
        cls.refresh(a0 - timedelta(hours=1), a1 + timedelta(hours=1))

    # ---------- 请求 ----------
    def get(self, path, who="platform-admin", **params):
        self.client.cookies.clear()
        return self.client.get(path, params=params, cookies={self.auth.COOKIE: self.tokens[who]})

    def bd(self, who="platform-admin", st=None, **params):
        params.setdefault("start", "2026-01-05")
        params.setdefault("end", "2026-01-05")
        return self.get(f"/api/stations/{(st or self.st)['code']}/energy/breakdown", who, **params)

    def fresh(self):
        with api._cache_lock:
            api._cache.clear()
        with AE._cache_lock:
            AE._cache.clear()

    # ---------- 计算（SQL 真跑） ----------
    def test_breakdown_by_category_real_sql(self):
        r = self.bd()
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertAlmostEqual(d["total"]["kwh"], 3600.0, places=2)               # 两块总表相加
        self.assertEqual((d["total"]["meters"], d["total"]["source"], d["no_total"]), (2, "total_meters", False))
        hv2 = 22 * 10 + 10 * 55 / 60                                              # 缺一小时；后一小时只算小时内
        classified = 960 + hv2 + 23 * 30 + 480
        self.assertAlmostEqual(d["classified"]["kwh"], classified, places=2)
        self.assertAlmostEqual(d["unclassified"]["kwh"], 3600 - classified, places=2)
        items = {i["key"]: i for i in d["items"]}
        self.assertEqual(sorted(items), ["hvac", "other", "power"])
        self.assertEqual((items["hvac"]["incomplete"], items["hvac"]["meters"]), (True, 2))
        self.assertAlmostEqual(items["hvac"]["coverage"], 47 / 48, places=4)
        self.assertEqual((items["power"]["jumps"], items["power"]["incomplete"]), (1, False))
        self.assertTrue(items["other"]["estimated"])
        self.assertAlmostEqual(items["other"]["kwh"], 480.0, places=2)
        self.assertEqual(d["start"], "2026-01-05T00:00:00+08:00")
        self.assertEqual(d["prev"]["start"], "2026-01-04T00:00:00+08:00")
        self.assertTrue(d["prev"]["incomplete"])                                   # 前一天只有 23 点那小时

    def test_breakdown_drilldown_and_area(self):
        d = self.bd(by="subitem", category="hvac").json()
        self.assertEqual([(i["key"], i["name"]) for i in d["items"]], [(str(self.sub["主机"]), "主机"), ("none", "未细分")])
        d = self.bd(by="device", category="hvac", subitem=str(self.sub["主机"])).json()
        self.assertEqual([(i["meter_code"], i["name"], i["device_code"]) for i in d["items"]], [("m-ch", "测试 zz-ch-1", "zz-ch-1")])
        self.assertAlmostEqual(d["items"][0]["avg_kw"], 40.0, places=2)
        d = self.bd(by="device", category="hvac", subitem="none").json()
        self.assertEqual([i["meter_code"] for i in d["items"]], ["m-hv2"])
        d = self.bd(by="device", category="hvac", subitem="00" + str(self.sub["主机"])).json()   # 前导零别名规范成同一个 id（Codex 第 1 轮）
        self.assertEqual((d["subitem"], [i["meter_code"] for i in d["items"]]), (str(self.sub["主机"]), ["m-ch"]))
        self.assertEqual(self.bd(by="device", category="hvac", subitem="０" + str(self.sub["主机"])).status_code, 400)
        d = self.bd(by="area").json()
        got = {i["key"]: (i["name"], i["meters"]) for i in d["items"]}
        self.assertEqual(got, {str(self.area): ("一车间", 1), "none": ("未划区域", 4)})   # 计量对象的区域
        for bad in ({"by": "subitem"}, {"by": "category", "category": "hvac"}, {"by": "device"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.bd(**bad).status_code, 400)
        self.assertEqual(self.bd(by="subitem", category="nope").status_code, 404)
        self.assertEqual(self.bd(by="device", category="power", subitem=str(self.sub["主机"])).status_code, 404)
        self.assertEqual(self.bd(start="2026-01-06", end="2026-01-05").json()["code"], "invalid_time_range")
        self.assertEqual(self.bd(range="today", start="2026-01-05").status_code, 400)

    def test_breakdown_by_meter(self):
        """by=meter：每块在用电表一项，总表、没有配置行的分表（未归类）也在；不带 category / subitem（AI 问询查按天电量用）。"""
        d = self.bd(by="meter").json()
        got = {i["meter_code"]: i for i in d["items"]}
        self.assertEqual(sorted(got), sorted(["main-1", "main-2", "m-ch", "m-hv2", "m-pw", "m-unc", "m-est"]))
        self.assertAlmostEqual(got["main-1"]["kwh"], 2400.0, places=2)
        self.assertAlmostEqual(got["m-unc"]["kwh"], 120.0, places=2)
        self.assertEqual((got["m-ch"]["device_code"], got["m-unc"]["device_code"]), ("zz-ch-1", None))
        self.assertEqual((got["m-hv2"]["incomplete"], got["m-pw"]["jumps"], got["m-est"]["estimated"]), (True, 1, True))
        self.assertAlmostEqual(got["main-2"]["avg_kw"], 50.0, places=2)
        self.assertEqual(d["by"], "meter")
        denom = max(d["total"]["kwh"], sum(i["kwh"] for k, i in got.items() if not k.startswith("main-")))   # 同 by=area
        self.assertAlmostEqual(got["m-unc"]["share"], round(got["m-unc"]["kwh"] / denom, 4), places=4)
        self.assertGreater(sum(i["share"] for i in d["items"]), 1)                 # 总表和分表都在：各项不可相加
        # 已移出的电表不出现（同其他切分：只算在用的）
        st = self.station()
        a, b = self.dev(st, "r-a"), self.dev(st, "r-b")
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (b,))
        self.assertEqual([i["meter_code"] for i in self.bd(st=st, by="meter").json()["items"]], ["r-a"])
        for bad in ({"by": "meter", "category": "hvac"}, {"by": "meter", "subitem": "none"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.bd(**bad).status_code, 400)

    def test_trend_day_and_hour(self):
        r = self.get(f"/api/stations/{self.st['code']}/energy/trend", start="2026-01-04", end="2026-01-05", interval="day")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["buckets"], ["2026-01-04T00:00:00+08:00", "2026-01-05T00:00:00+08:00"])
        self.assertEqual([s["key"] for s in d["series"]], ["hvac", "power", "other", E.UNCLASSIFIED])
        self.assertAlmostEqual(d["total"]["kwh"][1], 3600.0, places=2)
        self.assertAlmostEqual(sum(s["kwh"][1] for s in d["series"]), 3600.0, places=2)   # 堆起来 = 总用电
        h = self.get(f"/api/stations/{self.st['code']}/energy/trend", start="2026-01-05", end="2026-01-05", interval="hour").json()
        self.assertEqual(len(h["buckets"]), 24)
        hv = h["series"][0]
        self.assertEqual((hv["incomplete"][6], hv["incomplete"][7]), (True, False))
        self.assertAlmostEqual(hv["kwh"][7], 40 + 10 * 55 / 60, places=2)
        long = self.get(f"/api/stations/{self.st['code']}/energy/trend", start="2025-11-01", end="2026-01-05", interval="hour")
        self.assertEqual(long.status_code, 400)

    def test_no_total_and_over_total(self):
        st = self.station()
        a, b = self.dev(st, "s-a"), self.dev(st, "s-b")
        self.cfg(a, category_code="hvac")
        a0, a1 = DAY - timedelta(hours=1), DAY + timedelta(days=1)
        self.feed(self.point(a, E.E_KEY), a0, a1, self.counter(10))
        self.feed(self.point(b, E.E_KEY), a0, a1, self.counter(5))
        self.refresh(a0 - timedelta(hours=1), a1 + timedelta(hours=1))
        d = self.bd(st=st).json()
        self.assertEqual((d["no_total"], d["no_total_message"], d["unclassified"]), (True, E.NO_TOTAL_MSG, None))
        self.assertAlmostEqual(d["total"]["kwh"], 360.0, places=2)
        self.assertEqual([i["key"] for i in d["items"]], ["hvac", E.UNCATEGORIZED])
        # 加一块很小的总表：分表之和远超总表 → 未分项不给数、over_total
        t = self.dev(st, "s-main")
        self.cfg(t, is_total=True)
        self.feed(self.point(t, E.E_KEY), a0, a1, self.counter(1))
        self.refresh(a0 - timedelta(hours=1), a1 + timedelta(hours=1))
        self.fresh()
        d = self.bd(st=st).json()
        self.assertEqual((d["unclassified"]["kwh"], d["unclassified"]["over_total"], d["unclassified"]["message"]),
                         (None, True, E.OVER_TOTAL_MSG))

    # ---------- 权限 ----------
    def test_customer_scope_and_out_of_scope(self):
        """客户侧：看得到这个站的账号 200，看不到的 403（不在可见范围）；平台管理员 200。"""
        seen = {True: 0, False: 0}
        for who in CUSTOMER:
            with self.subTest(who=who):
                vis = {x["code"] for x in self.get("/api/stations", who, view="brief").json()["items"]}
                r = self.bd(who)
                self.assertEqual(r.status_code, 200 if self.st["code"] in vis else 403, r.text)
                seen[self.st["code"] in vis] += 1
                t = self.get(f"/api/stations/{self.st['code']}/energy/trend", who, range="7d")
                self.assertEqual(t.status_code, 200 if self.st["code"] in vis else 403)
        self.assertTrue(seen[True] and seen[False], seen)   # 两种情况都覆盖到
        self.assertEqual(self.get("/api/stations/zz-no-such-station/energy/breakdown").status_code, 404)

    def test_computed_at_kept_by_cache(self):
        """60 秒内同样的参数：返回同一次结果，computed_at 不变；自定义日期每次现算。"""
        t = [datetime(2026, 1, 5, 10, 0, tzinfo=SH)]
        real = AE._window
        with mock.patch.object(AE, "_window", lambda st, r, s, e: real(st, r, s, e, now=t[0])):
            for path in ("breakdown", "trend"):
                at = lambda **q: self.get(f"/api/stations/{self.st['code']}/energy/{path}", **q).json()["computed_at"]   # noqa: B023, E731
                t[0] = datetime(2026, 1, 5, 10, 0, tzinfo=SH)
                self.assertEqual((at(range="7d"), at(start="2026-01-04", end="2026-01-05")), ("2026-01-05T10:00:00+08:00",) * 2)
                t[0] += timedelta(seconds=40)
                self.assertEqual(at(range="7d"), "2026-01-05T10:00:00+08:00")
                self.assertEqual(at(start="2026-01-04", end="2026-01-05"), "2026-01-05T10:00:40+08:00")

    def test_feature_switch(self):
        self.assertIs(self.get("/api/stations").json()["energy_config"], True)   # P1-16：看板按它显隐用能分析
        with mock.patch.dict(os.environ, {"ENERGY_CONFIG": "0"}):
            self.assertIs(self.get("/api/stations").json()["energy_config"], False)
            r = self.bd()
            self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"]), (404, "feature_disabled", "用能分析未开启"))
            self.assertEqual(self.get(f"/api/stations/{self.st['code']}/energy/trend").status_code, 404)

    def test_product_module_gate(self):
        """PRODUCT_ENFORCE=1：项目只开通设备运维 → 403 product_not_enabled；开通能源管理 → 200；开关关时不拦。"""
        st = self.station()
        lid = self.q("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, '{ops}') "
                     "RETURNING id", st["id"])[0]
        self.assertEqual(self.bd(st=st).status_code, 200)
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
            r = self.bd(st=st)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "product_not_enabled"))
            self.assertEqual(self.get(f"/api/stations/{st['code']}/energy/trend").status_code, 403)
            self.su.execute("UPDATE station_license SET products = '{energy}' WHERE id = %s", (lid,))
            self.fresh()
            self.assertEqual(self.bd(st=st).status_code, 200)

    def test_license_suspended_not_blocked(self):
        """年费许可同历史曲线等看板接口：许可停了（没有许可行的已签站 = suspended）也照常返回；AI 接口这时 402（对照）。"""
        st = self.station()
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            self.assertEqual(self.get(f"/api/sites/{st['code']}/ai/latest").status_code, 402)
            self.assertEqual(self.bd(st=st).status_code, 200)
            self.assertEqual(self.get(f"/api/stations/{st['code']}/energy/trend").status_code, 200)

    # ---------- 总览今日电量 ----------
    def today_station(self, totals, subs, dead=(), nopoint=(), now=None):
        """「今天」的数据（站点时区 0 点前一小时到 now，5 分钟一条）。now 缺省 = 真实现在（接口冒烟用）；核心断言用固定时刻。
        返回站和每块表的期望值（末值相邻相减，整段等于末条 − 0 点前那小时末条）。dead = 有电能测点但没数；nopoint = 没有任何测点。"""
        st = self.station("测试站·今日电量")
        now = now or datetime.now(SH)
        t0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        a0 = t0 - timedelta(hours=1)
        want = {}
        for code, kw, total in [(c, k, True) for c, k in totals] + [(c, k, False) for c, k in subs]:
            did = self.dev(st, code)
            self.cfg(did, **(dict(is_total=True, max_kw=200) if total else dict(category_code="hvac", max_kw=200)))
            if code in nopoint:
                continue
            if code in dead:
                self.point(did, E.E_KEY)
                continue
            f = self.counter(kw, base=a0)
            self.feed(self.point(did, E.E_KEY), a0, now, f)
            last = a0 + ((now - a0) // timedelta(minutes=5)) * timedelta(minutes=5)
            if last >= now:
                last -= timedelta(minutes=5)
            want[code] = f(last) - f(t0 - timedelta(minutes=5))
        self.refresh(a0 - timedelta(hours=1), None)
        self.fresh()
        return st, want

    FIXED = datetime(2026, 1, 8, 15, 20, tzinfo=SH)   # 固定「现在」：不受跑测试时刻（整点、0 点附近）影响

    def today(self, st):
        with self.pool.connection() as c:
            return E.today(c, st["id"], SH, now=self.FIXED)

    def test_today_total_meters_summed(self):
        st, want = self.today_station([("main-a", 60), ("main-b", 40)], [("sub-x", 30), ("sub-y", 5)], now=self.FIXED)
        r = self.today(st)
        self.assertEqual((r["source"], r["partial"], r["no_point_meters"]), ("total_meters", None, 0))
        self.assertAlmostEqual(r["kwh"], 100 * (15 + 20 / 60), places=2)   # 末条 15:15 − 0 点前末条 23:55
        self.assertAlmostEqual(r["kwh"], want["main-a"] + want["main-b"], places=2)

    def test_today_without_total_missing_and_no_point(self):
        st, want = self.today_station([], [("sub-x", 30), ("sub-y", 5)], now=self.FIXED)
        r = self.today(st)
        self.assertEqual(r["source"], "all_meters")
        self.assertAlmostEqual(r["kwh"], want["sub-x"] + want["sub-y"], places=2)
        # 有电能测点、今天一条数都没有：不把其余表的和当全站，给小计
        st2, want2 = self.today_station([], [("sub-x", 30), ("sub-dead", 5)], dead=("sub-dead",), now=self.FIXED)
        r = self.today(st2)
        self.assertIsNone(r["kwh"])
        self.assertEqual((r["partial"]["covered"], r["partial"]["of"]), (1, 2))
        self.assertAlmostEqual(r["partial"]["subtotal"], round(want2["sub-x"], 2), places=1)
        # 一个测点都没有的表（建了还没配点表）：不参与、另报个数，今日电量照常（评审建议 1）
        st3, want3 = self.today_station([], [("sub-x", 30), ("sub-empty", 5)], nopoint=("sub-empty",), now=self.FIXED)
        r = self.today(st3)
        self.assertEqual(r["no_point_meters"], 1)
        self.assertAlmostEqual(r["kwh"], want3["sub-x"], places=2)
        # 唯一的总表没有测点：照样是总表，按「有表没数」——不给全站数，也不悄悄退回分表之和（第 2 轮必须修 1）
        st4, _ = self.today_station([("main-empty", 100)], [("sub-x", 30)], nopoint=("main-empty",), now=self.FIXED)
        r = self.today(st4)
        self.assertEqual((r["source"], r["kwh"], r["partial"], r["no_point_meters"]), ("total_meters", None, None, 0))

    def breakdown_today(self, st):
        tz, now, t0, t1, p0, p1 = AE._window(st, "today", None, None, now=self.FIXED)
        with self.pool.connection() as c:
            return AE.breakdown_data(c, st, tz, now, t0, t1, p0, p1, "category", None, None)

    def test_two_totals_one_without_points_and_same_pick_as_breakdown(self):
        """两块总表其中一块还没有测点（新加的第二路进线）：今日电量不把另一块当全站，给小计；
        用能分析同一站同一时刻取的是同一批表（pick_total），总用电标数据不全。"""
        st, want = self.today_station([("main-a", 60), ("main-new", 40)], [("sub-x", 30)], nopoint=("main-new",), now=self.FIXED)
        r = self.today(st)
        self.assertEqual((r["source"], r["kwh"]), ("total_meters", None))
        self.assertEqual((r["partial"]["covered"], r["partial"]["of"]), (1, 2))
        self.assertAlmostEqual(r["partial"]["subtotal"], round(want["main-a"], 2), places=1)
        d = self.breakdown_today(st)
        self.assertEqual((d["total"]["source"], d["total"]["meters"], d["total"]["incomplete"]), ("total_meters", 2, True))
        self.assertAlmostEqual(d["total"]["kwh"], r["partial"]["subtotal"], places=1)
        # 数据完整的站：两边数字相同
        st2, _ = self.today_station([("main-a", 60), ("main-b", 40)], [("sub-x", 30)], now=self.FIXED)
        r2, d2 = self.today(st2), self.breakdown_today(st2)
        self.assertEqual((d2["total"]["source"], d2["total"]["meters"], d2["total"]["incomplete"]), ("total_meters", 2, False))
        self.assertAlmostEqual(d2["total"]["kwh"], r2["kwh"], places=2)
        # 没有总表、有一块没测点的分表：两边都跳过它，都报 1
        st3, _ = self.today_station([], [("sub-x", 30), ("sub-empty", 5)], nopoint=("sub-empty",), now=self.FIXED)
        r3, d3 = self.today(st3), self.breakdown_today(st3)
        self.assertEqual((r3["no_point_meters"], d3["no_point_meters"], d3["total"]["meters"]), (1, 1, 1))
        self.assertAlmostEqual(d3["total"]["kwh"], r3["kwh"], places=2)

    def test_overview_smoke(self):
        """总览接口冒烟（真实现在）：口径字段带出来，数值 = 总表之和。"""
        st, want = self.today_station([("main-a", 60), ("main-b", 40)], [("sub-x", 30)], nopoint=())
        k = self.get("/api/overview", station_id=st["code"]).json()["kpis"]
        self.assertEqual((k["energy_today_source"], k["energy_today_partial"], k["energy_today_no_point_meters"]), ("total_meters", None, 0))
        self.assertAlmostEqual(k["energy_today_kwh"], want["main-a"] + want["main-b"], delta=0.11)

if __name__ == "__main__":
    unittest.main()
