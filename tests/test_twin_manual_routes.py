"""手画管道的图从发布到看板走线，前后端接起来的验收（F2a）：这里把改动层（topology.pipes_mode = manual）按发布的路径
合并、编译（twin_store.build），把看板画管道要用的部分写成 tests/fixtures/twin_manual_published.json；web/tests/twin-ports.vitest.js
拿它画，断言管道从冷机的冷冻水出口出来。标记在合并或编译里丢了，这里和前端的测试都会失败。
改了编译结果：UPDATE_TWIN_MANUAL_PUBLISHED=1 跑一次本文件重写夹具。"""

import json
import os
import unittest
from pathlib import Path

from newco import twin_auto, twin_site, twin_store

FIX = Path(__file__).resolve().parent / "fixtures"
OUT = FIX / "twin_manual_published.json"
PIPE = {"id": "w1", "from": "ch-1:evapOut", "to": "chwp-1:suction", "medium": "chw_s"}


def base():
    x = json.loads((FIX / "twin_auto_st-chiller-01.json").read_text(encoding="utf-8"))
    return twin_auto.generate(x["station"], x["devices"], x["points"], x.get("station_type"))


def published(mode, content):
    lay = twin_store.build({"id": 1, "mode": mode, "content": content}, base, lambda d: d)
    return {"devices": [{k: d[k] for k in ("id", "name", "type", "template") if k in d} for d in lay["devices"]], "links": lay["links"],
            "topology": lay["topology"], "view2d": {k: v for k, v in lay["view2d"].items() if k in ("nodes", "size", "pipes")}}


class ManualRoutesTest(unittest.TestCase):
    def test_published_manual_layout_keeps_mode(self):
        ov = {"schema": twin_store.OVERLAY_SCHEMA, "topology": {"pipes_mode": "manual", "pipes": [PIPE]}}
        got = published("overlay", ov)
        self.assertEqual(got["topology"]["pipes_mode"], "manual")
        self.assertEqual([p["id"] for p in got["topology"]["pipes"]], ["w1"])
        text = json.dumps({"_note": "看板拿到的手画管道布局（由 test_twin_manual_routes.py 生成）", **got}, ensure_ascii=False, indent=1) + "\n"
        if os.environ.get("UPDATE_TWIN_MANUAL_PUBLISHED") == "1":
            OUT.write_text(text, encoding="utf-8")
        self.assertEqual(OUT.read_text(encoding="utf-8"), text, "编译结果变了：UPDATE_TWIN_MANUAL_PUBLISHED=1 重新生成")

    def test_full_mode_keeps_it_and_others_do_not_get_it(self):
        doc = base()
        doc["topology"]["pipes"] = [PIPE]
        self.assertEqual(published("full", {**doc, "topology": {**doc["topology"], "pipes_mode": "manual"}})["topology"]["pipes_mode"], "manual")
        # 没动过管道的改动层、写着 auto 的、整份里没写的、乱写的：都不带，看板走原来的走线
        OV = {"schema": twin_store.OVERLAY_SCHEMA}
        for mode, content in (("overlay", OV), ("overlay", {**OV, "topology": {"pipes_mode": "auto", "pipes": [PIPE]}}), ("full", doc),
                              ("full", {**doc, "topology": {**doc["topology"], "pipes_mode": ["manual"]}})):
            self.assertNotIn("pipes_mode", published(mode, content)["topology"])
        for f in sorted((Path(twin_site.__file__).resolve().parents[1] / "config" / "twin").glob("*.json")):   # 现有站点文件一份都不带
            self.assertNotIn("pipes_mode", json.loads(f.read_text(encoding="utf-8")).get("topology") or {}, f.name)


if __name__ == "__main__":
    unittest.main()
