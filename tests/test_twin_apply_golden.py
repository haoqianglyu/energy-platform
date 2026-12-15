"""没有 base 的改动层：合并结果和 F5a（手画底图）之前逐字节一样（编辑器设计 §4.10 验收；Codex #240 第 1 轮）。

基线 tests/fixtures/twin_apply_golden.json 由 F5a 之前的 newco/twin_store.py（f2b490c9）生成：每例存 apply() 的完整输出（合并后的文档 + 问题清单）。
以后有意改合并规则或模板：UPDATE_TWIN_APPLY_GOLDEN=1 python -m unittest tests.test_twin_apply_golden，并在 PR 里说明哪些图会变。
"""
import copy
import json
import os
import unittest
from pathlib import Path

from newco import twin_store
from tests.test_twin_editor_cases import CASES, auto_base

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "twin_apply_golden.json"
S = twin_store.OVERLAY_SCHEMA
P = [{"id": "p1", "from": "c1:out", "to": "v1:in1", "medium": "air"}, {"id": "p2", "from": "v1:out", "to": "hdr:a", "medium": "air"}]
MORE = {   # 共用样例没盖到的：3D 摆放 / 镜头 / 线缆、隐藏后连着的 3D 走线、手工管道的 3D 走线、坏段
    "3D 摆放、镜头、走线": ("st-demo-01", {"schema": S, "views": {"3d": {"place": {"c1": {"at": [1000, 2000], "rot": 90}, "ghost": {"at": [0, 0]}}, "shots": [{"id": "home"}, {"id": "a", "targets": ["c1", "v1"]}], "pipes": {"p1": {"y": 1500}}}}}),
    "隐藏两台，3D 摆放和镜头指着它们": ("st-demo-01", {"schema": S, "assets": {"hide": ["c1", "v1"]}, "views": {"3d": {"place": {"c1": {"at": [0, 0]}, "c2": {"at": [500, 0]}}, "shots": [{"id": "a", "targets": ["c1"]}]}}}),
    "手工管道 + 2D、3D 走线": ("st-demo-01", {"schema": S, "topology": {"pipes_mode": "manual", "pipes": P}, "views": {"2d": {"nodes": {"c1": [100, 100], "v1": [400, 100], "hdr": [700, 100]}, "pipes": {"p1": [[140, 100], [360, 100]], "gone": [[0, 0], [1, 1]]}}, "3d": {"pipes": {"p2": {"y": 900}, "gone": {"y": 1}}}}}),
    "手工管道 + 隐藏 + 冷站": ("st-chiller-01", {"schema": S, "assets": {"hide": ["chwp-1"]}, "topology": {"pipes_mode": "manual", "pipes": [{"id": "p1", "from": "chwp-1:discharge", "to": "ch-1:evapIn", "medium": "chw_r"}, {"id": "p2", "from": "chwp-2:discharge", "to": "ch-2:evapIn", "medium": "chw_r"}]}, "views": {"2d": {"nodes": {"ch-1": [300, 300], "chwp-2": [300, 500, 90]}}}}),
    "坏段": ("st-demo-01", {"schema": S, "assets": [], "topology": "x", "bindings": 3, "views": {"2d": [], "3d": 1}}),
}


def inputs():
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    out = {c["name"]: (c["station"], c["overlay"]) for c in cases if not (isinstance(c["overlay"], dict) and "base" in c["overlay"])}
    return {**out, **MORE}


def result(station, ov):
    base, ov = auto_base(station), copy.deepcopy(ov)
    was = json.dumps([base, ov], ensure_ascii=False)
    doc, issues = twin_store.apply(base, ov)
    assert json.dumps([base, ov], ensure_ascii=False) == was, "apply 改了入参"
    return json.dumps([doc, issues], ensure_ascii=False, separators=(",", ":"))   # 不排序：键的顺序也算


class ApplyGoldenTest(unittest.TestCase):
    maxDiff = 2000

    def test_overlays_without_base_merge_exactly_as_before(self):
        now = {k: result(*v) for k, v in inputs().items()}
        if os.environ.get("UPDATE_TWIN_APPLY_GOLDEN") == "1":
            GOLDEN.write_text("{\n" + ",\n".join(f"{json.dumps(k, ensure_ascii=False)}: {v}" for k, v in now.items()) + "\n}\n", encoding="utf-8")
        was = {k: json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in json.loads(GOLDEN.read_text(encoding="utf-8")).items()}
        self.assertEqual(list(was), list(now), "加了不带 base 的样例要更新基线（见文件头）")
        for k in was:
            with self.subTest(k):
                self.assertEqual(now[k], was[k])


if __name__ == "__main__":
    unittest.main()
