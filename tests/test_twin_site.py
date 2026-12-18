"""孪生站点配置 schema 2 编译 + 校验（newco/twin_site.py），以及启停式小机大屏汇总（twin.build_live start_stop）。"""
import copy
import hashlib
import json
import os
import unittest
from pathlib import Path

from newco import twin, twin_site, twin_store

TPL = {
    "comp": {"type": "compressor", "label": "空压机", "model": {"type": "oilFreeCompressor"}, "ports": ["out"],
             "parts": {"tank": {"ports": {"in": None, "out": "out"}}},
             "points": {"p_kw": {"label": "功率", "unit": "kW", "dp": 3, "required": True}}},
    "tank": {"type": "tank", "label": "罐", "model": None, "ports": ["in", "out"],
             "points": {"p": {"label": "压力", "unit": "MPa", "dp": 3, "required": True, "ma": [4, 20]}}},
    "reg": {"type": "regulator", "label": "调压过滤器", "model": {"type": "regulatorFilter", "params": {"dn": 8}},
            "ports": ["in", "out"], "points": {}},
    "nipple": {"type": "part", "label": "对丝", "model": {"type": "nipple"}, "ports": ["a", "b"], "points": {}},
    "socket": {"type": "part", "label": "插座", "model": {"type": "wallSocket"}, "ports": [], "points": {}},
    "panel": {"type": "panel", "label": "配电箱", "model": {"type": "distributionBox"}, "ports": [],
              "points": {"e": {"label": "电能", "unit": "kWh"}}},
    "lora": {"type": "lora_gw", "label": "LoRa 网关", "model": {"type": "loraGateway"}, "ports": [], "points": {},
             "extra_points": True},
}


def site(**kw):
    raw = {
        "schema": twin_site.SCHEMA_V2, "station": "st-x",
        "assets": [
            {"id": "c1", "template": "comp", "name": "空压机", "rated_kw": 0.6, "params": {"len": 500}},
            {"id": "v1", "template": "tank", "part_of": "c1"},
            {"id": "r1", "template": "reg"},
            {"id": "n1", "template": "nipple"},
            {"id": "r2", "template": "reg"},
            {"id": "pb", "template": "panel"},
            {"id": "sk", "template": "socket"},
        ],
        "bindings": {"c1": {"p_kw": "meter:p"}, "v1": {"p": {"point": "ai:p1", "label": "罐压"}}},
        "topology": {
            "pipes": [{"from": "c1:out", "to": "r1:in", "kind": "hose"}, {"from": "r1:out", "to": "n1:a"},
                      {"from": "n1:b", "to": "r2:in"}],
            "power": [{"from": "pb", "to": "sk"}, {"from": "sk", "to": "c1"}],
            "comm": [],
        },
        "views": {"3d": {"place": {"c1": {"pos": [1000, 0]}}}, "display": {"kpis": ["energy_today"]}},
    }
    raw.update(kw)
    return raw


def codes(out, level=None):
    return [i["code"] for i in out["issues"] if level is None or i["level"] == level]


class CompileTest(unittest.TestCase):
    def test_basic_shape(self):
        out = twin_site.compile_site(site(), TPL)
        self.assertEqual(out["version"], 2)
        ids = [d["id"] for d in out["devices"]]
        self.assertEqual(ids, ["c1", "v1", "r1", "n1", "r2", "pb", "sk"])
        c1 = out["devices"][0]
        self.assertEqual(c1["points"], {"p_kw": "meter:p"})
        self.assertEqual(c1["model3d"], {"type": "oilFreeCompressor", "params": {"len": 500}})   # 实例参数覆盖模板默认
        self.assertEqual(c1["rated_kw"], 0.6)
        self.assertIsNone(out["devices"][1]["model3d"])                     # 一体机内含件由宿主画
        self.assertEqual(out["devices"][2]["model3d"]["params"], {"dn": 8})
        self.assertEqual(out["devices"][3]["view"], "3d")                   # 部件不进 2D
        self.assertEqual(out["scene"], {"place": {"c1": {"pos": [1000, 0]}}})
        self.assertEqual(out["display"], {"kpis": ["energy_today"]})
        self.assertNotIn("error", [i["level"] for i in out["issues"]])

    def test_binding_meta(self):
        out = twin_site.compile_site(site(), TPL)
        v1 = next(d for d in out["devices"] if d["id"] == "v1")
        self.assertEqual(v1["points"], {"p": "ai:p1"})
        # 罐不是 sensor / panel 类，不带 values_meta；sensor 类才带（模板 meta + 绑定覆盖）
        self.assertNotIn("values_meta", v1)
        tpl = {**TPL, "tank": {**TPL["tank"], "type": "sensor"}}
        v1 = next(d for d in twin_site.compile_site(site(), tpl)["devices"] if d["id"] == "v1")
        self.assertEqual(v1["values_meta"]["p"], {"label": "罐压", "unit": "MPa", "dp": 3, "ma": [4, 20]})

    def test_part_of_port_maps_to_host(self):
        raw = site()
        raw["topology"]["pipes"].append({"id": "tk", "from": "v1:out", "to": "r2:out"})
        out = twin_site.compile_site(raw, TPL)
        p = next(p for p in out["topology"]["pipes"] if p["id"] == "tk")
        self.assertEqual((p["a"], p["pa"]), (["v1", "out"], ["c1", "out"]))
        self.assertEqual(out["topology"]["pipes"][0]["id"], "p1")           # 没给 id 的按序号补

    def test_links_skip_parts(self):
        out = twin_site.compile_site(site(), TPL)
        # c1 → r1 是数据设备之间；r1 → n1 → r2 经过部件，不出 2D 连线
        self.assertEqual(out["links"], [["c1", "r1"]])
        self.assertEqual(twin_site.compile_site(site(links=[["c1", "r2"]]), TPL)["links"], [["c1", "r2"]])

    def test_signals_fold_through_parts(self):
        out = twin_site.compile_site(site(), TPL)
        self.assertEqual(out["signals"], [["pb", "c1"]])                   # 插座 sk 折叠掉
        self.assertEqual(out["topology"]["power"][0]["kind"], "ac")


class ValidateTest(unittest.TestCase):
    def test_dup_and_unknown_template(self):
        raw = site()
        raw["assets"] += [{"id": "c1", "template": "comp"}, {"template": "comp"}, {"id": "zz", "template": "ufo"}]
        out = twin_site.compile_site(raw, TPL)
        self.assertEqual(codes(out, "error").count("dup_id"), 1)
        self.assertIn("missing_id", codes(out, "error"))
        self.assertIn("unknown_template", codes(out, "error"))
        self.assertEqual(len(out["devices"]), 7)

    def test_unknown_point_and_bad_binding(self):
        out = twin_site.compile_site(site(bindings={"c1": {"p_kw": "m:p", "rpm": "m:r"}, "v1": {"p": {"label": "x"}}}), TPL)
        errs = codes(out, "error")
        self.assertIn("unknown_point", errs)
        self.assertIn("bad_binding", errs)
        self.assertIn("unbound_point", codes(out, "warn"))                 # v1.p 必绑没绑上

    def test_extra_points_allowed(self):
        raw = site(bindings={"c1": {"p_kw": "m:p"}, "v1": {"p": "a:p"}, "gw": {"rssi_em300": "ug65:rssi"}})
        raw["assets"].append({"id": "gw", "template": "lora"})
        out = twin_site.compile_site(raw, TPL)
        self.assertEqual(codes(out, "error"), [])
        self.assertEqual(next(d for d in out["devices"] if d["id"] == "gw")["points"], {"rssi_em300": "ug65:rssi"})

    def test_unbound_required(self):
        out = twin_site.compile_site(site(bindings={}), TPL)
        self.assertEqual(codes(out, "warn").count("unbound_point"), 2)
        self.assertEqual(codes(out, "error"), [])

    def test_binding_to_unknown_device(self):
        out = twin_site.compile_site(site(bindings={"c1": {"p_kw": "m:p"}, "v1": {"p": "a:p"}, "ghost": {"p": "x:y"}}), TPL)
        self.assertEqual(codes(out, "error"), ["unknown_ref"])

    def test_dangling_pipes(self):
        raw = site()
        raw["topology"]["pipes"] += [{"id": "half", "from": "r2:out"}, {"id": "badport", "from": "r2:out", "to": "c1:nope"},
                                     {"id": "nodev", "from": "ghost:a", "to": "r2:out"}, {"id": "noport", "from": "r2", "to": "c1:out"}]
        out = twin_site.compile_site(raw, TPL)
        dang = [i["ref"] for i in out["issues"] if i["code"] == "dangling_pipe"]
        self.assertEqual(dang, ["half", "badport", "nodev", "noport"])
        self.assertEqual(len(out["topology"]["pipes"]), 3)

    def test_open_port(self):
        out = twin_site.compile_site(site(), TPL)
        opened = sorted(i["msg"].split("：")[0] + ":" + i["msg"].split("接口 ")[1].split(" ")[0]
                        for i in out["issues"] if i["code"] == "open_port")
        self.assertEqual(opened, ["r2:out", "v1:in", "v1:out"])

    def test_unknown_refs_in_topology_and_views(self):
        raw = site()
        raw["topology"]["power"].append({"from": "pb", "to": "ghost"})
        raw["topology"]["comm"] = [{"id": "rs485-1", "master": "pb", "members": ["c1", "nobody"]}]
        raw["views"]["3d"]["place"].update({"ghost2": {"at": [0, 0, 0]}, "r1": {"on": "shelf9"}})
        raw["assets"].append({"id": "x1", "template": "reg", "select": "nowhere"})
        out = twin_site.compile_site(raw, TPL)
        refs = [i["ref"] for i in out["issues"] if i["code"] == "unknown_ref"]
        self.assertEqual(sorted(refs), sorted(["x1", "pb", "rs485-1", "ghost2", "r1"]))
        self.assertEqual(len(out["topology"]["power"]), 2)

    def test_malformed_input_never_raises(self):
        bad = site()
        bad["assets"] += [None, 3, {"id": "q", "template": "reg", "params": [1]}]
        bad["bindings"] = {"c1": {"p_kw": 5}, "v1": "x"}
        bad["topology"]["pipes"] += [None, {"id": "p1", "from": "r2:out", "to": "c1:out"}]
        bad["topology"]["power"] += ["x", {"from": None, "to": "c1"}]
        bad["topology"]["comm"] = [{"id": "b", "master": None, "members": "x"}]
        bad["views"]["3d"] = {"place": {"c1": {"pos": [1]}, "r1": 7, "r2": {"on": "c1"}}, "cables": [3, {"id": "k", "via": [[1, 2]]}],
                              "shots": [{"id": "s", "dir": [0, 0, 0], "targets": ["ghost"]}], "pipes": {"zz": {}}}
        out = twin_site.compile_site(bad, TPL)
        errs = codes(out, "error")
        for c in ("bad_type", "bad_binding", "unknown_ref", "bad_value", "dup_id"):
            self.assertIn(c, errs)
        self.assertEqual(out["scene"]["place"], {})            # 坏的摆放不下发
        self.assertTrue(all(i.get("path") for i in out["issues"] if i["code"] == "bad_type"))

    def test_pipe_rules(self):
        raw = site()
        raw["topology"]["pipes"] += [{"id": "x1", "from": "r2:out", "to": "r2:out"}, {"id": "x2", "from": "r2:out", "to": "c1:out"},
                                     {"id": "x3", "from": "r2:out", "to": "v1:in", "kind": "bogus"}]
        out = twin_site.compile_site(raw, TPL)
        self.assertEqual([i["code"] for i in out["issues"] if i["level"] == "error"], ["self_loop", "port_conflict", "bad_value"])

    def test_meta_validation(self):
        out = twin_site.compile_site(site(bindings={"c1": {"p_kw": {"point": "m:p", "dp": "x"}}, "v1": {"p": {"point": "a:p", "ma": [0, 0]}}}), TPL)
        self.assertEqual(codes(out, "error"), ["bad_value", "bad_value"])

    def test_part_without_host(self):
        raw = site()
        raw["assets"].append({"id": "v9", "template": "tank"})
        self.assertIn("bad_part_of", codes(twin_site.compile_site(raw, TPL), "error"))

    def test_explicit_links_checked(self):
        out = twin_site.compile_site(site(links=[["c1", "ghost"], ["c1", "r1"]], signals=[["pb"]]), TPL)
        self.assertEqual(out["links"], [["c1", "r1"]])
        self.assertEqual(out["signals"], [])
        self.assertEqual(codes(out, "error").count("unknown_ref"), 2)

    def test_mount_cycle(self):
        raw = site()
        raw["views"]["3d"]["place"] = {"r1": {"on": "r2", "slot": "a"}, "r2": {"on": "r1", "slot": "b"}}
        self.assertIn("mount_cycle", codes(twin_site.compile_site(raw, TPL), "error"))

    def test_unsupported_schema(self):
        out = twin_site.compile_site(site(schema="newco.twin.site/3"), TPL)
        self.assertEqual(codes(out, "error"), ["unsupported_schema"])
        self.assertTrue(twin_site.is_site_config({"assets": []}))
        self.assertFalse(twin_site.is_site_config({"version": 1, "devices": []}))

    def test_load_layout_rejects_errors(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            raw = json.loads(Path("config/twin/st-lab-01.json").read_text(encoding="utf-8"))
            raw["assets"][0]["template"] = "nope"
            Path(d, "st-lab-01.json").write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(twin.LayoutError) as cm:
                twin.load_layout("st-lab-01", config_dir=Path(d))
            self.assertIn("自动布局", str(cm.exception))
            Path(d, "st-lab-01.json").write_text(json.dumps({**raw, "schema": "typo"}), encoding="utf-8")
            with self.assertRaises(twin.LayoutError):
                twin.load_layout("st-lab-01", config_dir=Path(d))

    def test_is_v2(self):
        self.assertTrue(twin_site.is_v2(site()))
        self.assertFalse(twin_site.is_v2({"version": 1, "devices": []}))

    def test_cli_rc(self):
        self.assertEqual(twin_site.main(["config/twin/st-lab-01.json"]), 0)


class LabSiteTest(unittest.TestCase):
    """实验台真实配置：编译后无 error、2D 字段齐、经 load_layout 自动编译；旧格式三站不经编译。"""

    def test_lab_compiles_clean(self):
        raw = json.loads(Path("config/twin/st-lab-01.json").read_text(encoding="utf-8"))
        self.assertTrue(twin_site.is_v2(raw))
        out = twin_site.compile_site(raw)
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        ids = {d["id"] for d in out["devices"]}
        for a, b in out["links"] + out["signals"]:
            self.assertIn(a, ids)
            self.assertIn(b, ids)

    def test_load_layout_compiles_v2_only(self):
        lab = twin.load_layout("st-lab-01")
        self.assertEqual(lab["schema"], twin_site.SCHEMA_V2)
        self.assertIn("scene", lab)
        self.assertIn("issues", lab)
        for code in ("st-demo-01", "st-demo-02", "st-demo-03"):
            old = twin.load_layout(code)
            self.assertNotIn("schema", old)
            self.assertNotIn("issues", old)

    def test_existing_sites_compile_unchanged(self):
        """五个现有站的编译结果一个字不变（基线由 main bc4995a6 生成）。有意改了某个站或编译规则：UPDATE_TWIN_COMPILE_GOLDEN=1 跑一次本用例，并在 PR 里说明哪个站变了。"""
        path = Path("tests/fixtures/twin_compile_sha.json")
        now = {p.stem: hashlib.sha256(json.dumps(twin.load_layout(p.stem), ensure_ascii=False, sort_keys=True).encode()).hexdigest() for p in sorted(Path("config/twin").glob("*.json"))}
        if os.environ.get("UPDATE_TWIN_COMPILE_GOLDEN") == "1":
            path.write_text(json.dumps(now, indent=1) + "\n", encoding="utf-8")
        self.assertEqual(len(now), 5)
        self.assertEqual(now, json.loads(path.read_text(encoding="utf-8")))

    def test_rollback_keeps_new_port_pipes_in_overlay(self):
        """回退到 2 进 2 出以后：接在新口上的管道不画、有提示、不报 error，改动层原样留着。"""
        T = copy.deepcopy(twin_site.load_templates())   # 清单有缓存，别改到别的用例
        T["header.water"]["ports"] = ["in1", "in2", "out1", "out2", "bp"]
        ports = ["in3", "in4", "out3", "out4", "out1"]
        pipes = [{"id": p, "medium": "chw_s", **({"from": f"z{i}:out", "to": f"h:{p}"} if p.startswith("in") else {"from": f"h:{p}", "to": f"z{i}:in"})} for i, p in enumerate(ports)]
        ov = {"schema": twin_store.OVERLAY_SCHEMA, "assets": {"add": [{"id": "h", "template": "header.water", "name": "分水器"}] + [{"id": f"z{i}", "template": "zone.ahu", "name": f"末端 {i}"} for i in range(5)]},
              "topology": {"pipes_mode": "manual", "pipes": pipes}}
        was = json.dumps(ov, ensure_ascii=False)
        doc, issues = twin_store.apply({"schema": twin_site.SCHEMA_V2, "station": "st-x", "assets": [], "topology": {"pipes": []}}, ov, T)
        out = twin_site.compile_site(doc, T)
        self.assertEqual([p["id"] for p in out["topology"]["pipes"]], ["out1"])
        self.assertEqual(len([i for i in issues if i["code"] == "overlay_orphan"]), 4)
        self.assertEqual([i for i in issues + out["issues"] if i["level"] == "error"], [])
        self.assertEqual(json.dumps(ov, ensure_ascii=False), was)

    def test_water_header_four_in_four_out(self):
        """分集水器 4 进 4 出加旁通都接得上；资产照旧可以用 ports 收窄。"""
        T = twin_site.load_templates()
        n = [1, 2, 3, 4]
        raw = {"schema": twin_site.SCHEMA_V2, "station": "st-x",
               "assets": [{"id": "sh", "template": "header.water"}, {"id": "rh", "template": "header.water"}] + [{"id": f"z{i}", "template": "zone.ahu"} for i in n],
               "topology": {"pipes": [{"from": f"sh:out{i}", "to": f"z{i}:in"} for i in n] + [{"from": f"z{i}:out", "to": f"rh:in{i}"} for i in n] + [{"from": "sh:bp", "to": "rh:bp"}]}}
        out = twin_site.compile_site(raw, T)
        self.assertEqual(codes(out, "error"), [])
        self.assertEqual(len(out["topology"]["pipes"]), 9)
        raw["assets"][0]["ports"] = ["in1", "out1", "out2", "out4"]
        self.assertEqual([i["path"] for i in twin_site.compile_site(raw, T)["issues"] if i["code"] == "dangling_pipe"], ["topology.pipes[2]", "topology.pipes[8]"])

    def test_templates_well_formed(self):
        for name, t in twin_site.load_templates().items():
            self.assertIn(t["type"], twin.TYPES, name)
            self.assertIn("label", t, name)
            for p in t.get("points") or {}:
                self.assertIsInstance(p, str)


class BoundFilterWorkshopTest(unittest.TestCase):
    """F4：过滤器压差、车间流量绑上以后看板要出读数；没绑的逐字段和以前一样。"""
    T = twin_site.load_templates()

    def live(self, binds, latest):
        lay = twin_site.compile_site({"schema": twin_site.SCHEMA_V2, "station": "s", "bindings": binds, "assets": [
            {"id": "f1", "template": "filter.line", "name": "精密过滤"}, {"id": "ws", "template": "zone.workshop", "name": "车间"}]}, self.T)
        self.assertNotIn("error", [i["level"] for i in lay["issues"]])
        status = {"ai:dp1": "active", "fm:flow": "active", "ai:new": "pending"}
        lay = twin.resolve_layout(lay, [], status)
        return lay["devices"], twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["devices"]

    def test_bound(self):
        devs, d = self.live({"f1": {"dp": "ai:dp1"}, "ws": {"flow": "fm:flow"}},
                            {"ai:dp1": (6.2, "GOOD", 1.0, "active", 1), "fm:flow": (120.4, "GOOD", 1.0, "active", 1)})
        self.assertTrue(all(x["has_points"] for x in devs))
        for k, key, val, unit in (("f1", "dp", 6.2, "kPa"), ("ws", "flow", 120.4, "m³/h")):
            self.assertEqual((d[k]["state"], d[k]["label"]), ("MEASURED", "实测"))
            v, = d[k]["values"]
            self.assertEqual((v["key"], v["value"], v["unit"], v["kind"]), (key, val, unit, "measured"))

    def test_no_fresh_value(self):
        for ref, latest, label in (("ai:dp1", {"ai:dp1": (6.0, "GOOD", 99.0, "active", 1)}, "离线"), ("ai:dp1", {}, "离线"),
                                   ("ai:new", {"ai:new": (None, None, None, "pending", 1)}, "离线（未接入）")):
            _, d = self.live({"f1": {"dp": ref}}, latest)
            self.assertEqual((d["f1"]["state"], d["f1"]["label"], d["f1"]["values"][0]["value"]), ("OFFLINE", label, None))
        _, d = self.live({"f1": {"dp": "ai:dp1"}}, {"ai:dp1": (0.0, "BAD_OPEN", 1.0, "active", 1)})
        self.assertEqual((d["f1"]["state"], d["f1"]["label"]), ("FAULT", "压差 断线"))
        for q, want in (("BAD_OVER", ("FAULT", "超量程")), ("UNCERTAIN", ("UNKNOWN", "数据质量差")), ("BAD_OPEN", ("FAULT", "用气流量 断线"))):
            _, d = self.live({"ws": {"flow": "fm:flow"}}, {"fm:flow": (9.0, q, 1.0, "active", 1)})
            self.assertEqual((d["ws"]["state"], d["ws"]["label"], d["ws"]["values"][0]["value"]), (*want, None))

    def test_hand_written_meta(self):
        for lb in (1, None):   # 标签写坏 + 断线：以前会让整站的实时数据一起报错
            _, d = self.live({"f1": {"dp": {"point": "ai:dp1", "label": lb}}}, {"ai:dp1": (0.0, "BAD_OPEN", 1.0, "active", 1)})
            self.assertEqual((d["f1"]["state"], d["f1"]["label"]), ("FAULT", f"{lb or 'dp'} 断线"))
        _, d = self.live({"f1": {"dp": {"point": "ai:dp1", "ma": [0, 100]}}}, {"ai:dp1": (6.4, "GOOD", 1.0, "active", 1)})
        self.assertEqual(d["f1"]["values"][0]["value"], 6.4)   # 不反算成电流

    def test_unbound_unchanged(self):
        devs, d = self.live({}, {})
        self.assertFalse(any("values_meta" in x or x["has_points"] for x in devs))
        self.assertEqual(d["f1"], {"values": [], "alarm": None, "state": "NO_POINT", "label": "无测点"})
        self.assertEqual(d["ws"], {"values": [], "alarm": None, "state": "NONE", "label": ""})

    def test_unbound_full_response_frozen_on_fe8aa47c(self):
        """过滤器、车间没绑点的站（旧格式 + 新格式）：完整布局和完整实时响应（正常 / 超时 / 断线 / 质量差 / 有告警）
        和合并前 fe8aa47c 上算出的基线逐字段相同（生成方法见生成脚本）。"""
        import importlib.util
        fix = Path(__file__).resolve().parent / "fixtures"
        spec = importlib.util.spec_from_file_location("twin_unbound_baseline_gen", fix / "twin_unbound_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        want = json.loads((fix / "twin_unbound_baseline.json").read_text(encoding="utf-8"))
        want.pop("_note")
        self.maxDiff = None
        got = gen.compute()
        self.assertEqual({s: sorted(x["live"]) for s, x in got.items()}, dict.fromkeys(("old", "v2"), ["alarm", "normal", "open", "stale", "uncertain"]))
        self.assertEqual(got, want)


class StartStopSummaryTest(unittest.TestCase):
    def test_summary_start_stop(self):
        lay = twin.resolve_layout(twin.load_layout("st-lab-01"), [], {})
        ss = {"window_s": 3600, "starts": 4, "starts_per_h": 4.0, "avg_fill_s": 86.2, "fills": 4, "run_pct": 9.5,
              "coverage_pct": 100, "ignored": 1}
        s = twin.build_live(lay, {}, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[],
                            start_stop=ss, energy_today_kwh=0.21987)["summary"]["start_stop"]
        self.assertEqual(s["energy_today_kwh"], 0.22)
        self.assertEqual((s["starts"], s["avg_fill_s"], s["run_pct"], s["coverage_pct"]), (4, 86.2, 9.5, 100))
        self.assertNotIn("ignored", s)
        none = twin.build_live(lay, {}, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["summary"]
        self.assertIsNone(none["start_stop"])
        s2 = twin.build_live(lay, {}, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[],
                             start_stop=ss)["summary"]["start_stop"]
        self.assertIsNone(s2["energy_today_kwh"])


if __name__ == "__main__":
    unittest.main()
