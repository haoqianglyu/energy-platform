"""P2-30a 点表 AI 导入：逐格确认 / 修改和确认进度（30a-1），存草稿、「AI 整理，未实测」标记和 verified_at（30a-2，问题 N12）。纯函数 review_state 不连库；库用例要 TEST_DB_DSN。"""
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

    def test_low_conf_only_needs_no_confirm(self):
        """两遍一致、只是把握不大：量程 / 读写 / 类型 / 有出处的功能码不用确认；别的标记、别的格照旧。标记本身还在，页面照样看得到。"""
        src = [{"b": 0, "page": 1}]

        def pend(f, c):
            s = review_state({"rows": [{"cells": {**ROWS[0]["cells"], f: c}}]}, None, None)
            self.assertEqual(s["rows"][0]["cells"][f], c)   # 值和标记原样给页面
            return (0, f) in [(p["row"], p["field"]) for p in s["pending"]]
        vals = {"range": "0~100", "rw": "r", "type": "float32", "fc": "03"}
        for f, v in vals.items():
            self.assertFalse(pend(f, {**cell(v, "low_conf"), "src": src}), f)
            for other in (["disagree"], ["disagree", "low_conf"], ["one_pass", "low_conf"], ["low_conf", "ambiguous"], ["low_conf", "no_source"], ["low_conf", "row_mismatch"]):
                self.assertTrue(pend(f, {**cell(v, *other), "src": src, "alt": None}), (f, other))
        for f in ("fc", "type"):
            self.assertTrue(pend(f, cell(vals[f], "low_conf")), f)   # 没出处的是推断的
        for f, v in (("addr", "0"), ("key", "u_a"), ("name", "A相电压"), ("scale", "1"), ("unit", "V"), ("order", "ABCD")):
            self.assertTrue(pend(f, {**cell(v, "low_conf"), "src": src}), f)
        rows = [{"cells": {**ROWS[0]["cells"], "type": {**cell("uint16", "low_conf"), "src": src}, "scale": cell(1)}}, edit(ROWS, 3, "addr", "2")[3]]
        self.assertIn((0, "type"), self.pend(rows, {}))   # 程序检查的 warn（type_spacing）照样要确认
        with mock.patch("newco.api_admin_import._no_confirm", return_value=False):
            old = ok(rows, {}, "0:type")
        self.assertNotIn((0, "type"), self.pend(rows, old))   # 签名照旧算上原来的 flag：这条规则上线前确认过的不作废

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
        rows = [{"cells": {**ROWS[0]["cells"], "type": cell("uint16", "disagree"), "scale": cell(1)}}, edit(ROWS, 3, "addr", "4")[3]]   # B：同一格先因 flag 黄、确认
        self.assertEqual(self.pend(rows, done := ok(rows, {}, "0:type")), [])
        self.assertIn((0, "type"), self.pend(rows := edit(rows, 1, "addr", "2"), done))   # 又冒出 type_spacing
        r3 = [{"cells": {"addr": cell(a), "type": cell("uint16"), "fc": cell(f)}} for a, f in (("0", "03"), ("2", "03"), ("2", "04"))]
        self.assertIn((0, "type"), self.pend(edit(edit(r3, 1, "fc", "04"), 2, "fc", "03"), ok(r3, {}, "0:type")))   # r3：别行 fc 换了「下一个点」
        r4 = [{"cells": {**ROWS[0]["cells"], "order": cell("CDAB")}}, {"cells": {k: v for k, v in ROWS[3]["cells"].items() if k != "order"}}]
        self.assertIn((1, "order"), self.pend(edit(r4, 0, "order", "ABCD"), ok(r4, {}, "1:order")))   # 没写字节序的行跟着别行变了
        r4 = edit(r4, 0, "rw", "w")   # Codex r3：别行从「写、跳过」改回可读，整表字节序跟着变
        self.assertIn((1, "order"), self.pend(edit(r4, 0, "rw", "r"), ok(r4, {}, "1:order")))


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
        cls.su.execute("UPDATE profile_import SET profile_id = NULL WHERE model_id = %s", (cls.mid,))   # 两表互相引用，先断开
        cls.su.execute("DELETE FROM model_profile WHERE model_id = %s", (cls.mid,))   # 只有草稿，删得掉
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

    def draft(self, iid):
        return self.req("POST", f"{URL}/{iid}/draft", json={"confirm": True, "note": "试"})

    def test_draft(self):
        iid = self.job()
        r = self.draft(iid)
        self.assertEqual((r.status_code, r.json()["code"], len(r.json()["pending"])), (409, "review_incomplete", 2))
        self.review(iid, {"row": 0, "field": "type", "v": "xx"})
        self.assertEqual(self.draft(iid).status_code, 422)   # error 先于 pending
        self.review(iid, {"row": 0, "field": "type", "v": "float32"}, {"row": 1, "field": "unit", "v": "kW"})
        self.review(iid, {"row": 1, "field": "key", "sig": self.sig(iid, 1, "key")})
        r = self.draft(iid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "saved"), r.text)
        pid = r.json()["profile_id"]
        p = self.q("SELECT status, source, import_id, verified_at, note, content FROM model_profile WHERE id = %s", pid)
        self.assertEqual(p[:5], ("draft", "ai_import", iid, None, "试"))
        self.assertEqual(([x["key"] for x in p[5]["points"]], p[5]["byte_order"], p[5]["polls"], "scale" in p[5]["points"][1]),
                         (["u_a", "p_total", "energy_imp_kwh"], "ABCD", [{"fc": 3, "start": 0, "count": 6}], False))
        self.assertEqual([self.draft(iid).status_code, self.review(iid, {"row": 0, "field": "key", "sig": "x"}).status_code], [409, 409])
        acts = {a for (a,) in self.su.execute("SELECT action FROM audit_log WHERE target_id IN (%s, %s)", (str(iid), str(pid)))}
        self.assertLessEqual({"model.import_save", "model.profile_create"}, acts)

    def test_mark_and_verify(self):
        """问题 N12：宁少勿错地推「试读通过」，每种排除情况各一台网关；最后一台满足全部条件 → 写 verified_at、摘标记。"""
        from psycopg.types.json import Jsonb
        iid = self.job()
        self.review(iid, {"row": 1, "field": "unit", "v": "kW"})
        self.review(iid, {"row": 1, "field": "key", "sig": self.sig(iid, 1, "key")})
        pid, url, mark = self.draft(iid).json()["profile_id"], f"/api/admin/models/{self.mid}", "AI 整理，未实测"
        d = self.req("GET", url).json()
        self.assertEqual((d["ai_mark"], [p["ai_mark"] for p in d["profiles"] if p["id"] == pid]), (mark, [mark]))
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):   # 开关关：响应和之前一样，没有这几个键
            d = self.req("GET", url).json()
            self.assertFalse({"ai_mark"} & set(d) or {"source", "verified_at", "ai_mark"} & set(d["profiles"][0]))
        self.assertTrue(self.q("SELECT has_column_privilege('newco_api', 'model_profile', 'verified_at', 'UPDATE')")[0])
        from newco import gwconfig
        from newco.api_admin_models import VERIFY_AFTER_S
        self.assertGreater(VERIFY_AFTER_S, gwconfig.WATCH_S)
        tenant, sid = self.q("SELECT tenant_id, id FROM station ORDER BY id LIMIT 1")
        use = {"o": ("o", 999999, [1]), "A": ("a", 999998, [2]), "P": ("m", pid, [2])}   # 设备 d1 用的：(模板名, 版本 id, 内容)；A 和 P 内容一样
        cases = (  # 每台网关按顺序的下发：(data_source, 状态, ack 几秒前, d1 用哪个)；只有最后一台算实测
            [("field", "applied", 1000, "P")],                                  # 过了网关的 300 秒、没过 1 小时
            [("simulated", "applied", 9000, "P")],                              # 模拟数据
            [("simulated", "applied", 9000, "P"), ("field", "applied", 5000, "P")],   # 模拟改现场：设备没变，不试读
            [("field", "failed", 5000, "P")], [("field", "received", 5000, "P")],   # 观察窗内回滚 / 没等到新版本数据
            [("field", "applied", 9000, "A"), ("field", "applied", 5000, "P")],   # 换到内容一样的版本：试读输入没变，不试读
            [("field", "applied", 9000, "o"), ("simulated", "superseded", 8000, "P"), ("field", "applied", 5000, "P")],   # 中间夹一次：基线说不准
            [("field", "applied", 9000, "o"), ("field", "applied", 5000, "P")])   # 点表内容变了、现场、已生效且过了 1 小时
        for n, case in enumerate(cases):
            gid = f"gw-zr{uuid.uuid4().hex[:6]}"
            self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, %s, %s, 'rev', 'active')", (gid, tenant, sid))
            for seq, (src, st, age, u) in enumerate(case, 1):
                k, v, pts = use[u]
                content = {"data_source": src, "profiles": {k: {"profile_id": v}}, "templates": {k: {"points": pts}}, "devices": [{"id": "d1", "template": k}]}
                cid = self.q("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, %s, %s, %s) RETURNING id",
                             gid, seq, f"{seq:012x}", Jsonb(content))[0]
                self.su.execute("INSERT INTO gateway_config_push (gateway_id, config_id, seq, status, initiator_role, ack_applied_at) "
                                "VALUES (%s, %s, %s, %s, 'platform', now() - make_interval(secs => %s))", (gid, cid, seq, st, age))
            self.req("GET", url)
            at = self.q("SELECT verified_at FROM model_profile WHERE id = %s", pid)[0]
            self.assertEqual(at is not None, n == len(cases) - 1, case)
        p = next(p for p in self.req("GET", url).json()["profiles"] if p["id"] == pid)   # 型号上的标记看全部版本（别的用例还留着未实测的草稿）
        self.assertEqual((p["ai_mark"], p["verified_at"] is not None), (None, True))
        self.req("GET", url)   # 幂等：已写过的不再改
        self.assertEqual(self.q("SELECT verified_at FROM model_profile WHERE id = %s", pid)[0], at)

    def test_draft_order_and_custom_names(self):
        """字节序认不出（小端）→ error，存不了；原文没写 → 标黄要确认；CUSTOM_POINTS 关时 x_ 点的名称照样进草稿。"""
        rows = [{"cells": {**r["cells"], "order": cell("小端")}} for r in (ROWS[0], ROWS[1], ROWS[3])]
        iid = self.job(rows=rows)
        self.assertEqual({x["code"] for x in self.req("GET", f"{URL}/{iid}/review").json()["errors"]}, {"order_ambiguous"})
        self.assertEqual(self.draft(iid).status_code, 422)
        rows = [{"cells": {k: v for k, v in r["cells"].items() if k != "order"}} for r in ROWS[:2] + ROWS[3:]]
        iid = self.job(rows=[*edit(rows, 1, "key", "p_total"), {"cells": {"name": cell("柜内温度"), "addr": cell("6"), "type": cell("uint16"), "unit": cell("°C")}}])
        with mock.patch.dict(os.environ, {"CUSTOM_POINTS": "0"}):
            pend = self.req("GET", f"{URL}/{iid}/review").json()["pending"]
            self.assertEqual({(p["row"], p["field"]) for p in pend}, {(0, "order"), (1, "order"), (1, "unit"), (2, "order"), (3, "key"), (3, "scale")})   # 3：custom_off、没写倍率
            self.review(iid, *[{"row": p["row"], "field": p["field"], "sig": p["sig"]} for p in pend])
            r = self.draft(iid)
        pts = self.q("SELECT content FROM model_profile WHERE id = %s", r.json()["profile_id"])[0]["points"]
        self.assertEqual([(p["key"][:2], p.get("name")) for p in pts], [("u_", None), ("p_", None), ("en", None), ("x_", "柜内温度")])
        self.assertEqual((pts[1]["unit"], pts[1]["scale"]), ("kW", 0.001))   # 原文 W：确认换算后倍率乘 0.001 进了草稿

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
            self.assertEqual([self.req(m, f"{URL}/{iid}/{p}", json={}).status_code for m, p in (("GET", "review"), ("POST", "review"), ("POST", "draft"))],
                             [404, 404, 404])
