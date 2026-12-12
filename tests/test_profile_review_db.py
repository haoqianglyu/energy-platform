"""P2-30a-1 点表 AI 导入的逐格确认 / 修改和确认进度（存草稿、「未实测」标记在 P2-30a-2）。纯函数 review_state 不连库；库用例要 TEST_DB_DSN。"""
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import auth
from newco.api_admin_import import review_state

DSN = os.environ.get("TEST_DB_DSN")
URL = "/api/admin/profile-imports"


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

    def test_review(self):
        iid = self.job()
        self.assertEqual(len(self.req("GET", f"{URL}/{iid}/review").json()["pending"]), 2)
        for bad in ({"row": 9, "field": "key"}, {"row": None, "field": "addr", "v": "1"}, {"row": 0, "field": "bit"}):
            self.assertEqual(self.review(iid, bad).status_code, 422, bad)
        r = self.review(iid, {"row": 1, "field": "unit", "v": "kW"}, {"row": 0, "field": "type", "v": "xx"})
        self.assertEqual((r.status_code, r.json()["pending"]), (200, [{"row": 1, "field": "key"}]), r.text)
        self.assertEqual([x["code"] for x in r.json()["errors"]], ["type_missing"])
        r = self.review(iid, {"row": 1, "field": "key"}, {"row": 1, "field": "unit"}, {"row": 0, "field": "type", "v": "float32"})
        self.assertEqual((r.json()["pending"], r.json()["errors"], r.json()["review"]["cells"]["1:unit"]["v"]), ([], [], "kW"))   # 确认不冲掉改过的值
        self.assertEqual(self.req("GET", f"{URL}/{iid}/review").json()["rows"][1]["point"]["scale"], 1.0)
        rv = self.q("SELECT review FROM profile_import WHERE id = %s", iid)[0]["cells"]
        self.assertEqual((sorted(rv), rv["0:type"]["v"]), (["0:type", "1:key", "1:unit"], "float32"))
        self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE action = 'model.import_review' AND target_id = %s", str(iid))[0], 2)

    def test_gate(self):
        iid = self.job()
        self.assertEqual(self.req("GET", f"{URL}/{iid}/review", who="east").status_code, 403)
        for st in ("running", "saved", "cancelled"):
            self.assertEqual(self.review(self.job(st), {"row": 0, "field": "key"}).status_code, 409, st)
        running = self.job("running")
        self.su.execute("UPDATE profile_import SET result = NULL WHERE id = %s", (running,))
        self.assertEqual(self.req("GET", f"{URL}/{running}/review").status_code, 409)   # 还没整理完
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
            for m, path in (("GET", f"{URL}/{iid}/review"), ("POST", f"{URL}/{iid}/review")):
                self.assertEqual(self.req(m, path, json={}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
