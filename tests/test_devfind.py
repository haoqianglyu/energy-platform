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
    ("kyj", "ambiguous", [1, 2, 3], ("type", "initials")),          # 三台空压机都叫 kyj
    ("yhkyj", "unique", [1], ("name", "initials")),                  # 阿拉伯数字也按中文读：1 号 → yh
    ("ehkyj", "unique", [2], ("name", "initials")),
    ("erhaokongyaji", "unique", [2], ("name", "pinyin")),
    # 两台同名
    ("照明电表", "ambiguous", [6, 7], ("name", "exact")),            # 同分按名称、位号排
    # 区域 + 类型
    ("3号车间的空压机", "ambiguous", [1, 2], ("type", "part")),      # 3 号车间两台空压机
    ("3车间空压机", "ambiguous", [1, 2], ("type", "part")),          # 漏了「号」也一样
    ("5号车间的空压机", "unique", [3], ("type", "part")),
    ("1号楼3号车间2号空压机", "unique", [2], ("name", "part")),
    ("3号车间的老二", "unique", [2], ("alias", "part")),
    # 说的是名称的一部分 / 只说类型
    ("空压", "ambiguous", [1, 2, 3], ("name", "contains")),
    ("那台", "ambiguous", [2], ("alias", "contains")),               # 只说中别名的一段：反问，不直接用
    ("总进线", "ambiguous", [5], ("name", "contains")),
    ("冷机", "ambiguous", [9], ("type", "exact")),                    # 站里只有一台冷机，但只说了类型：也反问
    ("空压机", "ambiguous", [1, 2, 3], ("type", "exact")),
    # 说了编号但站里没有这个编号：列出来反问，不能直接认成那台不带编号的
    ("2号总进线电表", "ambiguous", [5], None),
    ("冷却塔2", "ambiguous", [8], None),
    ("1号冷机2", "ambiguous", [9], None),
    ("2号冷却塔", "ambiguous", [8], None),
    # 型号
    ("SA55", "unique", [3], ("model", "exact")),
    # 不存在的设备
    ("冷冻泵", "none", [], None),
    ("二号冷机", "ambiguous", [9], None),                            # 没有 2 号冷机：列出 1 号冷机让用户确认
    ("13号车间空压机", "none", [], None),                            # 「3号车间」不算出现在「13号车间」里
    ("erhao", "ambiguous", [2], ("name", "pinyin")),                 # 拼音只打了一段
    ("的", "none", [], None),
    # 同义词和「N号机」（P2-12b 演示：「2号机」「压缩机」原来找不到）
    ("压缩机", "ambiguous", [1, 2, 3], ("type", "exact")),
    ("空气压缩机", "ambiguous", [1, 2, 3], ("type", "exact")),
    ("2号压缩机", "unique", [2], ("name", "exact")),
    ("2号机", "unique", [2], ("name", "contains")),
    ("二号机", "unique", [2], ("name", "contains")),
    ("2#机", "unique", [2], ("name", "contains")),
    ("1号机", "ambiguous", [9, 1], ("name", "contains")),            # 1 号空压机和 1 号冷机都是「1号…机」：反问
    ("13号机", "none", [], None),
    ("4号机", "none", [], None),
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

    def test_single_device_type_or_part_not_unique(self):
        """站里只有一台空压机：只说类型名、类型首字母、名称的一段都要反问；说全了名称才 unique。"""
        one = [D(1, "ac-1", "1号空压机", (), "空压机")]
        for q in ("空压机", "kyj", "空压", "压机"):
            with self.subTest(q=q):
                self.assertEqual(devfind.verdict(devfind.find(q, one)), "ambiguous")
        self.assertEqual(devfind.verdict(devfind.find("1号空压机", one)), "unique")

    def test_perf_long_aliases(self):
        """粗性能：300 台、每台 20 个 40 字（别名上限）的长别名，单次 find 不到 1 秒（冷缓存；CI 机器慢，阈值留了余量）。"""
        import time
        filler = "东西南北上下左右前后里外高低大小新旧冷热"
        devs = [D(i, f"d-{i}", f"{i}号空压机", tuple(f"{filler}{i:04d}{j:02d}{filler}"[:40] for j in range(20)), "空压机",
                  ("GA37",), ("1号楼", f"{i % 9}号车间")) for i in range(300)]
        for q in ("kyj", "abcdefghijklmnop", "a" * 40, "冷" * 40, "3号车间的2号空压机"):
            devfind.key.cache_clear(), devfind.key_hao.cache_clear(), devfind.pinyin.cache_clear()
            t = time.perf_counter()
            devfind.find(q, devs)
            with self.subTest(q=q):
                self.assertLess(time.perf_counter() - t, 1.0)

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


class DevFindSynonymTest(unittest.TestCase):
    def test_synonym_keeps_original_pinyin(self):
        """「压缩机」当「空压机」比，但原名的拼音 / 首字母照样能找到（两份都算，取高的）。"""
        devs = [D(1, "c-1", "螺杆压缩机"), D(2, "p-1", "冷却水泵")]
        for q in ("lgysj", "luoganyasuoji", "螺杆压缩机", "螺杆空压机", "lgkyj"):
            with self.subTest(q=q):
                got = devfind.find(q, devs)
                self.assertEqual((devfind.verdict(got), got[0].device.id), ("unique", 1))


class DevFindPartsTest(unittest.TestCase):
    def test_key(self):
        for raw, want in (("二号空压机", "2空压机"), ("两号", "2"), ("十二号", "12"), ("二十号", "20"), ("二十三", "23"),
                          ("一百零五", "105"), ("二零二六", "2026"), ("2# 冷机", "2冷机"), ("ＡＣ－０２", "ac2"),
                          ("3号车间的空压机", "3车间空压机"), ("2号压缩机", "2空压机"), ("No.10", "no10"), ("信号灯", "信号灯"), ("", "")):
            with self.subTest(raw=raw):
                self.assertEqual(devfind.key(raw), want)

    def test_num_cn(self):
        import re
        for n, want in (("1", "一"), ("10", "十"), ("12", "十二"), ("20", "二十"), ("105", "一百零五"), ("110", "一百一十"),
                        ("2026", "二零二六"), ("0", "零")):
            self.assertEqual(devfind._num_cn(re.match(r"\d+", n)), want)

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

class ParenNameTest(unittest.TestCase):
    """12/12 线上：名称带规格括号，「1号空压机」只算部分说中、三台都 0.6 要点选。去掉括号那段另算一个名称词条。"""
    DEVS = [devfind.Device(1, "c1", "1# 空压机（75 kW 定频）", type_name="空压机"),
            devfind.Device(2, "c2", "2# 空压机（75 kW 定频）", type_name="空压机"),
            devfind.Device(3, "c3", "3# 空压机（55 kW 变频）", type_name="空压机"),
            devfind.Device(4, "meter-c1", "1# 空压机电表", type_name="电表")]

    def test_unique(self):
        for q in ("1号空压机", "1# 空压机", "一号空压机", "#1空压机", "1#空压机", "1号空气压缩机"):
            with self.subTest(q=q):
                c = devfind.find(q, self.DEVS)
                self.assertEqual((devfind.verdict(c), c[0].device.code), ("unique", "c1"))

    def test_full_name_and_paren_part(self):
        c = devfind.find("1# 空压机（75 kW 定频）", self.DEVS)
        self.assertEqual((devfind.verdict(c), c[0].device.code, c[0].score), ("unique", "c1", 1.0))
        # 只说规格：三台里两台一样，照样反问
        self.assertEqual(devfind.verdict(devfind.find("75 kW 定频", self.DEVS)), "ambiguous")

    def test_paren_alias(self):
        d = [devfind.Device(1, "c1", "甲", aliases=("3号机（东边那台）",)), devfind.Device(2, "c2", "乙")]
        c = devfind.find("3号机", d)
        self.assertEqual((devfind.verdict(c), c[0].device.code), ("unique", "c1"))

    def test_review_r1(self):
        """评审 r1：泛称去括号后不能认定一台；全名和「全名（说明）」都在时说全名的那台胜出。"""
        D = devfind.Device
        devs = [D(1, "a", "空压机（备用）", type_name="空压机"), D(2, "b", "1号空压机", type_name="空压机"), D(3, "c", "2号空压机", type_name="空压机")]
        self.assertEqual(devfind.verdict(devfind.find("空压机", devs)), "ambiguous")
        devs = [D(1, "a", "三通阀（备用）"), D(2, "b", "1号三通阀")]   # Codex r2：「三」是名称的一部分，不是编号
        self.assertEqual(devfind.verdict(devfind.find("三通阀", devs)), "ambiguous")
        for devs, q in (([D(1, "a", "UPS（备用）"), D(2, "b", "1号UPS")], "UPS"),                 # Codex r3：字母 / 规格不是编号
                        ([D(1, "a", "DN50阀门（备用）"), D(2, "b", "1号DN50阀门")], "DN50阀门")):
            with self.subTest(q=q):
                self.assertEqual(devfind.verdict(devfind.find(q, devs)), "ambiguous")
        self.assertEqual(devfind.verdict(devfind.find("信号2", [D(1, "a", "信号2（备用）"), D(2, "b", "1号信号2")])), "ambiguous")
        # 已知取舍（Fable 裁定）：括号里是位置、另一台把位置写在前面时，选去括号后编号对上的那台
        c = devfind.find("1号空压机", [D(1, "a", "1号空压机（2号楼）"), D(2, "b", "3号楼1号空压机")])
        self.assertEqual((devfind.verdict(c), c[0].device.code), ("unique", "a"))
        c = devfind.find("一号空压机", [D(1, "a", "一号空压机（75 kW）"), D(2, "b", "2号空压机")])   # 中文编号照样算
        self.assertEqual((devfind.verdict(c), c[0].device.code), ("unique", "a"))
        for devs, q, want in (([D(1, "a", "1# 空压机"), D(2, "b", "1# 空压机（备用）")], "1号空压机", "a"),
                              ([D(1, "a", "冷却塔"), D(2, "b", "冷却塔(东)")], "冷却塔", "a"),
                              ([D(1, "a", "1# 空压机"), D(2, "b", "1# 空压机（备用）")], "1# 空压机（备用）", "b")):
            with self.subTest(q=q, want=want):
                c = devfind.find(q, devs)
                self.assertEqual((devfind.verdict(c), c[0].device.code), ("unique", want))

if __name__ == "__main__":
    unittest.main()


class PickTest(unittest.TestCase):
    """问答认设备（devfind.pick）：只认说的那类设备、不列它的电表；只剩一个直接用。打分（find / verdict）不变。"""
    ONE = [D(1, "c1", "1# 空压机（GA37）", (), "空压机", ("GA37",), ("1号楼",)), D(2, "meter-c1", "1# 空压机电表", (), "电表", measures=1)]
    TWO = [*ONE, D(3, "c2", "2# 空压机", (), "空压机"), D(4, "meter-c2", "2# 空压机电表", (), "电表", measures=3)]

    def check(self, devs, q, status, ids):
        with self.subTest(q=q):
            got = devfind.pick(q, devs)
            self.assertEqual((got[0], [c.device.id for c in got[1]][:1 if status == "unique" else None]), (status, ids))   # 直接认的只用第一名

    def test_single(self):
        for q in ("空压机", "那台空压机", "这台空压机", "压缩机", "kyj", "kongyaji", "空鸭机", "1号", "1号空压机", "空压机现在功率多少", "1号空压机功率"):
            self.check(self.ONE, q, "unique", [1])
        for q in ("电表", "那块电表", "空压机电表", "1号空压机电表", "1号空压机的电表"):
            self.check(self.ONE, q, "unique", [2])
        for q in ("空压", "压机", "5号空压机", "空压机房"):   # 泛的一段、编号对不上、说的是地方：仍反问，也不列它的电表
            self.check(self.ONE, q, "ambiguous", [1])
        for q in ("空调机", "冷机", "热泵"):
            self.check(self.ONE, q, "none", [])

    def test_two(self):
        self.check(self.TWO, "那台空压机", "ambiguous", [1, 3])
        self.check(self.TWO, "空压机电表", "ambiguous", [2, 4])
        self.check(self.TWO, "2号", "unique", [3])
        self.check(self.TWO, "2号空压机", "unique", [3])

    def test_fixed_cases_unchanged(self):
        """原来的固定问法：除「只剩一个」的两条变成直接认，其余和 find / verdict 一样。"""
        now = {"总进线": "unique", "冷机": "unique"}
        for q, status, ids, _ in CASES:
            with self.subTest(q=q):
                got = devfind.pick(q, STATION)
                self.assertEqual((got[0], [c.device.id for c in got[1]][:len(ids)]), (now.get(q, status), ids))

    def test_filter_before_limit(self):
        """电表排在前面占满 5 个名额时，空压机不能被挤掉。"""
        devs = [D(i, f"m{i}", f"空压机{i}表", (), "电表") for i in range(1, 9)] + [D(20, "c1", "1# 空压机（GA37）", (), "空压机")]
        self.check(devs, "空压机", "unique", [20])

    def test_learned_alias_on_meter(self):
        """以前点选时把「那台空压机」记成了电表的别名：现在问的仍是空压机。"""
        devs = [self.ONE[0], D(2, "meter-c1", "1# 空压机电表", ("那台空压机",), "电表", measures=1)]
        self.check(devs, "那台空压机", "unique", [1])

    def test_same_name_meter(self):
        """电表和空压机同名：没说「表」就是空压机。"""
        self.check([D(1, "c1", "1# 空压机", (), "空压机"), D(2, "m1", "1# 空压机", (), "电表", measures=1)], "1号空压机", "unique", [1])

    def test_other_type_said_in_full(self):
        """名称里带别的类型词、整段说全了的，照样认得出（不被按类型滤掉）。"""
        devs = [*self.ONE, D(5, "v1", "空压机变频器", (), "变频器"), D(6, "t1", "空压机总表", (), "电表")]
        self.check(devs, "空压机变频器", "unique", [5])
        self.check(devs, "空压机总表", "unique", [6])

    def test_type_word_as_modifier(self):
        """评审 r1：类型词后面还有别的字（「空压机冷却泵」「空压机出口压力」）时，不能按空压机过滤，更不能直接给空压机。"""
        ac, pump = D(1, "c1", "1# 空压机", (), "空压机"), D(2, "p1", "空压机冷却水泵", (), "水泵")
        self.check([ac, pump], "空压机冷却泵", "unique", [2])
        fan = D(3, "f1", "东区空压机排风机", (), "电表")
        got = devfind.pick("东区空压机风机", [D(1, "c1", "东区空压机", (), "空压机"), fan])
        self.assertEqual((got[0], got[1][0].device.id), ("ambiguous", 3))
        self.check([ac, D(2, "p1", "1# 空压机冷却水泵", (), "水泵")], "1号空压机水泵", "ambiguous", [2])
        self.check([ac, D(2, "p1", "补水泵", (), "水泵")], "1号空压机冷却塔", "ambiguous", [1])
        meter = D(5, "m1", "1# 空压机电表", (), "电表", measures=1)
        for q in ("1号空压机风机", "1号空压机出口", "1号空压机水冷"):   # 去掉电表后只剩空压机分数高，也不能认定
            self.assertEqual(devfind.pick(q, [ac, meter, D(6, "x", "1# 空压机冷却风机", (), "智能插座")])[0], "ambiguous", q)
        press = D(4, "pt", "空压机出口压力变送器", (), "压力变送器")
        self.assertIn(4, [c.device.id for c in devfind.pick("空压机出口压力", [ac, press])[1]])
        self.check([ac, D(5, "m1", "1# 空压机功率电表", (), "电表", measures=1)], "空压机状态", "unique", [1])

    def test_meter_found_by_measures(self):
        """评审 r1（Fable）：电表名称里没有「空压机」（「1# 电表」「单相电表」）时，按计量关系找，不能说没找到。"""
        c1, c2 = D(1, "c1", "1# 空压机", (), "空压机"), D(2, "c2", "2# 空压机", (), "空压机")
        m1, m2 = D(3, "m1", "1# 电表", (), "电表", measures=1), D(4, "m2", "2# 电表", (), "电表", measures=2)
        self.check([c1, D(3, "m", "单相电表", (), "电表", measures=1)], "空压机的电表", "unique", [3])
        self.check([c1, D(3, "m", "单相电表", (), "电表", measures=1)], "空压机的电表读数", "unique", [3])
        self.check([c1, c2, m1, m2], "空压机电表", "ambiguous", [3, 4])
        self.check([c1, c2, m1, m2], "2号空压机电表", "unique", [4])
        self.check([c1, c2], "2号空压机电表", "ambiguous", [2])      # 没登记电表：列出那台
        self.check([c1, m1], "冷机电表", "none", [])

    def test_power_meter_word(self):
        """评审 r1：「1号空压机功率表」说的是表。"""
        self.assertNotEqual(devfind.pick("1号空压机功率表", self.ONE)[1][0].device.id, 1)

    def test_place_not_device(self):
        """评审 r1：「3号车间」是地方，不能认成「3号车间空压机」。"""
        devs = [D(1, "c1", "3号车间空压机", (), "空压机"), D(2, "m1", "3号车间空压机电表", (), "电表", measures=1)]
        self.check(devs, "3号车间", "ambiguous", [1])
        self.check(devs, "3号车间昨天用了多少电", "ambiguous", [1])

        devs = [D(1, "c1", "A栋空压机", (), "空压机"), D(2, "m1", "A栋空压机电表", (), "电表", measures=1), D(3, "c2", "一期空压机", (), "空压机")]
        self.check(devs, "A栋昨天用了多少电", "ambiguous", [1])
        self.check(devs, "一期用了多少电", "ambiguous", [3])

    def test_untyped_counts(self):
        """类型没填、名称带「空压机」的也算一台：不能当成只有一台。"""
        self.check([self.ONE[0], D(3, "x", "备用空压机")], "空压机", "ambiguous", [1, 3])

    def test_generic_part(self):
        self.check([D(1, "l1", "主机房照明箱", (), "电表")], "主机", "ambiguous", [1])
        self.check([D(1, "l1", "主机房照明箱", ("东边那台",), "空压机")], "那台", "ambiguous", [1])

    def test_only_its_meter(self):
        devs = [D(1, "m", "2# 水泵电表", (), "电表"), D(2, "n", "3# 水泵电表", (), "电表")]
        self.check(devs, "2号水泵", "ambiguous", [1])
        self.check(devs, "5号水泵", "none", [])

    def test_loose(self):
        c = [{"name": "1# 空压机", "code": "c1", "type_name": "空压机", "area": ["2号楼"]}]
        self.assertTrue(devfind.loose("5号空压机", c))
        self.assertTrue(devfind.loose("1号水泵", [{"name": "1# 水泵电表", "code": "m", "type_name": "电表"}]))
        for q, cs in (("那台空压机", c), ("1号", c), ("2号楼空压机", c), ("5号空压机", [])):
            self.assertFalse(devfind.loose(q, cs), q)
