"""P2-05 新建型号的 rated 前后端契约（不连数据库）：web/tests/fixtures/p2-05-rated-contract.json 里每条的 rated 是前端 ratedBody 的输出
（web/tests/p2-05-model-forms.vitest.js 核对），这里核对后端 category_forms.model_issues 对它的结论和 back_ok 一致，且前端放行（front_ok）的后端一定收。"""
import json
import unittest
from pathlib import Path

from newco import category_forms

CASES = json.loads((Path(__file__).resolve().parent.parent / "web/tests/fixtures/p2-05-rated-contract.json").read_text(encoding="utf-8"))["cases"]


class RatedContract(unittest.TestCase):
    def test_backend_agrees(self):
        self.assertGreater(len(CASES), 10)
        for c in CASES:
            with self.subTest(c["name"]):
                issues = category_forms.model_issues(c["kind"], c["rated"])
                self.assertEqual(not issues, c["back_ok"], issues)
                if c["front_ok"]:
                    self.assertTrue(c["back_ok"], "前端放行的请求体后端必须收")


if __name__ == "__main__":
    unittest.main()
