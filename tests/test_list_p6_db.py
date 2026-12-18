"""列表分页 P6（项目、许可、网关、设备台账、站点 brief）数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。
许可状态 SQL 与 license.state 逐状态比对（含边界日、月末）；项目状态 / 网关状态 SQL 与原 Python 结果比对；
网关 counts 与筛选无关；配置里的站序仍然生效；逐页翻到底每行恰好一次；facets 不应用本维度；服务商详情不再带 stations。"""
import os
import unittest
from datetime import date, datetime, timedelta

DSN = os.environ.get("TEST_DB_DSN")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ListP6DbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, api_admin, auth, license
        cls.api, cls.adm, cls.auth, cls.lic = api, api_admin, auth, license
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        n = cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.tok),)).rowcount
        assert n == 1, "临时库里没有 platform-admin"

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def get(self, path, _code=200, **p):
        self.client.cookies.clear()
        r = self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, _code, r.text)
        return r.json()

    def text(self, path, **p):
        self.client.cookies.clear()
        return self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok}).text

    def walk(self, path, size, key="id", **p):
        seen, page = [], 1
        while True:
            d = self.get(path, page=page, page_size=size, **p)
            if not d["items"]:
                break
            seen += [x[key] for x in d["items"]]
            page += 1
        self.assertEqual(len(seen), len(set(seen)), f"{path}: 有重复")
        self.assertEqual(len(seen), d["total"])
        return seen

    # ---------- 许可状态：SQL 与 license.state 逐个比对 ----------
    def test_license_state_sql_matches_python(self):
        sql = (f"SELECT {self.adm.LIC_STATE_SQL} FROM (VALUES (%(id)s::bigint, %(kind)s::text, %(end)s::date)) l(license_id, kind, ends_on) "
               "CROSS JOIN (VALUES (%(stage)s::text)) s(stage)")   # P1-07：没有许可行时按阶段分未开通 / 已停用
        seen = set()
        for today in (date(2026, 11, 16), date(2026, 8, 31), date(2027, 2, 28), date(2027, 3, 1), date(2028, 2, 29)):
            cases = [(None, None, None), (1, "internal", None), (1, "internal", today - timedelta(days=400))]
            cases += [(1, k, today + timedelta(days=dd)) for k in ("paid", "trial") for dd in range(-200, 45)]
            for (lid, kind, end), stg in [(x, "delivered") for x in cases] + [((None, None, None), "lead"), ((None, None, None), "signed"),
                                                                              ((1, "paid", today), "lead")]:
                want = self.lic.state(today, None if lid is None else {"kind": kind, "ends_on": end}, stg == "lead")
                got = self.su.execute(sql, {"id": lid, "kind": kind, "end": end, "stage": stg, "_today": today}).fetchone()[0]
                self.assertEqual(got, want, f"today={today} kind={kind} ends_on={end} stage={stg}")
                seen.add(want)
        self.assertEqual(seen, set(self.lic.STATES))   # 五种状态都覆盖到（正常、即将到期、宽限、停用、待归档）

    # ---------- 项目 ----------
    def _stable(self, dim, get, *reqs):
        """在线口径是「网关 30 秒内上报」，库里的上报时间是别的用例写的：某个站正好在 30 秒边界上时，
        前后两次请求会一个算在线、一个算离线（CI 偶发红过一次）。所以在筛选请求前后各取一次全表，
        两次一致才拿来比；不一致说明中间有站跨过了边界，重来（一个站只会跨一次，最多重来两次）。
        前提：用例串行跑（unittest discover），本用例运行期间没人写 ingest_batch，状态只会单调变化（在线→离线、许可随日期往后）。"""
        for _ in range(3):
            before = self.get("/api/admin/projects", page_size=100)
            out = [self.get("/api/admin/projects", **q) for q in reqs]
            after = self.get("/api/admin/projects", page_size=100)
            if [(p["id"], get(p)) for p in before["items"]] == [(p["id"], get(p)) for p in after["items"]]:
                return before, out
        self.fail(f"{dim}：全表连续 3 次在请求前后不一致")

    def test_projects_status_and_license_filters_match_python(self):
        for dim, vals, get in (("status", ("pending", "online", "offline"), lambda p: p["status"]),
                               ("license_state", self.lic.STATES, lambda p: p["license"]["state"])):
            for v in vals:
                with self.subTest(dim=dim, v=v):
                    allp, (got, fq) = self._stable(dim, get, dict(page_size=100, **{dim: v}), dict(page_size=1, facets=dim, **{dim: vals[0]}))
                    self.assertEqual(len(allp["items"]), allp["total"])
                    want = {p["id"] for p in allp["items"] if get(p) == v}   # 行里的值仍由 Python（license.info）算
                    self.assertEqual({p["id"] for p in got["items"]}, want)
                    self.assertEqual(fq["facets"][dim].get(v, 0), len(want))   # facets 不应用本维度
        allp, (two,) = self._stable("status", lambda p: p["status"], dict(page_size=100, status="online,offline"))
        self.assertEqual(two["total"], sum(1 for p in allp["items"] if p["status"] != "pending"))

    def test_projects_station_order_and_paging(self):
        allp = self.get("/api/admin/projects", page_size=100)["items"]
        want = sorted(allp, key=lambda p: self.api.station_sort_key(p["code"], p["id"]))
        self.assertEqual([p["id"] for p in allp], [p["id"] for p in want])   # 配置里的站序仍然生效
        self.assertEqual(self.walk("/api/admin/projects", 2), [p["id"] for p in allp])
        beyond = self.get("/api/admin/projects", page=999, page_size=20)
        self.assertEqual((beyond["items"], beyond["total"]), ([], len(allp)))
        names = [p["name"] for p in self.get("/api/admin/projects", page_size=100, sort="name")["items"]]
        self.assertEqual(len(names), len(allp))
        p0 = allp[0]
        hit = self.get("/api/admin/projects", page_size=100, q=p0["code"].upper())["items"]
        self.assertIn(p0["id"], [p["id"] for p in hit])
        brief = self.get("/api/admin/projects", page_size=100, view="brief")["items"]
        # P1-07：brief 带 stage（登记网关的项目下拉按阶段筛 / 显示，P1-08 用）
        self.assertEqual({tuple(sorted(b)) for b in brief}, {("agent_id", "code", "id", "name", "stage")})
        self.get("/api/admin/projects", 400, status="bogus")
        self.get("/api/admin/projects", 400, sort="bogus")
        self.get("/api/admin/projects", 400, agent_id="x")

    def test_agent_detail_projects_tab(self):
        ag = self.get("/api/admin/agents", page_size=100)["items"]
        a = max(ag, key=lambda x: x["project_count"])
        d = self.get(f"/api/admin/agents/{a['id']}")
        self.assertNotIn("stations", d)
        want = {r[0] for r in self.su.execute("SELECT id FROM station WHERE agent_id = %s", (a["id"],))}
        got = self.walk("/api/admin/projects", 1, agent_id=str(a["id"]))
        self.assertEqual(set(got), want)
        self.assertEqual(len(got), d["project_count"])

    # ---------- 许可 ----------
    def test_licenses_list(self):
        allp = self.get("/api/admin/projects", page_size=100)["items"]
        d = self.get("/api/admin/licenses", page_size=100, facets="state", state="active")
        self.assertIn("enforced", d)
        self.assertIn("today", d)
        allp_state = {p["id"]: p["license"]["state"] for p in allp}
        for s in self.lic.STATES:
            got = {x["station_id"] for x in self.get("/api/admin/licenses", page_size=100, state=s)["items"]}
            self.assertEqual(got, {i for i, v in allp_state.items() if v == s}, s)
            self.assertEqual(d["facets"]["state"].get(s, 0), len(got))
        self.assertEqual(self.walk("/api/admin/licenses", 2, key="station_id"), [p["id"] for p in allp])
        ends = [x["ends_on"] or "9999" for x in self.get("/api/admin/licenses", page_size=100, sort="ends_on")["items"]]
        self.assertEqual(ends, sorted(ends))

    # ---------- 网关 ----------
    def test_gateways_status_counts_and_order(self):
        # 在线判定是 15 秒窗口：前面测试刚写过 ingest_batch 的网关会在翻页途中由在线变离线，排序位置变了就重复 / 漏行（CI 偶发）。
        # 测的是计数口径和分页稳定性，不是阈值本身，这里把窗口放大
        from unittest import mock
        from newco import monitor
        self.enterContext(mock.patch.object(monitor, "STALE_MIN_S", 10 ** 9))
        with self.pool.connection() as c:
            py = {g["id"]: g["status"] for g in self.adm._gateway_rows(c, [], [])}   # 原 Python 口径
        base = self.get("/api/admin/gateways", page_size=100)
        self.assertEqual({g["id"]: g["status"] for g in base["items"]}, py)
        self.assertEqual(base["counts"], {k: sum(1 for v in py.values() if v == k) for k in ("online", "offline", "pending")})
        rank = {"offline": 0, "pending": 1, "online": 2}
        ranks = [rank[g["status"]] for g in base["items"]]
        self.assertEqual(ranks, sorted(ranks))   # 离线在前
        for s in ("online", "offline", "pending"):
            d = self.get("/api/admin/gateways", page_size=100, status=s)
            self.assertEqual(d["counts"], base["counts"])   # counts 与筛选无关
            self.assertEqual(d["total"], base["counts"][s])
            self.assertTrue(all(g["status"] == s for g in d["items"]))
        self.assertEqual(self.get("/api/admin/gateways", page_size=1, q="zz-no-such")["counts"], base["counts"])
        self.walk("/api/admin/gateways", 1)
        if base["items"]:
            sid = base["items"][0]["project"]["id"]
            d = self.get("/api/admin/gateways", page_size=100, station_id=sid)
            self.assertEqual(sum(d["counts"].values()), d["total"])
            self.assertTrue(all(g["project"]["id"] == sid for g in d["items"]))

    # ---------- 设备台账 ----------
    def test_devices_list(self):
        # 台账 = 当前在用的设备：已移出项目的（status = retired，别的用例会留下几台）不列，下面的期望都只数在用的
        live = "status <> 'retired'"
        n = self.su.execute(f"SELECT count(*) FROM device WHERE {live}").fetchone()[0]
        ids = self.walk("/api/admin/devices", 3)
        self.assertEqual(len(ids), n)
        gone = [r[0] for r in self.su.execute("SELECT id FROM device WHERE status = 'retired'").fetchall()]
        self.assertFalse(set(gone) & set(ids))   # 已移出的一台都不在台账里
        d = self.get("/api/admin/devices", page_size=100, facets="kind,station_id", kind="meter")
        self.assertTrue(all(x["kind"] == "meter" for x in d["items"]))
        want = dict(self.su.execute(f"SELECT kind, count(*) FROM device WHERE {live} GROUP BY 1").fetchall())
        self.assertEqual(d["facets"]["kind"], {k: v for k, v in want.items()})   # 不应用 kind 自己的筛选
        g = self.su.execute(f"SELECT gateway_id, count(*) FROM device WHERE gateway_id IS NOT NULL AND {live} GROUP BY 1 LIMIT 1").fetchone()
        if g:
            self.assertEqual(self.get("/api/admin/devices", page_size=1, gateway_id=g[0])["total"], g[1])
        self.assertEqual(len(self.get("/api/admin/devices", page_size=100, sort="-last_seen_at")["items"]), min(n, 100))
        self.get("/api/admin/devices", 400, kind="bogus")
        r = self.su.execute("SELECT d.id, d.code, d.gateway_id FROM device d WHERE d.code IS NOT NULL AND d.gateway_id IS NOT NULL "
                            "AND d.status <> 'retired' LIMIT 1").fetchone()
        if r:   # q 按设备编码、网关编号各搜一次（q 曾因列数超限 500）
            self.assertIn(r[0], [x["id"] for x in self.get("/api/admin/devices", page_size=100, q=r[1].upper())["items"]])
            self.assertIn(r[0], self.walk("/api/admin/devices", 50, q=r[2]))

    def test_devices_by_area(self):
        """按区域筛（含下级）和按区域数台数：只在一个项目里数；别家项目的区域筛不出东西。"""
        url, live = "/api/admin/devices", "status <> 'retired'"
        sids = [r[0] for r in self.su.execute(f"SELECT station_id FROM device WHERE {live} GROUP BY 1 HAVING count(*) >= 4 ORDER BY 1 LIMIT 2").fetchall()]
        self.assertEqual(len(sids), 2)
        sid, other = sids
        ids = [r[0] for r in self.su.execute(f"SELECT id FROM device WHERE station_id = %s AND {live} ORDER BY id", (sid,)).fetchall()]
        was = self.su.execute("SELECT id, area_id FROM device WHERE station_id = ANY(%s)", (sids,)).fetchall()

        def area(s, name, parent=None):
            return self.su.execute("INSERT INTO station_area (station_id, parent_id, name, kind) VALUES (%s, %s, %s, 'other') RETURNING id", (s, parent, name)).fetchone()[0]
        a = area(sid, "zz 楼")
        b, o = area(sid, "zz 层", a), area(other, "zz 别家")
        fed = None
        try:
            self.su.execute("UPDATE device SET area_id = NULL WHERE station_id = ANY(%s)", (sids,))
            plain = ({"page_size": 100, "facets": "kind,station_id"}, {"station_id": f"{sid},{other}", "sort": "-name", "page_size": 5}, {"station_id": sid, "q": "1"}, {"kind": "meter", "facets": "kind"})
            fed = self.su.execute("INSERT INTO point (tenant_id, device_id, key) SELECT tenant_id, id, 'zz_area' FROM device WHERE id = %s RETURNING id", (ids[0],)).fetchone()[0]
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - interval '3 hours', tenant_id, id, 1, 'GOOD', 'SYNCED' FROM point WHERE id = %s", (fed,))
            before = [self.text(url, **p) for p in plain]
            self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (a, ids[0]))
            self.su.execute("UPDATE device SET area_id = %s WHERE id = ANY(%s)", (b, ids[1:3]))
            self.su.execute("UPDATE device SET area_id = %s WHERE id = (SELECT min(id) FROM device WHERE station_id = %s)", (o, other))
            got = lambda **p: {x["id"] for x in self.get(url, page_size=100, station_id=sid, **p)["items"]}   # noqa: E731
            self.assertEqual(got(area_id=a), set(ids[:3]))          # 含下级
            self.assertEqual(got(area_id=b), set(ids[1:3]))
            self.assertEqual(got(area_id="none"), set(ids[3:]))
            self.assertEqual(got(area_id=f"{b},none"), set(ids[1:]))
            self.assertEqual(got(area_id=o), set())                 # 别家项目的区域
            d = self.get(url, page_size=1, station_id=sid, facets="area_id,kind", area_id=b)
            self.assertEqual(d["facets"]["area_id"], {str(a): 1, str(b): 2, "none": len(ids) - 3})   # 直接所在，不应用自己的筛选
            self.assertEqual(sum(d["facets"]["kind"].values()), 2)
            self.get(url, 400, facets="area_id")
            self.get(url, 400, facets="area_id", station_id=f"{sid},{other}")
            self.get(url, 400, area_id="1;drop")
            self.get(url, 400, area_id="99999999999999999999")
            # 不带 area_id：设备划没划区域，响应一个字都不差（和划区域之前比），值、顺序、计数对着库
            self.assertEqual([self.text(url, **p) for p in plain], before)
            p = self.get(url, page_size=100, station_id=sid, facets="kind,station_id", sort="name")
            self.assertEqual(set(p), {"items", "page", "page_size", "total", "facets"})
            rows = self.su.execute("SELECT d.id, d.code, d.name, d.kind, coalesce(nullif(d.model, ''), m.model_no), d.gateway_id, coalesce(g.name, d.gateway_id), s.id, s.code, s.name, t.name, "
                                   "(SELECT count(*) FROM point p WHERE p.device_id = d.id), a.id, a.asset_code FROM device d JOIN station s ON s.id = d.station_id JOIN tenant t ON t.id = s.tenant_id "
                                   "LEFT JOIN gateway g ON g.id = d.gateway_id LEFT JOIN device_model m ON m.id = d.model_id LEFT JOIN device_asset a ON a.id = d.asset_id "
                                   f"WHERE d.station_id = %s AND d.{live} ORDER BY coalesce(d.name, ''), d.id", (sid,)).fetchall()
            last = dict(self.su.execute("SELECT p.device_id, max(t.time) FROM point p JOIN telemetry t ON t.point_id = p.id WHERE p.device_id = ANY(%s) AND t.time > now() - interval '7 days' GROUP BY 1", (ids,)).fetchall())
            self.assertTrue(last)   # 有数据的设备带最近时间，不是全空着比
            stamp = lambda v: v and int(datetime.fromisoformat(v).timestamp())   # noqa: E731
            self.assertEqual([{**{k: v for k, v in x.items() if k != "spec"}, "last_data_at": stamp(x["last_data_at"])} for x in p["items"]],
                             [{"id": r[0], "code": r[1], "name": r[2], "kind": r[3], "kind_name": self.adm.DEVICE_KINDS.get(r[3], r[3]), "model": r[4], "gateway": {"id": r[5], "name": r[6]} if r[5] else None,
                               "project": {"id": r[7], "code": r[8], "name": r[9]}, "tenant_name": r[10], "points": r[11], "asset": {"id": r[12], "asset_code": r[13]} if r[12] else None,
                               "last_data_at": int(last[r[0]].timestamp()) if r[0] in last else None} for r in rows])
            self.assertEqual((p["total"], sum(p["facets"]["kind"].values()), p["facets"]["station_id"][str(sid)]), (len(ids), len(ids), len(ids)))
            # 可见范围仍然管着：看不到这个项目的账号，拿着区域 id 也筛不出
            blind = self.su.execute("SELECT u.login FROM users u WHERE u.status = 'active' AND u.login = 'east'").fetchone()
            self.assertIsNotNone(blind)
            tok, keep = self.auth.new_token(), self.tok
            self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = 'east'", (self.auth.token_hash(tok),))
            self.tok = tok
            try:
                seen = {x["project"]["id"] for x in self.get(url, page_size=100)["items"]}
                for s, x in ((sid, a), (other, o)):
                    if s not in seen:
                        self.assertEqual(self.get(url, area_id=x)["total"], 0)
                self.assertTrue({sid, other} - seen)
            finally:
                self.tok = keep
                self.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (self.auth.token_hash(tok),))
        finally:
            if fed:
                self.su.execute("DELETE FROM telemetry WHERE point_id = %s", (fed,))
                self.su.execute("DELETE FROM point WHERE id = %s", (fed,))
            for i, x in was:
                self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (x, i))
            self.su.execute("DELETE FROM station_area WHERE id = ANY(%s)", ([b, a, o],))

    # ---------- 站点 brief ----------
    def test_stations_brief(self):
        full = self.get("/api/stations")["stations"]
        b = self.get("/api/stations", view="brief")["items"]
        self.assertEqual([x["id"] for x in b], [x["id"] for x in full])
        code = full[0]["code"]
        hit = self.get("/api/stations", view="brief", q=code.upper())["items"]
        self.assertIn(full[0]["id"], [x["id"] for x in hit])
        self.assertTrue(all(code.lower() in (x["code"] + x["name"]).lower() for x in hit))
        self.assertIn("tree", self.get("/api/stations", q=code))


class StableHelperTest(unittest.TestCase):
    """不连库：_stable 的重试按设计工作（Codex 第 1 轮必须修）。用假的 get 按顺序吐结果，不依赖真实时间。"""

    def run_stable(self, seq):
        test = self
        calls = []

        class Fake:
            def get(self, path, **q):
                calls.append(q)
                return seq[len(calls) - 1]

            def fail(self, msg):
                test.fail_msg = msg
                raise AssertionError(msg)
        return ListP6DbTest._stable(Fake(), "status", lambda p: p["status"], {"status": "offline"}), calls

    def test_retries_until_before_equals_after(self):
        on, off = {"items": [{"id": 1, "status": "online"}]}, {"items": [{"id": 1, "status": "offline"}]}
        f1, f2 = {"items": []}, {"items": [{"id": 1}]}
        (allp, out), calls = self.run_stable([on, f1, off, off, f2, off])   # 第一轮中间跨了边界 → 用第二轮
        self.assertIs(allp, off)
        self.assertEqual(out, [f2])
        self.assertEqual(len(calls), 6)

    def test_gives_up_after_three(self):
        a, b = {"items": [{"id": 1, "status": "online"}]}, {"items": [{"id": 1, "status": "offline"}]}
        with self.assertRaises(AssertionError):
            self.run_stable([a, {}, b] * 3)
        self.assertIn("3 次", self.fail_msg)
