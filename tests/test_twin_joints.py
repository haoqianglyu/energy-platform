"""G1：吸附式干燥机、管接头、旁通、干燥机读数（规划 G1）。"""
import unittest

from newco import twin, twin_site


def site(assets, pipes, binds=None):
    return {"schema": "newco.twin.site/2", "station": "zz", "assets": assets, "bindings": binds or {},
            "topology": {"pipes": [{"id": f"p{i}", "from": a, "to": b, "medium": "air", **(x[0] if x else {})} for i, (a, b, *x) in enumerate(pipes)]}}


A = [{"id": "v1", "template": "tank.vertical", "name": "湿罐"}, {"id": "s1", "template": "pipe.split"}, {"id": "d1", "template": "dryer.refrigerated", "name": "冷干机"},
     {"id": "d2", "template": "dryer.adsorption", "name": "吸干机"}, {"id": "m1", "template": "pipe.merge"}, {"id": "h", "template": "header.air", "name": "总管"}]
PIPES = [("v1:out", "s1:a"), ("s1:b", "d1:in"), ("s1:branch", "d2:in"), ("d1:out", "m1:a"), ("d2:out", "m1:branch"), ("m1:b", "h:a")]


class Joints(unittest.TestCase):
    def test_parallel_compiles_without_errors(self):
        out = twin_site.compile_site(site(A, PIPES))
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        self.assertIn(["s1", "d2"], out["links"])
        self.assertEqual({d["type"] for d in out["devices"]}, {"tank", "joint", "dryer", "header"})
        twin.resolve_layout(out, [], {})

    def test_one_port_one_pipe_still_holds(self):
        out = twin_site.compile_site(site(A, PIPES + [("s1:b", "h:b")]))
        self.assertIn("port_conflict", [i["code"] for i in out["issues"]])

    def test_air_bypass_not_in_links_water_unchanged(self):
        two = [{"id": "a", "template": "filter.line"}, {"id": "b", "template": "filter.line"}]
        self.assertEqual(twin_site.compile_site(site(two, [("a:out", "b:in", {"bypass": True})]))["links"], [])
        self.assertEqual(twin_site.compile_site(site(two, [("a:out", "b:in")]))["links"], [["a", "b"]])
        self.assertEqual(twin_site.compile_site(site(two, [("a:out", "b:in", {"bypass": True, "medium": "chw_s"})]))["links"], [["a", "b"]])   # 冷站照旧


class DryerLive(unittest.TestCase):
    def live(self, binds, latest):
        lay = twin.resolve_layout(twin_site.compile_site(site(A[2:4], [], binds)), [], {})
        return twin.build_live(lay, {k: (*v, "active", 1) for k, v in latest.items()}, gateway_online=True, gateway_age_s=1, diag_1h=None, alarms=[])

    def test_unbound_is_no_point(self):
        self.assertEqual(self.live({}, {})["devices"]["d1"]["state"], "NO_POINT")

    def test_run_signal_and_readings(self):
        b = {"d1": {"p_kw": "m:p", "run": "x:run"}, "d2": {"dew_c": "y:dew"}}
        r = self.live(b, {"m:p": (4.1, "GOOD", 1), "x:run": (1, "GOOD", 1), "y:dew": (-40.2, "GOOD", 1)})
        D = r["devices"]
        self.assertEqual((D["d1"]["state"], D["d1"]["values"][0]["value"]), ("RUN", 4.1))
        self.assertEqual((D["d2"]["state"], D["d2"]["values"][0]["value"], D["d2"]["values"][0]["unit"]), ("MEASURED", -40.2, "℃"))
        self.assertEqual(r["summary"]["delivering"], 0)                # 干燥机不算供气的台数
        self.assertEqual(self.live(b, {"m:p": (0.0, "GOOD", 1), "x:run": (0, "GOOD", 1)})["devices"]["d1"]["state"], "STOP")
        self.assertEqual(self.live(b, {"y:dew": (-40.2, "GOOD", 900)})["devices"]["d2"]["state"], "OFFLINE")

    def test_fault_signal(self):
        on = lambda run, fault: self.live({"d1": {"run": "x:run", "fault": "x:flt"}}, {"x:run": run, "x:flt": fault})["devices"]["d1"]["state"]   # noqa: E731
        self.assertEqual(on((1, "GOOD", 1), (1, "GOOD", 1)), "FAULT")
        self.assertEqual(on((1, "GOOD", 1), (1, "GOOD", 900)), "RUN")       # 故障信号断了：旧的 1 不算
        only = lambda v: self.live({"d1": {"fault": "x:flt"}}, {"x:flt": v})["devices"]["d1"]["state"]   # noqa: E731
        self.assertEqual([only((1, "GOOD", 1)), only((0, "GOOD", 1)), only((1, "GOOD", 900))], ["FAULT", "MEASURED", "OFFLINE"])


if __name__ == "__main__":
    unittest.main()
