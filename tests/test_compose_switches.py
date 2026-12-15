"""代码里「= "1" 才打开」的开关，compose.yaml 里都要有一行，不然写进 .env 传不进容器、开了也不生效（AGENT_MODELS、MODEL_SPEC 漏过）。
TWIN_AUTO 的写法不一样，这里查不到，由孪生图那条线自己接。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWITCH = re.compile(r"""environ\.get\(\s*["']([A-Z][A-Z0-9_]+)["']\s*(?:,\s*["']0?["']\s*)?\)\s*==\s*["']1["']""")


class ComposeSwitchTest(unittest.TestCase):
    def test_every_switch_is_passed_to_a_container(self):
        used = {m for f in (ROOT / "newco").rglob("*.py") for m in SWITCH.findall(f.read_text(encoding="utf-8"))}
        self.assertIn("AGENT_MODELS", used)   # 正则还认得出写法
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        missing = {s for s in used if not re.search(rf"^\s+{s}: \$\{{{s}:-0\}}", compose, re.M)}
        self.assertEqual(missing, set())


if __name__ == "__main__":
    unittest.main()
