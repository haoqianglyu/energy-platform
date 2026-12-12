"""P2-30a 点表 AI 导入的逐格确认、存草稿、「AI 整理，未实测」标记（问题 N12）。纯函数 review_state 不连库；库用例要 TEST_DB_DSN。"""
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import auth
from newco.api_admin_import import review_state

DSN = os.environ.get("TEST_DB_DSN")
URL = "/api/admin/profile-imports"
MARK = "AI 整理，未实测"


def cell(v, *flag):
    return {"v": v, "conf": 0.9, "src": [], **({"flag": list(flag)} if flag else {})}


ROWS = [  # 0 正常；1 点名两遍不一致（标黄）+ 单位 W 要换成 kW（warn）；2 写寄存器（skip）；3 电能
    {"cells": {"key": cell("u_a"), "name": cell("A相电压"), "addr": cell("0"), "type": cell("float32"), "order": cell("ABCD"), "unit": cell("V")}},
    {"cells": {"key": cell("p_total", "disagree"), "addr": cell("2"), "type": cell("float32"), "order": cell("ABCD"), "unit": cell("W")}},
    {"cells": {"name": cell("控制", "low_conf"), "addr": cell("100"), "type": cell("uint16"), "rw": cell("w")}},
    {"cells": {"key": cell("energy_imp_kwh"), "addr": cell("4"), "type": cell("float32"), "order": cell("ABCD"), "unit": cell("kWh")}},
]


class ReviewStatePureTest(unittest.TestCase):
    def test_pending_errors_and_edits(self):
        s = review_state({"rows": ROWS}, None, "power_meter")
        self.assertEqual((s["pending"], s["errors"]), ([{"row": 1, "field": "key"}, {"row": 1, "field": "unit"}], []))   # skip 行不用确认
        rv = {"cells": {"1:key": {"by": 1}, "1:unit": {"by": 1, "v": "kW"}, "0:type": {"by": 1, "v": "xx"}}}
        s = review_state({"rows": ROWS}, rv, "power_meter")
        self.assertEqual(s["pending"], [])
        self.assertEqual([x["code"] for x in s["errors"]], ["type_missing"])
        self.assertEqual((s["rows"][1]["cells"]["unit"], s["rows"][1]["point"]["scale"]), ({"v": "kW", "conf": 0.9, "src": [], "edited": True}, 1.0))
        s = review_state({"rows": ROWS[:1]}, None, "power_meter")   # 缺必填点：整表 error
        self.assertEqual({x["code"] for x in s["errors"]}, {"required_missing"})
        s = review_state({"rows": [{"cells": {**ROWS[0]["cells"], "addr": cell("0x10")}}]}, None, None)   # 整表 warn → row 为空
        self.assertEqual(s["pending"], [])
        s = review_state({"rows": [{"cells": {**ROWS[0]["cells"], "addr": cell("10")}}, {"cells": {**ROWS[3]["cells"], "addr": cell("0x12")}}]}, None, None)
        self.assertIn({"row": None, "field": "addr"}, s["pending"])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProfileReviewDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        cls.tokens = {}
        for login in ("platform-admin", "east"):
            cls.tokens[login] = tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(tok), login))
        bid = cls.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        cls.mid = cls.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES ('power_meter', %s, %s) RETURNING id",
                        bid, f"ZZ-REV-{uuid.uuid4().hex[:8]}")[0]
        cls.vid = cls.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", cls.mid)[0]

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("UPDATE profile_import SET profile_id = NULL WHERE model_id = %s", (cls.mid,))   # 两表互相引用，先断开
        cls.su.execute("DELETE FROM model_profile WHERE model_id = %s", (cls.mid,))   # 只有草稿，删得掉
        cls.su.execute("DELETE FROM profile_import WHERE model_id = %s", (cls.mid,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def setUp(self):
        p = mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "1"})
        p.start()
        self.addCleanup(p.stop)

    def req(self, method, path, who="platform-admin", **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        cl.cookies.set(auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def job(self, status="need_review"):
        from psycopg.types.json import Jsonb
        return self.q("INSERT INTO profile_import (model_id, variant_id, filename, mime, size, sha256, status, result) "
                      "VALUES (%s, %s, 'a.pdf', 'application/pdf', 1, repeat('0', 64), %s, %s) RETURNING id",
                      self.mid, self.vid, status, Jsonb({"version": 1, "rows": ROWS}))[0]

    def review(self, iid, *cells):
        return self.req("POST", f"{URL}/{iid}/review", json={"cells": list(cells)})

    def draft(self, iid):
        return self.req("POST", f"{URL}/{iid}/draft", json={"confirm": True, "note": "试"})

    def test_review_then_draft(self):
        iid = self.job()
        self.assertEqual(len(self.req("GET", f"{URL}/{iid}/review").json()["pending"]), 2)
        r = self.draft(iid)
        self.assertEqual((r.status_code, r.json()["code"], len(r.json()["pending"])), (409, "review_incomplete", 2))
        for bad in ({"row": 9, "field": "key"}, {"row": None, "field": "addr", "v": "1"}, {"row": 0, "field": "bit"}):
            self.assertEqual(self.review(iid, bad).status_code, 422, bad)
        r = self.review(iid, {"row": 1, "field": "unit", "v": "kW"}, {"row": 0, "field": "type", "v": "xx"})
        self.assertEqual((r.status_code, r.json()["pending"]), (200, [{"row": 1, "field": "key"}]), r.text)
        r = self.review(iid, {"row": 1, "field": "key"}, {"row": 1, "field": "unit"})   # 确认不冲掉改过的值
        self.assertEqual((r.json()["pending"], r.json()["review"]["cells"]["1:unit"]["v"]), ([], "kW"))
        self.assertEqual(self.draft(iid).status_code, 422)   # 0 行类型认不出：error
        self.review(iid, {"row": 0, "field": "type", "v": "float32"})
        r = self.draft(iid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "saved"), r.text)
        pid = r.json()["profile_id"]
        p = self.q("SELECT status, source, import_id, verified_at, content, note FROM model_profile WHERE id = %s", pid)
        self.assertEqual(p[:4] + (p[5],), ("draft", "ai_import", iid, None, "试"))
        self.assertEqual(([x["key"] for x in p[4]["points"]], p[4]["byte_order"], p[4]["polls"]),
                         (["u_a", "p_total", "energy_imp_kwh"], "ABCD", [{"fc": 3, "start": 0, "count": 6}]))
        self.assertNotIn("scale", p[4]["points"][1])   # 改成 kW 后倍率是 1
        self.assertEqual(self.draft(iid).status_code, 409)   # 已存过：不能再存，也不能再改
        self.assertEqual(self.review(iid, {"row": 0, "field": "key"}).status_code, 409)
        acts = {a for (a,) in self.su.execute("SELECT action FROM audit_log WHERE target_id IN (%s, %s)", (str(iid), str(pid)))}
        self.assertLessEqual({"model.import_review", "model.import_save", "model.profile_create"}, acts)

    def test_gate(self):
        iid = self.job()
        self.assertEqual(self.req("GET", f"{URL}/{iid}/review", who="east").status_code, 403)
        self.assertEqual(self.draft(self.job("running")).status_code, 409)
        running = self.job("running")
        self.su.execute("UPDATE profile_import SET result = NULL WHERE id = %s", (running,))
        self.assertEqual(self.req("GET", f"{URL}/{running}/review").status_code, 409)   # 还没整理完
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
            for m, path in (("GET", f"{URL}/{iid}/review"), ("POST", f"{URL}/{iid}/review"), ("POST", f"{URL}/{iid}/draft")):
                self.assertEqual(self.req(m, path, json={}).status_code, 404)

    def test_mark_and_verify(self):
        from psycopg.types.json import Jsonb
        iid = self.job()
        self.review(iid, {"row": 1, "field": "key"}, {"row": 1, "field": "unit"})
        pid = self.draft(iid).json()["profile_id"]
        url = f"/api/admin/models/{self.mid}"
        d = self.req("GET", url).json()
        self.assertEqual((d["ai_mark"], [p["ai_mark"] for p in d["profiles"] if p["id"] == pid]), (MARK, [MARK]))
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
            d = self.req("GET", url).json()
            self.assertNotIn("ai_mark", d)
            self.assertFalse({"source", "verified_at", "ai_mark"} & set(d["profiles"][0]))
        tenant, sid = self.q("SELECT tenant_id, id FROM station ORDER BY id LIMIT 1")
        gid = f"gw-zr{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, %s, %s, 'rev', 'active')", (gid, tenant, sid))
        cfg = {}
        for seq, src, st in ((1, "simulated", "applied"), (2, "field", "sent"), (3, "field", "applied")):
            content = {"data_source": src, "profiles": {"m": {"profile_id": pid}}}
            cfg[seq] = self.q("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, %s, %s, %s) RETURNING id",
                              gid, seq, f"{seq:012x}", Jsonb(content))[0]
            self.su.execute("INSERT INTO gateway_config_push (gateway_id, config_id, seq, status, initiator_role, ack_applied_at) "
                            "VALUES (%s, %s, %s, %s, 'platform', CASE WHEN %s = 'applied' THEN now() END)", (gid, cfg[seq], seq, st, st))
            self.su.execute("INSERT INTO gateway_config_state (gateway_id, online, running_seq, running_cfg_version) VALUES (%s, true, %s, %s) "
                            "ON CONFLICT (gateway_id) DO UPDATE SET running_seq = EXCLUDED.running_seq, running_cfg_version = EXCLUDED.running_cfg_version",
                            (gid, seq, f"{seq:012x}"))
            d = self.req("GET", url).json()
            p = next(p for p in d["profiles"] if p["id"] == pid)
            with self.subTest(seq=seq):   # 模拟数据、还没生效的都不算实测；现场跑着且已生效 → 摘标记
                self.assertEqual((p["ai_mark"], p["verified_at"] is not None, d["ai_mark"]),
                                 (None, True, None) if seq == 3 else (MARK, False, MARK))
        self.assertIsNotNone(self.q("SELECT verified_at FROM model_profile WHERE id = %s", pid)[0])


if __name__ == "__main__":
    unittest.main()
