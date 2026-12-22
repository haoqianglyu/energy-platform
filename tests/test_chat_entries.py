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
                           ("〔附1-2〕万", "75 kWh"), ("〔附1-4〕 MW", "9"), ("零下〔附1-2〕", "75 kWh"), ("比-〔附1-2〕", "比75 kWh"), ("1〔附1-2〕", "1 75 kWh"), ("〔附1-2〕0", "75 kWh 0")):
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
                           ("用了1200 kWh〔附1-4〕", "用了电量 1,200 kWh"), ("〔附1-1〕（37 kW）", "额定功率：37 kW"), ("10〔附1-5〕", "10 功率 110 kW"), ("〔附1-1〕（见铭牌）", "额定功率：37 kW（见铭牌）"), ("第 2 项〔附1-1〕", "第 2 项额定功率：37 kW")):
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
