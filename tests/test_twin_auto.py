"""自动底图生成器（newco/twin_auto.py，组态孪生图计划 PR-1）：按设备清单生成 schema 2 文档。纯函数，不连库。

夹具 tests/fixtures/twin_auto_*.json 的设备清单 / 测点与种子 SQL 一致（形状同 api._twin_layout 的 devs，另带 device_type）。
"""
import contextlib
import copy
import io
import json
import unittest
from pathlib import Path

from newco import device_types, twin, twin_auto, twin_site

FIX = Path(__file__).resolve().parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIX / f"twin_auto_{name}.json").read_text(encoding="utf-8"))


def gen(f: dict, **kw) -> dict:
    return twin_auto.generate(f["station"], f["devices"], f["points"], kw.pop("station_type", f.get("station_type")), **kw)


def dev(code, device_type, kind="other", **kw):
    return {"code": code, "name": code, "kind": kind, "model": None, "rated": {}, "measures": None, "retired": False,
            "device_type": device_type, **kw}


class Base(unittest.TestCase):
    def compile_ok(self, doc: dict) -> dict:
        out = twin_site.compile_site(doc)
        errs = [i for i in out["issues"] if i["level"] == "error"]
        self.assertEqual(errs, [], json.dumps(errs, ensure_ascii=False))
        return out

    @staticmethod
    def assets(doc: dict) -> dict:
        return {a["id"]: a for a in doc["assets"]}

    @staticmethod
    def ref(doc: dict, aid: str, key: str):
        b = (doc["bindings"].get(aid) or {}).get(key)
        return b["point"] if isinstance(b, dict) else b


class AirStation(Base):
    def setUp(self):
        self.f = fixture("st-demo-01")
        self.doc = gen(self.f)

    def test_compiles_and_shape(self):
        out = self.compile_ok(self.doc)
        self.assertEqual(self.doc["schema"], twin_site.SCHEMA_V2)
        self.assertEqual(self.doc["station"], "st-demo-01")
        self.assertTrue(self.doc["generated"])
        self.assertEqual([a["id"] for a in self.doc["assets"]], ["c1", "c2", "c3", "v1", "hdr", "ws"])
        self.assertEqual({a["id"]: a["template"] for a in self.doc["assets"]},
                         {"c1": "compressor.screw", "c2": "compressor.screw", "c3": "compressor.screw",
                          "v1": "tank.vertical", "hdr": "header.air", "ws": "zone.workshop"})
        # 电表、采集模块是采集设备：不单独出节点，测点绑到被测设备 / 储气罐 / 总管上
        self.assertNotIn("meter-c1", self.assets(self.doc))
        self.assertNotIn("ai8-01", self.assets(self.doc))
        self.assertEqual(self.assets(self.doc)["c1"]["device"], "c1")
        self.assertNotIn("device", self.assets(self.doc)["v1"])   # 虚拟节点没有设备行
        # 编译后能走现有 resolve_layout（类型都在 twin.TYPES 里），引用都属于本站
        lay = twin.resolve_layout(out, self.f["devices"], {p: "active" for p in self.f["points"]})
        self.assertEqual(twin.check_ownership(out, self.f["devices"], dict.fromkeys(self.f["points"])), [])
        self.assertEqual(lay["devices"][0]["drive"], "fixed")

    def test_auto_bind_p_kw_and_p(self):
        for i in (1, 2, 3):
            self.assertEqual(self.ref(self.doc, f"c{i}", "p_kw"), f"meter-c{i}:p_total")
            self.assertEqual(self.ref(self.doc, f"c{i}", "energy"), f"meter-c{i}:energy_imp_kwh")
        self.assertEqual(self.ref(self.doc, "v1", "p"), "ai8-01:p_tank")
        self.assertEqual(self.ref(self.doc, "hdr", "p"), "ai8-01:p_outlet")
        warns = [i for i in self.compile_ok(self.doc)["issues"] if i["code"] == "unbound_point"]
        self.assertEqual(warns, [])

    def test_unbound_when_point_missing(self):
        # 电表在、测点没建（还没接入）→ 不绑（绑不存在的测点前端会显示「缺失」），校验只报 warn
        pts = [p for p in self.f["points"] if p != "meter-c2:p_total"]
        doc = twin_auto.generate("st-demo-01", self.f["devices"], pts)
        self.assertIsNone(self.ref(doc, "c2", "p_kw"))
        warns = [i for i in self.compile_ok(doc)["issues"] if i["code"] == "unbound_point"]
        self.assertEqual([w["ref"] for w in warns], ["c2"])

    def test_pipes_chain(self):
        out = self.compile_ok(self.doc)
        self.assertEqual(out["links"], [["c1", "v1"], ["c2", "v1"], ["c3", "v1"], ["v1", "hdr"], ["hdr", "ws"]])
        self.assertTrue(all(p["medium"] == "air" for p in out["topology"]["pipes"]))
        self.assertEqual([i for i in out["issues"] if i["code"] == "open_port"], [])   # 罐的进口按机台数收窄
        self.assertEqual(self.assets(self.doc)["v1"]["ports"], ["in1", "in2", "in3", "out"])

    def test_no_2d_coords_for_air_station(self):
        # 空压站不给坐标：前端继续用 layout2D() 自动排布（手机竖排）；坐标式渲染器画不了空压站图元
        self.assertNotIn("2d", self.doc.get("views") or {})

    def test_station_type(self):
        self.assertEqual(gen(self.f, station_type="air_compressor"), self.doc)
        # 站房类型只是显示分类：「其他」/ 自定义类型但有空压机 → 照样按空压站补（同现在的 default_layout）
        self.assertEqual(gen(self.f, station_type="other"), self.doc)
        # 明确是冷站：不补罐 / 总管 / 车间，不连管道；压力采集模块的测点没人绑 → 自己作读数卡片上图
        doc = gen(self.f, station_type="chiller")
        self.assertEqual([a["id"] for a in doc["assets"]], ["c1", "c2", "c3", "ai8-01"])
        self.assertEqual(self.ref(doc, "ai8-01", "p_tank"), "ai8-01:p_tank")
        self.assertEqual(doc["topology"]["pipes"], [])
        self.compile_ok(doc)

    def test_air_station_with_pump_stays_auto_layout(self):
        # 空压站里有冷却水泵 / 冷却塔（水冷机组）：仍不给坐标（给了前端会换坐标式渲染器，气路没有走线就全不画了）
        doc = twin_auto.generate("st-demo-01", self.f["devices"] + [dev("cwp-1", "pump"), dev("ct-1", "cooling_tower")],
                                 self.f["points"])
        self.assertNotIn("views", doc)
        self.compile_ok(doc)

    def test_ai_module_with_key_wins(self):
        # 站里两个采集模块：罐压 / 总管压力取有 p_tank / p_outlet 的那个，不是第一个
        devs = [dev("c1", "compressor", "compressor"), dev("ai-a", "ai_module", "ai_module"), dev("ai-b", "ai_module", "ai_module")]
        doc = twin_auto.generate("st-x", devs, ["ai-a:temp_c", "ai-b:p_tank", "ai-b:p_outlet"])
        self.assertEqual(self.ref(doc, "v1", "p"), "ai-b:p_tank")
        self.assertEqual(self.ref(doc, "hdr", "p"), "ai-b:p_outlet")
        self.assertNotIn("ai-b", self.assets(doc))
        self.assertEqual(self.assets(doc)["ai-a"]["template"], "generic.card")

    def test_treatment_devices_in_chain(self):
        # 型号指定了过滤器 / 冷干机模板的设备：串在罐和总管之间（按设备顺序）
        devs = self.f["devices"] + [dev("f1", "x_filter", twin_template="filter.line"),
                                    dev("d1", "x_dryer", twin_template="dryer.refrigerated")]
        out = self.compile_ok(twin_auto.generate("st-demo-01", devs, self.f["points"]))
        self.assertEqual(out["links"][3:], [["v1", "f1"], ["f1", "d1"], ["d1", "hdr"], ["hdr", "ws"]])
        # 过滤器的压差是必绑测点（编辑器 F0）：自动底图不绑它 → 只报一条提醒，不报错；车间的用气流量是选填，不报
        warns = [(i["ref"], i["path"]) for i in out["issues"] if i["code"] == "unbound_point"]
        self.assertEqual(warns, [("f1", "bindings.f1.dp")])

    def test_header_extra_outlets_narrowed_and_usable(self):
        # 编辑器 F0：空压总管多了出口 b2–b4。自动底图只接一个车间，资产收窄到 [a, b]，不多出「接口没有连接」的提醒
        T = twin_site.load_templates()
        self.assertEqual(T["header.air"]["ports"], ["a", "b", "b2", "b3", "b4"])
        self.assertEqual(self.assets(self.doc)["hdr"]["ports"], ["a", "b"])
        self.assertEqual([i for i in self.compile_ok(self.doc)["issues"] if i["code"] == "open_port"], [])
        # 编辑器放开 b2 再接第二个车间：编译通过、连线在、没有敞口
        doc = copy.deepcopy(self.doc)
        self.assets(doc)["hdr"]["ports"] = ["a", "b", "b2"]
        doc["assets"].append({"id": "ws2", "template": "zone.workshop", "name": "喷涂车间"})
        doc["topology"]["pipes"].append({"id": "p99", "from": "hdr:b2", "to": "ws2:a", "medium": "air"})
        out = self.compile_ok(doc)
        self.assertIn(["hdr", "ws2"], out["links"])
        self.assertEqual([i for i in out["issues"] if i["code"] == "open_port"], [])

    def test_editor_templates_have_points(self):
        # 附录 A：过滤器、车间模板以前没有任何测点，绑点位做不了
        T = twin_site.load_templates()
        self.assertEqual(T["filter.line"]["points"]["dp"], {"label": "压差", "unit": "kPa", "dp": 0, "required": True})
        self.assertEqual(T["zone.workshop"]["points"]["flow"], {"label": "用气流量", "unit": "m³/h", "dp": 0})
        self.assertEqual(twin_site.template_issues(T), [])

    def test_many_compressors_no_port_conflict(self):
        devs = [dev(f"c{i}", "compressor", "compressor") for i in range(1, 11)]
        out = self.compile_ok(twin_auto.generate("st-x", devs, []))
        piped = {lk[0] for lk in out["links"] if lk[1] == "v1"}
        self.assertEqual(piped, {f"c{i}" for i in range(1, 9)})   # 罐最多 8 个进口；多出的机台上图、不连管
        self.assertEqual(len([a for a in out["devices"] if a["type"] == "compressor"]), 10)

    def test_virtual_id_collision(self):
        devs = [dev("v1", "compressor", "compressor"), dev("hdr", "compressor", "compressor")]
        doc = twin_auto.generate("st-x", devs, [])
        out = self.compile_ok(doc)
        ids = [a["id"] for a in doc["assets"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(out["topology"]["pipes"]), 4)

    def test_bad_code_not_bound(self):
        # 点位引用格式只认 "设备:测点"（\w.-）：编码里有空格的设备不绑，不让整份文档出 error
        devs = [dev("c 1", "compressor", "compressor"), dict(dev("m1", "power_meter", "meter"), measures="c 1")]
        doc = twin_auto.generate("st-x", devs, ["c 1:energy_imp_kwh", "m1:p_total"])
        self.compile_ok(doc)
        self.assertEqual(doc["bindings"]["c 1"], {"p_kw": "m1:p_total"})


class ChillerStation(Base):
    def setUp(self):
        self.f = fixture("st-chiller-01")
        self.doc = gen(self.f)

    def test_equipment_on_map_run_fault_bound(self):
        self.compile_ok(self.doc)
        a = self.assets(self.doc)
        want = {"ch-1": "chiller.screw", "ch-2": "chiller.screw", "chwp-1": "pump.vsd", "chwp-2": "pump.vsd",
                "cwp-1": "pump.vsd", "cwp-2": "pump.vsd", "ct-1": "tower.crossflow", "ct-2": "tower.crossflow"}
        for code, tpl in want.items():
            self.assertEqual(a[code]["template"], tpl, code)
            self.assertEqual(self.ref(self.doc, code, "run"), f"{code}:run")
            self.assertEqual(self.ref(self.doc, code, "fault"), f"{code}:fault")
        self.assertEqual(self.ref(self.doc, "ch-1", "p_kw"), "meter-ch1:p_total")   # 计量它的电表
        self.assertEqual(self.ref(self.doc, "chwp-1", "p_kw"), "chwp-1:p_total")    # 变频器读数（自己的测点）
        self.assertEqual(self.ref(self.doc, "ch-1", "chw_supply_c"), "ch-1:chw_supply_c")
        self.assertEqual(self.ref(self.doc, "ct-1", "freq_hz"), "ct-1:freq_hz")

    def test_no_pipes_no_virtual_nodes(self):
        out = self.compile_ok(self.doc)
        self.assertEqual(self.doc["topology"]["pipes"], [])
        self.assertEqual(out["links"], [])
        self.assertFalse({"v1", "hdr", "ws"} & set(self.assets(self.doc)))

    def test_acq_devices(self):
        a = self.assets(self.doc)
        # 有被测对象的电表不出节点；总进线表（没有被测对象）按配电箱上图
        self.assertNotIn("meter-ch1", a)
        self.assertEqual(a["meter-main"]["template"], "panel.distribution")
        self.assertEqual(self.ref(self.doc, "meter-main", "p_total"), "meter-main:p_total")
        self.assertEqual(self.ref(self.doc, "meter-main", "u"), "meter-main:u_ab")   # 三相表：线电压
        # 自己的测点没被任何节点绑走的采集设备上图（流量计、室外温湿度、温度采集模块）
        self.assertEqual(a["fm-chw"]["template"], "flowmeter.emf")
        self.assertEqual(self.ref(self.doc, "fm-chw", "flow"), "fm-chw:flow_m3h")
        self.assertEqual(a["env-out"]["template"], "th_sensor.din")
        self.assertEqual(a["ai-chw"]["template"], "generic.card")
        self.assertEqual(self.ref(self.doc, "ai-chw", "dp_kpa"), "ai-chw:dp_kpa")

    def test_2d_rows_by_category(self):
        nodes = self.doc["views"]["2d"]["nodes"]
        self.assertEqual(set(nodes), set(self.assets(self.doc)))
        y = {code: nodes[code][1] for code in nodes}
        self.assertLess(y["ct-1"], y["ch-1"])
        self.assertLess(y["ch-1"], y["chwp-1"])
        self.assertEqual(y["chwp-1"], y["cwp-2"])
        w, h = self.doc["views"]["2d"]["size"]
        self.assertTrue(all(0 < x < w and 0 < yy < h for x, yy in nodes.values()))
        self.assertEqual(len({tuple(v) for v in nodes.values()}), len(nodes))   # 不重叠


class TemplateChoice(Base):
    def test_model_template_wins(self):
        f = fixture("st-demo-01")
        devs = copy.deepcopy(f["devices"])
        devs[0]["twin_template"] = "compressor.oilfree"
        doc = twin_auto.generate("st-demo-01", devs, f["points"])
        self.compile_ok(doc)
        self.assertEqual(self.assets(doc)["c1"]["template"], "compressor.oilfree")
        self.assertEqual(self.ref(doc, "c1", "p_kw"), "meter-c1:p_total")
        self.assertEqual(self.assets(doc)["c2"]["template"], "compressor.screw")

    def test_model_template_wins_over_type_for_asset(self):
        doc = twin_auto.generate("st-x", [dev("p1", "pump", twin_template="generic.card")], ["p1:run"])
        self.assertEqual(self.assets(doc)["p1"]["template"], "generic.card")

    def test_unusable_model_template_falls_back(self):
        # 清单外的旧值、无 3D 模型的部件模板：都退回按类别选（否则编译报 unknown_template / bad_part_of）
        for bad in ("legacy.gone", "elec.meter", "tank.integrated", ""):
            with self.subTest(bad=bad):
                doc = twin_auto.generate("st-x", [dev("c1", "compressor", "compressor", twin_template=bad)], [])
                self.compile_ok(doc)
                self.assertEqual(self.assets(doc)["c1"]["template"], "compressor.screw")

    def test_unknown_type_generic_card(self):
        devs = [dev("b1", "boiler"), dev("x1", None), dev("x2", None, kind="weird"),
                dict(dev("m1", "power_meter", "meter"), measures="b1")]
        pts = ["b1:temp_c", "b1:foo_bar", "b1:p_total", "m1:p_total", "x1:run"]
        doc = twin_auto.generate("st-x", devs, pts)
        out = self.compile_ok(doc)
        a = self.assets(doc)
        self.assertEqual({k: a[k]["template"] for k in ("b1", "x1", "x2")}, dict.fromkeys(("b1", "x1", "x2"), "generic.card"))
        self.assertEqual(self.ref(doc, "b1", "p_kw"), "m1:p_total")
        # 自己的标准 key 测点作读数绑上（带中文名、单位）；没登记的 key 不绑
        self.assertEqual(doc["bindings"]["b1"]["temp_c"], {"point": "b1:temp_c", "label": device_types.KEYS["temp_c"][1],
                                                           "unit": "°C"})
        self.assertNotIn("foo_bar", doc["bindings"]["b1"])
        b1 = next(d for d in out["devices"] if d["id"] == "b1")
        self.assertEqual(b1["type"], "sensor")   # 2D 读数卡片：build_live 的 sensor 分支按 values_meta 列读数
        self.assertEqual(b1["values_meta"]["temp_c"]["unit"], "°C")

    def test_role_from_category(self):
        # 设备带类别角色（PR-2 JOIN device_category 传入）时以它为准：界面新加的采集类别不单独出节点
        devs = [dev("c1", "compressor", "compressor"), dict(dev("ct-x", "current_transformer"), role="acq", measures="c1"),
                dict(dev("pm", "power_meter", "meter"), role="asset")]
        doc = twin_auto.generate("st-x", devs, ["ct-x:i_a", "pm:p_total"], "chiller")
        self.assertEqual([a["id"] for a in doc["assets"]], ["c1", "pm"])
        self.assertEqual(self.assets(doc)["pm"]["template"], "panel.distribution")

    def test_gateway_never_shown(self):
        doc = twin_auto.generate("st-x", [dev("gw", "lora_gateway"), dev("eg", "edge_gateway")], ["gw:rssi_dbm"])
        self.assertEqual(doc["assets"], [])


class Retired(Base):
    def test_retired_not_on_map(self):
        f = fixture("st-demo-01")
        devs = copy.deepcopy(f["devices"])
        for d in devs:
            if d["code"] in ("c3", "meter-c1"):
                d["retired"] = True
        doc = twin_auto.generate("st-demo-01", devs, f["points"])
        out = self.compile_ok(doc)
        self.assertNotIn("c3", self.assets(doc))
        self.assertNotIn("c3", json.dumps(doc["topology"]))
        self.assertIsNone(self.ref(doc, "c1", "p_kw"))   # 计量 c1 的电表已移出：不绑它
        self.assertNotIn("meter-c1", json.dumps(doc))
        self.assertEqual(out["links"], [["c1", "v1"], ["c2", "v1"], ["v1", "hdr"], ["hdr", "ws"]])

    def test_retired_acq_not_shown(self):
        doc = twin_auto.generate("st-x", [dev("fm", "flow_meter", "sensor", retired=True)], ["fm:flow_m3h"])
        self.assertEqual(doc["assets"], [])


class Empty(Base):
    def test_empty(self):
        doc = twin_auto.generate("st-x", [], [])
        out = self.compile_ok(doc)
        self.assertEqual(doc["assets"], [])
        self.assertEqual(out["devices"], [])
        self.assertEqual(out["issues"], [])

    def test_empty_air_station(self):
        doc = twin_auto.generate("st-x", [], [], "air_compressor")
        self.compile_ok(doc)
        self.assertEqual([a["id"] for a in doc["assets"]], ["v1", "hdr", "ws"])

    def test_pure(self):
        f = fixture("st-chiller-01")
        before = copy.deepcopy(f)
        self.assertEqual(gen(f), gen(f))
        self.assertEqual(f, before)


class Templates(unittest.TestCase):
    def test_repo_templates_bind_hints_valid(self):
        self.assertEqual(twin_site.template_issues(twin_site.load_templates()), [])

    def test_bad_bind_hints_reported(self):
        T = {"t": {"type": "sensor", "points": {
            "a": {"bind": [{True: "self", "key": "temp_c"}]},       # yaml 里没加引号的 on 被读成布尔
            "b": {"bind": [{"on": "self", "key": "no_such_key"}]},
            "c": {"bind": [{"on": "neighbour", "key": "temp_c"}]},
            "d": {"bind": {"on": "self", "key": "temp_c"}},
            "e": {"bind": [{"on": "self", "key": "temp_c"}]}}}}
        msgs = twin_site.template_issues(T)
        self.assertEqual(len(msgs), 4, msgs)
        self.assertTrue(all(m.startswith("t.") for m in msgs))

    def test_bind_not_leaked_into_meta(self):
        out = twin_site.compile_site(twin_auto.generate("st-x", [dev("c1", "chiller")], ["c1:run"]))
        self.assertNotIn("bind", json.dumps(out["devices"]))

    def test_cli_prints_valid_doc(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = twin_auto.main([str(FIX / "twin_auto_st-demo-01.json")])
        self.assertEqual(rc, 0)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc, gen(fixture("st-demo-01")))


if __name__ == "__main__":
    unittest.main()
