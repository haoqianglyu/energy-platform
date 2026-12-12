"""P2-29b-2 点表导入评测：夹具和来源登记对得上；假模型（照标准答案应答）跑通 抽取 → 整理 → 检查 → 打分，全对；
打分本身能抓到错格、缺行、整理失败（不连库、不调真模型）。"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("profile_eval", ROOT / "scripts" / "profile-eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class ProfileEvalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.golds = ev.load_gold()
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

    def test_fake_model_full_marks(self):
        for gid, r in self.res.items():
            self.assertIsNone(r["error"], gid)
            self.assertEqual(r["rows"][0], r["rows"][1], gid)
            self.assertEqual(r["extra"], 0, gid)
            for f in ev.SCORED:
                self.assertEqual(r[f][0], r[f][1], f"{gid} {f}")
        self.assertIn("合计", ev.table(list(zip(self.golds, self.res.values()))))

    def test_scoring_catches_wrong_cells(self):
        def tweak(row):   # 常见错：Scalefactor 照抄成 10（应是 0.1）、点名乱给
            if row["scale"][0] == 0.1:
                row["scale"][0] = 10
            row["key"][0] = "x_whatever"
            return row
        g = next(g for g in self.golds if g["id"] == "victron-grid")
        (_, r), = ev.evaluate([g], tweak=tweak)
        self.assertLess(r["scale"][0], r["scale"][1])
        self.assertEqual(r["addr"][0], r["addr"][1])
        n_std = sum(1 for x in g["rows"] if x["key"] is not None and None not in (x["key"] if isinstance(x["key"], list) else [x["key"]]))
        self.assertEqual(r["key"][1] - r["key"][0], n_std)   # 只有必须对上标准点名的行算错

    def test_missing_rows_and_failed_run_count_as_wrong(self):
        g = next(g for g in self.golds if g["id"] == "victron-temperature")
        r = ev.score(g, None)
        self.assertEqual(r["rows"], [0, len(g["rows"])])
        self.assertEqual(r["type"][0], 0)
        (_, r), = ev.evaluate([g], tweak=lambda row: row if row["addr"][0] != 3304 else {**row, "addr": [9999, 0.9, []]})
        self.assertEqual(r["rows"][0], len(g["rows"]) - 1)
        self.assertEqual(r["extra"], 1)

    def test_normalisation_matches_checks(self):
        self.assertTrue(ev.ok("unit", "V AC", ["V", "V AC"], None) and ev.ok("unit", "kwh", "kWh", None))
        self.assertTrue(ev.ok("type", "Unsigned", "uint16", None))
        self.assertTrue(ev.ok("scale", "0.1", 0.1, None))
        self.assertTrue(ev.ok("scale", None, 1, None))
        self.assertTrue(ev.ok("rw", "R/W", "rw", None))
        self.assertTrue(ev.ok("fc", "FC03", 3, None))
        self.assertTrue(ev.ok("order", "高字在前", "ABCD", None))
        self.assertFalse(ev.ok("order", "ABCD", None, None))   # 原文没写字节序：猜了就算错
        self.assertTrue(ev.ok("addr", "0x0A28", 2600, "hex"))
