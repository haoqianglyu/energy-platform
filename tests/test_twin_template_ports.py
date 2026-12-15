"""孪生图接口位置表（web/src/twin/ports.js）要盖到每个模板的每个接口：这里把 templates.yaml 里会进 2D 的模板（不是部件）
的类型和接口写成 tests/fixtures/twin_template_ports.json，web/tests/twin-ports.vitest.js 拿它核对前端的表。
模板加了接口：UPDATE_TWIN_TEMPLATE_PORTS=1 跑一次本文件重写夹具，前端测试就会提醒补位置。"""

import json
import os
import unittest
from pathlib import Path

from newco import twin_site

TEMPLATE_PORTS = Path(__file__).resolve().parent / "fixtures" / "twin_template_ports.json"
NOTE = "接口位置表核对用：templates.yaml 里会进 2D 的模板和接口（本文件由 test_twin_template_ports.py 生成）"


class TemplatePortsTest(unittest.TestCase):
    def test_fixture_matches_templates_yaml(self):
        T = twin_site.load_templates()
        want = {"_note": NOTE, **{k: {"type": t.get("type"), "ports": list(t.get("ports") or [])} for k, t in sorted(T.items()) if t.get("type") != "part"}}
        if os.environ.get("UPDATE_TWIN_TEMPLATE_PORTS") == "1":
            TEMPLATE_PORTS.write_text("{\n" + ",\n".join(f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in want.items()) + "\n}\n", encoding="utf-8")
        self.assertEqual(json.loads(TEMPLATE_PORTS.read_text(encoding="utf-8")), want, "模板接口变了：UPDATE_TWIN_TEMPLATE_PORTS=1 重新生成，再补 ports.js")


if __name__ == "__main__":
    unittest.main()
