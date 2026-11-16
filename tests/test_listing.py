"""列表分页公共件（列表分页规范 §3、§8 P1 验收）。

纯函数部分不需要数据库；取数部分（LIMIT n+1 边界、anchor、total、facets）在 TEST_DB_DSN 下用临时表跑。
"""
from __future__ import annotations

import base64
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, Query
from fastapi.testclient import TestClient

from newco import errors, listing as L
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
BJ = L.BJ
TIME_DESC = (L.SortKey("t", True, "time"), L.SortKey("id", True, "int"))
TIME_ASC = (L.SortKey("t", False, "time"), L.SortKey("id", False, "int"))
ACTIVE_FIRST = (L.SortKey("active", True, "bool"), L.SortKey("t", True, "time"), L.SortKey("id", True, "int"))
SORTS = {"-t": TIME_DESC, "t": TIME_ASC, "-active": ACTIVE_FIRST}


def _code(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except ApiError as e:
        return e.code
    return None


class Pure(unittest.TestCase):
    def test_sort(self):
        self.assertEqual(L.parse_sort(None, SORTS, "-active"), "-active")
        self.assertEqual(L.parse_sort(" t ", SORTS, "-active"), "t")
        self.assertEqual(_code(L.parse_sort, "name", SORTS, "-t"), "invalid_sort")
        self.assertEqual(_code(L.parse_sort, "-t,id", SORTS, "-t"), "invalid_sort")
        self.assertEqual(_code(L.parse_sort, "t; drop table x", SORTS, "-t"), "invalid_sort")
        self.assertEqual(L.order_by(TIME_DESC), "t DESC, id DESC")

    def test_cursor_roundtrip(self):
        t = datetime(2026, 11, 10, 8, 30, 1, 123456, tzinfo=BJ)
        for sort, keys, vals in (("-t", TIME_DESC, [t, 42]), ("-active", ACTIVE_FIRST, [True, t, 7])):
            tok = L.encode_cursor(sort, keys, vals)
            self.assertNotIn("=", tok)
            self.assertLessEqual(len(tok), L.CURSOR_MAX)
            self.assertEqual(L.decode_cursor(tok, sort, keys), vals)

    def test_cursor_rejects(self):
        tok = L.encode_cursor("-t", TIME_DESC, [datetime(2026, 1, 1, tzinfo=timezone.utc), 1])
        enc = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode()   # noqa: E731
        bad = ["!!!", "e30", tok[:-3], "x" * 600,
               enc({"v": 2, "s": "-t", "k": ["2026-01-01T00:00:00+00:00", 1]}),
               enc({"v": 1, "s": "-t", "k": ["2026-01-01T00:00:00+00:00"]}),
               enc({"v": 1, "s": "-t", "k": ["2026-01-01T00:00:00", 1]}),        # 没有时区
               enc({"v": 1, "s": "-t", "k": ["2026-01-01T00:00:00+00:00", "1"]}),  # id 不是整数
               enc({"v": 1, "s": "-t", "k": ["2026-01-01T00:00:00+00:00", True]})]
        for b in bad:
            self.assertEqual(_code(L.decode_cursor, b, "-t", TIME_DESC), "invalid_cursor", b)
        self.assertEqual(_code(L.decode_cursor, tok, "t", TIME_ASC), "invalid_cursor")   # 排序换了

    def test_after_condition(self):
        a = {}
        self.assertEqual(L.after_condition(TIME_DESC, a), "(t, id) < (%(_c0)s, %(_c1)s)")
        self.assertEqual(L.after_condition(TIME_ASC, a), "(t, id) > (%(_c0)s, %(_c1)s)")
        mixed = (L.SortKey("sev", False, "int"), L.SortKey("id", True, "int"))
        self.assertEqual(L.after_condition(mixed, a), "((sev > %(_c0)s) OR (sev = %(_c0)s AND id < %(_c1)s))")

    def test_anchor(self):
        a = {}
        self.assertEqual(L.anchor_condition("2026-11-10", TIME_DESC, a), "t < %(_anchor)s")
        self.assertEqual(a["_anchor"], datetime(2026, 11, 11, tzinfo=BJ))
        self.assertEqual(L.anchor_condition("2026-11-10T08:00:00+08:00", TIME_DESC, a), "t <= %(_anchor)s")
        self.assertEqual(L.anchor_condition("2026-11-10", TIME_ASC, a), "t >= %(_anchor)s")
        self.assertEqual(a["_anchor"], datetime(2026, 11, 10, tzinfo=BJ))
        for raw, keys in (("2026-11-10", ACTIVE_FIRST), ("11/10", TIME_DESC), ("2026-11-10T08:00:00", TIME_DESC),
                          ("2026-13-01", TIME_DESC), ("9999-12-31", TIME_DESC)):
            self.assertEqual(_code(L.anchor_condition, raw, keys, {}), "invalid_anchor", raw)

    def test_time_range(self):
        a, b = L.time_range("2026-11-10", "2026-11-11T00:00:00Z")
        self.assertEqual(a, datetime(2026, 11, 10, tzinfo=BJ))
        self.assertEqual(_code(L.time_range, "2026-11-11", "2026-11-10"), "invalid_time_range")
        self.assertEqual(_code(L.time_range, "2026-11-11", "2026-11-11"), "invalid_time_range")
        self.assertEqual(_code(L.time_range, "yesterday", None), "invalid_time_range")

    def test_multi_and_search(self):
        self.assertEqual(L.parse_multi("critical, warning,critical", "severity", allowed=["critical", "warning"]),
                         ["critical", "warning"])
        self.assertIsNone(L.parse_multi(" ", "severity"))
        self.assertEqual(L.parse_multi("1,2", "agent_id", cast=int), [1, 2])
        self.assertEqual(_code(L.parse_multi, "info", "severity", allowed=["critical"]), "invalid_filter")
        self.assertEqual(_code(L.parse_multi, "1,x", "agent_id", cast=int), "invalid_filter")
        self.assertEqual(_code(L.parse_multi, "a,,b", "s"), "invalid_filter")
        self.assertEqual(_code(L.parse_multi, ",".join(map(str, range(21))), "s"), "invalid_filter")
        self.assertEqual(_code(L.parse_facets, "status,secret", ["status"]), "invalid_filter")
        self.assertEqual(L.like_escape(r"50%_a\b"), r"50\%\_a\\b")
        self.assertIsNone(L.parse_q("   "))
        self.assertEqual(_code(L.parse_q, "x" * 81), "invalid_filter")
        a = {}
        self.assertEqual(L.search_condition(["a.sn", "a.code"], "x_1", a), "(a.sn ILIKE %(_q)s OR a.code ILIKE %(_q)s)")
        self.assertEqual(a["_q"], r"%x\_1%")

    def test_error_codes_registered(self):
        for c in ("invalid_sort", "invalid_filter", "invalid_cursor", "invalid_anchor", "invalid_time_range"):
            self.assertEqual(errors.CODES[c][0], 400)


class Deps(unittest.TestCase):
    """参数依赖：越界走 422；业务校验走 400 + 错误码（经过全局错误处理器）。"""

    @classmethod
    def setUpClass(cls):
        app = FastAPI()
        errors.install(app)

        @app.get("/p")
        def p(pg: L.PageParams = Depends(L.page_params), sort: str | None = Query(None)):
            return {"page": pg.page, "page_size": pg.page_size, "offset": pg.offset, "sort": L.parse_sort(sort, SORTS, "-t")}

        @app.get("/c")
        def c(cp: L.CursorParams = Depends(L.cursor_params)):
            if cp.cursor and cp.anchor:
                raise ApiError(400, "x", "invalid_anchor")
            return {"cursor": cp.cursor, "page_size": cp.page_size, "with_total": cp.with_total, "anchor": cp.anchor}

        cls.cl = TestClient(app)

    def test_page(self):
        self.assertEqual(self.cl.get("/p").json(), {"page": 1, "page_size": 20, "offset": 0, "sort": "-t"})
        self.assertEqual(self.cl.get("/p?page=3&page_size=50").json()["offset"], 100)
        for q in ("page=0", "page_size=101", "page_size=0", "page=x"):
            r = self.cl.get("/p?" + q)
            self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"), q)
        r = self.cl.get("/p?sort=nope")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_sort"))

    def test_cursor(self):
        self.assertEqual(self.cl.get("/c?with_total=1").json()["with_total"], True)
        self.assertEqual(self.cl.get("/c?cursor=" + "x" * 513).status_code, 422)
        r = self.cl.get("/c?cursor=abc&anchor=2026-11-10")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "invalid_anchor"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class Fetch(unittest.TestCase):
    """临时表 lt(id, t, active, kind)：每天 3 条，11-01 到 11-10，11-05 没有数据。"""

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.c.execute("CREATE TEMP TABLE lt (id int PRIMARY KEY, t timestamptz NOT NULL, active bool NOT NULL, kind text NOT NULL)")
        rows, i = [], 0
        for d in range(1, 11):
            if d == 5:
                continue
            for h in (1, 12, 23):
                i += 1
                rows.append((i, datetime(2026, 11, d, h, 30, tzinfo=BJ), i % 4 == 0, "ab"[i % 2]))
        cls.n = len(rows)   # 27
        with cls.c.cursor() as cur:
            cur.executemany("INSERT INTO lt VALUES (%s, %s, %s, %s)", rows)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def cur(self, sort="-t", page_size=10, **kw):
        return L.fetch_cursor(self.c, cols="id", from_sql="lt", conds=kw.pop("conds", []), args=kw.pop("args", {}),
                              sort=sort, keys=SORTS[sort], params=L.CursorParams(page_size=page_size, **kw),
                              row=lambda r: r[0])

    def walk(self, sort, page_size, **kw):
        seen, cursor = [], None
        while True:
            r = self.cur(sort, page_size, cursor=cursor, **kw)
            seen += r["items"]
            cursor = r["next_cursor"]
            if not cursor:
                return seen

    def test_limit_n_plus_1_boundaries(self):
        cond = ["id <= %(m)s"]
        for m, more in ((10, False), (11, True), (0, False)):   # 正好 n 行、n+1 行、0 行
            r = self.cur(page_size=10, conds=cond, args={"m": m})
            self.assertEqual(len(r["items"]), min(m, 10))
            self.assertEqual(r["next_cursor"] is not None, more, m)

    def test_walk_every_row_once(self):
        for sort in SORTS:
            for ps in (1, 4, 10, 27, 100):
                got = self.walk(sort, ps)
                self.assertEqual(sorted(got), list(range(1, self.n + 1)), (sort, ps))
                self.assertEqual(len(got), len(set(got)))

    def test_anchor(self):
        first = lambda **kw: self.cur(page_size=3, **kw)["items"]   # noqa: E731
        ts = dict(self.c.execute("SELECT id, t FROM lt").fetchall())
        day = lambda i: ts[i].astimezone(BJ).date().isoformat()   # noqa: E731
        d = first(anchor="2026-11-10")   # 倒序：含当天最后一条、不含次日
        self.assertEqual(day(d[0]), "2026-11-10")
        d = first(anchor="2026-11-04")
        self.assertEqual([day(i) for i in d], ["2026-11-04"] * 3)
        self.assertEqual(ts[d[0]].astimezone(BJ).hour, 23)
        self.assertEqual(day(first(anchor="2026-11-05")[0]), "2026-11-04")   # 当天没数据 → 沿方向下一条
        a = self.cur("t", 3, anchor="2026-11-05")["items"]                   # 正序从 00:00 起
        self.assertEqual(day(a[0]), "2026-11-06")
        self.assertEqual(ts[self.cur("t", 1, anchor="2026-11-06")["items"][0]].astimezone(BJ).hour, 1)
        self.assertEqual(first(anchor="2026-10-01"), [])
        r = self.cur(anchor="2026-11-04", with_total=True)
        self.assertEqual((r["total"], r["total_capped"]), (self.n, False))   # anchor 不改变 total
        self.assertEqual(_code(self.cur, "-active", anchor="2026-11-04"), "invalid_anchor")
        tok = self.cur()["next_cursor"]
        self.assertEqual(_code(self.cur, cursor=tok, anchor="2026-11-04"), "invalid_anchor")
        self.assertEqual(_code(self.cur, "t", cursor=tok), "invalid_cursor")

    def test_total_capped(self):
        self.assertEqual(L.count_capped(self.c, from_sql="lt", conds=[], args={}, cap=10), {"total": 10, "total_capped": True})
        self.assertEqual(L.count_capped(self.c, from_sql="lt", conds=[], args={}, cap=27), {"total": 27, "total_capped": False})

    def test_page_and_facets(self):
        args = {}
        kind = L.multi_condition("kind", ["a"], args, "kind")
        p = L.fetch_page(self.c, cols="id", from_sql="lt", conds=[kind], args=args, keys=TIME_DESC,
                         params=L.PageParams(99, 10), row=lambda r: r[0])
        self.assertEqual((p["items"], p["total"], p["page"]), ([], 13, 99))   # 超出末尾：空 items + 真实 total
        p = L.fetch_page(self.c, cols="id", from_sql="lt", conds=[kind], args=args, keys=TIME_DESC,
                         params=L.PageParams(2, 10), row=lambda r: r[0])
        self.assertEqual(len(p["items"]), 3)
        act = "active"
        f = L.facet_counts(self.c, from_sql="lt", base=[], filters={"kind": kind, "active": act},
                           dims={"kind": "kind", "active": "active"}, wanted=["kind", "active"], args=args)
        # kind 维度：不应用自己的 kind=a，只应用 active；active 维度：只应用 kind=a
        n_active = self.c.execute("SELECT count(*) FILTER (WHERE kind='a'), count(*) FILTER (WHERE kind='b') FROM lt WHERE active").fetchone()
        self.assertEqual(f["kind"], {k: v for k, v in zip("ab", n_active) if v})
        self.assertEqual(sum(f["active"].values()), 13)


if __name__ == "__main__":
    unittest.main()
