"""P2-30c 点表 AI 整理后对照原文查漏行、错行（纯函数，不连库、不调模型）。"""
import copy
import unittest

from newco.agent import profile_organize as PO, profile_source as PS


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

    def test_range_second_line_and_modicon_rewrite_are_not_missed(self):
        bl = pdf("301001 (03E9) A", "301002 (03EA) B", "301003 (03EB) C", "301007 (03EF) to", "301012 (03F4)")
        self.assertEqual(missed(bl, [row(a, i) for i, a in enumerate(("301001", "301002", "301003", "301007"))]), [])
        bl = pdf(*(f"{i} RO Holding Register" for i in range(1, 6)))
        rows = check(bl, [row(str(40000 + i), i - 1) for i in range(1, 5)])
        self.assertEqual([(r["cells"]["addr"]["v"], r["cells"]["addr"]["flag"]) for r in rows],
                         [*((str(40000 + i), ["addr_source"]) for i in range(1, 5)), ("5", ["missed"])])   # 「5」写成 40005：标黄，但不当漏行

    def test_scope_is_respected(self):
        bl = pdf(*(f"4010{i} 点" for i in range(6)))
        self.assertEqual(PS.missed(bl, PO.Index(bl, [0, 1, 2, 3]).rows, [row(f"4010{i}", i) for i in range(3)]), [(3, 3, "40103")])   # 圈外的不补


class MismatchTest(unittest.TestCase):
    def test_shifted_addresses_are_flagged(self):
        bl = sheet(*((str(i), f"点{i}") for i in range(1, 6)))   # 第 i 行：地址块 2i-2，名称块 2i-1
        flags = lambda rows: [r["cells"]["addr"].get("flag") for r in check(bl, rows) if "flag" not in r]   # noqa: E731
        self.assertEqual(flags([row(str(i), 2 * i - 2, f"点{i}", 2 * i - 1) for i in range(1, 6)]), [None] * 5)
        self.assertEqual(flags([row("1", 2, "点2", 3)]), [["addr_source"]])          # 出处指着「2」，写的是 1
        self.assertEqual(flags([row("1", 0, "点2", 3)]), [["row_mismatch"]])         # 地址第 1 行、名称第 2 行
        self.assertEqual(flags([row("1", 0, "点1", 3)]), [None])                     # 名称的出处指错了，但同一行里确实有
        self.assertEqual([flags([row(a, 0)]) for a in ("0x1", "01", 1)], [[None]] * 3)   # 同一个数的别的写法

    def test_pdf_name_on_another_line_is_fine(self):
        bl = pdf("模式", "34 RW")
        self.assertNotIn("flag", check(bl, [row("34", 1, "模式", 0)])[0]["cells"]["addr"])
