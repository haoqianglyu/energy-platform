"""P2-29b-1 点表 AI 导入的程序检查（纯函数）：规划 4.11 检查表逐条 + 对不上标准点名转 x_ 自定义点（问题 24）。"""
import copy
import os
import unittest
from unittest import mock

from newco import profile_checks as PC, registry


def row(**f) -> dict:
    return {"cells": {k: {"v": v, "conf": 0.9, "src": []} for k, v in f.items()}}


def run(rows, category=None):
    return PC.check_rows(rows, category)


def codes(r) -> list[str]:
    return [x["code"] for x in r["issues"]]


def has(out, code) -> list[bool]:
    return [code in codes(r) for r in out]


class AddressTest(unittest.TestCase):
    def test_plc_notation_subtracts_offset(self):
        out, table = run([row(addr="40001", type="uint16"), row(addr=40002, type="uint16"), row(addr="30011", type="int16")])
        self.assertEqual([(r["point"]["addr"], r["point"]["fc"]) for r in out], [(0, 3), (1, 3), (10, 4)])
        self.assertEqual([x["code"] for x in table], ["addr_plc"])

    def test_hex_whole_table(self):
        out, _ = run([row(addr="0x0010", type="uint16"), row(addr="0011", type="uint16"), row(addr="001AH", type="uint16")])
        self.assertEqual([r["point"]["addr"] for r in out], [16, 17, 26])
        self.assertEqual([[(x["code"], x["level"]) for x in run([row(addr=a, type="uint16") for a in t])[1]] for t in (("0x10", "D100"), ("0x10", "11h"))],
                         [[("addr_hex", "warn")], []])   # 没带 0x / H 的要人核对

    def test_missing_scale_is_flagged(self):
        out, _ = run([row(addr=str(i), type=t, unit=u, scale=sc) for i, (t, u, sc) in enumerate(
            (("uint16", "V", None), ("uint16", "V", 1), ("uint16", None, None), ("float32", "V", None), ("uint16", "0.1V", None)))])
        self.assertEqual(has(out, "scale_assumed"), [True, False, False, False, False])
        self.assertEqual([has(run([row(addr="1", type=t, key="pf_total")])[0], "scale_assumed") for t in ("int16", "float32")], [[True], [False]])

    def test_mixed_notation_asks_human(self):
        for a, b in (("0x10", 17), ("40001", "100")):
            out, table = run([row(addr=a, type="uint16"), row(addr=b, type="uint16")])
            self.assertEqual(table[0]["code"], "addr_notation")
            self.assertEqual(table[0]["level"], "error")
            self.assertIsNone(out[0]["point"]["addr"])

    def test_one_based_warn_and_bad_addr(self):
        _, table = run([row(addr="1", type="uint16"), row(addr="2", type="uint16")])
        self.assertEqual(table[0]["code"], "addr_one_based")
        out, _ = run([row(addr="保留", type="uint16")])
        self.assertIn("addr_bad", codes(out[0]))

    def test_fc_parse_and_conflict(self):
        self.assertEqual([PC.parse_fc(x) for x in ("功能码03", "0x10", "16", "04H", "读保持寄存器", "read", None)],
                         [3, 16, 16, 4, 3, None, None])
        out, _ = run([row(addr="40001", fc="04", type="uint16")])
        self.assertIn("fc_conflict", codes(out[0]))
        out, _ = run([row(addr="5", type="uint16")])
        self.assertEqual((out[0]["point"]["fc"], codes(out[0])[0]), (3, "fc_assumed"))


class SpacingTest(unittest.TestCase):
    def test_sixteen_bit_with_gap_two_is_yellow(self):
        out, _ = run([row(addr=0, type="uint16"), row(addr=2, type="uint16"), row(addr=4, type="float32", order="ABCD")])
        self.assertEqual([x["level"] for x in out[0]["issues"] if x["code"] == "type_spacing"], ["warn"])
        self.assertNotIn("type_spacing", codes(out[2]))

    def test_overlap_is_error(self):
        out, _ = run([row(addr=0, type="float32", order="ABCD"), row(addr=1, type="uint16")])
        self.assertIn("addr_overlap", codes(out[1]))
        out, _ = run([row(addr=0, type="float32", order="ABCD"), row(addr=2, type="float32", order="ABCD")])
        self.assertNotIn("addr_overlap", codes(out[1]))

    def test_different_fc_do_not_overlap(self):
        out, _ = run([row(addr=0, fc="03", type="uint16"), row(addr=0, fc="04", type="uint16")])
        self.assertNotIn("addr_overlap", codes(out[1]))


class ScaleUnitTest(unittest.TestCase):
    def test_scale_forms(self):
        self.assertEqual([PC.parse_scale(x) for x in (0.1, "×0.01", "1/10", "÷100", "0.1A", "约")],
                         [(0.1, None), (0.01, None), (0.1, None), (0.01, None), (0.1, "A"), (None, None)])

    def test_scale_in_unit_is_split(self):
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1"}):
            out, _ = run([row(addr=0, type="uint32", key="energy_imp_kwh", unit="0.01kWh", order="CDAB")])
        p = out[0]["point"]
        self.assertEqual((p["scale"], p["unit"], p["order"]), (0.01, "kWh", "CDAB"))
        self.assertIn("scale_from_unit", codes(out[0]))

    def test_unit_converted_to_standard(self):
        out, _ = run([row(addr=0, type="float32", key="p_total", unit="W", scale=1, order="ABCD")])
        p = out[0]["point"]
        self.assertAlmostEqual(p["scale"], 0.001)
        self.assertEqual((p["unit"], codes(out[0])), ("kW", ["fc_assumed", "unit_convert"]))

    def test_unit_mismatch_and_conflict(self):
        out, _ = run([row(addr=0, type="uint16", key="u_a", unit="A", scale=0.1)])
        self.assertIn("unit_mismatch", codes(out[0]))
        out, _ = run([row(addr=0, type="uint16", key="i_a", unit="0.01A", scale=0.1)])
        self.assertIn("scale_conflict", codes(out[0]))
        out, _ = run([row(addr=0, type="uint16", scale=0)])
        self.assertIn("scale_bad", codes(out[0]))
        out, _ = run([row(addr=0, type="uint16", key="u_a", unit="v", scale=0.1)])
        self.assertEqual(out[0]["point"]["unit"], "V")


class RangeTest(unittest.TestCase):
    def test_scale_off_by_ten(self):
        out, _ = run([row(addr=0, type="uint16", key="u_a", unit="V", scale=0.01, range="0~2500")])
        self.assertIn("range_off", codes(out[0]))
        out, _ = run([row(addr=0, type="uint16", key="u_a", unit="V", scale=0.1, range="0-65535")])
        self.assertNotIn("range_off", codes(out[0]))
        out, _ = run([row(addr=0, type="uint16", key="pf_total", unit="", scale=1, range="-1000~1000")])
        self.assertIn("range_off", codes(out[0]))


class OrderTest(unittest.TestCase):
    def test_order_not_guessed(self):
        out, _ = run([row(addr=0, type="float32"), row(addr=2, type="float32", order="大端"), row(addr=4, type="uint16")])
        self.assertIsNone(out[0]["point"]["order"])
        self.assertEqual(out[0]["issues"][-1]["code"], "order_missing")
        self.assertEqual(out[1]["point"]["order"], "ABCD")
        self.assertNotIn("order", out[2]["point"])

    def test_unknown_and_mixed(self):
        out, table = run([row(addr=0, type="float32", order="3412"), row(addr=2, type="float32", order="ABCD"),
                          row(addr=4, type="float32", order="看情况")])
        self.assertIn("order_unknown", codes(out[2]))
        self.assertEqual([x["code"] for x in table], ["order_mixed"])


class KeyTest(unittest.TestCase):
    def test_required_and_duplicate(self):
        out, table = run([row(addr=0, type="float32", key="p_total", unit="kW", order="ABCD"),
                          row(addr=2, type="float32", key="p_total", unit="kW", order="ABCD")], "power_meter")
        self.assertIn("key_dup", codes(out[1]))
        self.assertEqual([(x["code"], x["level"]) for x in table], [("required_missing", "error")])
        self.assertIn("energy_imp_kwh", table[0]["msg"])

    def test_unmatched_become_custom_points(self):
        rows = [row(addr=10, type="uint16", name="A相谐波 THD", key="thd_a", unit="%"),
                row(addr=11, type="uint16", name="母线电压", unit="V"),
                row(addr=12, type="uint16", name="直流母线", key=None),
                row(addr=13, type="uint16", name="A相谐波 THD"),
                row(addr=14, type="uint16", name="Very long english register name " * 3),
                row(type="uint16", name="")]
        out, _ = run(rows)
        keys = [r["point"]["key"] for r in out]
        self.assertEqual(keys[:4], ["x_a_thd", "x_r11", "x_r12", "x_a_thd_2"])
        self.assertTrue(all(PC.CUSTOM_KEY_RE.fullmatch(k) for k in keys), keys)
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(out[1]["point"]["name"], "母线电压")
        self.assertLessEqual(len(out[4]["point"]["name"]), 40)
        self.assertEqual((out[5]["point"]["key"], out[5]["point"]["name"]), ("x_row6", "寄存器 6"))
        self.assertEqual([x["level"] for x in out[0]["issues"] if x["code"] == "custom"], ["info"])
        self.assertEqual(run(copy.deepcopy(rows))[0], out)   # 同一输入同一结果
        with mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1"}):   # 生成的自定义点过得了 P2-32 的发布校验
            self.assertEqual([m for r in out for m in registry.point_issues(r["point"])], [])

    def test_custom_key_collision_with_long_base(self):
        used = set()
        ks = [PC._custom_key("a" * 60, 1, 0, used) for _ in range(12)]
        self.assertEqual(len(set(ks)), 12)
        self.assertTrue(all(PC.CUSTOM_KEY_RE.fullmatch(k) for k in ks), ks)


class SkipTest(unittest.TestCase):
    def test_write_registers_not_imported(self):
        out, _ = run([row(addr=0, type="uint16", rw="W"), row(addr=1, type="uint16", fc="06"), row(addr=2, type="uint16", fc="01"),
                      row(addr=3, type="uint16", rw="读写")])
        self.assertEqual([(r["point"], codes(r)) for r in out[:3]], [(None, ["write_only"]), (None, ["write_only"]), (None, ["coil"])])
        self.assertIsNotNone(out[3]["point"])

    def test_unsupported_types(self):
        out, _ = run([row(addr=0, type="string"), row(addr=8, type="uint32", order="ABCD"), row(addr=10, type="bit"),
                      row(addr=11, type="char16"), row(addr=12, type="神秘")])
        self.assertEqual([r["point"] is None for r in out], [True, True, True, True, False])
        self.assertTrue(all(r["issues"][0]["level"] == "skip" for r in out[:4]))
        self.assertIn("type_missing", codes(out[4]))
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1"}):
            out, _ = run([row(addr=8, type="UINT32", order="ABCD"), row(addr=10, type="bit"), row(addr=10, type="bool")])
        self.assertEqual(out[0]["point"]["type"], "uint32")
        self.assertEqual(out[1]["point"], {"addr": 10, "fc": 3, "type": "uint16", "bit": None, "key": "x_r10", "name": "寄存器 10",
                                           "scale": 1.0, "unit": ""})
        self.assertIn("bit_index", codes(out[1]))
        self.assertNotIn("addr_overlap", codes(out[2]))


class ReviewTest(unittest.TestCase):   # 评审 r1 / r2 的回归
    def test_addr_forms(self):
        self.assertEqual(PC._custom_key("中文", -1, 0, set()), "x_r_1")   # 负地址兜底名不死循环
        self.assertEqual([PC.parse_addr(x) for x in ("12xyz", "1.5", "2x0001", float("inf"), float("nan"), "10-0x11", "40001~40002", "0x10-0x11",
                                                     "40001(0x0000)")], [None] * 6 + [("bare", "40001"), ("hex", 16), ("bare", "40001")])
        mode = lambda *a: PC.address_mode([{"cells": {"addr": {"v": x}}} for x in a])   # noqa: E731
        for t in (("4X8003", "4X8004"), ("3X0001", "0x0010")):     # 带区号的：有的手册不减 1（易事特 4X8001 的报文就是 8001），不猜，整表报错
            self.assertEqual([(m, x[0]["code"], x[0]["level"]) for m, x in [mode(*t)]], [(None, "addr_zone", "error")])
        self.assertEqual(mode("8003", "8004")[0], "dec")           # 人改成协议地址后就认了
        self.assertEqual(mode("0x0000(4X0001)", "0x0002")[0], "hex")   # 括号里的区号只是说明，不算混用
        self.assertEqual([PC.parse_addr(x) for x in ("4X8003", "3x0001", "4x00001", "0x4001", "14x0001", "4x01")],   # 区号写法只认 4X / 3X；0X 仍是十六进制
                         [("bare", "48003"), ("bare", "30001"), ("bare", "400001"), ("hex", 0x4001), None, None])
        out, _ = run([row(addr=65535, type="float32", order="ABCD"), row(addr=65535, type="uint16")])   # 32 位点要放得下
        self.assertEqual(has(out, "addr_bad"), [True, False])

    def test_fc(self):
        self.assertEqual([PC.parse_fc(x) for x in ("FC04", "FC4", "Read Input Registers", "输入", "Holding", "0", "06 Write Single Holding Register",
                                                   "输入寄存器 03")], [4, 4, 4, 4, 3, 0, 6, None])
        out, _ = run([row(addr=0, type="uint16", fc="garbage"), row(addr=1, type="uint16", fc="0"), row(addr=2, type="uint16", fc="输入寄存器 03")])
        self.assertEqual(has(out, "fc_bad"), [True] * 3)
        self.assertEqual(codes(run([row(addr=0, type="uint16", fc="06 Write Single Holding Register")])[0][0]), ["write_only"])

    def test_modicon_zones(self):
        out, table = run([row(addr="00001", type="bit"), row(addr="10001"), row(addr="40001", type="uint16"),
                          row(addr="30001", type="uint16"), row(addr="40002", type="uint16", rw="W"), row(addr="00002", type="uint16")])
        self.assertEqual(([x["code"] for x in table], [codes(r)[0] for r in out[:2]]), (["addr_plc"], ["coil", "coil"]))
        self.assertEqual([(r["point"]["addr"], r["point"]["fc"]) for r in out[2:4]], [(0, 3), (0, 4)])
        self.assertIn("fc_conflict", codes(out[5]))   # 寄存器类型落在 0x 区：报错，不跳过
        self.assertEqual(run([row(addr="40001", type="uint16"), row(addr="10100", type="float32", order="ABCD")])[1][0]["code"], "addr_notation")
        self.assertEqual(run([row(addr="10100", type="uint16"), row(addr="10102", type="uint16")])[0][0]["point"]["addr"], 10100)

    def test_scale_and_unit(self):
        out, _ = run([row(addr=0, type="uint16", unit="1/min", scale=0.1), row(addr=1, type="uint16", unit="0.1"),
                      row(addr=2, type="uint16", unit="0A"), row(addr=3, type="uint16", scale="1e309"), row(addr=4, type="uint16", scale="0.1A", unit="V")])
        self.assertEqual([(r["point"]["scale"], r["point"]["unit"]) for r in out], [(0.1, "1/min"), (0.1, ""), (1, "A"), (1, ""), (0.1, "V")])
        self.assertEqual([has(out, c) for c in ("scale_from_unit", "scale_bad", "unit_conflict")],
                         [[False, True, True, False, False], [False, False, True, True, False], [False] * 4 + [True]])
        self.assertEqual([PC.norm_unit(u) for u in ("mW", "kwh", "mpa", "MPA", "mPa")], ["mW", "kWh", "MPa", "MPa", "mPa"])
        self.assertEqual([PC.parse_scale(x)[0] for x in ("10⁻¹", "×10^-2", "10^-2", "2×10⁻¹", "10^", "0.1倍")], [0.1, 0.01, 0.01, 0.2, None, 0.1])
        self.assertEqual(run([row(addr=0, type="uint16", unit=0.1)])[0][0]["point"]["scale"], 0.1)   # 数字单位格
        self.assertEqual(has(run([row(addr=0, type="uint16", scale=x) for x in ("1/10 A", "1:10", "1,000", "1位小数", "0.1A")])[0], "scale_bad"), [True] * 4 + [False])

    def test_overlap_order_custom(self):
        out, _ = run([row(addr=10, type="float32", order="LITTLE"), row(addr=10, type="uint16"), row(addr=11, type="uint16")])
        self.assertEqual(has(out, "addr_overlap"), [False, True, True])   # 跟覆盖最远的点比
        self.assertEqual((out[0]["point"]["order"], codes(out[0])[-2:]), (None, ["custom_off", "order_ambiguous"]))
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1"}):
            self.assertNotIn("type_spacing", codes(run([row(addr=0, type="bit"), row(addr=2, type="bit")])[0][0]))


class ResultTest(unittest.TestCase):
    def test_check_result_keeps_rest_and_does_not_mutate(self):
        res = {"version": 1, "model": "m", "rows": [row(addr="40001", type="uint16", key="u_a", unit="V", scale=0.1)], "calls": []}
        before = copy.deepcopy(res)
        out = PC.check_result(res, "power_meter")
        self.assertEqual(res, before)
        self.assertEqual((out["version"], out["calls"], out["rows"][0]["cells"]), (1, [], res["rows"][0]["cells"]))
        self.assertEqual(out["rows"][0]["point"], {"addr": 0, "fc": 3, "type": "uint16", "key": "u_a", "scale": 0.1, "unit": "V"})
        self.assertEqual({x["code"] for x in out["issues"]}, {"addr_plc", "required_missing"})
        self.assertTrue(all(x["level"] in PC.LEVELS for r in out["rows"] for x in r["issues"]))

    def test_junk_does_not_raise(self):
        out = PC.check_result([{"cells": None}, "x", {"cells": {"addr": {"v": True}, "scale": {"v": []}}}, {}], None)
        self.assertEqual(len(out["rows"]), 3)
        self.assertEqual(PC.check_result(None, None), {"rows": [], "issues": []})


if __name__ == "__main__":
    unittest.main()
