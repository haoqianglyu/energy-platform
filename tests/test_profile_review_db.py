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


def ok(rows, done, *keys, cat=None):   # 同接口：按现在的样子确认这几格（存签名）；不黄的格（不在 sigs 里）KeyError
    sigs = review_state({"rows": rows}, {"cells": done}, cat)["sigs"]
    return {**done, **{k: {**{a: b for a, b in done.get(k, {}).items() if a == "v"}, "sig": sigs[k]} for k in keys}}


def edit(rows, i, f, v):
    return [{**r, "cells": {**r["cells"], f: cell(v)}} if j == i else r for j, r in enumerate(rows)]


class ReviewStatePureTest(unittest.TestCase):
    def pend(self, rows, done, cat=None):
        return [(p["row"], p["field"]) for p in review_state({"rows": rows}, {"cells": done}, cat)["pending"]]

    def test_pending_errors_and_edits(self):
        self.assertEqual(self.pend(ROWS, {}, "power_meter"), [(1, "key"), (1, "unit")])   # skip 行不用确认
        rv = ok(ROWS, {"1:unit": {"v": "kW"}, "0:type": {"v": "xx"}}, "1:key", cat="power_meter")   # 改成 kW 后单位不黄了
        s = review_state({"rows": ROWS}, {"cells": rv}, "power_meter")
        self.assertEqual((s["pending"], [x["code"] for x in s["errors"]]), ([], ["type_missing"]))
        self.assertEqual((s["rows"][1]["cells"]["unit"], s["rows"][1]["point"]["scale"]), ({"v": "kW", "conf": 0.9, "src": [], "edited": True}, 1.0))
        self.assertEqual({x["code"] for x in review_state({"rows": ROWS[:1]}, None, "power_meter")["errors"]}, {"required_missing"})   # 整表 error
        self.assertIn((None, "addr"), self.pend([ROWS[0], edit(ROWS, 3, "addr", "0x12")[3]], {}))   # 整表 warn → row 为空

    def test_stale_confirm_reflags(self):
        """评审 r1 / r2：确认存签名（flag + warn + 输入），之后签名变了就重新标黄。"""
        rows = [edit(ROWS, 0, "addr", "1")[0], edit(ROWS, 3, "addr", "5")[3]]   # 最小地址是 1：整表 addr_one_based
        done = ok(rows, {}, "*:addr")
        self.assertEqual(self.pend(rows, done), [])
        self.assertIn((None, "addr"), self.pend(edit(rows, 0, "addr", "0x1"), done))   # A：转成十六进制，冒出 addr_hex
        self.assertIn((None, "addr"), self.pend(edit(rows, 1, "addr", "7"), done))   # r2：warn 没变、只改了别行的地址，也重新标黄
        rows = [ROWS[0], edit(ROWS, 3, "addr", "4")[3]]   # Codex：原来没有警告（旧确认记录），改地址后出现 addr_one_based
        self.assertNotIn("*:addr", review_state({"rows": rows}, None, None)["sigs"])   # 不黄的格不让确认
        self.assertIn((None, "addr"), self.pend(edit(rows, 0, "addr", "1"), {"*:addr": {"sig": "旧"}}))
        rows = [{"cells": {**ROWS[0]["cells"], "type": cell("uint16", "low_conf")}}, edit(ROWS, 3, "addr", "4")[3]]   # B：同一格先因 flag 黄、确认
        self.assertEqual(self.pend(rows, done := ok(rows, {}, "0:type")), [])
        self.assertIn((0, "type"), self.pend(rows := edit(rows, 1, "addr", "2"), done))   # 又冒出 type_spacing
        r3 = [{"cells": {"addr": cell(a), "type": cell("uint16"), "fc": cell(f)}} for a, f in (("0", "03"), ("2", "03"), ("2", "04"))]
        self.assertIn((0, "type"), self.pend(edit(edit(r3, 1, "fc", "04"), 2, "fc", "03"), ok(r3, {}, "0:type")))   # r3：别行 fc 换了「下一个点」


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
        cls.tokens = {login: auth.new_token() for login in ("platform-admin", "east")}
        for login, tok in cls.tokens.items():
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(tok), login))
        cls.mid = cls.q("INSERT INTO device_model (category_code, brand_id, model_no) SELECT 'power_meter', id, %s FROM device_brand "
                        "WHERE code = 'generic' RETURNING id", f"ZZ-REV-{uuid.uuid4().hex[:8]}")[0]
        cls.vid = cls.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", cls.mid)[0]

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM profile_import WHERE model_id = %s", (cls.mid,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "1"}))

    def req(self, method, path, who="platform-admin", **kw):
        from fastapi.testclient import TestClient
        return TestClient(api.app, cookies={auth.COOKIE: self.tokens[who]}).request(method, path, **kw)

    def job(self, status="need_review", rows=ROWS):
        from psycopg.types.json import Jsonb
        return self.q("INSERT INTO profile_import (model_id, variant_id, filename, mime, size, sha256, status, result) "
                      "VALUES (%s, %s, 'a.pdf', 'application/pdf', 1, repeat('0', 64), %s, %s) RETURNING id",
                      self.mid, self.vid, status, Jsonb({"version": 1, "rows": rows}))[0]

    def review(self, iid, *cells):
        return self.req("POST", f"{URL}/{iid}/review", json={"cells": list(cells)})

    def sig(self, iid, row, field):
        return next(p["sig"] for p in self.req("GET", f"{URL}/{iid}/review").json()["pending"] if (p["row"], p["field"]) == (row, field))

    def test_review(self):
        iid = self.job()
        self.assertEqual(len(self.req("GET", f"{URL}/{iid}/review").json()["pending"]), 2)
        k1 = {"row": 1, "field": "key", "sig": self.sig(iid, 1, "key")}
        for bad in ({"row": 9, "field": "key", "sig": "x"}, {"row": None, "field": "addr", "v": "1"}, {"row": 0, "field": "bit"}, {"row": 1, "field": "unit", "v": True},
                    {"row": 1, "field": "key"}, {**k1, "v": "u"}, [k1, k1]):   # 没带 sig、改值带 sig、同一格两次
            self.assertEqual(self.review(iid, *(bad if isinstance(bad, list) else [bad])).status_code, 422, bad)
        r = self.review(iid, {"row": 1, "field": "unit", "v": "kW"}, {"row": 0, "field": "type", "v": "xx"})
        self.assertEqual((r.status_code, [(p["row"], p["field"]) for p in r.json()["pending"]]), (200, [(1, "key")]), r.text)
        self.assertEqual([x["code"] for x in r.json()["errors"]], ["type_missing"])
        self.assertEqual(self.review(iid, {"row": 1, "field": "unit", "sig": "x"}).status_code, 409)   # 改成 kW 后不黄了：不让确认
        self.assertEqual(self.review(iid, k1).status_code, 409)   # B'：别人改了这行，旧页面上的确认 → 409
        r = self.review(iid, {"row": 1, "field": "key", "sig": self.sig(iid, 1, "key")}, {"row": 0, "field": "type", "v": "float32"})
        self.assertEqual((r.json()["pending"], r.json()["errors"], r.json()["review"]["cells"]["1:unit"]["v"]), ([], [], "kW"))
        rv = self.q("SELECT review FROM profile_import WHERE id = %s", iid)[0]["cells"]
        self.assertEqual((sorted(rv), rv["0:type"]["v"], "sig" in rv["1:key"]), (["0:type", "1:key", "1:unit"], "float32", True))
        self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE action = 'model.import_review' AND target_id = %s", str(iid))[0], 2)

    def test_confirm_with_edit_same_request(self):   # A'：同一请求里先确认 *:addr、再改地址冒出 addr_hex → 409，什么都不存
        iid = self.job(rows=[{"cells": {**ROWS[0]["cells"], "addr": cell("1")}}, {"cells": {**ROWS[3]["cells"], "addr": cell("5")}}])
        r = self.review(iid, {"row": None, "field": "addr", "sig": self.sig(iid, None, "addr")}, {"row": 0, "field": "addr", "v": "0x1"})
        self.assertEqual((r.status_code, self.q("SELECT review FROM profile_import WHERE id = %s", iid)[0]), (409, None))

    def test_gate(self):
        iid = self.job()
        self.assertEqual(self.req("GET", f"{URL}/{iid}/review", who="east").status_code, 403)
        for st in ("running", "saved", "cancelled"):
            self.assertEqual(self.review(self.job(st), {"row": 0, "field": "key"}).status_code, 409, st)
        for st, msg in (("running", "AI 还没整理完"), ("failed", "任务已失败，没有整理结果（原因见任务详情的 error）")):
            self.su.execute("UPDATE profile_import SET result = NULL, status = %s WHERE id = %s", (st, j := self.job()))
            self.assertEqual(self.req("GET", f"{URL}/{j}/review").json()["detail"], msg)
        big = {"cells": [{"row": 0, "field": "name", "v": "x" * 200}] * 1400}   # 约 300 KB：解析前就 413（带 / 不带 Content-Length）
        self.assertEqual(self.req("POST", f"{URL}/{iid}/review", json=big).json()["code"], "too_large")
        r = self.req("POST", f"{URL}/{iid}/review", content=(b"x" * 65536 for _ in range(5)), headers={"Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"))
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
            self.assertEqual([self.req(m, f"{URL}/{iid}/review", json={}).status_code for m in ("GET", "POST")], [404, 404])
