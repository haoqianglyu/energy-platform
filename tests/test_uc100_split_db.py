"""一个 UC100 接几块电表 + 低频网关在线判断（开关 UC100_SPLIT）的库用例：真的走接口配入、改、移出、移回、拼包、下发，
并逐种情况比对普通网关的在线判断和改动前的写法完全一样。没设 TEST_DB_DSN 时跳过。自己建站，用完删。"""
import os
import unittest
import uuid
from unittest import mock

from newco import api, api_admin, auth, cfgcheck, diag, diag_task, registry, siteconf
from tests.test_uc100_split import EUI, EUI2, SPLIT

DSN = os.environ.get("TEST_DB_DSN")
RULES = {"gateway_offline": {"severity": "critical", "max_age_s": 30}, "point_stale": {"severity": "warning", "max_age_s": 60}}
# 改动前的写法，原样留着做对照
OLD_STATION = ("(SELECT max(b.ts_recv) > now() - interval '30 seconds' FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id "
               "WHERE g.station_id = s.id AND b.ts_recv > now() - interval '10 minutes')")
OLD_GATEWAY = ("SELECT g.id, coalesce(extract(epoch FROM now() - (SELECT max(b.ts_recv) FROM ingest_batch b WHERE b.gateway_id = g.id "
               "AND b.ts_recv > now() - interval '30 days')) < 15, false) FROM gateway g WHERE g.station_id = %s")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class Uc100DbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool
        cls.enterClassContext(mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "UC100_SPLIT": "1", "CONFIG_PUSH": "1"}))
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=3, open=True, kwargs={"autocommit": True},
                                  configure=lambda c: c.execute("SET ROLE newco_api"))
        cls.enterClassContext(mock.patch.object(api, "pool", cls.pool))
        cls.client, cls.tokens, cls.sids = TestClient(api.app), {}, []
        for login in ("platform-admin", "agent_demo", "demo-admin", "lab", "demo-operator", "viewer"):   # 六个角色各一个
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' FROM users "
                           "WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.addClassCleanup(cls.finish)
        with cls.pool.connection() as c:
            registry.import_models(c, registry.load_templates())
        cls.mid = cls.q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id WHERE v.source_template = 'dtsu666'")[0]
        cls.su.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE model_id = %s AND status = 'draft'", (cls.mid,))
        cls.agent = cls.q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.tenant, cls.ou = cls.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        # 分表点表走真实的建用法 → 存草稿 → 发布；发布时间最新，顺带验证不会被自动配上
        cls.vid = cls.req("POST", f"/api/admin/models/{cls.mid}/variants", {"code": f"uc{uuid.uuid4().hex[:6]}", "name": "UC100 分表"}, 201)["id"]
        cls.vids = [cls.vid]
        cls.pid = cls.req("POST", f"/api/admin/models/{cls.mid}/profiles", {"variant_id": cls.vid, "content": SPLIT}, 201)["id"]
        cls.req("POST", f"/api/admin/models/profiles/{cls.pid}/publish", {"confirm": True}, 200)

    @classmethod
    def q(cls, sql, *a):
        return cls.su.execute(sql, a).fetchone()

    @classmethod
    def req(cls, method, path, body=None, code=200, who="platform-admin"):
        cls.client.cookies.clear()
        r = cls.client.request(method, path, json=body, cookies={auth.COOKIE: cls.tokens[who]})
        if r.status_code != code:
            raise AssertionError((r.status_code, r.text))
        return r.json()

    @classmethod
    def finish(cls):
        su, sids = cls.su, cls.sids
        gws = [r[0] for r in su.execute("SELECT id FROM gateway WHERE station_id = ANY(%s)", (sids,)).fetchall()]
        devs = [r[0] for r in su.execute("SELECT id FROM device WHERE station_id = ANY(%s)", (sids,)).fetchall()]
        with su.transaction():
            su.execute("SET LOCAL session_replication_role = replica")   # 履历、配置版本、发布过的点表不许删，测试自己造的临时关掉触发器清
            su.execute("DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id = ANY(%s))", (devs,))
            su.execute("DELETE FROM point WHERE device_id = ANY(%s)", (devs,))
            su.execute("DELETE FROM device_asset_event WHERE station_id = ANY(%s)", (sids,))
            su.execute("DELETE FROM device_asset WHERE device_id = ANY(%s) OR station_id = ANY(%s)", (devs, sids))
            su.execute("DELETE FROM device WHERE id = ANY(%s)", (devs,))
            for t in ("gateway_config_push", "gateway_config_state", "gateway_config", "gateway_bus", "ingest_batch"):
                su.execute(f"DELETE FROM {t} WHERE gateway_id = ANY(%s)", (gws,))
            su.execute("DELETE FROM gateway WHERE id = ANY(%s)", (gws,))
            su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))
            su.execute("DELETE FROM model_profile WHERE variant_id = ANY(%s)", (cls.vids,))
            su.execute("DELETE FROM model_variant WHERE id = ANY(%s)", (cls.vids,))
        su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([auth.token_hash(t) for t in cls.tokens.values()],))
        cls.pool.close()
        su.close()

    def setUp(self):
        code = f"st-uc{uuid.uuid4().hex[:6]}"
        self.sid = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, 'UC100 测试', %s) RETURNING id",
                          self.tenant, self.ou, code, self.agent)[0]
        self.sids.append(self.sid)

    def gw(self, *buses):
        gid = f"gw-uc{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source, caps) VALUES (%s, %s, %s, '测试', 'active', 'db', "
                        "'{\"config.v1\": true}')", (gid, self.tenant, self.sid))
        for b, drv in buses:
            self.req("POST", f"/api/admin/gateways/{gid}/buses", {"code": b, "driver": drv, "params": {"link": "tcp", "host": "x", "port": 1883}
                                                                  if drv != "lorawan_ug65" else {"host": "x", "port": 1883}}, 201)
        return gid

    def add(self, gid, code, conn, status=201, bus="lora", **kw):
        body = {"code": code, "name": code, "gateway_id": gid, "bus": bus, "conn": conn, "model": {"model_id": self.mid, "ownership": "customer"}, **kw}
        return self.req("POST", f"/api/admin/projects/{self.sid}/config-devices", body, status)

    def split(self, gid, code, start, status=201, eui=EUI):
        return self.add(gid, code, {"dev_eui": eui, **({} if start is None else {"channel_start": start})}, status, profile_id=self.pid)

    # ---------- 分表 ----------
    def test_three_meters_flow(self):
        gid = self.gw(("lora", "lorawan_ug65"), ("b1", "modbus_tcp"))
        ids = [self.split(gid, f"m{i}", s)["id"] for i, s in enumerate((1, 11, 21))]
        for start, word in ((5, "占用"), (None, "channel_start"), (24, "channel_start")):
            self.assertIn(word, str(self.split(gid, "bad", start, 422)["detail"]))
        self.split(gid, "other", 5, eui=EUI2)
        # 接线还是 Modbus 的同型号：不带 profile_id 照旧配上 Modbus 点表，不会被刚发布的分表点表抢走
        wired = self.add(gid, "wired", {"unit_id": 1}, bus="b1")
        self.assertNotEqual(wired["profile_id"], self.pid)
        self.assertEqual(self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": 120}, 409)["code"], "gateway_wired")
        self.assertIn("channel_start", str(self.add(gid, "w2", {"unit_id": 2, "channel_start": 1}, 422, bus="b1")["detail"]))
        # 每块表各有自己的标准测点，周期按点表的 120 秒写
        for i in ids:
            self.assertEqual(dict(self.su.execute("SELECT key, expected_interval_s FROM point WHERE device_id = %s", (i,)).fetchall()),
                             dict.fromkeys([p["key"] for p in SPLIT["points"]], 120))
        # 改到别的表占着的通道不行，改到空着的可以；移出再移回沿用
        self.req("PATCH", f"/api/admin/config-devices/{ids[2]}", {"conn": {"dev_eui": EUI, "channel_start": 15}}, 422)
        self.req("PATCH", f"/api/admin/config-devices/{ids[2]}", {"conn": {"dev_eui": EUI, "channel_start": 22}})
        self.req("PATCH", f"/api/admin/config-devices/{ids[2]}", {"conn": {"dev_eui": EUI}}, 422)
        self.req("PATCH", f"/api/admin/config-devices/{ids[2]}", {"overrides": {"params": {"uc100_split": False}}}, 422)
        self.req("POST", f"/api/admin/config-devices/{ids[1]}/remove", {"confirm": "m1", "reason": "测试"})
        self.req("POST", f"/api/admin/config-devices/{ids[1]}/restore", {"bus": "lora"})
        with self.pool.connection() as c:
            pack, errs = siteconf.build_pack(c, gid)
        self.assertEqual((errs, pack["min_gateway_version"]), ([], cfgcheck.UC100_MIN_GATEWAY))
        self.assertEqual({d["id"]: d.get("channel_start") for d in pack["devices"]}, {"m0": 1, "m1": 11, "m2": 22, "other": 5, "wired": None})
        # 下发：旧程序没有这个能力 → 409 说清楚要升级；有了就能下发
        self.req("POST", f"/api/admin/gateways/{gid}/configs", {"note": ""}, 201)
        self.su.execute("INSERT INTO configd_heartbeat (id, beat_at, pushing) VALUES (1, now(), true) ON CONFLICT (id) DO UPDATE SET beat_at = now(), pushing = true")
        r = self.req("POST", f"/api/admin/gateways/{gid}/config-push", {"confirm": gid}, 409)
        self.assertEqual(r["code"], "gateway_caps_missing")
        self.assertIn(cfgcheck.UC100_MIN_GATEWAY, r["detail"])
        self.su.execute("UPDATE gateway SET caps = caps || '{\"uc100.split.v1\": true}' WHERE id = %s", (gid,))
        # 关掉开关：开着时提交的版本不能再下发，也不能回滚过去
        with mock.patch.dict(os.environ, {"UC100_SPLIT": "0"}):
            self.assertIn("UC100_SPLIT", str(self.req("POST", f"/api/admin/gateways/{gid}/config-push", {"confirm": gid}, 422)["detail"]))
        push = self.req("POST", f"/api/admin/gateways/{gid}/config-push", {"confirm": gid}, 202)["id"]
        self.su.execute("UPDATE gateway_config_push SET status = 'applied', finished_at = now() WHERE id = %s", (push,))
        with mock.patch.dict(os.environ, {"UC100_SPLIT": "0"}):
            self.assertIn("UC100_SPLIT", str(self.req("POST", f"/api/admin/gateways/{gid}/config-rollback", {"confirm": gid, "to_seq": 1}, 422)["detail"]))

    def test_replace_keeps_wiring(self):
        """分表的表换成只有普通 LoRa 点表的型号：当场拒绝，不留下一台提交不了的设备。"""
        other = self.q("SELECT id FROM device_model WHERE model_no = 'DDSU666'")[0]
        vid = self.req("POST", f"/api/admin/models/{other}/variants", {"code": f"uc{uuid.uuid4().hex[:6]}", "name": "LoRa"}, 201)["id"]
        self.vids.append(vid)
        plain = {"transport": "lorawan", "decoder": "milesight_uc100", "points": [{"key": "p_total", "field": "modbus_chn_1", "unit": "kW"}]}
        pid = self.req("POST", f"/api/admin/models/{other}/profiles", {"variant_id": vid, "content": plain}, 201)["id"]
        self.req("POST", f"/api/admin/models/profiles/{pid}/publish", {"confirm": True})
        gid = self.gw(("lora", "lorawan_ug65"))
        did = self.split(gid, "m0", 1)["id"]
        with mock.patch.dict(os.environ, {"MODEL_SPEC": "1"}):
            r = self.req("POST", f"/api/admin/config-devices/{did}/replace", {"model": {"model_id": other, "ownership": "customer"}, "old_to": "repair"}, 422)
        self.assertIn("channel_start", r["detail"])
        self.assertEqual(self.q("SELECT model_id, profile_id FROM device WHERE id = %s", did), (self.mid, self.pid))

    def test_switch_off(self):
        gid = self.gw(("lora", "lorawan_ug65"))
        self.split(gid, "m0", 1)
        self.assertIs(self.req("GET", "/api/admin/me")["features"]["uc100_split"], True)
        with mock.patch.dict(os.environ, {"UC100_SPLIT": "0"}):
            self.assertIn("UC100_SPLIT", self.split(gid, "m1", 11, 422)["detail"])
            self.assertNotIn("uc100_split", self.req("GET", "/api/admin/me")["features"])
            self.assertNotIn("low_freq_period_s", self.req("GET", f"/api/admin/gateways/{gid}"))
            self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": 120}, 404)
            self.su.execute("UPDATE gateway SET low_freq_period_s = 120 WHERE id = %s", (gid,))
            self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": None})     # 关着也能取消
            self.assertIsNone(self.q("SELECT low_freq_period_s FROM gateway WHERE id = %s", gid)[0])
            with self.pool.connection() as c:
                self.assertIn("UC100_SPLIT", "；".join(siteconf.build_pack(c, gid)[1]))

    # ---------- 在线判断 ----------
    def batch(self, gid, age):
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 1, 1, 1, now() - make_interval(secs => %s))", (self.tenant, gid, uuid.uuid4(), age))

    def dev(self, gid, code):
        did = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id) VALUES (%s, %s, %s, %s, 'meter', %s) RETURNING id",
                     self.tenant, self.sid, code, code, gid)[0]
        return self.q("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, 'p_total', 'active', 60) RETURNING id",
                      self.tenant, did)[0]

    def sample(self, pid, age):
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - make_interval(secs => %s), tenant_id, id, 1, 'GOOD', 'SYNCED' FROM point WHERE id = %s", (age, pid))

    def states(self, gid):
        """同一时刻：网关列表、实时页、项目列表、告警。"""
        with self.pool.connection() as c:
            row = api_admin._gateway_rows(c, ["g.id = %s"], [gid])[0]["status"]
            sql = c.execute(f"SELECT x.st FROM {api_admin.GATEWAY_FROM} WHERE x.id = %(g)s", {"_stale": 15, "g": gid}).fetchone()[0]
            on = api._gateway_on(c, self.sid)[gid]
            st = c.execute(f"SELECT {api.STATION_ONLINE_SQL} FROM station s WHERE s.id = %s", (self.sid,)).fetchone()[0]
            gws = [r[0] for r in c.execute("SELECT id FROM gateway WHERE station_id = %s", (self.sid,)).fetchall()]
            snap = diag_task.alarm_snapshot(c, {"id": self.sid, "gateways": gws}, RULES, None)
        self.assertEqual((row, on), (sql, row == "online"))
        return row, st, diag.eval_alarms(snap, RULES)

    def test_ordinary_gateway_same_as_before(self):
        gid = self.gw()
        self.dev(gid, "d")
        for age in (None, 90000, 700, 590, 31, 29, 16, 14, 0):
            with self.subTest(age=age):
                if age is not None:
                    self.batch(gid, age)
                with self.pool.connection() as c:
                    old = c.execute(f"SELECT {OLD_STATION}, {api.STATION_ONLINE_SQL} FROM station s WHERE s.id = %s", (self.sid,)).fetchone()
                    self.assertEqual(old[0], old[1])   # NULL / false / true 都一样
                    self.assertEqual(dict(c.execute(OLD_GATEWAY, (self.sid,)).fetchall()), api._gateway_on(c, self.sid))
                _, _, out = self.states(gid)
                self.assertEqual(("gateway_offline", gid) in out, age is not None and age > 30)
                if age == 31:
                    self.assertEqual((out[("gateway_offline", gid)]["threshold"], out[("gateway_offline", gid)]["desc"]), (30, "已 31 s 无上报，阈值 30 s"))

    def test_low_freq(self):
        gid = self.gw()
        pid = self.dev(gid, "lora")
        self.batch(gid, 100)
        self.sample(pid, 100)
        self.assertEqual(self.states(gid)[:2], ("offline", False))
        for who in ("agent_demo", "demo-admin", "lab", "demo-operator", "viewer"):
            self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": 60}, 403, who=who)
        for bad in (30, 601):
            self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": bad}, 422)
        self.assertEqual(self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": 60})["low_freq_period_s"], 60)
        self.assertEqual(self.req("GET", f"/api/admin/gateways/{gid}")["low_freq_period_s"], 60)
        self.assertEqual(self.states(gid)[:2], ("online", True))
        self.assertNotIn(("gateway_offline", gid), self.states(gid)[2])
        # 断了 181 秒以上：离线；这时补传进来一批旧数据（入库时间是现在、采样时间是旧的），不会判回在线
        self.su.execute("DELETE FROM telemetry WHERE point_id = %s", (pid,))
        self.sample(pid, 185)
        self.batch(gid, 0)
        row, st, out = self.states(gid)
        self.assertEqual((row, st, out[("gateway_offline", gid)]["threshold"]), ("offline", False, 180))
        # 采样时刻跑到将来（网关时钟错）不算；来了一条新的就恢复；取消登记回到原来的判法
        self.sample(pid, -60)
        self.assertEqual(self.states(gid)[0], "offline")
        self.sample(pid, 1)
        self.assertEqual(self.states(gid)[0], "online")
        self.req("POST", f"/api/admin/gateways/{gid}/low-freq", {"period_s": None})
        self.assertIsNone(self.q("SELECT grace_s FROM gateway_live WHERE id = %s", gid)[0])

    def test_mixed_station(self):
        """同一个站：低频网关离线只压它自己名下的告警；有线网关离线照旧整站压住，也不会沾到低频网关的宽限。"""
        low, wired = self.gw(), self.gw()
        pl, pw = self.dev(low, "lora"), self.dev(wired, "wired")
        self.req("POST", f"/api/admin/gateways/{low}/low-freq", {"period_s": 60})
        self.batch(low, 400)
        self.batch(wired, 1)
        self.sample(pl, 400)
        self.sample(pw, 400)
        out = self.states(low)[2]
        self.assertEqual({k for k in out if k[0] != "lora_offline"}, {("gateway_offline", low), ("point_stale", "wired")})
        self.sample(pl, 50)
        self.assertEqual(self.states(low)[:2], ("online", True))
        self.su.execute("UPDATE ingest_batch SET ts_recv = now() - interval '40 seconds' WHERE gateway_id = %s", (wired,))
        out = self.states(wired)
        self.assertEqual((out[0], set(out[2])), ("offline", {("gateway_offline", wired)}))

    def test_scene_station(self):
        """场景站（冷站这类）：低频网关离线时，有线设备的场景告警照判；有线网关离线照旧整站不判。"""
        low, wired = self.gw(), self.gw()
        pl = self.dev(low, "lora")
        self.dev(wired, "wired")
        self.req("POST", f"/api/admin/gateways/{low}/low-freq", {"period_s": 60})
        self.sample(pl, 400)
        self.batch(wired, 1)
        w = diag_task.Worker(self.pool, [(self.tenant, self.q("SELECT code FROM station WHERE id = %s", self.sid)[0])])
        sc = {"alarms": [{"rule": "zz_fault", "subject": "wired", "severity": "critical", "title": "zz", "value": "x", "op": ">", "threshold": 0, "bool": True}]}

        def active():
            with mock.patch.multiple(diag_task.scene_mod, module_of=lambda code: "chiller", load_scene=lambda code: sc, latest_env=lambda *a: {"x": 1.0},
                                     staging_recent=lambda *a: False), mock.patch.object(diag_task, "apply_alarms") as ap:
                w.run_alarms()
            return {k for k in ap.call_args[0][2] if k[0] in ("gateway_offline", "zz_fault")}
        self.assertEqual(active(), {("gateway_offline", low), ("zz_fault", "wired")})
        self.su.execute("UPDATE ingest_batch SET ts_recv = now() - interval '40 seconds' WHERE gateway_id = %s", (wired,))
        self.assertEqual(active(), {("gateway_offline", low), ("gateway_offline", wired)})


if __name__ == "__main__":
    unittest.main()
