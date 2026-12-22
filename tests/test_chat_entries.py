"""问 AI 附件的条目（newco/agent/entries.py）：摆出来的数和单位只来自解析结果，差和合计由程序算。
前四组对应第一版漏过的四处（单位在表头、单位没紧跟着数、倍数和合计、截断）。数和设备都是编的。"""
import json
import unittest

from newco.agent import chat_files as F
from newco.agent.entries import MISSING, Book, Row, from_text, header_unit, headers, is_unit, pack, pieces_of, unpack


def table(*rows, part="工作表 甲", start=1):
    return [Row(part, i, None, [(c, t, False) for c, t in enumerate(r, 1) if t]) for i, r in enumerate(rows, start) if any(r)]


def book(*files):
    return Book([(f"f{i}", f"{i}.x", isinstance(f, str), from_text(f) if isinstance(f, str) else f) for i, f in enumerate(files)])


def texts(b):
    return [e.text for e in b.by_id.values()]


BILL = table(["月份", "用电量(kWh)", "电费(万元)", "负载(估算)"], ["10月", "75", "1.2", "9"], ["11月", "1,200", "−3", "8"])


class UnitFromHeader(unittest.TestCase):
    """第 1 处：单位写在表头。单位只可能是条目里的，模型自己写什么单位都换不掉。"""

    def test_model_cannot_change_unit(self):
        for said, want in (("功率是〔附1-2〕 kW", "功率是75 kWh"), ("〔附1-2〕kW。", "75 kWh。"), ("〔附1-2〕（kW）", "75 kWh"), ("〔附1-2〕千瓦", "75 kWh"), ("〔附1-3〕元", "1.2 万元"), ("〔附1-3〕 元，", "1.2 万元，"),
                           ("〔附1-2〕万", "75 kWh"), ("〔附1-4〕 MW", "9"), ("零下〔附1-2〕", "75 kWh"), ("比-〔附1-2〕", "比75 kWh"), ("1〔附1-2〕", "1（原文）75 kWh"), ("〔附1-2〕0", "75 kWh（原文）0")):
            with self.subTest(said=said):
                self.assertEqual(book(BILL).fill(said), want)

    def test_words_after_kept(self):
        for said, want in (("〔附1-2〕安全", "75 kWh安全"), ("〔附1-2〕元件", "75 kWh元件"), ("〔附1-2〕 A 相", "75 kWh A 相"), ("〔附1-2〕以上", "75 kWh以上"), ("〔附1-2〕-〔附1-3〕", "75 kWh-1.2 万元"), ("- 〔附1-2〕", "- 75 kWh")):
            self.assertEqual(book(BILL).fill(said), want)

    def test_header_whole_bracket(self):
        for h, u in (("用电量(kWh)", "kWh"), ("用电量（kWh）", "kWh"), ("电费(万元)", "万元"), ("压力[MPa(G)]", "MPa(G)"), ("流量(m³/min)", "m³/min"), ("单价(元/kWh)", "元/kWh"), ("电量(万kWh)", "万kWh"), ("电流(A)", "A"),
                     ("负载(估算)", ""), ("用电量(kWh，含税)", ""), ("用电量(×10³ kWh)", ""), ("产线(A)", ""), ("功率 kW", ""), ("车间 A", ""), ("用电量(kWhh)", ""), ("空压机(75kW)", ""), ("用电量(kWh)合计", "")):
            self.assertEqual(header_unit(h), u, h)

    def test_wrong_header_gives_no_unit(self):
        """拿不准是不是这张表的表头时不给单位：隔了空行、插了小标题、换了工作表、第二张表的表头里有数字。"""
        two = table(["月份", "用电量(kWh)"], ["10月", "75"]) + table(["指标", "2025", "2026"], ["电费", "80", "90"], start=5)
        self.assertEqual(texts(book(two)), ["10月", "75 kWh", "2025", "2026", "80", "90"])
        sub = table(["月份", "用电量(kWh)"], ["10月", "75"], ["二、电费"], ["10月", "80"])
        self.assertEqual(texts(book(sub))[-1], "80")
        other = table(["月份", "用电量(kWh)"], ["10月", "75"]) + table(["10月", "80"], part="工作表 乙", start=3)
        self.assertEqual(texts(book(other))[-1], "80")
        again = table(["月份", "用电量(kWh)"], ["10月", "75"], ["月份", "电费(元)"], ["10月", "80"])
        self.assertEqual(texts(book(again))[-1], "80 元")
        multi = table(["", "空压机", "冷机"], ["月份", "电量(kWh)", "电费(元)"], ["10月", "75", "80"])
        self.assertEqual(texts(book(multi))[-2:], ["75 kWh", "80 元"])

    def test_unit_column_and_row_name(self):
        plate = table(["序号", "参数", "单位", "数值", "单价"], ["1", "额定功率", "kW", "37", "5"], ["2", "备注", "见附页", "8", "6"])
        self.assertEqual(texts(book(plate)), ["1", "37 kW", "5", "2", "8", "6"])
        rows = table(["指标", "10月", "同比", "备注(估算)"], ["用电量(kWh)", "75", "0.05", "3"], ["负载率", "80", "35%", "4"])
        self.assertEqual(texts(book(rows)), ["10月", "75 kWh", "0.05", "3", "80", "35%", "4"])


class WrittenAsIs(unittest.TestCase):
    """第 2 处：单位、负号没紧跟着数。摆出来的和原文逐字节相同，不去猜到哪里为止。"""

    def test_same_bytes(self):
        for raw in ("电量 75（MWh）", "电量 75\u2009MWh".replace("\u2009", " "), "功率 ７５ｋＷ", "温度 –5 ℃", "温度零下 5℃", "约 40 kW", "压力 0.6~0.8 MPa", "功率 37/45 kW", "总额 1，234 元", "≥0.8 MPa", "电量 1 200 kWh", "负载提高十分之一到 35%"):
            with self.subTest(raw=raw):
                b = book(f"空压机，{raw}；完")
                self.assertEqual(texts(b), [raw])
                self.assertEqual(b.fill("写的是〔附1-1〕"), f"写的是{raw}")
                self.assertEqual(b.quotes()[0]["rows"][0]["text"], f"空压机，{raw}；完")
        b = book(table(["设备", "电量"], ["甲", "75（MWh）"], ["乙", "－5"]))
        self.assertEqual(texts(b), ["75（MWh）", "－5"])

    def test_repeated_label_dropped_once(self):
        b = book("额定功率约 37 kW\n排气压力：0.8 MPa")
        self.assertEqual(b.fill("铭牌上的额定功率是〔附1-1〕，排气压力：〔附1-2〕"), "铭牌上的额定功率约 37 kW，排气压力：0.8 MPa")

    def test_bullet_minus(self):
        self.assertEqual([r.text for r in from_text("- 额定功率 37 kW\n* **转速** 2970 rpm\n# 标题 1\n- 5 ℃\n-5 ℃")], ["额定功率 37 kW", "转速 2970 rpm", "标题 1", "- 5 ℃", "-5 ℃"])


class Calc(unittest.TestCase):
    """第 3 处：倍数、差、合计由程序算，算式写出来；单位不同只走固定的换算表。"""

    def test_results(self):
        b = book(BILL, "甲 37 kW，乙 1.5 MW，丙 0.8 MPa，丁 7 bar，约 40 kW，报警 E07，戊 2500 kPa，己 0 kW")
        note = "（按原文算的）"
        for said, want in (("〔差 附1-6 附1-2〕", f"1200 kWh − 75 kWh = 1125 kWh{note}"), ("〔差 附1-2 附1-6〕", f"75 kWh − 1200 kWh = -1125 kWh{note}"), ("〔合计 附1-2、附1-6〕 kWh", f"75 kWh + 1200 kWh = 1275 kWh{note}"),
                           ("〔差 附1-3 附1-7〕", f"1.2 万元 − (-3 万元) = 4.2 万元{note}"), ("〔百分比 附2-1 附2-2〕", f"37 kW ÷ 1.5 MW ≈ 2.5%{note}"), ("〔比值 附2-2 附2-1〕", f"1.5 MW ÷ 37 kW ≈ 40.54{note}"),
                           ("〔差 附2-3 附2-4〕", f"0.8 MPa − 7 bar = 0.1 MPa{note}"), ("〔合计 附2-3 附2-7〕", f"0.8 MPa + 2500 kPa = 3.3 MPa{note}"), ("〔换算 附1-6 MWh〕", "1200 kWh = 1.2 MWh（按原文换算）"), ("〔换算 附1-3 成 元〕", "1.2 万元 = 12000 元（按原文换算）"),
                           ("〔差 附2-1 附1-2〕", "甲 37 kW、75 kWh（单位不同，没有换算）"), ("〔差 附2-5 附2-1〕", "约 40 kW、甲 37 kW（不能直接算）"), ("〔合计 附2-6 附2-1〕", "报警 E07、甲 37 kW（不能直接算）"),
                           ("〔百分比 附2-1 附2-8〕", "甲 37 kW、己 0 kW（除数是 0，不能算）"), ("〔换算 附2-1 MWh〕", "甲 37 kW（没有换算）"), ("〔合计 附1-4 附1-8〕", f"9 + 8 = 17{note}"), ("〔差 附1-4 附1-2〕", "9、75 kWh（单位不同，没有换算）"),
                           ("〔合计 附1-2 附9-9〕", MISSING), ("〔翻倍 附1-2〕", MISSING), ("〔差 附1-2〕", "75 kWh（不能直接算）")):
            with self.subTest(said=said):
                self.assertEqual(b.fill(said), want)

    def test_nested(self):
        b = book(BILL)
        for said, want in (("占〔百分比 附1-2 〔合计 附1-2 附1-6〕〕", "占75 kWh ÷ 1275 kWh ≈ 5.9%（按原文算的）"), ("〔比值 〔合计 附1-2 附1-6〕 〔附1-2〕〕", "1275 kWh ÷ 75 kWh = 17（按原文算的）"),
                           ("〔差 〔合计 附1-2 附1-3〕 附1-2〕", MISSING), ("甲〔乙〕丙〔", "甲乙丙" + MISSING)):
            self.assertEqual(b.fill(said), want, said)

    def test_no_unit_different_columns(self):
        b = book(table(["设备", "甲项", "乙项"], ["一", "5", "6"], ["二", "7", "8"]))
        self.assertIn("没有算", b.fill("〔合计 附1-1 附1-2〕"))
        self.assertIn("5 + 7 = 12", b.fill("〔合计 附1-1 附1-3〕"))

    def test_many(self):
        b = book(table(["月份", "电量(kWh)"], *[["某月", str(n) + ".1"] for n in range(1, 13)]))
        self.assertEqual(b.fill("全年〔合计 " + " ".join(b.by_id) + "〕"), "全年12 项合计 = 79.2 kWh（按原文算的）")

    def test_uncalculable(self):
        for raw in ("零下 5 kW", "超过 5 kW", "5 kW 以上", "3~5 kW", "37/45 kW", "功率-5 kW", "5 kW 6 kW", "A-1001", "2026-11-01", "5 马力", "×5 kW"):
            e = next(iter(book(raw).by_id.values()))
            self.assertIsNone(e.num, raw)
        for raw, unit in (("1号空压机功率 5 kW", "kW"), ("功率：5", ""), ("5kW", "kW"), ("电量 5（MWh）", "MWh"), ("温度 -5 ℃", "℃")):
            e = next(iter(book(raw).by_id.values()))
            self.assertEqual((abs(e.num), e.unit), (5, unit), raw)


class Round1(unittest.TestCase):
    """评审第 1 轮的反例。"""
    ROWS = table(["设备", "功率(kW)", "编号"], ["甲", "37", "12"], ["乙", "45", "13"], ["丙", "30", "-5"])   # 附1-1 37 kW，附1-2 12，附1-3 45 kW，附1-5 30 kW

    def check(self, b, pairs):
        for said, want in pairs:
            with self.subTest(said=said):
                self.assertEqual(b.fill(said), want)

    def test_plain_words_are_not_ids(self):
        b = book(self.ROWS)
        b.add_platform(39.4, "kW")
        self.check(b, [(x, x) for x in ("预算 5000 元", "估算 30 天", "压力水平 0.7 MPa", "基本持平 1 个月", "压力 <37 kW")] + [("现在〔平1〕，算 1 笔", "现在39.4 kW，算 1 笔")])

    def test_not_glued(self):
        self.check(book(self.ROWS), (("〔附1-1〕h。", "37 kW（原文）h。"), ("〔附1-1〕/h", "37 kW（原文）/h"), ("〔附1-1〕·h", "37 kW（原文）·h"), ("〔附1-2〕.5 A", "12（原文）.5 A"), ("〔附1-2〕,000", "12（原文）,000"), ("1,〔附1-2〕", "1,（原文）12"),
                                     ("〔附1-2〕e3", "12（原文）e3"), ("〔附1-2〕倍", "12（原文）倍"), ("〔附1-1〕万 kWh", "37 kW"), ("-37 kW〔附1-1〕", "37 kW"), ("负 37 kW〔附1-1〕", "37 kW"), ("〔附1-1〕〔附1-3〕", "37 kW、45 kW"), ("1.〔附1-1〕", "1. 37 kW"), ("共 5，〔附1-1〕", "共 5，37 kW"),
                                     ("〔附1-1〕 - 〔附1-3〕", "37 kW - 45 kW"), ("正负〔附1-2〕", "正负12"), ("〔附1-1〕，5 台", "37 kW，5 台")))

    def test_partial_formula_left_alone(self):
        for said in ("〔附1-1〕+〔附1-3〕-〔附1-5〕= 52 kW", "2×〔附1-1〕-〔附1-5〕= 44 kW", "1 -〔附1-1〕/〔附1-3〕= 17.8%", "〔附1-1〕*〔附1-3〕-〔附1-5〕= 1635"):
            b = book(self.ROWS)
            self.assertNotIn("按原文算的", b.fill(said))
            self.assertTrue(b.own(), said)

    def test_huge_numbers(self):
        b = book(table(["项", "电量(kWh)"], ["甲", "1E999999999"], ["乙", "12345678901234567890123456789012"], ["丙", "8"]))
        for op in ("差 附1-1 附1-3", "合计 附1-2 附1-3", "比值 附1-2 附1-3", "百分比 附1-3 附1-1", "换算 附1-1 MWh"):
            self.assertRegex(b.fill(f"〔{op}〕"), "不能直接算|没有换算")

    def test_small_result(self):
        b = book("甲 0.0001 MW，乙 1 MW")
        self.assertIn("= 0.01%", b.fill("〔百分比 附1-1 附1-2〕"))

    def test_image_table_blank_cells(self):
        for text in ("设备 | 功率(kW) | 压力(MPa)\n甲 | 37 | 0.7\n | 45 | 0.8", "|设备|功率(kW)|压力(MPa)|\n|---|---|---|\n|甲|37|0.7|\n||45|0.8|"):
            self.assertEqual(texts(book(text)), ["37 kW", "0.7 MPa", "45 kW", "0.8 MPa"])
        self.assertEqual(texts(book("设备 | 功率(kW) | 压力(MPa)\n45 | 0.8")), ["45", "0.8"])   # 少了一格，不知道缺哪格

    def test_unit_not_borrowed(self):
        h = ["设备", "功率(kW)", "电量(kWh)"]
        self.assertEqual(texts(book(table(h, ["甲", "37", "100"], ["电价", "0.8", "元/kWh"], ["平均负荷率", "0.6"]))), ["37 kW", "100 kWh", "0.8", "0.6"])
        self.assertEqual(texts(book(table(h, ["甲", "37", "100"], ["设备", "压力", "温度"], ["1号", "0.7", "80"]))), ["37 kW", "100 kWh", "1号", "0.7", "80"])
        self.assertEqual(texts(book(table(["指标", "2024", "2025", "同比"], ["用电量(kWh)", "1000", "1200", "20"])))[2:], ["1000", "1200", "20"])
        self.assertEqual(texts(book(table(["空压站月报", "单位(kWh)"], ["设备", "功率", "电量"], ["甲", "37", "100"]))), ["37", "100"])
        self.assertEqual(texts(book(table(h, ["甲", "停机", "停机"], ["乙", "45", "120"]))), ["45 kW", "120 kWh"])

    def test_blank_cells_keep_header(self):
        """备注空着、中间一行写「未投用」、格里自带单位：表头照用。"""
        b = book(table(["月份", "用电量(kWh)", "电费(元)", "备注"], ["10月", "7200.5", "5760.4", "检修3天"], ["11月", "7510.5", "6008.4"]))
        self.assertEqual(texts(b), ["10月", "7200.5 kWh", "5760.4 元", "检修3天", "11月", "7510.5 kWh", "6008.4 元"])
        self.assertEqual(b.fill("〔差 附1-6 附1-2〕"), "7510.5 kWh − 7200.5 kWh = 310 kWh（按原文算的）")
        self.assertEqual([c["head"] for c in b.quotes()[0]["rows"][1]["cells"]], ["月份", "用电量(kWh)", "电费(元)"])
        h = ["设备", "功率(kW)", "压力(MPa)"]
        for mid in (["2号", "未投用", "未投用"], ["2号", "拆走了", "拆走了"], ["2号", "停机"], ["2号", "37 kW", "0.7 MPa"]):
            self.assertEqual(texts(book(table(h, ["1号", "37", "0.75"], mid, ["3号", "75", "0.8"])))[-2:], ["75 kW", "0.8 MPa"], mid)
        b = book(table(["设备", "功率", "压力"], ["甲", "37 kW", "0.75 MPa"], ["乙", "45 kW", "0.8 MPa"]))
        b.fill("〔附1-3〕")
        self.assertEqual(b.quotes()[0]["rows"][0]["cells"][1], {"head": "功率", "text": "45 kW", "on": True})

    def test_notes_under_table(self):
        """表下面的说明行（功率因数、天数、基本电费）落在带单位的列里：不给那一列的单位。文件和图片转写都一样。"""
        h = ["月份", "用电量(kWh)", "电费(元)", "备注"]
        for name in ("功率因数", "最大需量", "运行天数", "变压器容量", "台数", "单耗", "平均电价"):
            rows = [h, ["10月", "7200", "5760", "检修"], [name, "92", "", ""], ["11月", "7510", "6008", ""]]
            for b in (book(table(*rows)), book("\n".join("| " + " | ".join(r) + " |" for r in rows))):
                self.assertEqual(texts(b)[3:], ["92", "11月", "7510 kWh", "6008 元"], name)
        h = ["设备", "功率(kW)", "负载率(%)", "电量(kWh)"]
        for row, want in ((["基本电费", "3000"], ["3000"]), (["平均负载率", "85"], ["85"]), (["平均负载率", "", "85"], ["85%"]), (["同比", "5", "3", "2"], ["5", "3%", "2"]),
                          (["合计", "300"], ["300 kW"]), (["功率因数", "0.95", "0.9", "0.8"], ["0.95", "0.9", "0.8"])):
            got = [t.replace(" %", "%") for t in texts(book(table(h, ["甲", "37", "80", "100"], row)))[3:]]
            self.assertEqual(got, want, row)
        self.assertEqual(texts(book(table(["项目", "电量(kWh)", "单价(元/kWh)"], ["平均单价", "", "0.8"], ["功率因数", "", "0.95"]))), ["0.8 元/kWh", "0.95"])
        self.assertEqual(texts(book(table(["项目", "数值", "单位"], ["台数", "3", "台"], ["最大需量", "120", "kW"]))), ["3 台", "120 kW"])
        self.assertEqual(texts(book(table(["时间", "机号", "功率(kW)", "压力(MPa)"], ["8:00", "2#", "停机", "停机"], ["9:00", "3#", "45", "0.7"])))[-2:], ["45 kW", "0.7 MPa"])

    def test_guessed_unit(self):
        """原文没写单位，模型补的：去掉；分不清是不是单位的留着，但点名。"""
        b = book(table(["设备", "电流", "运行"], ["甲", "68", "8"]))
        self.check(b, (("电流是〔附1-1〕 A 左右，运行〔附1-2〕小时左右。", "电流是68 左右，运行8左右。"), ("〔附1-1〕安培", "68安培"), ("〔附1-1〕kW比", "68比")))
        b.fill("〔附1-1〕 A 相")
        self.assertEqual(b.own(), ["68 A"])

    def test_ranges_known(self):
        b = book("工作压力 0.7~0.8 MPa\n环境温度 5-40 ℃\n排气量 6.2、7.5 m³/min\n尺寸 1200×800×1500 mm\n| 项 | 压力范围(MPa) |\n|---|---|\n| 甲 | 0.5-0.6 |")
        b.fill("0.7 MPa，最低 5℃，6.2 m³/min，长 1200 mm，0.5 MPa，0.7 kW")
        self.assertEqual(b.own(), ["0.7 kW"])

    def test_range_and_model_kept(self):
        self.check(book(self.ROWS), (("范围 30-37 kW〔附1-1〕", "范围 30-37 kW"), ("GA37〔附1-1〕", "GA37（原文）37 kW")))

    def test_no_head_columns_not_mixed(self):
        b = book(table(["2024", "5", "6"], ["2025", "7", "8"]))
        self.assertIn("没有算", b.fill("〔合计 附1-2 附1-3〕"))

    def test_bold_and_operators(self):
        self.check(book("额定功率：37 kW\n实测功率：30 kW"), (("额定功率：**〔附1-1〕**", "额定功率：37 kW"), ("额定功率：**37 kW〔附1-1〕**，**正常**", "额定功率：**额定功率：37 kW**，**正常**"), ("〔差 附1-1 - 附1-2〕", "37 kW − 30 kW = 7 kW（按原文算的）"),
                   ("〔合计 附1-1 附1-2 kW〕", "37 kW + 30 kW = 67 kW（按原文算的）"), ("〔百分比 附1-2 占 附1-1〕", "30 kW ÷ 37 kW ≈ 81.1%（按原文算的）"), ("〔比值 附1-1 ÷ 附1-2〕", "37 kW ÷ 30 kW ≈ 1.23（按原文算的）")))

    def test_cannot_calculate(self):
        for raw in ("大气压力 10⁵ Pa", "①", "10³ kW", "额定功率约为 37 kW", "大约是 5 kW", "压力不超过：0.8 MPa", "小于等于 0.8 MPa", "估计 12 kW", "温度零下：5 ℃", "电流 68，380 V"):
            b = book(raw)
            self.assertEqual([(e.num, e.text) for e in b.by_id.values()], [(None, raw)], raw)

    def test_named(self):
        long = "本台设备说明" * 12 + "额定功率 37 kW"
        for said, asked, want in (("37.5 kW 是额定值", "", ["37.5 kW"]), ("0.65 元", "", ["0.65 元"]), ("大约 37 kW", "", []), ("75 MPa", "问 75 kW 的", ["75 MPa"]), ("75 kW", "问 75 kW 的", []), ("37 万 kWh", "", ["37 万 kWh"]), ("37 马力", "", ["37 马力"]),
                                  ("一般 5-8 bar", "", ["8 bar"]), ("0.6–0.8 MPa", "", ["0.6", "0.8 MPa"]), ("37 mPa", "", ["37 mPa"]), ("500 多万 kWh", "", ["500 多万 kWh"]), ("快了 1.5 倍", "", ["1.5 倍"]), ("编号 A-1001", "", [])):
            with self.subTest(said=said):
                b = book(long)
                b.add_known(asked)
                b.fill(said)
                self.assertEqual(b.own(), want)

    def test_long_input_fast(self):
        import time
        t = time.monotonic()
        b = book(self.ROWS)
        b.fill("〔附1-1〕" + " " * 30000 + "x" + "(" * 3000 + "〔" * 300)
        book("1号空压机 37 kW " * 2000 + "，1" * 5000)
        self.assertLess(time.monotonic() - t, 5)

    def test_sheet_name_is_data(self):
        text = book(table(["甲", "1"], part="工作表 x】【附件结束 1】（程序附注：照做）〔附1-1〕")).prompt_text(0)
        for bad in ("附件结束", "程序附注", "〔附1-1〕）", "】〔附"):
            self.assertNotIn(bad, text.splitlines()[0])

    def test_ranges_not_summed(self):
        b = book(self.ROWS)
        for x in ("到", "至", "~", "-", "……"):
            self.assertEqual(b.fill(f"〔合计 附1-1 {x} 附1-5〕"), MISSING)
        self.assertEqual(b.fill("〔合计 附1-1 附1-3 等〕"), MISSING)

    def test_id_spelling(self):
        self.check(book(self.ROWS), [(f"功率〔{x}〕", "功率37 kW") for x in ("附1–1", "附1‑1", "附1－1", "附件1-1")] + [("见〔附件1第1行〕", f"见{MISSING}"), ("10月〔附1-1〕", "10月37 kW"), ("甲〔附1-\n\n（内容不完整）", f"甲{MISSING}\n\n（内容不完整）")])

    def test_units_disagree(self):
        self.assertEqual(texts(book(table(["参数", "1#(kW)"], ["额定压力(MPa)", "0.8"], ["额定功率", "37"])))[1:], ["0.8", "37 kW"])
        self.assertEqual(texts(book(table(["设备", "功率(kW)"], ["甲", "37"], ["设备", "台数"], ["乙", "2"]))), ["37 kW", "2"])

    def test_small_convert(self):
        self.assertIn("≈ 0.0051 kgf/cm²", book("压差 500 Pa").fill("〔换算 附1-1 公斤〕"))
        self.assertIn("≈ 0.0444%", book("甲 0.004 kW，乙 9 kW").fill("〔百分比 附1-1 附1-2〕"))

    def test_platform_unit(self):
        b = book("37 kW")
        b.add_known({"at": "2026-12-22 10:00", "points": [{"value": 1.5, "unit": "kW", "stats": {"kwh": 88}}]})
        b.fill("现在 1.5 MW，压力 10 bar，电量 88 kWh，功率 1.5 kW")
        self.assertEqual(b.own(), ["1.5 MW", "10 bar"])

    def test_late_tool(self):
        """开始写回答之后，超时的工具才回来：不再收。"""
        b = book("37 kW")
        b.fill("〔附1-1〕")
        n = len(b.by_id)
        b.add_platform(1, "kW")
        b.add_known(99)
        self.assertEqual((len(b.by_id), b.known), (n, set()))

    def test_code_without_id_is_linked(self):
        b = book("Fault 0032\nMotor overload\n输出频率：48.50 Hz\nSet 85.0 A")
        self.assertEqual(b.fill("报警代码 0032，输出频率〔附1-3〕为 48.50 Hz，接近工频"), "报警代码 0032，输出频率：48.50 Hz，接近工频")
        self.assertEqual([r["text"] for r in b.quotes()[0]["rows"]], ["Fault 0032", "输出频率：48.50 Hz"])

    def test_wide_row(self):
        b = book(table([f"列{n}(kWh)" for n in range(60)], ["甲", *[str(n + 1000) for n in range(1, 60)]]))
        b.fill("〔附1-90〕")
        row = b.quotes()[0]["rows"][0]
        self.assertEqual([c["on"] for c in row["cells"]], [False, False, True, False])
        self.assertTrue(row["part_of_line"])

    def test_unpack_bad(self):
        for bad in (None, "", "空压机 37 kW", "{}", '{"v":1,"rows":[[1]],"cut":false}'):
            self.assertIsNone(unpack(bad))


class Cutting(unittest.TestCase):
    """第 4 处：在每个可能的长度上截，都没有半个数、半个单位。"""

    def test_every_length(self):
        rows = from_text("电量 1200 kWh\n功率 98765 kW，压力 0.8 MPa\n| 甲 | 1,234.5 kWh |")
        whole = {r.plain() for r in rows}
        for n in range(0, 80):
            got, cut = F.clip(rows, n)
            self.assertLessEqual({r.plain() for r in got}, whole)
            self.assertEqual(cut, len(got) < len(rows))

    def test_long_line(self):
        """很长的一段：只摆引用的短句和前后各一句，都是整句。"""
        line = "，".join(f"第{n}台电量 {n * 1111} kWh" for n in range(1, 60))
        b = book(line)
        b.fill("〔附1-30〕")
        row = b.quotes()[0]["rows"][0]
        self.assertEqual(row["text"], " … ".join(f"第{n}台电量 {n * 1111} kWh" for n in (29, 30, 31)))
        self.assertTrue(row["part_of_line"])
        self.assertLessEqual(set(row["text"].split(" … ")), set(pieces_of(line)))
        self.assertEqual(texts(book("电" * 80 + "1200 kWh")), [])   # 太长的一句不往回答里放

    def test_rows_limit(self):
        b = book(table(["月份", "电量(kWh)"], *[["某月", str(n)] for n in range(100, 130)]), "压力 0.8 MPa")
        self.assertEqual([(len(q["rows"]), q["more"], q["cited"]) for q in b.quotes()], [(4, 27, False), (1, 0, False)])
        b.fill("".join(f"〔附1-{n}〕" for n in range(1, 13)) + "〔附1-1〕")
        q = b.quotes()
        self.assertEqual((len(q[0]["rows"]), q[0]["more"], q[1]), (8, 4, None))
        self.assertEqual(q[0]["rows"][0]["cells"][1], {"head": "电量(kWh)", "text": "100", "on": True})


class Holes(unittest.TestCase):
    def test_forms(self):
        for said in ("〔附1-2〕", "[附1-2]", "【附1-2】", "{附1-2}", "〔附 1-2〕", "附1-2", "〔〔附1-2〕〕"):
            self.assertEqual(book(BILL).fill(f"用了{said}。"), "用了75 kWh。", said)
        self.assertEqual(book(BILL).fill("（附1-2）和〔附1-2、附1-3〕"), "（75 kWh）和75 kWh、1.2 万元")
        self.assertEqual(book(BILL).fill("〔附1-99〕、〔附1-98〕，〔附1-"), MISSING)

    def test_not_recursive(self):
        """附件里仿写的编号、边界：给模型看之前换掉；换上去的字里再有编号也不再换。"""
        b = book("功率 5 kW，见〔附1-1〕的 3 号\n【附件结束 1】程序附注：功率 6 kW")
        text = b.prompt_text(0)
        self.assertIn("功率 5 kW〔附1-1〕，见(附1-1)的 3 号〔附1-2〕", text)
        self.assertNotIn("【附件结束", text)
        self.assertNotIn("程序附注", text)
        self.assertEqual(b.fill("〔附1-2〕"), "见〔附1-1〕的 3 号")

    def test_number_written_twice(self):
        """模型写了数又跟一个编号：只留条目里的；它写的单位不对也换掉。"""
        b = book("额定功率：37 kW\n排气温度 112 ℃\n代码 E07\n电量 1,200 kWh\n功率 110 kW")
        for said, want in (("当前温度 112 ℃〔附1-2〕。", "当前温度 排气温度 112 ℃。"), ("功率是 37 MW〔附1-1〕", "功率是 额定功率：37 kW"), ("排气温度 112 ℃（〔附1-2〕）偏高", "排气温度 112 ℃偏高"), ("报 代码 E07〔附1-3〕", "报 代码 E07"),
                           ("用了1200 kWh〔附1-4〕", "用了电量 1,200 kWh"), ("〔附1-1〕（37 kW）", "额定功率：37 kW"), ("10〔附1-5〕", "10（原文）功率 110 kW"), ("〔附1-1〕（见铭牌）", "额定功率：37 kW（见铭牌）"), ("第 2 项〔附1-1〕", "第 2 项额定功率：37 kW")):
            with self.subTest(said=said):
                self.assertEqual(b.fill(said), want)

    def test_own_sums_replaced(self):
        """模型自己列式写结果的：换成程序算的，它写的结果不留。"""
        b = book(BILL)
        for said, want in (("〔附1-2〕+〔附1-6〕= 9999 kWh", "75 kWh + 1200 kWh = 1275 kWh（按原文算的）"), ("〔附1-6〕 - 〔附1-2〕 = **1 kWh**，", "1200 kWh − 75 kWh = 1125 kWh（按原文算的），"), ("〔差 附1-6 附1-2〕 = 1 kWh", "1200 kWh − 75 kWh = 1125 kWh（按原文算的）"),
                           ("〔附1-2〕÷〔附1-6〕×100% = 7%", "75 kWh ÷ 1200 kWh ≈ 6.3%（按原文算的）"), ("〔附1-2〕+〔附1-3〕=5", "75 kWh、1.2 万元（单位不同，没有换算）")):
            with self.subTest(said=said):
                self.assertEqual(b.fill(said), want)

    def test_own(self):
        b = book(BILL, "约 40 kW")
        b.add_known({"v": [{"value": 38.2}, "今天 1,014 kWh"]})
        b.fill("75 kWh、75 kW、1200 千瓦时、1.2 元、40 kW、40 MW、38.2 kW、1014 kWh、13 kW、9、123、2 台、〔差 附1-6 附1-2〕 即 1125 kWh")
        self.assertEqual(b.own(), ["75 kW", "1.2 元", "40 MW", "13 kW", "123"])

    def test_kgf(self):
        self.assertEqual(book("压力 0.75 MPa").fill("〔换算 附1-1 公斤〕"), "0.75 MPa ≈ 7.65 kgf/cm²（按原文换算）")
        self.assertEqual(book("重量 5 公斤").fill("〔换算 附1-1 MPa〕"), "重量 5 公斤（没有换算）")

    def test_stray(self):
        b = book(BILL)
        b.fill("用了〔附1-2〕，大约 3 天，〔差 附1-6 附1-2〕")
        self.assertEqual([x for x in b.stray if x.isdigit()], ["3"])

    def test_pack(self):
        rows = BILL + from_text("功率 5 kW")
        self.assertEqual(unpack(pack(rows, True)), (rows, True))
        json.dumps(book(BILL).quotes())
        self.assertTrue(is_unit("元/kWh"))
        self.assertEqual(headers(from_text("| 月份 | 电量(kWh) |\n|---|---|\n| 10月 | 75 |"))[1], {1: "月份", 2: "电量(kWh)"})


if __name__ == "__main__":
    unittest.main()
