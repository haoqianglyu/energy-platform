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
