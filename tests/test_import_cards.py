"""点表 AI 导入第 4 步少点几下（开关 PROFILE_IMPORT_CARDS）：整表字节序卡、自定义点提示合成一条、量程两遍不一致不用确认。
纯函数不连库；库用例要 TEST_DB_DSN。"""
import os
import unittest
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco.api_admin_import import review_state
from tests import test_profile_review_db as base

cell, edit = base.cell, base.edit


def row(i, order=None, typ="float32", key=None, flag=None, **cells):
    r = {"cells": {"name": cell(f"点{i}"), "addr": cell(str(i * 2)), "type": cell(typ), "scale": cell(1), "fc": cell("03"), "rw": cell("r"), **cells}}
    if key:
        r["cells"]["key"] = cell(key)
    if order is not None:
        r["cells"]["order"] = order
    return {**r, **({"flag": flag} if flag else {})}


def seen(v, b=7):                      # 两遍一致、有出处
    return {**cell(v), "src": [{"b": b, "page": 14}]}


def half(v, *more, b=7):               # 一遍写了、一遍空着
    return {**cell(v, "disagree", "low_conf", *more), "alt": None, "src": [{"b": b, "page": 14}]}


ZT = [row(0, seen("ABCD")), row(1, seen("ABCD")), row(2, half("ABCD")), row(3, half("ABCD", b=9)), row(4, typ="uint16")]   # 正泰式
BLANK = [row(i) for i in range(3)]


def state(rows, done=None, cards=True, cat=None):
    return review_state({"rows": rows}, {"cells": done or {}}, cat, cards)


def card(rows, done=None):
    c = state(rows, done)["cards"]
    return c[0] if c else None


def pend(s):
    return {(p["row"], p["field"]) for p in s["pending"]}


@mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"})
class OrderCardTest(unittest.TestCase):
    def test_one_value_read(self):
        c = card(ZT)
        self.assertEqual({k: c[k] for k in ("case", "read", "n", "rows", "agreed", "one_side", "not_in_text", "allow_blank")},
                         {"case": "B", "read": "ABCD", "n": 2, "rows": [0, 1, 2, 3], "agreed": 2, "one_side": 2, "not_in_text": 0, "allow_blank": False})
        self.assertEqual([x["b"] for x in c["src"]], [7, 9])
        self.assertEqual(card([*ZT[:3], row(3, half("ABCD", "not_in_text"))])["not_in_text"], 1)

    def test_not_written(self):
        c = card(BLANK)
        self.assertEqual((c["case"], c["read"], c["n"], c["allow_blank"]), ("A", None, 3, True))

    def test_no_card_when_unsure(self):
        """读到两种、有歧义 / 认不出的写法、只有一格：照旧逐格。"""
        for name, extra in {"别行写着别的值": row(5, seen("CDAB")), "只出现在第二遍": row(5, {**half("ABCD"), "alt": "CDAB"}), "16 位的行": row(5, seen("CDAB"), typ="uint16"),
                            "不导入的行": row(5, seen("CDAB"), rw=cell("w")), "小端": row(5, seen("小端")), "认不出": row(5, seen("随便")), "带行级标记的行": row(5, seen("CDAB"), flag=["one_pass"])}.items():
            self.assertIsNone(card([*ZT, extra]), name)
            self.assertIn((2, "order"), pend(state([*ZT, extra])), name)
        self.assertIsNone(card(ZT[:3]))   # 只有一格
        self.assertIsNotNone(card([*ZT, row(5, seen("big endian"))]))   # 同一种的别的写法

    def test_rows_with_marks_and_errors(self):
        rows = [*ZT, row(5, half("ABCD"), flag=["one_pass"]), row(6, half("ABCD"), addr=cell("乱写"))]
        s = state(rows)
        self.assertEqual(s["cards"][0]["rows"], [0, 1, 2, 3, 6])   # 带行级标记的不进；有 error 的进（error 照旧要改）
        self.assertIn(6, {x["row"] for x in s["errors"]})

    def test_signature_follows_what_people_saw(self):
        g = card(ZT)["gsig"]
        self.assertEqual(card(ZT)["gsig"], g)
        self.assertNotEqual(card([*ZT[:3], row(3, half("ABCD", b=8)), ZT[4]])["gsig"], g)       # 出处变了
        self.assertNotEqual(card(ZT, {"4:type": {"v": "float32"}})["gsig"], g)                   # 多了一行 32 位
        self.assertNotEqual(card(ZT, {"2:name": {"v": "改名"}})["gsig"], g)                      # 这格的签名变了

    def test_off_is_the_same_as_before(self):
        for rows in (ZT, BLANK, base.ROWS):
            for env in ("0", "1"):
                with mock.patch.dict(os.environ, {"CUSTOM_POINTS": env}):
                    s = state(rows, cards=False, cat="power_meter")
                    self.assertEqual(s, review_state({"rows": rows}, {"cells": {}}, "power_meter"))
                    self.assertEqual(s["cards"], [])
        self.assertIn((2, "order"), pend(state(ZT, cards=False)))


class CustomOffTest(unittest.TestCase):
    ROWS = [row(0, seen("ABCD"), key="u_a", unit=cell("V")), *(row(i, seen("ABCD")) for i in (1, 2, 3))]

    @mock.patch.dict(os.environ, {"CUSTOM_POINTS": "0"})
    def test_merged_into_one(self):
        self.assertEqual(pend(state(self.ROWS, cards=False)), {(1, "key"), (2, "key"), (3, "key")})
        s = state(self.ROWS)
        self.assertEqual(pend(s), {(None, "key")})
        self.assertIn("3 个自定义点", s["issues"][-1]["msg"])
        self.assertEqual({x["level"] for r in s["rows"] for x in r["issues"] if x["code"] == "custom_off"}, {"info"})
        low = edit(self.ROWS, 1, "key", None)
        low[1]["cells"]["key"] = cell("zz_unknown", "low_conf")   # 点名格自己有 AI 标记：照旧逐格
        self.assertEqual(pend(state(low)), {(None, "key"), (1, "key")})

    @mock.patch.dict(os.environ, {"CUSTOM_POINTS": "0"})
    def test_confirm_survives_unrelated_edits(self):
        done = {"*:key": {"sig": state(self.ROWS)["sigs"]["*:key"]}}
        self.assertEqual(pend(state(self.ROWS, done)), set())
        self.assertEqual(pend(state(self.ROWS, {**done, "1:name": {"v": "换个名"}})), set())
        s = state(self.ROWS, {**done, "1:key": {"v": "u_b"}, "1:unit": {"v": "V"}})   # 少了一个自定义点：重新问
        self.assertEqual(pend(s), {(None, "key")})
        self.assertIn("2 个自定义点", s["issues"][-1]["msg"])

    @mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"})
    def test_gone_when_switch_on(self):
        self.assertEqual(pend(state(self.ROWS)), set())


@mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"})
class RangeTest(unittest.TestCase):
    def need(self, v, *flag, alt=None, scale=1, rowflag=None):
        rng = {**cell(v, *flag), "alt": alt}
        r = row(0, seen("ABCD"), key="u_a", unit=cell("V"), range=rng, flag=rowflag)
        r["cells"]["scale"] = cell(scale)
        return (0, "range") in pend(state([r]))

    def test_disagree_needs_no_confirm(self):
        self.assertFalse(self.need("0~300", "disagree"))
        self.assertFalse(self.need("0~300", "disagree", "low_conf", alt="0~400"))
        for f in (["disagree", "from_note"], ["one_pass"], ["disagree", "ambiguous"]):
            self.assertTrue(self.need("0~300", *f), f)

    def test_still_asked_when_it_says_something_about_scale(self):
        self.assertTrue(self.need("0~300", "disagree", alt="0~3"))              # 两遍对倍率的判断不一样
        self.assertTrue(self.need("(×0.1V)", "disagree", scale=None))           # 倍率可能抄到量程格里了
        self.assertTrue(self.need(None, "disagree", alt="×0.1", scale=None))
        self.assertFalse(self.need("(×0.1V)", "disagree", scale=0.1))


@unittest.skipUnless(base.DSN, "TEST_DB_DSN 未设置")
class CardDbTest(base.ProfileReviewDbTest):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"PROFILE_IMPORT_CARDS": "1", "CUSTOM_POINTS": "1"}))

    def get(self, iid):
        return self.req("GET", f"{base.URL}/{iid}/review").json()

    def put(self, iid, v, gsig=None, who="platform-admin", **kw):
        return self.req("POST", f"{base.URL}/{iid}/review", who, json={"card": {"id": "order", "gsig": gsig or self.get(iid)["cards"][0]["gsig"], "v": v}, **kw})

    def stored(self, iid):
        return self.q("SELECT review FROM profile_import WHERE id = %s", iid)[0]

    def test_confirm_read_value(self):
        iid = self.job(rows=ZT)
        r = self.put(iid, "ABCD")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["pending"], r.json()["cards"]), ([], []))
        rv = self.stored(iid)
        self.assertEqual(set(rv["cells"]), {"2:order", "3:order"})
        for c in rv["cells"].values():   # 只确认，不写值
            self.assertEqual((set(c), c["via"]), ({"sig", "by", "at", "via"}, "card:order"))
        self.assertEqual({k: rv["cards"][0][k] for k in ("kind", "case", "read", "v", "n", "written")},
                         {"kind": "order", "case": "B", "read": "ABCD", "v": "ABCD", "n": 2, "written": 0})
        self.assertEqual(self.q("SELECT detail FROM audit_log WHERE action = 'model.import_review' AND target_id = %s ORDER BY id DESC", str(iid))[0],
                         {"cells": 0, "edited": 0, "cards": 1, "card_cells": 2})
        # 确认完把 16 位的行改成 32 位：它的字节序要重新看
        s = self.review(iid, {"row": 4, "field": "type", "v": "float32"}).json()
        self.assertIn((4, "order"), pend(s))

    def test_choose_another_value(self):
        iid = self.job(rows=ZT)
        s = self.put(iid, "CDAB").json()
        self.assertEqual([r["cells"]["order"]["v"] for r in s["rows"][:4]], ["CDAB"] * 4)   # 两遍一致的也改
        self.assertNotIn("order_mixed", {x["code"] for x in s["issues"]})
        self.assertNotIn("order", s["rows"][4]["cells"])
        self.assertEqual(self.stored(iid)["cards"][0]["written"], 4)

    def test_not_written(self):
        iid = self.job(rows=BLANK)
        s = self.put(iid, None)
        self.assertEqual((s.status_code, s.json()["pending"], s.json()["cards"]), (200, [], []))
        self.assertNotIn("v", self.stored(iid)["cells"]["0:order"])
        iid = self.job(rows=BLANK)
        s = self.put(iid, "BADC").json()
        self.assertEqual(([r["cells"]["order"]["v"] for r in s["rows"]], s["pending"]), (["BADC"] * 3, []))

    def test_refused(self):
        iid = self.job(rows=ZT)
        g = self.get(iid)["cards"][0]["gsig"]
        self.assertEqual(self.put(iid, None).status_code, 422)                        # 读到了就不能空着
        self.assertEqual(self.put(iid, "XYZW").status_code, 422)
        self.assertEqual(self.put(iid, "ABCD", gsig="0" * 16).status_code, 409)
        self.assertEqual(self.put(iid, "ABCD", cells=[{"row": 0, "field": "name", "v": "x"}]).status_code, 422)
        self.assertEqual(self.req("POST", f"{base.URL}/{iid}/review", json={}).status_code, 422)
        self.assertEqual(self.put(iid, "ABCD", who="east", gsig=g).status_code, 403)
        with mock.patch.dict(os.environ, {"PROFILE_IMPORT_CARDS": "0"}):
            self.assertEqual(self.put(iid, "ABCD", gsig=g).status_code, 422)
            self.assertEqual(self.get(iid)["cards"], [])
        self.assertIsNone(self.stored(iid))                                           # 一个都没写
        self.assertEqual(self.put(iid, "ABCD", gsig=g).status_code, 200)
        self.assertEqual(self.put(iid, "ABCD", gsig=g).status_code, 409)              # 第二个人晚一步

    def test_draft_still_waits_for_the_card(self):
        rows = [{"cells": {**r["cells"], "key": cell(k), "unit": cell(u)}} for r, k, u in zip(ZT, ("u_a", "u_b", "p_total", "energy_imp_kwh"), ("V", "V", "kW", "kWh"))]
        iid = self.job(rows=rows)
        r = self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "review_incomplete"))
        self.put(iid, "ABCD")
        r = self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True})
        self.assertEqual(r.status_code, 200, r.text)


for _n in dir(base.ProfileReviewDbTest):   # 只跑本类自己的用例
    if _n.startswith("test_") and _n not in CardDbTest.__dict__:
        setattr(CardDbTest, _n, None)
del _n

if __name__ == "__main__":
    unittest.main()
