"""P1-20：点表标准模板 web/public/templates/pointmap-template.xlsx 由 scripts/gen-pointmap-template.py 生成，可复现。"""
import importlib.util
import io
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("gen_pointmap_template", ROOT / "scripts" / "gen-pointmap-template.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


class PointmapTemplateTest(unittest.TestCase):
    def test_committed_file_is_current(self):
        self.assertEqual(gen.OUT.read_bytes(), gen.build(), "模板不是最新的：跑 python scripts/gen-pointmap-template.py 重新生成")
        self.assertEqual(gen.build(), gen.build())

    def test_columns_and_examples(self):
        self.assertEqual(gen.HEADER, ["序号", "功能码", "地址", "名称", "平台测点键", "单位", "倍率", "数据类型", "读周期（秒）",
                                      "量程下限", "量程上限", "是否累计量", "说明"])
        for row in gen.EXAMPLES:
            key, unit, typ = row[4], row[5], row[7]
            self.assertEqual(gen.KEYS[key][0], unit, f"示例行 {row[0]} 的单位和字典不一致")
            self.assertIn(typ, ("float32", "uint16", "int16"))

    def test_valid_zip_with_two_sheets(self):
        z = zipfile.ZipFile(io.BytesIO(gen.build()))
        self.assertIsNone(z.testzip())
        names = z.namelist()
        self.assertIn("xl/worksheets/sheet1.xml", names)
        self.assertIn("xl/worksheets/sheet2.xml", names)
        sst = z.read("xl/sharedStrings.xml").decode()
        self.assertIn("累计量建议 60", sst)
        for k in gen.KEYS:
            self.assertIn(f">{k}<", sst, f"填写说明里缺测点键 {k}")


class PointmapTemplateExtTest(unittest.TestCase):
    """P2-27b：开关 POINT_TYPES_EXT 开时前端给 pointmap-template-ext.xlsx；关时用的老模板逐字节不变。"""

    def test_api_env_passes_switch(self):   # 以前 compose 没把开关传进 api 容器，.env 里打开也不生效
        api = (ROOT / "compose.yaml").read_text(encoding="utf-8").split("\n  api:\n", 1)[1].split("\n  configd:\n", 1)[0]
        self.assertIn("POINT_TYPES_EXT: ${POINT_TYPES_EXT:-0}", api)

    def test_base_template_unchanged(self):
        import hashlib
        # 12-15 加反向有功 energy_exp_kwh 后重新生成（测点键清单多一行，其余和 5c1b2c6、即 P2-27b 之前的相同）
        self.assertEqual(hashlib.sha256(gen.build()).hexdigest(), "5aa0d2439d1e0e719a3ac60bb2c4ca8788e7a01e1e6107ce5c326e75dcc8dae4")

    def test_ext_file_is_current(self):
        self.assertEqual(gen.OUT_EXT.read_bytes(), gen.build(ext=True), "模板不是最新的：跑 python scripts/gen-pointmap-template.py 重新生成")
        self.assertIsNone(zipfile.ZipFile(io.BytesIO(gen.build(ext=True))).testzip())

    def test_ext_examples_pass_backend_plan(self):
        """示例行交给后端上传预演（开关开）全部放进点表、没有问题；开关关时新类型和 bit 行都报暂不支持。"""
        import os
        from unittest import mock
        from newco import pollplan
        h = gen.HEADER_EXT
        self.assertEqual(h[gen.BIT_COL], "位（0–15，只用于 uint16 / int16）")
        rows = []
        for r in gen.EXAMPLES_EXT:
            c = dict(zip(h, r))
            a = c["地址"]
            rows.append({"row": c["序号"], "fc": int(c["功能码"]) if c["功能码"] else None, "key": c["平台测点键"], "unit": c["单位"] or "",
                         "addr": int(a, 16) if str(a).startswith("0x") else int(a), "type": c["数据类型"], "scale": c["倍率"],
                         "bit": c[h[gen.BIT_COL]], "interval_s": c["读周期（秒）"], "counter": c["是否累计量"] == "是",
                         "range": [c["量程下限"], c["量程上限"]] if c["量程下限"] is not None else None})
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1"}):
            out = pollplan.plan(rows, "ABCD")
        self.assertEqual([(r["row"], r["included"], r["errors"]) for r in out["rows"]], [(r["row"], True, []) for r in rows])
        self.assertEqual(out["errors"], [])
        self.assertEqual({p["type"] for p in out["content"]["points"]}, {"uint16", "float32", "uint32", "int32"})
        self.assertEqual([p.get("bit") for p in out["content"]["points"] if "bit" in p], [0, 3])
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "0"}):
            off = pollplan.plan(rows, "ABCD")
        self.assertEqual([r["row"] for r in off["rows"] if not r["included"]], [5, 6, 7, 8])
