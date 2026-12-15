"""P2-09a 型号提交公共库的接口（开关 MODEL_REVIEW，默认关）：规范和实测没过的退回、门槛和有效率怎么算、
哪些设备不算证据、待审核时不能改、越权。要 TEST_DB_DSN；每个用例在 force_rollback 的事务里跑。"""
import os
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock

from psycopg.types.json import Jsonb

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin_models as M
from newco import model_review as R
from tests import test_agent_models_db as T

GOOD = {**T.CONTENT, "manual": "ZZ 用户手册 V1.0", "points": [{**T.CONTENT["points"][0], "range": [0, 100], "expected_interval_s": 60}]}


@unittest.skipUnless(T.DSN, "TEST_DB_DSN 未设置")
class ReviewDbTest(T.AgentModelsDbTest):
    """沿用服务商写型号那套夹具：A、B 两家服务商各一个私有型号，六个角色的账号。"""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"MODEL_REVIEW": "1"})
        p.start()
        self.addCleanup(p.stop)
        # 别的用例刷新过 1 分钟聚合后，水位线以前补插的数据在同一事务里看不到：用同样口径的临时视图代替
        self.su.execute("CREATE TEMP VIEW telemetry_1m AS SELECT point_id, time_bucket('1 minute', time) AS bucket, min(value) FILTER (WHERE quality = 'GOOD') AS min, "
                        "max(value) FILTER (WHERE quality = 'GOOD') AS max, count(*) FILTER (WHERE quality = 'GOOD') AS n_good, count(*) AS n FROM telemetry GROUP BY 1, 2")
        self.su.execute("GRANT SELECT ON pg_temp.telemetry_1m TO newco_api")
        self.x = self.models["A"]
        self.su.execute("UPDATE model_profile SET status = 'retired' WHERE id = %s", (self.x["pub"],))
        self.pid = self.publish(GOOD, 3)
        self.tenant, self.org = self.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        self.end = datetime.now(UTC).replace(second=0, microsecond=0)

    def publish(self, content, ver):
        return self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                      "VALUES (%s, %s, %s, 'modbus', %s, 'published', now()) RETURNING id", self.x["m"], self.x["v"], ver, Jsonb(content))[0]

    def device(self, pid=None, agent=None, hours=26, gap=None, since=48, source="field", step="1 minute", ov=None, **kw):
        """一台在用的设备：since 小时前下发生效，最近 hours 小时每分钟一条；gap = (从, 到) 这几小时没数据。"""
        n, pid = uuid.uuid4().hex[:8], pid or self.pid
        sid = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id, simulated) VALUES (%s, %s, %s, 'zz 站', %s, %s) RETURNING id",
                     self.tenant, self.org, f"zz-{n}", agent or self.A, kw.pop("simulated", None))[0]
        gw = f"zz-gw-{n}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (gw, self.tenant, sid))
        did = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, profile_id, overrides, managed_by) "
                     "VALUES (%s, %s, 'm1', '一号表', 'meter', %s, %s, %s, 'db') RETURNING id", self.tenant, sid, gw, pid, Jsonb(ov or {}))[0]
        self.push(gw, 1, pid, since, source, ov)
        pt = self.q("INSERT INTO point (tenant_id, device_id, key, expected_interval_s) VALUES (%s, %s, 'p_total', 60) RETURNING id", self.tenant, did)[0]
        a, b = gap or (0, 0)
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT t, %s, %s, 12, 'GOOD', 'SYNCED' "
                        "FROM generate_series(%s::timestamptz, %s::timestamptz, %s::interval) t WHERE NOT (t >= %s AND t < %s)",
                        (self.tenant, pt, self.end - timedelta(hours=hours), self.end, step, self.end - timedelta(hours=a), self.end - timedelta(hours=b)))
        return did, gw, pt

    def push(self, gw, seq, pid, hours_ago, source="field", ov=None, until=0):
        """网关从 hours_ago 小时前到 until 小时前跑这份配置：按真拼包的结构（siteconf.build_pack）造配置，每半小时一批上报。"""
        ov, ver = ov or {}, uuid.uuid4().hex[:12]
        tpl = R.siteconf.apply_overrides(self.q("SELECT content FROM model_profile WHERE id = %s", pid)[0], ov)
        dev = {"id": "m1", "template": "t", **({"byte_order": ov["byte_order"]} if "byte_order" in ov else {})}
        cfg = {"data_source": source, "devices": [dev], "profiles": {"t": {"profile_id": pid}}, "templates": {"t": tpl}}
        self.su.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, %s, %s, %s)", (gw, seq, ver, Jsonb(cfg)))
        self.su.execute("DELETE FROM ingest_batch WHERE gateway_id = %s AND ts_recv >= %s AND ts_recv < %s", (gw, *(self.end - timedelta(hours=h) for h in (hours_ago, until))))
        self.batches(gw, ver, hours_ago, until)

    def batches(self, gw, ver, hours_ago, until=0):
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows, ts_recv) "
                        "SELECT %s, %s, gen_random_uuid(), 1, 1, %s, 1, t FROM generate_series(%s::timestamptz, %s::timestamptz - interval '1 second', '30 minutes') t",
                        (self.tenant, gw, ver, self.end - timedelta(hours=hours_ago), self.end - timedelta(hours=until)))

    def gateway(self, did):
        """同一个站里再加一台网关。"""
        return self.q("INSERT INTO gateway (id, tenant_id, station_id) SELECT 'zz-old-' || id, tenant_id, station_id FROM device WHERE id = %s RETURNING id", did)[0]

    def submit(self, who="A", m=None):
        self.su.execute("ALTER TABLE model_submission DISABLE TRIGGER model_submission_guard")
        self.su.execute("UPDATE model_submission SET submitted_at = submitted_at - interval '1 hour'")   # 跳过 30 秒间隔
        self.su.execute("ALTER TABLE model_submission ENABLE TRIGGER model_submission_guard")
        return self.req(who, "POST", f"/{m or self.x['m']}/submissions", json={"confirm": True})

    def other(self, who, method, path, **kw):
        return self.req(who, method, "/../model-submissions" + path, **kw)

    def why(self, r):
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["status"], "need_fix", r.text)
        return "；".join(r.json()["problems"])

    def test_pass_freeze_withdraw(self):
        self.device()
        r = self.submit()
        self.assertEqual((r.status_code, r.json()["status"], r.json()["problems"]), (201, "pending", []), r.text)
        pt = r.json()["evidence"]["profiles"][0]["devices"][0]["points"][0]
        self.assertEqual((pt["key"], pt["ratio"], pt["bad_ratio"], pt["min"], pt["range"], pt["in_range"]), ("p_total", 1, 0, 12, [0, 100], True))
        self.assertEqual(self.submit().status_code, 409)
        self.su.execute("UPDATE device_brand SET owner_agent_id = %s WHERE id = %s", (self.A, self.brand))
        self.assertEqual(self.req("A", "PATCH", f"/brands/{self.brand}", json={"name": "改名"}).json()["code"], "state_changed")
        self.assertNotEqual(R.snapshot(self.su, self.x["m"])["brand"], self.q("SELECT snapshot->'brand' FROM model_submission")[0])   # 品牌改了也比得出来
        self.su.execute("UPDATE device_brand SET owner_agent_id = NULL WHERE id = %s", (self.brand,))
        for method, path, body, _ in self.writes({**self.x, "pub": self.pid}):
            r2 = self.req("A", method, path, json=body)
            self.assertEqual((r2.status_code, r2.json()["code"]), (409, "state_changed"), path)
        self.assertEqual(self.req("platform", "PATCH", f"/{self.x['m']}", json={"note": "平台能改"}).status_code, 200)
        snap = self.q("SELECT snapshot FROM model_submission WHERE id = %s", r.json()["id"])[0]
        self.assertNotEqual(R.snapshot(self.su, self.x["m"]), snap)   # 09b 靠它发现提交后被改过
        sub = f"/{r.json()['id']}/withdraw"
        for who in ("B", "platform", "viewer"):
            self.assertEqual(self.other(who, "POST", sub, json={"confirm": True}).status_code, 403, who)
        self.assertEqual(self.other("A", "POST", sub, json={"confirm": True}).json()["status"], "withdrawn")
        self.assertEqual(self.other("A", "POST", sub, json={"confirm": True}).status_code, 409)
        self.assertEqual(self.req("A", "PATCH", f"/{self.x['m']}", json={"note": "撤回后能改"}).status_code, 200)
        self.assertEqual([r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE target_type = 'model_submission' AND target_id = %s ORDER BY id", (str(r.json()["id"]),))],
                         ["model.submit", "model.submit_withdraw"])

    def test_lint_blocks_before_evidence(self):
        self.device()
        old = self.publish(T.CONTENT, 2 + 2)   # 没写量程和出处；不是最新也要查，通过后别家都能选到
        self.pid = self.publish(GOOD, 5)
        r = self.submit()
        why = self.why(r)
        self.assertIn("v4：测点 p_total 没写量程", why)
        self.assertIn("v4：没写出处", why)
        self.assertNotIn("v5", why)
        self.assertIsNone(r.json()["evidence"])
        self.su.execute("UPDATE model_profile SET status = 'retired' WHERE id = %s", (old,))
        self.assertNotIn("没写", self.why(self.submit()))   # 停用旧版后只剩实测不够（v5 还没设备用）

    def test_evidence_threshold_counts_missing_time(self):
        self.device(gap=(10, 8))   # 24 小时里断了 2 小时：有效率约 92%，收到的数据全是好的
        self.assertRegex(self.why(self.submit()), r"p_total 91\.\d%")
        with mock.patch.dict(os.environ, {"MODEL_REVIEW_MIN_RATIO": "0.9"}):
            self.assertEqual(self.submit().json()["status"], "pending")

    def test_devices_that_prove_nothing(self):
        self.assertIn("没有设备在用", self.why(self.submit()))
        self.device(simulated=True)
        self.device(agent=self.B)
        self.assertIn("没有设备在用", self.why(self.submit()))
        for ov in ({"points": {"p_total": {"scale": 10}}}, {"byte_order": "CDAB"}):
            self.device(ov=ov)
        _, gw, _ = self.device(ov={"points": {"p_total": {"scale": 10}}})   # 一小时前才去掉覆盖：之前的数据是改过倍率采的
        self.push(gw, 2, self.pid, 1)
        self.assertIn("3 台改过倍率", self.why(self.submit()))
        self.device(since=3)   # 网关 3 小时前才开始上报（设备从别的网关挪来的，数据却有一整天）
        _, gw, _ = self.device()
        self.su.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (gw,))   # 现在的网关一批都没报过，数据是以前的
        did, _, _ = self.device()   # 同站另一台网关这段时间也配着这台设备：分不清数据是谁采的
        self.push(self.gateway(did), 1, self.x["pub"], 20, until=10)
        self.device(source="simulated")
        _, gw, _ = self.device()
        self.push(gw, 2, self.x["pub"], 5, until=4)   # 中间换到别的版本，又换回来（不管下发记录最后是什么状态）
        _, gw, _ = self.device()
        self.su.execute("DELETE FROM ingest_batch WHERE gateway_id = %s AND ts_recv >= %s", (gw, self.end - timedelta(hours=2)))
        self.batches(gw, "site-yaml", 2)   # 两小时前切回本机 YAML
        why = self.why(self.submit())
        for x in ("5 台在网关上跑这一版还不满", "1 台所在网关这段时间用过模拟数据", "3 台改过倍率"):
            self.assertIn(x, why)
        did, _, _ = self.device(ov={"points": {"p_total": {"interval_s": 30}}})   # 只改周期不影响
        self.batches(self.gateway(did), "site-yaml", 20)   # 同站别的网关跑本机 YAML 也不影响
        self.assertEqual(self.submit().json()["status"], "pending")

    def test_sparse_data_is_not_enough(self):
        did, _, _ = self.device(step="2 minutes")
        self.su.execute("UPDATE point SET expected_interval_s = 86400 WHERE device_id = %s", (did,))   # 设备覆盖周期会改它：不能拿它当标准
        # 每分钟该有一条，实际两分钟一条：每个时间格都有数据，但只有一半
        self.assertRegex(self.why(self.submit()), r"p_total (50|49\.9)%")

    def test_old_good_device_behind_many_new_ones(self):
        self.device()
        for _ in range(R.MAX_DEVICES + 1):
            self.device(hours=1)
        r = self.submit().json()
        self.assertEqual((r["status"], len(r["evidence"]["profiles"][0]["devices"])), ("pending", R.MAX_DEVICES + 1))

    def test_one_scan_per_gateway(self):
        """同一台网关下很多设备：批次只扫一遍（每秒一批，一天近 9 万行）。"""
        did, gw, _ = self.device(since=3)
        for n in range(30):
            self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, profile_id, managed_by) "
                            "SELECT tenant_id, station_id, %s, 'zz', 'meter', gateway_id, profile_id, 'db' FROM device WHERE id = %s", (f"n{n}", did))
        seen, real = [], R._configs

        def count(c, g, start, stop, cache):
            seen.append(g not in cache)
            return real(c, g, start, stop, cache)
        with mock.patch.object(R, "_configs", count):
            self.assertIn("31 台在网关上跑这一版还不满", self.why(self.submit()))
        self.assertEqual((len(seen), sum(seen)), (31, 1))

    def test_write_racing_with_submit_rolls_back(self):
        """改型号的请求过了第一次检查，提交才建好单：写事务里再查一次，整个回滚。"""
        self.device()
        self.assertEqual(self.submit().json()["status"], "pending")
        real, calls = R.check_frozen, []

        def second_only(c, mid, lock=False):
            calls.append(lock)
            return real(c, mid, lock) if lock else None
        for method, path, body, _ in self.writes({**self.x, "pub": self.pid}):
            with mock.patch.object(R, "check_frozen", second_only):
                self.assertEqual(self.req("A", method, path, json=body).status_code, 409, path)
            self.assertIn(True, calls)
            calls.clear()
        self.assertEqual(R.snapshot(self.su, self.x["m"]), self.q("SELECT snapshot FROM model_submission")[0])

    def test_changed_while_checking(self):
        """取证期间型号被停用：建单前重算快照发现，不建单。"""
        self.device()
        real = R.evidence

        def slow(c, *a):
            self.su.execute("RESET ROLE")
            self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (self.x["m"],))
            self.su.execute("SET ROLE newco_api")
            return real(c, *a)
        with mock.patch.object(R, "evidence", slow):
            self.assertEqual((r := self.submit()).json()["code"], "state_changed", r.text)
        self.assertEqual(self.q("SELECT count(*) FROM model_submission")[0], 0)
        self.assertEqual(self.submit().json()["code"], "conflict")   # 停用的型号不能提交

    def test_two_devices_required(self):
        self.device()
        with mock.patch.dict(os.environ, {"MODEL_REVIEW_MIN_DEVICES": "2"}):
            self.assertIn("只有 1 台", self.why(self.submit()))
            self.device()
            self.assertEqual(self.submit().json()["status"], "pending")

    def test_timeout_is_not_a_failure(self):
        from psycopg.errors import QueryCanceled
        self.device()
        with mock.patch.object(R, "_device", side_effect=QueryCanceled):
            self.assertEqual(self.submit().status_code, 503)
        self.assertEqual(self.q("SELECT count(*) FROM model_submission")[0], 0)

    def test_slow_gateway_is_scanned_once(self):
        """一台网关的批次超时：它下面别的设备不再重扫，后面的网关照样查得到。"""
        self.device()
        did, bad, _ = self.device()
        for n in range(5):
            self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, profile_id, managed_by) "
                            "SELECT tenant_id, station_id, %s, 'zz', 'meter', gateway_id, profile_id, 'db' FROM device WHERE id = %s", (f"n{n}", did))
        self.su.execute("CREATE TEMP SEQUENCE zz_scans")
        self.su.execute("GRANT USAGE ON SEQUENCE pg_temp.zz_scans TO newco_api")
        slow = f"SELECT nextval('zz_scans'), pg_sleep(CASE WHEN %(g)s = '{bad}' THEN 2 ELSE 0 END)"
        with mock.patch.object(R, "QUERY_MS", 300), mock.patch.object(R, "_CONFIGS", f"WITH z AS MATERIALIZED ({slow}) SELECT x.* FROM z, LATERAL ({R._CONFIGS}) x"):
            self.assertEqual(self.submit().json()["status"], "pending")
        self.assertEqual(self.q("SELECT last_value FROM zz_scans")[0], 2)

    def test_who_can_submit_and_see(self):
        for who in ("platform", "B", "tenant_admin", "site_manager", "operator", "viewer"):
            self.assertEqual(self.submit(who).status_code, 403, who)
        self.assertEqual([self.submit(m=m).status_code for m in (self.models["B"]["m"], self.models["pub"]["m"], 10 ** 9)], [403] * 3)
        self.assertEqual(self.req("A", "POST", f"/{self.x['m']}/submissions", json={"confirm": False}).status_code, 400)
        self.why(self.submit())
        self.assertEqual(self.req("A", "POST", f"/{self.x['m']}/submissions", json={"confirm": True}).status_code, 429)
        n = lambda who, q="": (lambda r: len(r.json()["items"]) if r.status_code == 200 else r.status_code)(self.other(who, "GET", q))   # noqa: E731
        self.assertEqual([n("A"), n("B"), n("platform"), n("viewer"), n("A", "?model_id=1")], [1, 0, 1, 403, 0])

    def test_switch_off(self):
        self.device()
        self.submit()
        with mock.patch.dict(os.environ, {"MODEL_REVIEW": "0"}):
            self.assertEqual((self.submit().status_code, self.other("A", "GET", "").status_code), (404, 404))
            self.assertEqual(self.req("A", "PATCH", f"/{self.x['m']}", json={"note": "x"}).status_code, 200)


    # ---------- 平台审核（P2-09b） ----------
    def pending(self):
        self.device()
        r = self.submit()
        self.assertEqual(r.json()["status"], "pending", r.text)
        return r.json()["id"]

    def act(self, sid, act, who="platform", **body):
        return self.other(who, "POST", f"/{sid}/{act}", json={"confirm": True, **body})

    def private_brand(self, name="zz私牌"):
        b = self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, %s, %s) RETURNING id", f"a{self.A}-{uuid.uuid4().hex[:8]}", name, self.A)[0]
        self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (b, self.x["m"]))
        return b

    def model(self, m=None):
        return self.q("SELECT visibility, owner_agent_id, brand_id FROM device_model WHERE id = %s", m or self.x["m"])

    def test_approve(self):
        sid, m = self.pending(), self.x["m"]
        self.assertEqual(self.req("B", "GET", f"/{m}").status_code, 403)
        for who in ("A", "B", "tenant_admin", "viewer"):
            self.assertEqual([self.other(who, "GET", f"/{sid}").status_code, self.act(sid, "approve", who).status_code, self.act(sid, "reject", who, comment="x").status_code], [403] * 3, who)
        d = self.other("platform", "GET", f"/{sid}").json()
        self.assertEqual((d["changed"], d["brand_private"], d["agent_id"], d["snapshot"]["model"]["id"]), ([], False, self.A, m))
        self.assertEqual([x["id"] for x in d["similar"] if x["id"] == self.models["pub"]["m"]], [self.models["pub"]["m"]])   # 同品牌、开头一样
        self.assertFalse(any(x["same_no"] for x in d["similar"]))
        self.assertEqual(self.act(sid, "approve", confirm=False).status_code, 400)
        self.assertEqual(self.act(sid, "approve", brand="publish").status_code, 422)   # 已在公共品牌下
        r = self.act(sid, "approve", comment="可以")
        self.assertEqual((r.status_code, r.json()["status"], r.json()["review_comment"]), (200, "approved", "可以"), r.text)
        self.assertEqual(self.model(), ("public", None, self.brand))
        self.assertEqual(self.q("SELECT count(*) FROM model_spec WHERE model_id = %s AND owner_agent_id IS NOT NULL", m)[0], 0)
        self.assertEqual(self.req("B", "GET", f"/{m}").status_code, 200)
        self.assertEqual(self.req("A", "PATCH", f"/{m}", json={"note": "x"}).status_code, 403)
        self.assertEqual(self.other("A", "GET", "").json()["items"][0]["status"], "approved")
        self.assertEqual([self.act(sid, "approve").status_code, self.act(sid, "reject", comment="x").status_code], [409, 409])
        self.assertEqual(self.req("platform", "PATCH", f"/{m}", json={"note": "平台改"}).status_code, 200)
        self.assertEqual(self.su.execute("SELECT action, agent_id FROM audit_log WHERE action IN ('model.approve', 'model.update') ORDER BY id DESC LIMIT 2").fetchall(),
                         [("model.update", None), ("model.approve", self.A)])
        no = self.q("SELECT model_no FROM device_model WHERE id = %s", m)[0]   # 原服务商以后能再建同号的私有型号
        self.assertEqual(self.req("A", "POST", "", json={"category_code": "zz_am_agent", "brand_id": self.brand, "model_no": no}).status_code, 201)

    def test_reject(self):
        sid = self.pending()
        self.assertEqual([self.act(sid, "reject").status_code, self.act(sid, "reject", comment="  ").status_code], [422, 422])
        self.assertEqual(self.act(10 ** 9, "reject", comment="x").status_code, 404)
        r = self.act(sid, "reject", comment="出处不对")
        self.assertEqual((r.json()["status"], r.json()["review_comment"]), ("rejected", "出处不对"))
        self.assertEqual(self.model()[:2], ("private", self.A))
        self.assertEqual(self.req("A", "PATCH", f"/{self.x['m']}", json={"note": "改好"}).status_code, 200)
        self.assertEqual(self.submit().json()["status"], "pending")
        self.assertEqual([self.other("platform", "GET", f"?status={s}").json()["total"] for s in ("pending", "rejected", "approved")], [1, 1, 0])

    def test_approve_refused_when_changed(self):
        sid = self.pending()
        self.assertEqual(self.req("platform", "PATCH", f"/{self.x['m']}/specs/{self.x['s']}", json={"sort": 9}).status_code, 200)
        self.assertEqual(self.other("platform", "GET", f"/{sid}").json()["changed"], ["规格"])
        r = self.act(sid, "approve")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"), r.text)
        self.assertIn("规格", r.text)
        self.assertEqual((self.q("SELECT status FROM model_submission WHERE id = %s", sid)[0], self.model()[0]), ("pending", "private"))

    def test_approve_number_clash(self):
        """系列、规格四种撞法都拦，前两种库里的唯一索引拦不住。"""
        sid = self.pending()
        mine, spec = self.q("SELECT m.model_no, s.model_no FROM device_model m JOIN model_spec s ON s.model_id = m.id AND s.suffix <> '' WHERE m.id = %s", self.x["m"])
        p = self.models["pub"]
        for table, oid, no in (("model_spec", p["s"], mine), ("device_model", p["m"], spec), ("device_model", p["m"], mine), ("model_spec", p["s"], spec)):
            with self.subTest(table=table, no=no), self.su.transaction(force_rollback=True):
                self.su.execute(f"UPDATE {table} SET model_no = %s WHERE id = %s", (no.lower().replace("-", " "), oid))
                d = self.other("platform", "GET", f"/{sid}").json()
                self.assertEqual((d["similar"][0]["id"], d["similar"][0]["same_no"]), (p["m"], True))
                r = self.act(sid, "approve")
                self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"), r.text)
                self.assertIn("已有同号", r.text)
        self.assertEqual(self.act(sid, "approve").status_code, 200)

    def test_publish_brand_and_sibling(self):
        b = self.private_brand()
        sid = self.pending()
        first, self.x = self.x, self.make(self.A)   # 同一私有品牌下的第二个型号，也在待审核
        self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (b, self.x["m"]))
        self.su.execute("UPDATE model_profile SET status = 'retired' WHERE id = %s", (self.x["pub"],))
        self.pid = self.publish(GOOD, 3)
        sid2, third = self.pending(), self.make(self.A)["m"]
        self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (b, third))
        self.assertTrue(self.other("platform", "GET", f"/{sid}").json()["brand_private"])
        self.assertEqual([self.act(sid, "approve").status_code, self.act(sid, "approve", brand="merge").status_code], [422, 422])
        with self.su.transaction(force_rollback=True):
            self.su.execute("INSERT INTO device_brand (code, name) VALUES ('zz-dup', 'ZZ 私牌')")
            self.assertEqual(self.act(sid, "approve", brand="publish").status_code, 409)
        self.assertEqual(self.act(sid, "approve", brand="publish").status_code, 200)
        self.assertEqual((self.model(first["m"]), self.model(third)), (("public", None, b), ("private", self.A, b)))
        self.assertEqual(self.other("platform", "GET", f"/{sid2}").json()["changed"], [])
        self.assertEqual(self.act(sid2, "approve").status_code, 200)

    def test_merge_brand(self):
        b = self.private_brand()
        sid = self.pending()
        mine = self.make(self.A)   # 这家在目标品牌下还有一个私有型号，规格同号：只和公共的比，不该拦
        no = self.q("SELECT model_no FROM model_spec WHERE id = %s", self.x["s"])[0]
        self.su.execute("UPDATE model_spec SET model_no = %s WHERE id = %s", (no, mine["s"]))
        other = self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES ('zz-b', 'zz 别家', %s) RETURNING id", self.B)[0]
        self.assertEqual([self.act(sid, "approve", brand="merge", brand_id=x).status_code for x in (other, b, 10 ** 9, 10 ** 12)], [422] * 4)
        with self.su.transaction(force_rollback=True):
            self.su.execute("UPDATE device_brand SET status = 'disabled' WHERE id = %s", (self.brand,))
            self.assertEqual(self.act(sid, "approve", brand="merge", brand_id=self.brand).json()["code"], "conflict")
        r = self.act(sid, "approve", brand="merge", brand_id=self.brand)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((self.model(), self.q("SELECT brand_id, owner_agent_id FROM model_spec WHERE id = %s", self.x["s"])), (("public", None, self.brand), (self.brand, None)))
        self.assertEqual(self.q("SELECT owner_agent_id FROM device_brand WHERE id = %s", b)[0], self.A)

    def test_parts_merge_clash_and_switch(self):
        b = self.private_brand()
        sid, m = self.pending(), self.x["m"]
        self.su.execute("UPDATE model_profile SET note = '给张三厂里用的' WHERE id = %s", (self.pid,))
        d = self.other("platform", "GET", f"/{sid}").json()
        self.assertEqual((d["profile_notes"], d["changed"]), ([{"profile_id": self.pid, "variant": "default", "version": 3, "note": "给张三厂里用的"}], []))
        self.assertEqual([d["similar"], [x["id"] for x in self.other("platform", "GET", f"/{sid}?brand_id={self.brand}").json()["similar"] if x["id"] == self.models["pub"]["m"]]],
                         [[], [self.models["pub"]["m"]]])
        for sql, oid, part in (("UPDATE device_model SET note = 'x' WHERE id = %s", m, "型号"), ("UPDATE device_brand SET name = 'zz改' WHERE id = %s", b, "品牌"),
                               ("UPDATE model_variant SET note = 'x' WHERE id = %s", self.x["v"], "用法"), ("UPDATE model_profile SET status = 'retired' WHERE id = %s", self.pid, "已发布的点表")):
            with self.su.transaction(force_rollback=True):
                self.su.execute(sql, (oid,))
                self.assertEqual(self.other("platform", "GET", f"/{sid}").json()["changed"], [part])
        with self.su.transaction(force_rollback=True):
            self.su.execute("UPDATE model_spec SET model_no = (SELECT model_no FROM device_model WHERE id = %s) WHERE id = %s", (m, self.models["pub"]["s"]))
            self.assertEqual(self.act(sid, "approve", brand="merge", brand_id=self.brand).json()["code"], "already_exists")
        with mock.patch.dict(os.environ, {"MODEL_REVIEW": "0"}):
            self.assertEqual([self.other("platform", "GET", f"/{sid}").status_code, self.act(sid, "approve").status_code, self.act(sid, "reject", comment="x").status_code], [404] * 3)

    def test_approved_between_check_and_write(self):
        """服务商的写请求过了归属检查，型号、品牌就转成公共的：写事务里再查归属，403 回滚。平台加规格等锁时型号被并走：409。"""
        b, x = self.private_brand(), {**self.x, "pub": self.pid}
        real, lock = R.check_frozen, M.registry.brand_lock

        def approved(c, mid, lock=False):
            real(c, mid, lock)
            if not lock:
                self.su.execute("UPDATE device_model SET visibility = 'public', owner_agent_id = NULL WHERE id = %s", (mid,))
        for method, path, body, _ in self.writes(x):
            with self.subTest(path=path), self.su.transaction(force_rollback=True), mock.patch.object(R, "check_frozen", approved):
                n = self.q("SELECT count(*) FROM audit_log")[0]
                self.assertEqual((self.req("A", method, path, json=body).status_code, self.q("SELECT count(*) FROM audit_log")[0]), (403, n))
        real_b = R.check_brand_frozen

        def published(c, bid, lock=False):
            real_b(c, bid, lock)
            if not lock:
                self.su.execute("UPDATE device_brand SET owner_agent_id = NULL WHERE id = %s", (bid,))
        with self.su.transaction(force_rollback=True), mock.patch.object(R, "check_brand_frozen", published):
            self.assertEqual(self.req("A", "PATCH", f"/brands/{b}", json={"name": "改名"}).status_code, 403)

        def merged(c, bid):
            lock(c, bid)
            self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (self.brand, x["m"]))
        for method, path, body, _ in self.writes(x):
            if "/specs" in path:
                with self.subTest(path=path), self.su.transaction(force_rollback=True), mock.patch.object(M.registry, "brand_lock", merged):
                    self.assertEqual(self.req("platform", method, path, json=body).json()["code"], "state_changed")

    # ---------- 复制为我的型号（P2-09b） ----------
    def test_copy(self):
        x = self.models["pub"]
        no, sno = self.q("SELECT model_no FROM device_model WHERE id = %s", x["m"])[0], "ZZ-AM-独立号"
        self.su.execute("UPDATE model_variant SET source_template = 'zz_copy' WHERE id = %s", (x["v"],))
        self.su.execute("UPDATE device_model SET verify = 'field', note = '平台备注' WHERE id = %s", (x["m"],))
        self.su.execute("UPDATE model_spec SET model_no = %s, variant_id = %s, sort = 3 WHERE id = %s", (no.lower().replace("-", " ") + "X", x["v"], x["s"]))
        self.su.execute("INSERT INTO model_spec (model_id, suffix, model_no, status) VALUES (%s, 'Y', %s, 'active'), (%s, 'Z', 'ZZ-AM-停用的', 'retired')", (x["m"], sno, x["m"]))
        self.su.execute("INSERT INTO model_variant (model_id, code, note) VALUES (%s, 'unreleased', '平台内部')", (x["m"],))   # 启用但没发布过点表：服务商看不见
        newest = {**T.CONTENT, "manual": "新版"}
        self.su.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at, source) VALUES (%s, %s, 5, 'modbus', %s, 'published', now(), 'ai_import')",
                        (x["m"], x["v"], Jsonb(newest)))
        self.su.execute("INSERT INTO model_variant (model_id, code, status) VALUES (%s, 'old', 'retired')", (x["m"],))
        r = self.req("A", "POST", f"/{x['m']}/copy", json={})
        self.assertEqual((r.status_code, r.json()["model_no"], r.json()["status"], r.json()["verify"]), (201, no, "draft", "manual"), r.text)
        m = r.json()["id"]
        self.assertEqual(self.model(m), ("private", self.A, self.brand))
        vs = self.su.execute("SELECT id, code, source_template FROM model_variant WHERE model_id = %s", (m,)).fetchall()
        self.assertEqual([v[1:] for v in vs], [("default", None)])
        self.assertEqual(self.su.execute("SELECT version, status, content, source, verified_at FROM model_profile WHERE model_id = %s", (m,)).fetchall(),
                         [(1, "draft", newest, "ai_import", None)])   # 只抄已发布的最新一版；AI 整理的来源留着
        self.assertEqual(self.su.execute("SELECT suffix, model_no, variant_id, sort, owner_agent_id FROM model_spec WHERE model_id = %s ORDER BY suffix", (m,)).fetchall(),
                         [("", no, None, 0, self.A), ("X", no + "X", vs[0][0], 3, self.A), ("Y", sno, None, 0, self.A)])
        self.assertEqual(self.q("SELECT detail->>'copied_from', agent_id FROM audit_log WHERE action = 'model.create' ORDER BY id DESC LIMIT 1"), (str(x["m"]), self.A))
        self.assertEqual([self.req(w, "GET", f"/{m}").status_code for w in ("A", "B")], [200, 403])
        self.assertEqual(self.req("A", "POST", f"/{x['m']}/copy", json={}).json()["code"], "already_exists")
        n = self.q("SELECT count(*) FROM device_model")[0]
        self.assertEqual(self.req("A", "POST", f"/{x['m']}/copy", json={"model_no": "ZZ-AM-2"}).json()["code"], "already_exists")   # 独立号的规格撞上第一份
        self.assertEqual(self.q("SELECT count(*) FROM device_model")[0], n)
        self.su.execute("DELETE FROM model_spec WHERE model_id = %s AND suffix = 'Y'", (m,))
        r = self.req("A", "POST", f"/{x['m']}/copy", json={"model_no": " ZZ-AM-2 "})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.q("SELECT model_no FROM model_spec WHERE model_id = %s AND suffix = 'X'", r.json()["id"])[0], "ZZ-AM-2X")
        self.assertEqual(self.req("B", "POST", f"/{x['m']}/copy", json={}).status_code, 201)

    def test_copy_refused(self):
        pub = self.models["pub"]["m"]
        for who in ("platform", "tenant_admin", "viewer"):
            self.assertEqual(self.req(who, "POST", f"/{pub}/copy", json={}).status_code, 403, who)
        self.assertEqual([self.req("A", "POST", f"/{m}/copy", json={}).status_code for m in (self.models["B"]["m"], 10 ** 9, self.x["m"])], [403, 403, 409])
        self.assertEqual([self.req("A", "POST", f"/{pub}/copy", json={"model_no": n}).status_code for n in ("  ", "", "x" * 81)], [422] * 3)
        with self.su.transaction(force_rollback=True), mock.patch.dict(os.environ, {"MODEL_SPEC": "0"}):   # 规格功能关着：看不见的规格不抄，免得占号
            m = self.req("A", "POST", f"/{pub}/copy", json={}).json()["id"]
            self.assertEqual(self.q("SELECT array_agg(suffix) FROM model_spec WHERE model_id = %s", m)[0], [""])
        lock = M.registry.brand_lock

        def retired(c, bid):   # 等锁时平台把它停用了
            lock(c, bid)
            self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (pub,))
        with self.su.transaction(force_rollback=True), mock.patch.object(M.registry, "brand_lock", retired):
            self.assertEqual(self.req("A", "POST", f"/{pub}/copy", json={}).status_code, 403)

        def renamed(c, bid):   # 等锁时平台改了型号号
            lock(c, bid)
            self.su.execute("UPDATE device_model SET model_no = 'ZZ-AM-改' WHERE id = %s", (pub,))
        with self.su.transaction(force_rollback=True), mock.patch.object(M.registry, "brand_lock", renamed):
            self.assertEqual(self.req("A", "POST", f"/{pub}/copy", json={}).json()["code"], "state_changed")
        from newco.api_admin_model_copy import _respec
        self.assertEqual([_respec(x, "AB-C", "新") for x in ("ABC-X", "-a b_c-X", "AB-D", "独立")], ["新-X", "新-X", "AB-D", "独立"])
        self.su.execute("UPDATE device_model SET status = 'draft' WHERE id = %s", (pub,))
        self.assertEqual(self.req("A", "POST", f"/{pub}/copy", json={}).status_code, 403)
        self.su.execute("UPDATE device_model SET status = 'active', category_code = 'zz_am_plat' WHERE id = %s", (pub,))
        self.assertEqual(self.req("A", "POST", f"/{pub}/copy", json={}).status_code, 403)   # 只能由平台建的类别
        with mock.patch.dict(os.environ, {"MODEL_REVIEW": "0"}):
            self.assertEqual(self.req("A", "POST", f"/{pub}/copy", json={}).status_code, 404)
            self.assertNotIn("model_review", self.req("A", "GET", "/../me").json()["features"])
        self.assertIs(self.req("A", "GET", "/../me").json()["features"]["model_review"], True)


# 只借夹具，不重跑父类的用例
for _n in [n for n in dir(T.AgentModelsDbTest) if n.startswith("test_")]:
    setattr(ReviewDbTest, _n, None)
del _n


def load_tests(loader, tests, pattern):   # 「from tests import ...」带进来的父类不在这里跑
    return loader.loadTestsFromTestCase(ReviewDbTest)


if __name__ == "__main__":
    unittest.main()
