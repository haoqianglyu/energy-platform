"""自动底图（组态孪生图计划 §4.1「① 底图」、PR-1）：按本站设备清单现算一份 schema 2（newco.twin.site/2）文档。

纯函数，不连库、不读接口；PR-2 由 api._twin_layout 在没有手写文件的站调用（开关 TWIN_AUTO）。本 PR 不接进接口。

规则：
- 谁上图：已移出（retired）的不上；网关不上；被测设备（asset）都上（角色取设备上的 role，没有按类型查表）；采集设备（acq：电表、采集模块、传感器…）
  有被测对象（measures）的不上，它的测点绑到被测设备上；没有被测对象、且自己的测点一个都没被别的节点绑走的
  上图（总进线电表、流量计、室外温湿度、冷站温度采集模块），否则不上（如空压站的压力采集模块）。
- 选模板：型号的 twin_template（模板表里有、且有 3D 模型）→ 按设备类型（device_type，没有时按 kind）的默认表 →
  generic.card（读数卡片）。
- 绑点：按模板测点的 bind 提示（config/twin/templates.yaml），取第一个本站存在的测点；extra_points 模板再把设备
  自己的标准 key 测点作读数绑上。绑不上的留空（compile_site 报 warn「必绑测点未绑」，不拦显示）。
  「self」= 设备自己，再加上计量它的非电表采集设备（变频器、温度采集模块…，measures 指向它），按设备顺序，
  设备自己的测点优先；「meter」= 计量它的电表。
- 空压站（station_type = air_compressor，或不是冷站（chiller）但有空压机）：补储气罐 v1、总管 hdr、用气车间 ws，
  管道 空压机 → 罐 → （型号指定了过滤器 / 冷干机模板的设备，按设备顺序）→ 总管 → 车间。其他站不补、不连管道
  （冷站环路靠规则猜容易错，留给编辑器）。
- 2D 坐标：不是空压站、且有只能用坐标式渲染器画的类型（冷机、冷却塔…）时按类别分行给 views.2d.nodes
  （自动排布 layout2D() 画不了这些类型，计划 §1.4 第 3 条）；空压站不给，前端照旧自动排布（含手机竖排）。

命令行（打印生成结果，再用 twin_site 校验）：
  python -m newco.twin_auto tests/fixtures/twin_auto_st-demo-01.json > /tmp/auto.json && python -m newco.twin_site /tmp/auto.json
输入文件：{"station": 站码, "station_type": 站房类型或 null, "devices": [...], "points": ["设备:测点", ...]}
"""
from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from pathlib import Path

from . import twin_site
from .device_types import KEYS

# 设备类型 → 角色（device_category.role 的种子值，99p-model-library.sql）：设备带 role（调用方 JOIN device_category 传入）时
# 以它为准，没带时查这两张表；不认识的类型按被测设备处理（上图，落到 generic.card）
ACQ = {"power_meter", "ai_module", "pressure_sensor", "th_sensor", "flow_meter", "smart_plug", "vfd", "lora_node", "sensor"}
GATEWAY = {"lora_gateway", "edge_gateway"}
# 旧设备没有 device_type 时按 kind 推（device.kind 只有这几种；other 推不出）
KIND_TYPE = {"compressor": "compressor", "meter": "power_meter", "ai_module": "ai_module", "sensor": "sensor"}
DEFAULT_TEMPLATE = {
    "compressor": "compressor.screw", "chiller": "chiller.screw", "pump": "pump.vsd", "cooling_tower": "tower.crossflow",
    "flow_meter": "flowmeter.emf", "th_sensor": "th_sensor.din", "smart_plug": "plug.smart",
    "power_meter": "panel.distribution",   # 只有没有被测对象的电表（总进线表）会上图
}
GENERIC = "generic.card"
EXTRA_MAX = 8                    # generic.card 最多列几个读数
TANK_INLETS = 8                  # tank.vertical 的进口数（templates.yaml），多出的空压机上图、不连管
TREATMENT = ("filter", "dryer")  # 串在罐和总管之间的处理设备
# 坐标式 2D：按类别分行（自上而下），同一行从左到右按设备顺序
SCHEMATIC_ONLY = {"chiller", "tower", "water_header", "zone"}   # 水泵自动排布能画（state.js CARD_TYPES）
ROWS = (("tower",), ("chiller", "water_header"), ("pump",), ("zone",))
X0, DX, Y0, DY = 160, 260, 110, 190


def _type(d: dict) -> str | None:
    return d.get("device_type") or KIND_TYPE.get(d.get("kind"))


def _role(d: dict) -> str:
    if d.get("role") in ("asset", "acq", "gateway"):
        return d["role"]
    t = _type(d)
    return "acq" if t in ACQ else "gateway" if t in GATEWAY else "asset"


def _usable(T: dict, name) -> bool:
    t = T.get(name) if isinstance(name, str) else None
    return bool(t) and t.get("model") is not None and t.get("type") != "part"


def _template(T: dict, d: dict) -> str:
    if _usable(T, d.get("twin_template")):
        return d["twin_template"]
    name = DEFAULT_TEMPLATE.get(_type(d) or "")
    return name if _usable(T, name) else GENERIC


def generate(station: str, devices: list[dict], points: Iterable[str], station_type: str | None = None,
             templates: dict | None = None) -> dict:
    """devices：本站设备（形状同 api._twin_layout：code / name / kind / model / rated / measures（被计量设备的 code）/
    retired，另可带 device_type、twin_template（型号的模板）、role（类别角色 asset / acq / gateway），后两项由调用方
    JOIN device_model / device_category 传入）。
    points：本站测点 "设备编码:key"（可直接传 api 里的 point_status 字典）。返回 schema 2 文档（未编译）。"""
    T = templates if templates is not None else twin_site.load_templates()
    devs = [d for d in devices if not d.get("retired")]
    pset = set(points)
    own: dict[str, list[str]] = {}
    for ref in sorted(pset):
        code, _, key = ref.partition(":")
        own.setdefault(code, []).append(key)
    alive = {d["code"] for d in devs}
    meter_of: dict[str, str] = {}
    for d in devs:
        if _type(d) == "power_meter" and d.get("measures") in alive:
            meter_of.setdefault(d["measures"], d["code"])
    ais = [d["code"] for d in devs if _type(d) == "ai_module"]
    probes: dict[str, list[str]] = {}   # 被测设备 → 计量它的非电表采集设备（变频器等）：测点按「自己的」绑
    for d in devs:
        if _role(d) == "acq" and _type(d) != "power_meter" and d.get("measures") in alive:
            probes.setdefault(d["measures"], []).append(d["code"])

    assets: list[dict] = []
    bindings: dict[str, dict] = {}
    used: set[str] = set()

    def bind(aid: str, tpl: str, self_code: str | None):
        out = {}
        selves = [self_code, *probes.get(self_code, [])] if self_code else []
        src = {"self": selves, "meter": [meter_of[self_code]] if self_code in meter_of else [],
               "ai_module": ais}   # 站里有几个采集模块：取第一个有这个 key 的
        for key, spec in (T[tpl].get("points") or {}).items():
            refs = [f"{c}:{h.get('key')}" for h in (spec or {}).get("bind") or [] for c in src.get(h.get("on"), [])]
            ref = next((r for r in refs if r in pset and twin_site.POINT_RE.fullmatch(r)), None)
            if ref:
                out[key] = ref
        if T[tpl].get("extra_points") and self_code:
            spec_keys = set(T[tpl].get("points") or {})
            for code, key in [(c, k) for c in selves for k in own.get(c, [])]:
                ref = f"{code}:{key}"
                if len(out) >= EXTRA_MAX or key not in KEYS or key in spec_keys or key in out or ref in out.values() \
                        or not twin_site.POINT_RE.fullmatch(ref):
                    continue
                unit, label = KEYS[key]
                out[key] = {"point": ref, "label": label or key, "unit": unit}
        if out:
            bindings[aid] = out
            used.update(r if isinstance(r, str) else r["point"] for r in out.values())

    def add(d: dict, tpl: str):
        a = {"id": d["code"], "template": tpl, "device": d["code"], "name": d.get("name") or d["code"]}
        assets.append(a)
        bind(d["code"], tpl, d["code"])

    for d in devs:
        if _role(d) == "asset":
            add(d, _template(T, d))

    # 站房类型只是显示用的分类、可在字典里增改（99s-station-type.sql）：只有明确是冷站才不补；其余有空压机就按空压站补
    # （同现在的 default_layout）
    is_air = station_type == "air_compressor" or (
        station_type != "chiller" and any(T[a["template"]]["type"] == "compressor" for a in assets))
    pipes = []
    if is_air:
        taken = {a["id"] for a in assets} | alive

        def vid(base: str) -> str:
            n, i = base, 1
            while n in taken:
                i += 1
                n = f"{base}-{i}"
            taken.add(n)
            return n

        comps = [a for a in assets if T[a["template"]]["type"] == "compressor" and "out" in (T[a["template"]].get("ports") or [])]
        chain = [a for a in assets if T[a["template"]]["type"] in TREATMENT
                 and {"in", "out"} <= set(T[a["template"]].get("ports") or [])]
        n_in = min(len(comps), TANK_INLETS)
        tank = {"id": vid("v1"), "template": "tank.vertical", "name": "储气罐", "tag": "V-01",
                "ports": [f"in{i}" for i in range(1, n_in + 1)] + ["out"]}
        hdr = {"id": vid("hdr"), "template": "header.air", "name": "总管", "tag": "PT-101", "ports": ["a", "b"]}   # 只接一个车间：多的出口不算敞口
        ws = {"id": vid("ws"), "template": "zone.workshop", "name": "用气车间"}
        assets += [tank, hdr, ws]
        bind(tank["id"], "tank.vertical", None)
        bind(hdr["id"], "header.air", None)
        ends = [(c["id"], "out", tank["id"], f"in{i + 1}") for i, c in enumerate(comps[:n_in])]
        prev = (tank["id"], "out")
        for x in chain:
            ends.append((*prev, x["id"], "in"))
            prev = (x["id"], "out")
        ends += [(*prev, hdr["id"], "a"), (hdr["id"], "b", ws["id"], "a")]
        pipes = [{"id": f"p{i}", "from": f"{a}:{pa}", "to": f"{b}:{pb}", "medium": "air"}
                 for i, (a, pa, b, pb) in enumerate(ends, 1)]

    for d in devs:   # 采集设备：在被测设备都绑完之后判断（它的测点有没有被绑走）
        if _role(d) == "acq" and not d.get("measures") and own.get(d["code"]) \
                and not any(f"{d['code']}:{k}" in used for k in own[d["code"]]):
            add(d, _template(T, d))

    doc = {"schema": twin_site.SCHEMA_V2, "station": station, "generated": True,
           "note": "自动底图（newco/twin_auto.py）：按设备清单生成", "assets": assets, "bindings": bindings,
           "topology": {"pipes": pipes}}
    if not is_air and any(T[a["template"]]["type"] in SCHEMATIC_ONLY for a in assets):   # 空压站（哪怕有水泵）走自动排布
        doc["views"] = {"2d": _grid(T, assets)}
    return doc


def _grid(T: dict, assets: list[dict]) -> dict:
    rows: list[list[str]] = [[] for _ in range(len(ROWS) + 1)]
    for a in assets:
        t = T[a["template"]]["type"]
        rows[next((i for i, r in enumerate(ROWS) if t in r), len(ROWS))].append(a["id"])
    rows = [r for r in rows if r]
    nodes = {aid: [X0 + DX * j, Y0 + DY * i] for i, r in enumerate(rows) for j, aid in enumerate(r)}
    width = X0 * 2 + DX * (max(len(r) for r in rows) - 1)
    return {"size": [max(1400, width), Y0 * 2 + DY * (len(rows) - 1)], "nodes": nodes}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.split("命令行")[1].strip(), file=sys.stderr)
        return 2
    f = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    doc = generate(f["station"], f["devices"], f["points"], f.get("station_type"))
    print(json.dumps(doc, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
