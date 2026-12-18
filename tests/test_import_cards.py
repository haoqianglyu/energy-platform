"""点表 AI 导入第 4 步少点几下（开关 PROFILE_IMPORT_CARDS）：整表字节序卡、自定义点提示合成一条、量程两遍不一致不用确认。
纯函数不连库；库用例要 TEST_DB_DSN。"""
import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import import_cards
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
OFF = Path(__file__).resolve().parent / "fixtures" / "import_review_off_baseline.json"   # 合并前（553d0e3a）的 review_state 跑出来冻结的，不随代码更新


def off_rows():
    marked = [row(0, seen("ABCD"), key="u_a", unit=cell("V"), range={**cell("0~300", "disagree"), "alt": "0~400"}), row(1, half("CDAB"), flag=["one_pass"]), row(2, addr=cell("乱写")), row(3, seen("小端"))]
    return {"一种": ZT, "没写": BLANK, "有标记和错": marked, "接口用例": base.ROWS}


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
        blank = [*ZT, row(5)]
        self.assertNotEqual(card(edit(blank, 5, "order", "ABCD"))["gsig"], card(blank)["gsig"])   # 一格由空变成有值，且不待确认
        for other in ([*ZT[:4], row(4, seen("ABCD"), typ="uint16")], [*ZT[:4], row(4, seen("ABCD"), rw=cell("w"))], [*ZT, row(5, half("ABCD"), flag=["one_pass"])],
                      [*ZT, row(5, half("ABCD"), flag=["ambiguous"])], [{**ZT[0], "cells": {**ZT[0]["cells"], "order": {**seen("ABCD"), "alt": "ABCD"}}}, *ZT[1:]]):
            self.assertNotEqual(card(other)["gsig"], g)
        same = [card([*ZT[:4], row(4, seen("ABCD"), **kw)])["gsig"] for kw in ({"typ": "uint16"}, {"typ": "float32"}, {"rw": cell("w")})]   # 写的都是 ABCD，只有类型 / 导不导入不同
        self.assertEqual(len(set(same)), 3)
        one, two = ([*ZT, row(5, half("ABCD"), flag=[f])] for f in ("one_pass", "ambiguous"))
        self.assertNotEqual(card(one)["gsig"], card(two)["gsig"])

    def test_edits_by_people(self):
        """人先逐格改过：改过的格不再算另一遍的值；清空过的格点卡后还是空的；值全是人写的要说明不是 AI 读到的。"""
        rows = [*ZT, row(5, {**half("ABCD"), "alt": "CDAB"})]
        self.assertIsNone(card(rows))
        self.assertIsNotNone(card(rows, {"5:order": {"v": "ABCD"}}))
        s = state(ZT, {"2:order": {"v": None}})
        done, _ = import_cards.apply(s["cards"][0], s["rows"], s["pending"], "ABCD", {"by": 1})
        self.assertIsNone(done["2:order"]["v"])
        self.assertEqual([card(BLANK, {"0:order": {"v": "CDAB"}})[k] for k in ("case", "read", "by_hand")], ["B", "CDAB", True])
        self.assertFalse(card(ZT, {"0:order": {"v": "ABCD"}})["by_hand"])

    def test_off_is_the_same_as_before(self):
        """开关关：和合并前冻结的结果逐字段相同（含签名，已存的确认不作废），只多一个空的 cards。"""
        for k, was in json.loads(OFF.read_text(encoding="utf-8")).items():
            name, env = k.split("/")
            with self.subTest(k), mock.patch.dict(os.environ, {"CUSTOM_POINTS": env}):
                now = json.loads(json.dumps(state(off_rows()[name], cards=False, cat="power_meter"), default=str))
                self.assertEqual(now.pop("cards"), [])
                self.assertEqual(now, was)
        self.assertIn((2, "order"), pend(state(ZT, cards=False)))

    def test_value_only_found_outside_the_wide_rows_is_written(self):
        """读到的值 32 位行自己一行都没写（只在第二遍里 / 只在 16 位行、不导入的行上）：选它也要写进去，不然存草稿时丢了、按 ABCD 读。"""
        other = [{**row(i, {**half(None), "alt": "CDAB"})} for i in range(3)]
        for name, rows in {"只在第二遍": other, "16 位的行": [*BLANK, row(3, seen("CDAB"), typ="uint16")], "不导入的行": [*BLANK, row(3, seen("CDAB"), rw=cell("w"))]}.items():
            with self.subTest(name):
                s = state(rows)
                c = s["cards"][0]
                self.assertEqual((c["read"], [x["b"] for x in c["src"]]), ("CDAB", [7]))   # 出处在别的行上也要带给人看
                done, n = import_cards.apply(c, s["rows"], s["pending"], "CDAB", {"by": 1})
                s = state(rows, done)
                self.assertEqual((n, {r["point"]["order"] for r in s["rows"][:3]}), (3, {"CDAB"}))
                self.assertFalse({(i, "order") for i in range(3)} & pend(s))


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
        swap = {"1:key": {"v": "u_b"}, "1:unit": {"v": "V"}}
        more = [*self.ROWS, row(4, seen("ABCD"), key="u_c", unit=cell("V"))]   # 换了一行但总数没变：也重新问
        self.assertEqual(pend(state(more, {"*:key": {"sig": state(more)["sigs"]["*:key"]}, **swap, "4:key": {"v": None}})), {(None, "key")})
        s = state(self.ROWS, {**done, **swap})   # 少了一个自定义点：重新问
        self.assertEqual(pend(s), {(None, "key")})
        self.assertIn("2 个自定义点", s["issues"][-1]["msg"])

    def test_key_cells_asked_same_as_with_custom_points_on(self):
        """合成一条以后，点名格逐格问的正好是自定义点开着时本来就问的那些。"""
        rows = [*self.ROWS, row(4, seen("ABCD"), key="u_b", unit=cell("V")), row(5, seen("ABCD"), unit=cell("V"))]
        rows[4]["cells"]["key"] = cell("u_b", "disagree")
        rows[5]["cells"]["key"] = cell("zz_x", "low_conf")
        keys = {}
        for env, cards in (("0", True), ("1", False)):
            with mock.patch.dict(os.environ, {"CUSTOM_POINTS": env}):
                keys[env] = {x for x in pend(state(rows, cards=cards)) if x[1] == "key" and x[0] is not None}
        self.assertEqual(keys["0"], keys["1"])
        self.assertEqual(keys["1"], {(4, "key"), (5, "key")})

    @mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"})
    def test_gone_when_switch_on(self):
        self.assertEqual(pend(state(self.ROWS)), set())


@mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"})
class RangeTest(unittest.TestCase):
    def need(self, v, *flag, alt=None, scale=1):
        rng = {**cell(v, *flag), "alt": alt}
        r = row(0, seen("ABCD"), key="u_a", unit=cell("V"), range=rng)
        r["cells"]["scale"] = cell(scale)
        return (0, "range") in pend(state([r]))

    def test_disagree_needs_no_confirm(self):
        self.assertFalse(self.need("0~300", "disagree"))
        self.assertFalse(self.need("0~300", "disagree", "low_conf", alt="0~400"))
        for f in (["disagree", "from_note"], ["one_pass"], ["disagree", "ambiguous"]):
            self.assertTrue(self.need("0~300", *f), f)   # 行级标记（只有一遍有这行等）整理时就写在每一格上

    def test_still_asked_when_it_says_something_about_scale(self):
        self.assertTrue(self.need("0~300", "disagree", alt="0~3"))              # 两遍对倍率的判断不一样
        self.assertTrue(self.need("(×0.1V)", "disagree", scale=None))           # 倍率可能抄到量程格里了
        self.assertTrue(self.need(None, "disagree", alt="×0.1", scale=None))
        self.assertTrue(self.need("0~3000 (×0.1V)", "disagree", alt="0~3000", scale=1))
        for x in ("0~3000，10⁻¹ V", "0~3000 0.1V/bit"):
            self.assertTrue(self.need(x, "disagree", alt="0~3000"), x)
        self.assertFalse(self.need("(×0.1V)", "disagree", scale=0.1))


@unittest.skipUnless(base.DSN, "TEST_DB_DSN 未设置")
class CardDbTest(base.ProfileReviewDbTest):
    KEYS = (("u_a", "V"), ("u_b", "V"), ("p_total", "kW"), ("energy_imp_kwh", "kWh"))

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

    def test_after_the_card_what_is_asked_again(self):
        """只确认过的：这行别的格变了就重问。写了值的是整表的值，同逐格改值，有意不重问；真会变的两种照旧拦住。"""
        rows = [*(row(i, r["cells"]["order"], key=k, unit=cell(u)) for i, (r, (k, u)) in enumerate(zip(ZT, self.KEYS))), row(5, typ="uint16", key="freq_hz", unit=cell("Hz"))]
        rename = {"row": 2, "field": "name", "v": "改名"}
        iid = self.job(rows=rows)
        self.put(iid, "ABCD")
        self.assertIn((2, "order"), pend(self.review(iid, rename).json()))
        iid = self.job(rows=rows)
        self.put(iid, "CDAB")
        self.assertEqual({x for x in pend(self.review(iid, rename).json()) if x[1] == "order"}, set())
        self.assertIn((4, "order"), pend(self.review(iid, {"row": 4, "field": "type", "v": "float32"}).json()))   # 16 位改成 32 位、没写字节序
        s = self.review(iid, {"row": 0, "field": "order", "v": "ABCD"}).json()
        self.assertIn("order_mixed", {x["code"] for x in s["issues"]})
        self.assertEqual(self.review(iid, *({k: p[k] for k in ("row", "field", "sig")} for p in s["pending"])).json()["pending"], [])   # 全点「核对过了」也存不了
        self.assertEqual(self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True}).status_code, 422)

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

    def test_two_people_at_once(self):
        """两个人拿着同一张卡同时提交：先拿到行锁的存上，后一个 409，不覆盖前一个。"""
        iid = self.job(rows=ZT)
        g, out, ts = self.get(iid)["cards"][0]["gsig"], {}, []
        try:
            with self.su.transaction():   # 先占住这一行，让两个请求都排在锁上
                self.su.execute("SELECT 1 FROM profile_import WHERE id = %s FOR UPDATE", (iid,))
                for v in ("ABCD", "CDAB"):
                    ts.append(threading.Thread(target=lambda v=v: out.__setitem__(v, self.put(iid, v, gsig=g).status_code)))
                    ts[-1].start()
                end = time.monotonic() + 15
                while self.q("SELECT pg_stat_clear_snapshot()") and self.q("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")[0] < 2:
                    self.assertLess(time.monotonic(), end, "没有等到两个请求都在等锁")
                    self.assertTrue(all(t.is_alive() for t in ts), "有请求没等锁就结束了")
                    time.sleep(0.02)
        finally:
            for t in ts:
                t.join(30)
        self.assertEqual(sorted(out.values()), [200, 409])
        won = next(v for v, code in out.items() if code == 200)
        rv = self.stored(iid)
        self.assertEqual([c["v"] for c in rv["cards"]], [won])
        self.assertEqual({c.get("v") for c in rv["cells"].values()}, {None} if won == "ABCD" else {"CDAB"})

    def test_switches_flipped_after_confirm(self):
        iid = self.job(rows=ZT)
        self.put(iid, "ABCD")
        for env in ({"PROFILE_IMPORT_CARDS": "0"}, {"CUSTOM_POINTS": "0"}):   # 卡上确认过的字节序格，哪个开关变了都还算数
            with mock.patch.dict(os.environ, env):
                self.assertFalse({x for x in pend(self.get(iid)) if x[1] == "order"}, env)
        iid = self.job(rows=CustomOffTest.ROWS)   # 整表确认过「自定义点开关没开」，关掉合并后按行问；再开回来仍算确认过
        with mock.patch.dict(os.environ, {"CUSTOM_POINTS": "0"}):
            self.review(iid, {"row": None, "field": "key", "sig": self.sig(iid, None, "key")})
            self.assertEqual(self.get(iid)["pending"], [])
            with mock.patch.dict(os.environ, {"PROFILE_IMPORT_CARDS": "0"}):
                self.assertEqual(pend(self.get(iid)), {(1, "key"), (2, "key"), (3, "key")})
            self.assertEqual(self.get(iid)["pending"], [])

    def test_marked_and_broken_rows_after_the_card(self):
        """带行级标记的行：卡确认后它的字节序格还要逐格看。有 error 的行：卡管它的字节序，error 照旧拦着存草稿。"""
        iid = self.job(rows=[*ZT, row(5, half("ABCD", "one_pass"), flag=["one_pass"]), row(6, half("ABCD"), addr=cell("乱写"))])
        s = self.put(iid, "ABCD").json()
        self.assertEqual({x for x in pend(s) if x[1] == "order"}, {(5, "order")})
        self.assertIn(6, {x["row"] for x in s["errors"]})
        self.assertEqual(self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True}).status_code, 422)

    def test_chosen_order_reaches_the_draft(self):
        """选的就是读到的、但要导入的 32 位行一行都没写着它：存出的草稿也要是这个字节序（不写就按 ABCD 读，全错）。"""
        rows = [row(i, key=k, unit=cell(u)) for i, (k, u) in enumerate(self.KEYS)]
        for name, rs in {"只在第二遍": [{"cells": {**r["cells"], "order": {**half(None), "alt": "CDAB"}}} for r in rows], "写寄存器": [*rows, row(5, seen("CDAB"), rw=cell("w"))],
                         "uint32 不导入": [*rows, row(5, seen("CDAB"), typ="uint32")], "16 位": [*rows, row(5, seen("CDAB"), typ="uint16", key="freq_hz", unit=cell("Hz"))]}.items():
            with self.subTest(name), mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "0"}):
                iid = self.job(rows=rs)
                self.assertEqual(self.put(iid, "CDAB").json()["pending"], [])
                r = self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.order_of(iid), "CDAB")

    def order_of(self, iid):
        return self.q("SELECT p.content FROM model_profile p JOIN profile_import i ON i.profile_id = p.id WHERE i.id = %s", iid)[0].get("byte_order")

    def test_whole_way_to_the_draft(self):
        """点卡 → 整表那条「自定义点开关没开」走逐格接口确认 → 量程不问 → 存得了草稿。"""
        rows = [row(i, r["cells"]["order"], key=k, unit=cell(u)) for i, (r, (k, u)) in enumerate(zip(ZT, self.KEYS))]
        iid = self.job(rows=[*rows, row(5, seen("ABCD"), range=cell("0~300", "disagree"))])
        with mock.patch.dict(os.environ, {"CUSTOM_POINTS": "0"}):
            self.assertEqual(pend(self.put(iid, "ABCD").json()), {(None, "key")})
            r = self.review(iid, {"row": None, "field": "key", "sig": self.sig(iid, None, "key")})
            self.assertEqual((r.status_code, r.json()["pending"]), (200, []), r.text)
            r = self.req("POST", f"{base.URL}/{iid}/draft", json={"confirm": True})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.order_of(iid), "ABCD")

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
