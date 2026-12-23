"""空压站按模板生成（web/src/admin/twin-editor/starter-air.js，规划 G2a）：前后端共用的夹具。

- twin_starter_air_bases.json：几座虚构的站（只有设备清单）的自动底图编译后的布局，前端生成时的输入。本文件用 twin_auto.generate 现算核对；
  改了底图规则：UPDATE_TWIN_STARTER_AIR=1 跑一次本文件重写。
- twin_starter_air.json：前端对每种答案生成的改动层（金样，web/tests/twin-starter-air.vitest.js 写）。这里逐个走保存、发布用的
  apply + compile_site：没有 error、没有敞口、没有一根管或一个图元被去掉。
"""
import json
import os
import unittest
from pathlib import Path

from newco import twin, twin_auto, twin_site, twin_store

FIX = Path(__file__).resolve().parent / "fixtures"
BASES, CASES = FIX / "twin_starter_air_bases.json", FIX / "twin_starter_air.json"


def station(n, more=(), points=()):
    devs = [{"code": f"c{i}", "name": f"{i}# 空压机", "device_type": "compressor", "rated": {"rated_kw": 75}} for i in range(1, n + 1)]
    devs += [{"code": f"meter-c{i}", "name": f"{i}# 空压机电表", "device_type": "power_meter", "measures": f"c{i}"} for i in range(1, n + 1)]
    return devs + list(more), [f"meter-c{i}:p_total" for i in range(1, n + 1)] + list(points)


FULL = ([{"code": "ad-1", "name": "1# 冷干机", "device_type": "other"}, {"code": "ad-2", "name": "吸干机", "device_type": "other"},
         {"code": "meter-ad-1", "name": "冷干机电表", "device_type": "power_meter", "measures": "ad-1"},
         {"code": "fm-a", "name": "A 车间流量计", "device_type": "flow_meter"}, {"code": "fm-b", "name": "B 车间流量计", "device_type": "flow_meter"},
         {"code": "ai8-01", "name": "压力采集模块", "device_type": "ai_module"}],
        ["meter-ad-1:p_total", "fm-a:flow_m3h", "fm-b:flow_m3h", "ai8-01:p_tank", "ai8-01:p_outlet"])
STATIONS = {"1 台": station(1), "4 台": station(4), "7 台": station(7), "9 台": station(9), "4 台带后处理": station(4, *FULL)}


def base(name):
    devs, pts = STATIONS[name]
    return twin_auto.generate("st-x", devs, pts, "air_compressor")


def slim(lay):
    keep = ("id", "name", "tag", "type", "template", "device", "points", "values_meta")
    return {"devices": [{k: d[k] for k in keep if d.get(k)} for d in lay["devices"]], "links": lay["links"], "topology": {"pipes": lay["topology"]["pipes"]}}


class StarterAir(unittest.TestCase):
    maxDiff = None

    def test_bases(self):
        now = {n: {"layout": slim(twin_site.compile_site(base(n))), "points": sorted(STATIONS[n][1]), "measures": {d["code"]: d["measures"] for d in STATIONS[n][0] if d.get("measures")}} for n in STATIONS}
        if os.environ.get("UPDATE_TWIN_STARTER_AIR") == "1":
            BASES.write_text("{\n" + ",\n".join(f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in now.items()) + "\n}\n", encoding="utf-8")
        self.assertEqual(json.loads(BASES.read_text(encoding="utf-8")), now, "底图变了：UPDATE_TWIN_STARTER_AIR=1 重新生成，再重写前端金样")

    def test_results_compile_clean(self):
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 12)
        for c in cases:
            with self.subTest(c["name"]):
                doc, issues = twin_store.apply(base(c["station"]), c["overlay"])
                out = twin_site.compile_site(doc)
                bad = [i for i in issues + out["issues"] if i["level"] == "error" or i["code"] == "overlay_orphan" or (i["code"] == "open_port" and not c["skipped"])]
                self.assertEqual(bad, [])
                self.assertEqual([p["id"] for p in out["topology"]["pipes"]], [p["id"] for p in c["overlay"]["topology"]["pipes"]])
                self.assertLessEqual({a["id"] for a in c["overlay"].get("assets", {}).get("add", [])}, {d["id"] for d in out["devices"]})
                self.assertNotIn("view2d", {k for k, v in out.items() if v})   # 不写坐标：看板按宽度自动排
                twin.resolve_layout(out, [], {})


if __name__ == "__main__":
    unittest.main()
