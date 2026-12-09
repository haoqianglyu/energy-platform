"""第 10 段：newco/dedup.py（地址解析到市、跨区、查重）+ newco/regions.py 与前端 regions.js 一致。纯函数。"""
import pathlib
import re
import unittest

from newco import dedup, regions
from newco.dedup import STRONG, WEAK

ROOT = pathlib.Path(__file__).resolve().parents[1]


class RegionsTest(unittest.TestCase):
    @unittest.skipUnless((ROOT / "web/src/admin/regions.js").exists(), "没有前端源码（服务器测试容器只挂 newco / tests）")
    def test_same_as_frontend(self):
        js = (ROOT / "web/src/admin/regions.js").read_text(encoding="utf-8")
        self.assertEqual(re.search(r"const RAW = `(.*?)`", js, re.S).group(1).strip(), regions.RAW.strip())

    def test_codes(self):
        self.assertEqual(regions.CITIES["320200"], ("无锡", "32"))
        self.assertEqual(regions.CITIES["429004"], ("仙桃", "42"))
        self.assertEqual(regions.CITIES["500100"], ("重庆", "50"))


class ResolveCityTest(unittest.TestCase):
    def test_cases(self):
        cases = {
            "江苏省无锡市新吴区长江路 7 号": "320200",
            "无锡市新吴区长江路7号": "320200",
            "无锡新吴区长江路7号": "320200",
            "江苏省苏州市工业园区星湖街": "320500",
            "江苏苏州工业园区": "320500",
            "上海市浦东新区张江路 1 号": "310100",
            "北京朝阳区": "110100",
            "重庆市璧山区": "500100",
            "吉林省长春市朝阳区": "220100",
            "吉林市船营区": "220200",
            "广西壮族自治区南宁市青秀区": "450100",
            "湖北省仙桃市": "429004",
            "海南省琼海市嘉积镇": "469002",
            "新疆维吾尔自治区乌鲁木齐市": "650100",
            "江苏省无锡市新吴区南京路 1 号": "320200",   # 地址中途出现别的市名：以开头的为准
            "江苏省江阴市澄江街道": None,          # 县级市不在字典里 → 要提交人选市
            "新吴区长江路": None,
            "": None,
        }
        for addr, want in cases.items():
            with self.subTest(addr=addr):
                self.assertEqual(dedup.resolve_city(addr), want)

    def test_normalize_city(self):
        self.assertEqual(dedup.normalize_city("500229"), "500100")   # 重庆「县」并入
        self.assertEqual(dedup.normalize_city("500200"), "500100")
        self.assertEqual(dedup.normalize_city("320214"), "320200")   # 区县码收到市
        self.assertEqual(dedup.normalize_city("429004"), "429004")   # 省直辖县级
        self.assertIsNone(dedup.normalize_city("abc"))


class CrossRegionTest(unittest.TestCase):
    def test_city_level(self):
        self.assertFalse(dedup.cross_region("320200", ["320200", "320500"]))
        self.assertTrue(dedup.cross_region("320400", ["320200", "320500"]))    # 同省别的市也算跨区（按市判）
        self.assertTrue(dedup.cross_region("320200", []))
        self.assertFalse(dedup.cross_region("500100", ["500200"]))             # 重庆县并入市辖区
        self.assertFalse(dedup.cross_region("320400", [], is_direct=True))      # 直营不判


class DedupTest(unittest.TestCase):
    C = "91320200MA1XXXXX0Y"

    def test_normalize_address(self):
        self.assertEqual(dedup.normalize_address("江苏省 无锡市，新吴区（长江路）7号"), "江苏无锡新吴长江路7号")
        self.assertEqual(dedup.normalize_address("ＡＢＣ１２"), "abc12")   # 全角转半角

    def test_levels(self):
        self.assertEqual(dedup.dup_level(self.C, "甲地", self.C.lower(), "乙地"), STRONG)             # 信用代码相同 → 强
        self.assertEqual(dedup.dup_level(None, "江苏省无锡市新吴区长江路7号", None, "无锡新吴长江路 7 号"), WEAK)   # 归一化后相同
        self.assertEqual(dedup.dup_level(None, "无锡市新吴区长江路7号", None, "无锡市新吴区长江路7号3号车间"), WEAK)  # 包含
        self.assertIsNone(dedup.dup_level(None, "无锡市新吴区长江路7号", None, "苏州市工业园区星湖街"))   # 都不中
        self.assertIsNone(dedup.dup_level(None, "无锡", None, "无锡市新吴区长江路7号"))            # 太短不算包含
        self.assertIsNone(dedup.dup_level("", "", None, None))

    def test_find_duplicates(self):
        cands = [{"kind": "station", "id": 1, "name": "甲", "credit_code": None, "address": "无锡市新吴区长江路7号"},
                 {"kind": "application", "id": 9, "name": "乙", "credit_code": self.C, "address": "别处"},
                 {"kind": "station", "id": 2, "name": "丙", "credit_code": None, "address": "苏州市工业园区"}]
        got = dedup.find_duplicates(self.C, "无锡新吴长江路7号", cands)
        self.assertEqual([(g["kind"], g["id"], g["level"]) for g in got], [("application", 9, STRONG), ("station", 1, WEAK)])
        self.assertNotIn("credit_code", got[0])
        self.assertEqual(dedup.find_duplicates(None, "北京", cands), [])


if __name__ == "__main__":
    unittest.main()
