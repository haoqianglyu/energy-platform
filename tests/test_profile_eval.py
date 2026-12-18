"""P2-29b-2 点表导入评测：夹具和来源登记对得上；假模型（照标准答案应答）跑通 抽取 → 整理 → 检查 → 打分，全对；
打分本身能抓到错格、缺行、整理失败（不连库、不调真模型）。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("profile_eval", ROOT / "scripts" / "profile-eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class ProfileEvalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all = ev.load_gold()
        cls.golds = [g for g in cls.all if not g.get("local")]   # 原件在仓库里的；版权原件只在本地，CI 里没有
        cls.res = dict((g["id"], r) for g, r in ev.evaluate(cls.golds))

    def test_fixtures_and_sources(self):
        self.assertGreaterEqual(len(self.golds), 4)
        self.assertEqual(ev.validate(self.golds), [])
        sources = (ROOT / "tests" / "fixtures" / "profile-import" / "SOURCES.md").read_text(encoding="utf-8")
        committed = {p.name for p in ev.EVAL.iterdir() if not p.name.endswith(".gold.json")}
        self.assertEqual(committed, {g["file"] for g in self.golds})   # 进仓库的文件都有标准答案，反过来也是
        for name in committed:
            self.assertIn(f"`eval/{name}`", sources, name)   # 每份都登记了来源和许可
        for p in ev.EVAL.iterdir():
            self.assertLessEqual(p.stat().st_size, 1 << 20, p.name)

    def test_local_only_golds(self):
        local = [g for g in self.all if g.get("local")]
        self.assertGreaterEqual(len(self.all), 10)
        self.assertEqual(ev.validate(local), [])   # 原件没下载也能过
        sources = (ROOT / "tests" / "fixtures" / "profile-import" / "SOURCES.md").read_text(encoding="utf-8")
        for g in local:
            self.assertRegex(g["sha256"], r"^[0-9a-f]{64}$", g["id"])
            self.assertIn(f"`{g['file']}`", sources, g["id"])
            self.assertFalse((ev.EVAL / g["file"]).exists(), g["id"])   # 版权原件不能放进会提交的目录
        self.assertIn("/tests/fixtures/profile-import/local/", (ROOT / ".gitignore").read_text(encoding="utf-8"))

    def test_local_file_must_be_the_same_version(self):
        g = next(g for g in self.all if g.get("local"))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ev, "LOCAL", Path(d)):
            (Path(d) / g["file"]).write_bytes(b"%PDF-other")
            self.assertIn("sha256", "".join(ev.validate([g])))
            self.assertEqual(ev.validate([g], local_files=False), [])   # 假模型不读原件，不拦

    def test_address_alternatives(self):
        gold = {"category": None, "rows": [{"addr": [99, 100], "name": "Uab"}]}
        for a, want in ((99, 1), (100, 1), (101, 0)):
            self.assertEqual(ev.score(gold, self.result({"name": "Uab", "addr": a}))["addr"], [want, 1])
        gold["rows"].append({"addr": [100, 101], "name": "Ubc"})   # 整张表要用同一种
        for pair, want in (((99, 100), 2), ((100, 101), 2), ((99, 101), 1)):
            got = self.result({"name": "Uab", "addr": pair[0]}, {"name": "Ubc", "addr": pair[1]})
            self.assertEqual(ev.score(gold, got)["addr"], [want, 2], pair)

    def test_one_placeholder_covers_one_lost_row(self):
        gold = {"category": None, "rows": [{"addr": a, "name": n} for a, n in ((1, "Ua"), (2, "Ub"), (2, "Uc"))]}
        res = self.result({"name": "Ua", "addr": 1, "type": "uint16"}, {"name": "Ub", "addr": 2})
        res["rows"][1]["flag"] = ["missed"]
        got = ev.score(gold, res)
        self.assertEqual((got["rows"], got["lost"], got["placeholders"]), ([1, 3], [1, 2], 1))   # 占位行不算认出来的；一行只抵一行

    def grid(self, tweak=None):
        g = next(g for g in self.golds if g["id"] == "victron-grid")
        return g, ev.evaluate([g], tweak=tweak)[0][1] if tweak else self.res["victron-grid"]

    def test_fake_model_full_marks(self):
        for gid, r in self.res.items():
            self.assertIsNone(r["error"], gid)
            self.assertEqual((r["rows"][0], r["extra"], r["pred"]), (r["rows"][1], 0, r["rows"][1]), gid)
            for f in ev.SCORED:
                self.assertEqual(r[f][0], r[f][1], f"{gid} {f}")
        _, r = self.grid()
        self.assertEqual(r["rows"], [33, 33])
        for f in set(ev.SCORED) - {"fc"}:
            self.assertEqual(r[f], [33, 33], f)
        self.assertEqual(r["fc"], [0, 0])   # 标准答案 fc 全是 "*"：不计分，分母 0
        self.assertIn("合计", ev.table(list(zip(self.golds, self.res.values()))))

    def test_scoring_catches_wrong_cells(self):
        def tweak(row):   # 常见错：Scalefactor 照抄成 10（应是 0.1）、点名乱给
            if row["scale"][0] == 0.1:
                row["scale"][0] = 10
            row["key"][0] = "x_whatever"
            return row
        _, r = self.grid(tweak)
        self.assertEqual(r["scale"], [27, 33])   # 3 个电压 + 3 个电流
        self.assertEqual(r["key"], [23, 33])     # 10 行必须对上标准点名，其余标准答案是空或可空
        self.assertEqual(r["addr"], [33, 33])

    def test_clicks_and_order_card(self):
        """要点的次数：开关开时整表字节序卡算一次；读到的和标准答案不一样要标出来；两遍不一致的量程不再问。"""
        gold = {"category": None, "rows": [{"addr": a, "name": f"N{a}", "type": "float32", "order": "ABCD"} for a in (0, 2, 4)]}

        def one(order):
            return ev.score(gold, {"rows": [{"cells": {"name": {"v": f"N{a}"}, "addr": {"v": a}, "type": {"v": "float32"}, "scale": {"v": 1}, "fc": {"v": "03"}, "key": {"v": "u_a" if a == 0 else None},
                                                       "unit": {"v": "V"}, "range": {"v": "0~300", "alt": None, "flag": ["disagree"]}, "order": {"v": order, "alt": None, "flag": ["disagree"]}}} for a in (0, 2, 4)]})
        with mock.patch.dict("os.environ", {"CUSTOM_POINTS": "1"}):
            r, bad = one("ABCD"), one("CDAB")
        self.assertEqual((r["clicks"], r["card"], r["card_bad"], r["unasked"]), ([6, 1], {"case": "B", "read": "ABCD", "n": 3}, False, []))
        self.assertTrue(bad["card_bad"])
        self.assertIn("和答案不一样", ev.table([({**gold, "id": "x"}, {**bad, "error": None})]))
        with mock.patch.dict("os.environ", {"CUSTOM_POINTS": "1"}):
            blank = one(None)   # 手册写了 ABCD、AI 两遍都没读到：卡说「原文没写」，也算和答案不一样
        self.assertEqual((blank["card"]["case"], blank["card_bad"]), ("A", True))

    def test_wrong_keys_folded_into_table_line(self):
        """「自定义点开关没开」合成整表一条后，点名留空、答案其实是标准点的格单独列出来；前面有占位行时卡管的行号不能错位。"""
        gold = {"category": None, "rows": [{"addr": a, "name": f"N{a}", "type": "float32", "key": k, "order": "*" if a else "ABCD"} for a, k in ((0, "i_a"), (2, "u_a"), (4, None))]}
        cells = [{"name": {"v": f"N{a}"}, "addr": {"v": a}, "type": {"v": "float32"}, "fc": {"v": "03"}, "unit": {"v": u}, "key": {"v": k}, "order": {"v": "CDAB", "alt": None, "flag": ["disagree"]}}
                 for a, u, k in ((0, "A", None), (2, "V", "u_a"), (4, "V", None))]
        lost = {"flag": ["missed"], "cells": {"name": {"v": "多的一行", "flag": ["missed"]}, "addr": {"v": 90, "flag": ["missed"]}}}
        with mock.patch.dict("os.environ", {"CUSTOM_POINTS": "0"}):
            r = ev.score(gold, {"rows": [lost, *({"cells": x} for x in cells)]})
        self.assertEqual((r["folded"], r["unasked"], r["card_bad"]), (["0.key"], [], True))
        self.assertIn("只在整表提示里的格 x：0.key", ev.table([({**gold, "id": "x"}, {**r, "error": None})]))

    def test_silent_errors_compared_on_both_sides_of_the_switch(self):
        """错没标在开关关、开时各算一遍：开了以后少问的格里有错的，表里要报出来。"""
        gold = {"category": None, "rows": [{"addr": 0, "name": "N0", "type": "uint16", "unit": "V", "fc": "03", "key": "u_a"}]}
        got = {"rows": [{"cells": {"name": {"v": "N0"}, "addr": {"v": 0}, "type": {"v": "uint16"}, "scale": {"v": 1}, "fc": {"v": "03"}, "unit": {"v": "V"}, "key": {"v": "u_b", "flag": ["disagree"]}}}]}
        r = ev.score(gold, got)
        self.assertEqual((r["silent"], r["silent_on"]), ([], []))
        real = ev.review_state

        def less(result, review, category, cards=False):   # 装作开关开时点名格不问了
            s = real(result, review, category, cards)
            return {**s, "pending": [p for p in s["pending"] if p["field"] != "key"]} if cards else s
        with mock.patch.object(ev, "review_state", less):
            r = ev.score(gold, got)
        self.assertEqual((r["silent"], r["silent_on"]), ([], ["0.key"]))
        self.assertIn("错没标变了", ev.table([({**gold, "id": "x"}, {**r, "error": None})]))

    def test_silent_errors_counted(self):
        """错了但没标黄、程序也没提示的格单独数；标黄的、留空有提示的不算。"""
        gold = {"category": None, "rows": [{"addr": 100, "name": "Uab", "type": "uint16", "scale": 0.1, "unit": "V", "fc": "03"}]}
        one = lambda flag=None, **kw: ev.score(gold, {"rows": [{"cells": {f: {"v": v, **({"flag": flag} if flag and f == "scale" else {})} for f, v in   # noqa: E731
                                                                         {"name": "Uab", "addr": 100, "type": "uint16", "unit": "V", "fc": "03", **kw}.items()}}]})
        self.assertEqual([(r["silent"], r["scaled"]) for r in (one(scale=0.1), one(scale=1), one(["disagree"], scale=1), one())],
                         [([], [1, 1]), (["100.scale"], [0, 1]), ([], [0, 1]), ([], [0, 1])])

    def test_silent_errors_not_hidden_by_table_warnings(self):
        rows = [{"name": f"P{i}", "addr": i, "type": "uint16", "scale": 1, "unit": "V", "fc": "03"} for i in range(3)]
        gold = {"category": None, "rows": rows}
        got = lambda a: self.result(*({**r, "addr": x} for r, x in zip(rows, a)))   # noqa: E731
        self.assertEqual(ev.score(gold, got(["40001", "40002", "40009"]))["silent"], ["2.addr（整表提示过）"])   # addr_plc 盖不住单格抄错
        self.assertEqual(ev.score(gold, got(["4X0000", "4X0001", "4X0009"]))["silent"], [])                    # 整列判断不了：存不了，不算漏
        self.assertEqual(ev.score(gold, self.result(*({**r, "rw": "w", "type": "int16"} for r in rows)))["silent"], [])   # 不导入的行不算

    def test_shifted_addresses_score_zero(self):
        _, r = self.grid(lambda row: {**row, "addr": [row["addr"][0] + 1, 0.9, row["addr"][2]]})
        self.assertEqual(r["addr"], [0, 33])
        self.assertEqual((r["rows"], r["type"], r["scale"], r["extra"]), ([33, 33], [33, 33], [33, 33], 0))   # 其余格按名称配上的行比

    def test_missing_rows_and_failed_run_count_as_wrong(self):
        g = next(g for g in self.golds if g["id"] == "victron-temperature")
        self.assertEqual((ev.score(g, None)["rows"], ev.score(g, None)["type"]), ([0, 15], [0, 15]))
        (_, r), = ev.evaluate([g], tweak=lambda row: row if row["name"][0] != "Temperature" else {**row, "name": ["温度 1", 0.9, []], "addr": [9999, 0.9, []]})
        self.assertEqual((r["rows"], r["type"], r["extra"], r["pred"]), ([14, 15], [14, 15], 1, 15))

    @staticmethod
    def result(*rows):
        return {"rows": [{"cells": {f: {"v": v} for f, v in r.items()}} for r in rows]}

    def test_same_address_picked_by_name_and_reserved_not_extra(self):
        gold = {"category": None, "rows": [{"addr": 2600, "name": "Grid L1 - Power", "type": "int16"}]}
        r = ev.score(gold, self.result({"name": "Other", "addr": "2600", "type": "uint16"},
                                       {"name": "Grid L1 - Power", "addr": "2600", "type": "int16"},
                                       {"name": "RESERVED", "addr": "2601", "type": "uint16"}))
        self.assertEqual((r["rows"], r["addr"], r["type"], r["extra"], r["pred"]), ([1, 1], [1, 1], [1, 1], 1, 2))

    def test_name_suffix_falls_back_to_address(self):
        _, r = self.grid(lambda row: {**row, "name": [row["name"][0] + " (W)", 0.9, row["name"][2]]})
        self.assertEqual((r["rows"], r["addr"], r["name"], r["type"], r["extra"]), ([33, 33], [33, 33], [0, 33], [33, 33], 0))

    def test_same_name_wrong_addresses_independent_of_order(self):
        gold = {"category": None, "rows": [{"addr": 2600, "name": "Grid L1 - Power", "type": "int16"},
                                           {"addr": 2638, "name": "Grid L1 - Power", "type": "int32"}]}
        a = {"name": "Grid L1 - Power", "addr": "2601", "type": "int16"}
        b = {"name": "Grid L1 - Power", "addr": "2639", "type": "int32"}
        r1, r2 = ev.score(gold, self.result(a, b)), ev.score(gold, self.result(b, a))
        self.assertEqual((r1["addr"], r1["type"]), ([0, 2], [2, 2]))
        self.assertEqual({k: v for k, v in r1.items() if k != "issues"}, {k: v for k, v in r2.items() if k != "issues"})

    def test_same_name_pairs_globally_nearest(self):
        gold = {"category": None, "rows": [{"addr": 2600, "name": "Power", "type": "int16"}, {"addr": 2638, "name": "Power", "type": "int32"}]}
        r = ev.score(gold, self.result({"name": "Power", "addr": "2637", "type": "int32"}))
        self.assertEqual((r["rows"], r["type"], r["addr"]), ([1, 2], [1, 2], [0, 2]))   # 配给 2638，不是排在前面的 2600

    def test_extra_row_with_other_notation_keeps_addresses(self):
        gold = {"category": None, "rows": [{"addr": 1, "name": "A"}, {"addr": 2, "name": "B"}]}
        r = ev.score(gold, self.result({"name": "A", "addr": 1, "type": "uint16"}, {"name": "B", "addr": 2, "type": "uint16"},
                                       {"name": "extra", "addr": "0x3", "type": "uint16"}))
        self.assertEqual((r["addr"], r["extra"], r["addr_unsure"]), ([2, 2], 1, False))
        gold2 = {"category": None, "rows": [{"addr": 2600, "name": "A"}, {"addr": 2601, "name": "B"}]}
        r = ev.score(gold2, self.result({"name": "A", "addr": "2600"}, {"name": "B", "addr": "2601"}, {"name": "x", "addr": "0x3"}))
        self.assertEqual((r["addr"], r["addr_unsure"]), ([2, 2], False))   # 十进制字符串表多出 0x3：写法只按配上的行判断
        plc = {"category": None, "rows": [{"addr": i, "name": f"P{i}"} for i in range(10)]}
        r = ev.score(plc, self.result(*({"name": f"P{i}", "addr": str(40001 + i), "type": "uint16"} for i in range(10)),
                                      {"name": "从站地址", "addr": "1", "type": "uint16"}))
        self.assertEqual((r["addr"], r["extra"]), ([10, 10], 1))
        hexg = {"category": None, "rows": [{"addr": 16 + i, "name": f"H{i}"} for i in range(4)]}
        r = ev.score(hexg, self.result(*({"name": f"H{i}", "addr": f"0x{16 + i:X}"} for i in range(4)), {"name": "波特率", "addr": 9600}))
        self.assertEqual(r["addr"], [4, 4])
        r = ev.score({"category": None, "rows": [{"addr": 1, "name": "A"}]}, self.result({"name": "zzz", "addr": "1"}))
        self.assertEqual((r["rows"], r["addr"], r["name"], r["addr_unsure"]), ([1, 1], [1, 1], [0, 1], True))   # 没有按名称配上的行
        self.assertIn("地址写法判断不了", ev.table([({"id": "x"}, {**r, "error": None})]))

    def test_only_placeholder_names_are_reserved(self):
        gold = {"category": None, "rows": [{"addr": 1, "name": "A"}]}
        r = ev.score(gold, self.result({"name": "A", "addr": "1"}, {"name": "RESERVED 2", "addr": "2"}, {"name": " 备用 ", "addr": "3"},
                                       {"name": "保留(4)", "addr": "4"}, {"name": "备用电源电压", "addr": "5"}))
        self.assertEqual((r["extra"], r["pred"]), (1, 2))
        self.assertTrue(ev.ok("unit", " ", None, None))   # 只有空白算空

    def test_plc_integer_addresses(self):
        self.assertTrue(ev.ok("addr", 40001, 0, "plc"))
        self.assertTrue(ev.ok("addr", "40001", 0, "plc"))
        gold = {"category": None, "rows": [{"addr": 0, "name": "Ua"}, {"addr": 1, "name": "Ub"}]}
        r = ev.score(gold, self.result({"name": "Ua", "addr": 40001, "type": "uint16"}, {"name": "Ub", "addr": 40002, "type": "uint16"}))
        self.assertEqual(r["addr"], [2, 2])

    def test_unrecognised_value_is_not_empty(self):
        gold = {"category": None, "rows": [{"addr": 0, "name": "A", "fc": 3}, {"addr": 1, "name": "B", "fc": None}]}
        r = ev.score(gold, self.result({"name": "A", "addr": "0", "fc": "保持寄存器 04"}, {"name": "B", "addr": "1", "fc": "abc"}))
        self.assertEqual(r["fc"], [0, 2])

    def test_normalisation_matches_checks(self):
        self.assertTrue(ev.ok("unit", "V AC", ["V", "V AC"], None) and ev.ok("unit", "kwh", "kWh", None))
        self.assertTrue(ev.ok("type", "Unsigned", "uint16", None))
        self.assertTrue(ev.ok("scale", "0.1", 0.1, None) and ev.ok("scale", None, 1, None))
        self.assertTrue(ev.ok("rw", "R/W", "rw", None) and ev.ok("rw", None, ["r", None], None))
        self.assertTrue(ev.ok("fc", "FC03", 3, None))
        self.assertTrue(ev.ok("order", "高字在前", "ABCD", None) and ev.ok("range", "-10 至 10", "-10 to 10", None))
        self.assertFalse(ev.ok("range", "10 to 10", "-10 to 10", None))
        self.assertFalse(ev.ok("order", "ABCD", None, None))   # 原文没写字节序：猜了就算错
        self.assertTrue(ev.ok("addr", "0x0A28", 2600, "hex"))

    def test_validate_requires_name(self):
        g = {**self.golds[0], "rows": [{"addr": 1}]}
        self.assertTrue(ev.validate([g]))
