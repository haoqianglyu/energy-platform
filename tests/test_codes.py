"""平台编号（newco/codes.py，P1-09）：新网关编号的格式、显示编号、输入归一化。不需要数据库。
库里的行为（撞号重试、搜索、详情查找）在 tests/test_no_sn_db.py。"""
import re
import unittest

from newco import api, codes
from newco import api_admin_gateways as AG

FMT = re.compile(r"^kd-gw-[0-9a-hjkmnp-tv-z]{6}$")


class CodesTest(unittest.TestCase):
    def test_new_gateway_id_format(self):
        """kd-gw- + 6 位小写 Crockford base32（不含 i l o u），满足库里 gateway_id_chk；大写形式就是台账资产编码 KD-GW-xxxxxx。"""
        ids = {codes.new_gateway_id() for _ in range(500)}
        self.assertGreater(len(ids), 490)                                      # 随机，不是流水号
        for gid in ids:
            self.assertRegex(gid, FMT)
            self.assertRegex(gid, AG.GW_ID_RE)
            self.assertRegex(gid.upper(), r"^KD-GW-[0-9A-HJKMNP-TV-Z]{6}$")
            self.assertFalse(set(gid[6:]) & set("ilou"))
        self.assertEqual(codes.ALPHABET, AG.GW_ALPHABET)

    def test_display_code(self):
        """平台编号显示大写；老网关原样（编号已写在现场配置里）。"""
        self.assertEqual(codes.display_code("kd-gw-8m2q4t"), "KD-GW-8M2Q4T")
        for old in ("gw-lab-01", "gw-sim-01", "gw-7k3m9q"):
            self.assertEqual(codes.display_code(old), old)

    def test_candidates_normalize(self):
        """去空格横杠、不分大小写、o → 0、i / l → 1、可省略 KD-GW- 前缀；尾号 4–6 位才算，字母表外的字符不算。"""
        full = [("gw", "8m2q4t")]
        for raw in ("KD-GW-8M2Q4T", "kd-gw-8m2q4t", " kd gw 8m2q 4t ", "KDGW8M2Q4T", "KD - GW - 8M2Q-4T"):
            with self.subTest(raw=raw):
                self.assertEqual(codes.candidates(raw)[:1], full)
        self.assertEqual(codes.candidates("8M2Q4T"), [(None, "8m2q4t")])
        self.assertEqual(codes.candidates("q4t1"), [(None, "q4t1")])
        self.assertEqual(codes.candidates("KD-GW-O1ILAB"), [("gw", "0111ab")])        # o → 0、i / l → 1
        self.assertEqual(codes.candidates("oil9"), [(None, "0119")])
        self.assertEqual(codes.candidates("KD-EM-7Q3K"), [("em", "7q3k")])
        for raw in ("", None, "abc", "8m2q4t7", "gw-lab-01", "kd-gw-8m2", "kd-gw-8m2q!t", "uuuu"):
            with self.subTest(raw=raw):
                self.assertEqual(codes.candidates(raw), [])

    def test_code_condition(self):
        """生成的 LIKE 模式：编号定长，尾号不足 6 位时前面补占位 = 以这几位结尾。prefix 限定类别：写了别的类别前缀的不算。"""
        args: dict = {}
        self.assertEqual(codes.code_condition("x.id", "KD-GW-8M2Q4T", args, "n", prefix="gw"), "lower(x.id) LIKE ANY(%(n)s)")
        self.assertEqual(args["n"], ["kd-gw-8m2q4t"])
        args = {}
        codes.code_condition("x.id", "Q4TO", args, "n", prefix="gw")
        self.assertEqual(args["n"], ["kd-gw-__q4t0"])
        args = {}
        codes.code_condition("a.asset_code", "4t0", args, "n")
        self.assertEqual(args, {})
        self.assertIsNone(codes.code_condition("x.id", "KD-EM-7Q3K9D", {}, "n", prefix="gw"))
        args = {}
        codes.code_condition("a.asset_code", "kd-em-7q3k9d", args, "n")
        self.assertEqual(args["n"], ["kd-em-7q3k9d"])
        args = {}
        codes.code_condition("a.asset_code", "7q3k", args, "n")
        self.assertEqual(args["n"], ["kd-__-__7q3k"])

    def test_hardware_condition(self):
        """资产编码 / 序列号：原样包含、序列号去空格横杠后包含、资产编码归一化，四种任一命中。"""
        args: dict = {}
        sql = codes.hardware_condition("a.asset_code", "a.sn", "ab-12 3o", args)
        self.assertEqual(sql.count(" OR "), 3, sql)
        self.assertEqual((args["_hw"], args["_hw_sn"], args["_hw_code"]), ("%ab-12 3o%", "%ab123o%", ["kd-__-ab1230"]))
        args = {}
        self.assertEqual(codes.hardware_condition("a.asset_code", "a.sn", "x%", args).count(" OR "), 2)
        self.assertEqual(args["_hw"], "%x\\%%")                                # 用户输入里的 % 转义
        self.assertIsNone(codes.hardware_condition("a.asset_code", "a.sn", None, {}))

    def test_gateway_lookup(self):
        """详情查找：原样优先（老网关原样匹配），再小写，再归一化后的完整平台编号。"""
        self.assertEqual(codes.gateway_lookup("gw-lab-01"), ["gw-lab-01"])
        self.assertEqual(codes.gateway_lookup("KD-GW-8M2Q4T"), ["KD-GW-8M2Q4T", "kd-gw-8m2q4t"])
        self.assertEqual(codes.gateway_lookup("8m2q4o")[-1], "kd-gw-8m2q40")
        self.assertEqual(codes.gateway_lookup("KD GW OL2Q4T")[-1], "kd-gw-012q4t")
        self.assertNotIn("kd-gw-m2q4", codes.gateway_lookup("m2q4"))           # 详情只认完整 6 位，后几位模糊搜在列表里

    def test_openapi_shapes(self):
        """接口形状：登记网关 asset_id 可选、多 model_id；网关响应带 display_code；配入多 model（含 ownership）；
        项目设备行带 prev_asset；详情路径的编号放宽到大写。"""
        spec = api.app.openapi()
        S = spec["components"]["schemas"]
        self.assertEqual(sorted(S["RegisterBody"]["required"]), ["name", "station_id"])
        self.assertIn("model_id", S["RegisterBody"]["properties"])
        self.assertIn("display_code", S["GatewayOut"]["required"])
        self.assertIn("model", S["AssignBody"]["properties"])
        self.assertEqual(S["ModelAsset"]["properties"]["ownership"]["default"], "platform")
        self.assertIn("prev_asset", S["DeviceCfgOut"]["properties"])
        det = spec["paths"]["/api/admin/gateways/{gateway_id}"]["get"]["parameters"][0]["schema"]["pattern"]
        self.assertTrue(re.match(det, "KD-GW-8M2Q4T"))
        cred = spec["paths"]["/api/admin/gateways/{gateway_id}/credentials"]["post"]["parameters"][0]["schema"]["pattern"]
        self.assertFalse(re.match(cred, "KD-GW-8M2Q4T"))                       # 写接口仍只认库里的小写编号


if __name__ == "__main__":
    unittest.main()
