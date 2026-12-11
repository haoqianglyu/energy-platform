"""P2-11b 找设备的打分函数（newco/devfind.py）：一组固定用例钉住排序和歧义判断，不连库。

用例覆盖规划验收列的几类：别名、错别字（同音 / 非同音）、拼音首字母、拼音全拼、「2 号」对「二号」「两号」「2#」、两台同名、
区域名 + 类型（「3 号车间的空压机」）、不存在的设备；外加位号、型号、数字边界（「3 号车间」不算在「13 号车间」里）。
"""
import unittest

from newco import devfind
from newco.devfind import Device as D

# 一个站：两栋楼，3 号车间里两台空压机和一台水泵；两块同名的照明电表在不同楼
STATION = [
    D(1, "ac-1", "1号空压机", ("老大",), "空压机", ("GA37",), ("1号楼", "3号车间")),
    D(2, "ac-2", "2号空压机", ("老二", "东边那台"), "空压机", ("GA37",), ("1号楼", "3号车间")),
    D(3, "ac-3", "3号空压机", (), "空压机", ("SA55",), ("2号楼", "5号车间")),
    D(4, "pump-1", "冷却水泵", (), "水泵", (), ("1号楼", "3号车间")),
    D(5, "meter-a", "总进线电表", (), "电表", (), ()),
    D(6, "meter-b1", "照明电表", (), "电表", (), ("2号楼",)),
    D(7, "meter-b2", "照明电表", (), "电表", (), ("1号楼",)),
    D(8, "ct-1", "冷却塔", (), "冷却塔", (), ()),
    D(9, "ch-1", "1号冷机", (), "冷机", (), ()),
]

# (用户说的, 期望判断, 期望候选 id 的前几名（按顺序）, 第一名的命中方式 (field, match) 或 None)
CASES = [
    # 别名（手工 / 学来的都在 aliases 里）
    ("老二", "unique", [2], ("alias", "exact")),
    ("东边那台", "unique", [2], ("alias", "exact")),
    # 名称、中文数字和阿拉伯数字互通、「#」当「号」、全角
    ("2号空压机", "unique", [2], ("name", "exact")),
    ("2 号空压机", "unique", [2], ("name", "exact")),
    ("二号空压机", "unique", [2], ("name", "exact")),
    ("两号空压机", "unique", [2], ("name", "exact")),
    ("2#空压机", "unique", [2], ("name", "exact")),
    ("２号空压机", "unique", [2], ("name", "exact")),
    # 位号（大小写、连字符、前导零）
    ("AC-2", "unique", [2], ("code", "exact")),
    ("ac02", "unique", [2], ("code", "exact")),
    # 错别字：同音（输入法最常见）和不同音的一个错字
    ("1号空亚机", "unique", [1], ("name", "homophone")),
    ("1号空玉机", "unique", [1], ("name", "fuzzy")),
    ("冷确塔", "unique", [8], ("name", "homophone")),
    # 拼音首字母 / 全拼（含一处拼错）
    ("2hkyj", "unique", [2], ("name", "initials")),
    ("lqt", "unique", [8], ("name", "initials")),
    ("lengqueta", "unique", [8], ("name", "pinyin")),
    ("lengquta", "unique", [8], ("name", "pinyin_fuzzy")),
    ("kyj", "ambiguous", [1, 2, 3], ("name", "initials")),          # 三台空压机都叫 kyj
    # 两台同名
    ("照明电表", "ambiguous", [6, 7], ("name", "exact")),            # 同分按名称、位号排
    # 区域 + 类型
    ("3号车间的空压机", "ambiguous", [1, 2, 4], ("type", "part")),   # 3 号车间两台空压机，水泵只沾区域
    ("5号车间的空压机", "unique", [3], ("type", "part")),
    ("1号楼3号车间2号空压机", "unique", [2], ("name", "part")),
    ("3号车间的老二", "unique", [2], ("alias", "part")),
    # 说的是名称的一部分 / 只说类型
    ("空压", "ambiguous", [1, 2, 3], ("name", "contains")),
    ("冷机", "unique", [9], ("name", "contains")),                    # 站里只有一台冷机
    ("空压机", "ambiguous", [1, 2, 3], ("name", "contains")),
    # 型号
    ("SA55", "unique", [3], ("model", "exact")),
    # 不存在的设备
    ("冷冻泵", "none", [], None),
    ("二号冷机", "none", [], None),                                  # 有 1 号冷机、有 2 号空压机，但没有 2 号冷机
    ("13号车间空压机", "none", [], None),                            # 「3号车间」不算出现在「13号车间」里
    ("erhao", "none", [], None),
    ("的", "none", [], None),
]


class DevFindCasesTest(unittest.TestCase):
    def test_fixed_cases(self):
        for q, status, ids, top in CASES:
            with self.subTest(q=q):
                got = devfind.find(q, STATION)
                self.assertEqual(devfind.verdict(got), status, [(c.device.id, c.score, c.reasons) for c in got])
                self.assertEqual([c.device.id for c in got][:len(ids)], ids)
                if top:
                    self.assertIn(top, {(r["field"], r["match"]) for r in got[0].reasons})
                self.assertIs(devfind.is_ambiguous(got), status != "unique")

    def test_scores_sorted_bounded(self):
        for q, *_ in CASES:
            got = devfind.find(q, STATION)
            scores = [c.score for c in got]
            self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertTrue(all(devfind.MIN_SCORE <= s <= 1 for s in scores), (q, scores))
            self.assertLessEqual(len(got), devfind.LIMIT)

    def test_exact_beats_everything(self):
        """说全了名称 / 别名 / 位号就是 1.0，别的设备只沾类型或区域的都和它拉开 CLOSE 以上。"""
        for q, want in (("2号空压机", 2), ("老大", 1), ("pump-1", 4)):
            got = devfind.find(q, STATION)
            self.assertEqual((got[0].device.id, got[0].score), (want, 1.0))
            if len(got) > 1:
                self.assertGreaterEqual(got[0].score - got[1].score, devfind.CLOSE)

    def test_pinyin_before_numerals(self):
        """名称里的「一 / 三 / 百」也按原字算拼音：一号冷机 yhlj、三通阀 stf、百叶窗 byc；转成数字后的 1hlj 也认。"""
        devs = [D(1, "ch-1", "一号冷机"), D(2, "v-1", "三通阀"), D(3, "w-1", "百叶窗")]
        for q, want in (("yhlj", 1), ("yihaolengji", 1), ("1hlj", 1), ("stf", 2), ("santongfa", 2), ("byc", 3)):
            with self.subTest(q=q):
                got = devfind.find(q, devs)
                self.assertEqual((devfind.verdict(got), got[0].device.id), ("unique", want))

    def test_description_alone_not_unique(self):
        """只命中描述词条（区域、类型）的完全一致，就算站里只有这一台也不算认准：问的可能是这栋楼 / 这类设备本身。"""
        devs = [D(1, "ac-1", "1号空压机", (), "空压机", (), ("1号楼",)), D(2, "m-1", "总表", (), "电表")]
        for q in ("1号楼", "电表"):
            with self.subTest(q=q):
                got = devfind.find(q, devs)
                self.assertEqual([c.device.id for c in got], [1 if q == "1号楼" else 2])
                self.assertEqual(devfind.verdict(got), "ambiguous")

    def test_number_mismatch_never_fuzzy(self):
        """数字不同不算错别字：「2号空压机」不会因为只差一个字被当成「1号空压机」的错写。"""
        _, why = devfind.score("2号空压机", STATION[0])
        self.assertNotIn("fuzzy", {r["match"] for r in why})
        self.assertNotIn("homophone", {r["match"] for r in why})

    def test_limit_and_empty(self):
        many = [D(i, f"m-{i}", f"{i}号电表", (), "电表") for i in range(1, 12)]
        self.assertEqual(len(devfind.find("电表", many)), devfind.LIMIT)
        self.assertEqual(len(devfind.find("电表", many, limit=20)), 11)
        self.assertEqual(devfind.find("电表", []), [])
        self.assertEqual(devfind.find("   ", STATION), [])

    def test_order_independent(self):
        """清单顺序不影响结果（同分按名称、位号、id 排）。"""
        for q, *_ in CASES:
            self.assertEqual([c.device.id for c in devfind.find(q, STATION)],
                             [c.device.id for c in devfind.find(q, list(reversed(STATION)))])


class DevFindPartsTest(unittest.TestCase):
    def test_key(self):
        for raw, want in (("二号空压机", "2号空压机"), ("两号", "2号"), ("十二号", "12号"), ("二十号", "20号"), ("二十三", "23"),
                          ("一百零五", "105"), ("二零二六", "2026"), ("2# 冷机", "2号冷机"), ("ＡＣ－０２", "ac2"),
                          ("3号车间的空压机", "3号车间空压机"), ("No.10", "no10"), ("", "")):
            with self.subTest(raw=raw):
                self.assertEqual(devfind.key(raw), want)

    def test_pinyin(self):
        self.assertEqual(devfind.pinyin("2号空压机"), ("2haokongyaji", "2hkyj"))
        self.assertEqual(devfind.pinyin("冷却塔"), ("lengqueta", "lqt"))

    def test_verdict_thresholds(self):
        c = lambda i, s: devfind.Candidate(D(i, f"d{i}", f"设备{i}"), s)   # noqa: E731
        self.assertEqual(devfind.verdict([]), "none")
        self.assertEqual(devfind.verdict([c(1, 0.9)]), "unique")
        self.assertEqual(devfind.verdict([c(1, devfind.SURE - 0.01)]), "ambiguous")          # 只有一个但分不够
        self.assertEqual(devfind.verdict([c(1, 0.9), c(2, 0.81)]), "ambiguous")              # 前两名接近
        self.assertEqual(devfind.verdict([c(1, 0.9), c(2, 0.79)]), "unique")
        self.assertEqual(devfind.verdict([c(1, devfind.SURE)]), "unique")
        self.assertGreater(devfind.SURE, max(devfind.WEIGHT[f] for f in ("type", "area")))


if __name__ == "__main__":
    unittest.main()
