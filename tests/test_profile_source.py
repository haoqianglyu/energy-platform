"""P2-30c 点表 AI 整理后对照原文查漏行、错行（纯函数，不连库、不调模型）。"""
import copy
import unittest

from newco import api  # noqa: F401  先加载 api（api_admin_import 由它挂载）
from newco.agent import profile_organize as PO, profile_source as PS
from newco.api_admin_import import review_state


def sheet(*rows):
    """[(地址, 名称, 类型), ...] → 块，每格一块。"""
    return [{"sheet": "S", "row": r, "col": c, "text": t} for r, cells in enumerate(rows, 1) for c, t in enumerate(cells, 1) if t]


def pdf(*lines):
    return [{"page": 1, "line": n, "text": t} for n, t in enumerate(lines, 1)]


def row(addr, a, name="x", n=None):
    cells = {f: {"v": None, "conf": 0, "src": []} for f in PO.FIELDS}
    ids = lambda x: [{"b": i} for i in ([] if x is None else [x])]   # noqa: E731
    return {"cells": {**cells, "addr": {"v": addr, "conf": 0.9, "src": ids(a)}, "name": {"v": name, "conf": 0.9, "src": ids(a if n is None else n)}}}


def check(bl, rows):
    ix = PO.Index(bl, list(range(len(bl))))
    return PS.check(bl, ix.rows, copy.deepcopy(rows), PO.FIELDS)


def missed(bl, rows):
    return [r["cells"]["addr"]["v"] for r in check(bl, rows) if r.get("flag") == ["missed"]]


class MissedTest(unittest.TestCase):
    def test_sheet_row_nobody_claimed_is_added_in_place(self):
        bl = sheet(("地址", "名称"), *((str(i), f"点{i}", "uint16") for i in range(1, 7)), ("", "0: 关", "1"))
        at = lambda a: next(i for i, b in enumerate(bl) if b["text"] == str(a))   # noqa: E731
        rows = check(bl, [row(str(a), at(a), f"点{a}", at(a) + 1) for a in (1, 2, 4, 5, 6)])
        self.assertEqual([r["cells"]["addr"]["v"] for r in rows], ["1", "2", "3", "4", "5", "6"])   # 按原文顺序；说明行不补
        self.assertEqual(rows[2]["flag"], ["missed"])
        self.assertEqual(rows[2]["cells"]["addr"], {"v": "3", "conf": 0.0, "src": [{"b": at(3), "sheet": "S", "row": 4, "col": 1}], "flag": ["missed"]})
        self.assertEqual((rows[2]["cells"]["name"]["v"], rows[2]["cells"]["type"]), ("点3 uint16", {"v": None, "conf": 0.0, "src": []}))
        self.assertTrue(all("flag" not in r for i, r in enumerate(rows) if i != 2))

    def test_pdf_lines(self):
        bl = pdf("地址 名称", "40100 电压 1", "40101 电流 1", "4010A 功率 1", "40103 频率 1", "40104 保留", "量程 0 到 65535", "2026 年 12 月版", "40105 温度 1")
        rows = [row(a, n) for a, n in (("40100", 1), ("40101", 2), ("4010A", 3))]
        self.assertEqual(missed(bl, rows), ["40103", "40105"])        # 保留的、说明里的数字、年份不补
        self.assertEqual(missed(bl, rows[:2]), [])                     # 认出来的太少，拿不准地址长什么样
        self.assertEqual(missed(bl, [*rows, row("40103", None)]), ["40105"])   # 没写出处的按地址认，不重复补
        short = pdf("SET_A 0 RW S 10", "SET_B 1 RO S 10", "SET_C 2 RW S 10", "SET_D 3 RO S 1", "Page 4 of 9", "Factor 10 means tenths")
        self.assertEqual(missed(short, [row(str(i), i) for i in range(3)]), ["3"])   # 短数字还要看后面跟的是不是读写

    def test_far_numbers_and_reserved_words(self):
        rows = [row(f"4010{i}", i) for i in range(3)]
        lines = [f"4010{i} 电压{i} 1" for i in range(3)]
        self.assertEqual(missed(pdf(*lines, "20261 年修订", "40103 备用电源电压 1", "40104 保留时间 1", "40105 RO 保留 1", "40106 UINT16 Reserved", "40107(0x6B) to 40109 Reserved"), rows),
                         ["40103", "40104"])
        bl = sheet(*((f"4010{i}", f"点{i}") for i in range(3)), ("40103", "保留"), ("40104", "备用泵频率"))
        self.assertEqual(missed(bl, [row(f"4010{i}", 2 * i) for i in range(3)]), ["40104"])

    def test_placeholder_neither_skews_address_mode_nor_gets_skipped(self):
        """寄存器类型的 1000x 是十进制地址：占位行没有类型，不能当成离散输入把整表判乱，也不能自动跳过、让人看不见。"""
        bl = pdf(*(f"1000{i} 点{i}" for i in range(1, 5)))
        rows = [row(f"1000{i}", i - 1) for i in range(1, 4)]
        for r in rows:
            r["cells"]["type"]["v"] = "uint16"
        st = review_state({"rows": check(bl, rows)}, None, None)
        self.assertEqual([x["code"] for x in st["issues"] if x["field"] == "addr"], [])
        self.assertEqual([x["code"] for x in st["errors"]], ["type_missing"])
        self.assertIn((3, "addr"), [(p["row"], p["field"]) for p in st["pending"]])
        fixed = review_state({"rows": check(bl, rows)}, {"cells": {"3:type": {"v": "uint16"}}}, None)
        self.assertEqual((fixed["errors"], fixed["rows"][3]["point"]["addr"]), ([], 10004))
        gone = review_state({"rows": check(bl, rows)}, {"cells": {"3:rw": {"v": "w"}}}, None)
        self.assertEqual((gone["errors"], [p for p in gone["pending"] if p["row"] == 3]), ([], []))

    def test_range_second_line_and_modicon_rewrite_are_not_missed(self):
        bl = pdf("301001 (03E9) A", "301002 (03EA) B", "301003 (03EB) C", "301007 (03EF) to", "301012 (03F4)")
        self.assertEqual(missed(bl, [row(a, i) for i, a in enumerate(("301001", "301002", "301003", "301007"))]), [])
        bl = pdf(*(f"{i} RO Holding Register" for i in range(1, 6)))
        rows = check(bl, [row(str(40000 + i), i - 1) for i in range(1, 5)])
        self.assertEqual([(r["cells"]["addr"]["v"], r["cells"]["addr"]["flag"]) for r in rows],
                         [*((str(40000 + i), ["addr_source"]) for i in range(1, 5)), ("5", ["missed"])])   # 「5」写成 40005：标黄，但不当漏行

    def test_enum_values_are_not_addresses(self):
        """枚举、位号列在别的列里，AI 偶尔把几个当成地址引用：不能照着把剩下的枚举值都补成漏行。"""
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 11)), *(("", f"状态{i}", str(i)) for i in range(1, 9)))
        at = [i for i, b in enumerate(bl) if b["col"] == 3]
        rows = [*(row(str(i), 2 * i - 2) for i in range(1, 10)), *(row(str(i), at[i - 1]) for i in range(1, 5))]
        self.assertEqual(missed(bl, rows), ["10"])

    def test_scope_is_respected(self):
        bl = pdf(*(f"4010{i} 点" for i in range(6)))
        self.assertEqual(PS.missed(bl, PO.Index(bl, [0, 1, 2, 3]).rows, [row(f"4010{i}", i) for i in range(3)]), [(3, 3, "40103", 1)])   # 圈外的不补

    def test_number_column_is_not_taken_for_the_address(self):
        """「序号 | 地址 | 名称」两列数值一样：照 AI 指的那一列，AI 两格都指了就取写法一样的。"""
        for fmt in ("0x{:04X}".format, lambda i: str(40000 + i)):
            bl = sheet(*((str(i), fmt(i), f"点{i}") for i in range(1, 17)))
            rows = [row(fmt(i), 3 * i - 2, f"点{i}", 3 * i - 1) for i in range(1, 17) if i != 12]
            self.assertEqual(missed(bl, rows), [fmt(12)])
            for r in rows:
                b = r["cells"]["addr"]["src"][0]["b"]
                r["cells"]["addr"]["src"] = [{"b": b - 1}, {"b": b}]
            self.assertEqual(missed(bl, rows), [fmt(12)])

    def test_two_lines_for_one_32_bit_point(self):
        bl = sheet(*((str(40001 + i), f"电量{i // 2}") for i in range(12)))
        def pair(i, v, typ):
            r = row(v, 2 * i)
            r["cells"]["addr"]["src"].append({"b": 2 * i + 2})
            r["cells"]["type"]["v"] = typ
            return r
        for v in ("{0}", "{0}-{1}", "{0} to {1}"):
            rows = [pair(i, v.format(40001 + i, 40002 + i), "uint32") for i in range(0, 12, 2)]
            self.assertEqual([r["cells"]["addr"].get("flag") for r in check(bl, rows)], [None] * 6)
        for typ in ("uint16", None):   # 16 位的占不了两行；没写类型的不能凭引用就算认领
            self.assertEqual(len(missed(bl, [pair(i, str(40001 + i), typ) for i in range(0, 12, 2)])), 6)
        bl = sheet(*((str(40001 + 2 * i), f"电量{i}") for i in range(6)))   # 隔 2 个地址一行：引用到下一行是引错了，不是另一半
        rows = [row(str(40001 + 2 * i), 2 * i) for i in (0, 1, 2, 4)]
        rows[2]["cells"]["addr"]["src"].append({"b": 6})
        rows[2]["cells"]["type"]["v"] = "float32"
        self.assertEqual(missed(bl, rows), ["40007", "40011"])

    def test_long_gap_is_filled_row_by_row(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 11)))
        self.assertEqual(missed(bl, [row(str(i), 2 * i - 2) for i in range(1, 4)]), [str(i) for i in range(4, 11)])

    def test_title_splits_long_gaps(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 7)), *((str(i), f"线圈{i}") for i in (1, 2, 3)), ("二、参数", ""), *((str(i), f"参数{i}") for i in (7, 8, 9)))
        self.assertEqual(missed(bl, [row(str(i), 2 * i - 2) for i in range(1, 7)]), ["1", "2", "3", "7", "8", "9"])

    def test_neighbour_in_another_notation_is_not_the_other_half(self):
        bl = sheet(*((str(i), f"点{i}") for i in (90, 95, 100)), ("0101", "另一个"), *((f"0{i}", f"甲{i}") for i in (201, 202, 203)))
        rows = [row("90", 0), row("95", 2), row("100", 4), *(row(f"0{i}", 2 * k + 8) for k, i in enumerate((201, 202, 203)))]
        rows[2]["cells"]["addr"]["src"].append({"b": 6})
        rows[2]["cells"]["type"]["v"] = "float32"
        self.assertEqual(missed(bl, rows), ["0101"])

    def test_short_address_alone_on_a_pdf_line(self):
        rows = [row(str(i), i - 1) for i in (1, 2, 3)]
        self.assertEqual(missed(pdf("1 R 电压", "2 R 电流", "3 R 功率", "4", "频率"), rows), ["4"])
        self.assertEqual(missed(pdf("1 R 电压", "2 R 电流", "3 R 功率", "12", "第二章"), rows), [])   # 页码

    def test_address_wrapped_onto_its_own_pdf_line(self):
        self.assertEqual(missed(pdf("40101 电压", "40102 电流", "40103 功率", "40104", "频率"), [row(f"4010{i}", i - 1) for i in (1, 2, 3)]), ["40104"])

    def test_another_table_below_gives_one_hint(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 7)), ("故障码", "含义"), *((str(i), f"故障{i}") for i in range(1, 31)))
        got = [r for r in check(bl, [row(str(i), 2 * i - 2) for i in range(1, 7)]) if r.get("flag")]
        self.assertEqual(len(got), 1)
        self.assertIn("连着 30 行", got[0]["cells"]["name"]["v"])

    def test_pdf_with_one_cell_per_line(self):
        bl = pdf(*(t for i in range(8) for t in (str(i), f"点{i}", "UINT16", "1", "100", "V")))
        self.assertEqual(missed(bl, [row(str(i), 6 * i, f"点{i}", 6 * i + 1) for i in range(8)]), [])

    def test_row_without_address_is_filled_not_repeated(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 6)))
        rows = check(bl, [row(str(i) if i != 4 else None, 2 * i - 2 if i != 4 else None, f"点{i}", 2 * i - 1) for i in range(1, 6)])
        self.assertEqual([(r["cells"]["addr"]["v"], r["cells"]["name"]["v"]) for r in rows], [(str(i), f"点{i}") for i in range(1, 6)])
        self.assertEqual(rows[3]["cells"]["addr"]["flag"], ["addr_filled"])
        rows = check(bl, [*(row(str(i), 2 * i - 2, f"点{i}", 2 * i - 1) for i in (1, 2, 3)), row(None, None, "点5", 7)])   # 名称的出处指错到第 4 行：不能把 4 填给「点5」
        self.assertEqual([(r["cells"]["addr"]["v"], r["cells"]["name"]["v"]) for r in rows if r["cells"]["addr"].get("flag") != ["missed"]][3:], [(None, "点5")])
        self.assertEqual([r["cells"]["addr"]["v"] for r in rows if r.get("flag")], ["4", "5"])

    def test_odd_input_does_not_raise(self):
        bl = sheet(*((f"({i}){i}", f"点{i}") for i in range(1, 6)), ("9" * 5000, "x"), ("１", "说明"))
        self.assertEqual(missed(bl, [row(str(i), 2 * i - 2) for i in range(1, 4)]), ["(4)4", "(5)5"])


class MismatchTest(unittest.TestCase):
    def test_shifted_addresses_are_flagged(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 6)))   # 第 i 行：地址块 2i-2，名称块 2i-1
        flags = lambda rows: [r["cells"]["addr"].get("flag") for r in check(bl, rows) if "flag" not in r]   # noqa: E731
        self.assertEqual(flags([row(str(i), 2 * i - 2, f"点{i}", 2 * i - 1) for i in range(1, 6)]), [None] * 5)
        self.assertEqual(flags([row("1", 2, "点2", 3)]), [["addr_source"]])          # 出处指着「2」，写的是 1
        self.assertEqual(flags([row("1", 0, "点2", 3)]), [["row_mismatch"]])         # 地址第 1 行、名称第 2 行
        self.assertEqual(flags([row("1", 0, "点1", 3)]), [None])                     # 名称的出处指错了，但同一行里确实有
        self.assertEqual([flags([row(a, 0)]) for a in ("0x1", "01", 1)], [[None]] * 3)   # 同一个数的别的写法
        same = lambda v, t: PS.has_addr(v, t)   # noqa: E731
        self.assertEqual([same("10", "16"), same("16", "10"), same("40001", "400010"), same("1", "11")], [False] * 4)   # 进制不明不算同一个，也不认半截
        self.assertEqual([same("100", "0x64"), same("0064H", "64"), same("300101(0064)", "300101 (0064) -"), same("03e9", "x 03E9")], [True] * 4)

    def test_merged_address_cell(self):
        bl = sheet(("40001", "bit0", "运行"), ("", "bit1", "故障"), ("40002", "bit0", "报警"), ("", "bit1", "停机"))
        at = lambda t: next(i for i, b in enumerate(bl) if b["text"] == t)   # noqa: E731
        rows = [row("40001", 0, n, at(n)) for n in ("运行", "故障", "停机")]
        self.assertEqual([r["cells"]["addr"].get("flag") for r in check(bl, rows) if "flag" not in r], [None, None, ["row_mismatch"]])   # 「停机」是 40002 的

    def flags(self, text, whole=(), addr="0001", **v):
        bl = pdf(text, *whole)
        r = row(addr, 0)
        r["cells"].update({f: {"v": x, "conf": 0.9, "src": []} for f, x in v.items()})
        PS._unsaid(bl, [[i] for i in range(len(bl))], [r])
        return {f: c["flag"][0] for f, c in r["cells"].items() if c.get("flag")}

    def test_guessed_unit_and_order_are_flagged(self):
        for text, unit in (("0001 Voltage 10V", "V"), ("Temp ℃", "°C"), ("Flow m³ /h", "m3/h"), ("Power (KW)", "kW"), ("Angle 30°", "°"), ("流量 吨", "吨"), ("I(×0.001A)", "A")):
            self.assertEqual(self.flags(text, unit=unit, scale=1), {}, text)
        for text, unit in (("Speed of motor", "rpm"), ("Voltage", "V"), ("0x000A Speed", "A"), ("2000H Speed", "h"), ("Power R/W", "W"), ("Phase A current", "A"), ("A 相电流", "A"),
                           ("is a value", "A"), ("ver V1.2", "V"), ("Angle", "°")):
            self.assertEqual(self.flags(text, ["另一行 100 rpm V A W h °"], unit=unit, scale=1), {"unit": "not_in_text"}, text)   # 别的行写了不算
        self.assertEqual(self.flags("100A Speed", addr="100A", unit="A", scale=1), {"unit": "not_in_text"})
        self.assertEqual(self.flags("100A Current 10A", addr="100A", unit="A", scale=1), {})
        self.assertEqual(self.flags("x", ["floats are AB-CD"], scale=1, order="ABCD"), {})
        self.assertEqual(self.flags("x", scale=1, order="ABCD"), {"order": "not_in_text"})
        self.assertEqual(self.flags("x", ["floats are ABCD"], scale=1, order="ABCD"), {})

    def test_conversion_without_scale_is_flagged(self):
        """正泰「电压变比」：两遍都没写倍率，按 1 存会差 10 倍。"""
        for t in ("(1～9999 represents voltage ratio 0.1～999.9) Signed 1 R/W", "1 代表 0.1V", "Unit V(×0.1V)", "读数 / 10", "resolution 0.2 V", "分辨率：0.5"):
            self.assertEqual(self.flags(t), {"scale": "scale_unsaid"}, t)
            self.assertEqual(self.flags(t, scale=0.1), {}, t)
        for t in ("codE(1～9999) Signed 1 R/W", "0x10 状态", "40010 温度 20.5"):
            self.assertEqual(self.flags(t), {}, t)

    def test_float_address(self):
        self.assertTrue(PS.has_addr(40001.0, "40001"))

    def test_pdf_name_on_another_line_is_fine(self):
        bl = pdf("模式", "34 RW")
        self.assertNotIn("flag", check(bl, [row("34", 1, "模式", 0)])[0]["cells"]["addr"])


class MixedScaleTest(unittest.TestCase):
    def flags(self, *cells):
        """[(原文, AI 填的倍率), ...]，一行一个，倍率都在第 3 列。"""
        bl = sheet(*((str(n), f"点{n}", t) for n, (t, _) in enumerate(cells, 1)))
        rows = []
        for n, (_, v) in enumerate(cells):
            r = row(str(n + 1), n * 3, f"点{n + 1}", n * 3 + 1)
            r["cells"]["scale"] = {"v": v, "conf": 0.9, "src": [{"b": n * 3 + 2}]}
            rows.append(r)
        return [r["cells"]["scale"].get("flag") for r in check(bl, rows)]

    def test_both_sides_are_flagged(self):
        self.assertEqual(self.flags(("100", 0.01), ("1", 1), ("x10", 10.0)), [["scale_mixed"], None, ["scale_mixed"]])
        self.assertEqual(self.flags(("0–100% × 10", "10"), ("0–100% × 10", 0.1)), [["scale_mixed"]] * 2)   # 值写成字符串、原文带量程
        self.assertEqual(self.flags(("60", "x60"), ("60", 0.0167)), [["scale_mixed"]] * 2)   # 照抄乘号、倒数取过整

    def test_consistent_column_is_left_alone(self):
        self.assertEqual(self.flags(("100", 0.01), ("1", 1), ("0.1", 0.1), ("1000", 0.001)), [None] * 4)   # 精度照抄、×1 不算方向
        self.assertEqual(self.flags(("100", 100), ("10", 10)), [None] * 2)
        self.assertEqual(self.flags(("100", 0.01), ("10 / 100", 10), ("100", None), ("10", "无")), [None] * 4)   # 看不出方向的不管
