"""旧格式（version 1）的孪生图文件 → schema 2 文档（编辑器设计 §4.10，F5「手画图的老站接着编辑」）。

纯函数，不连库。转完 2D 和转之前一样；3D 只差一处：只进一根管的储气罐，进口低约 35 厘米（模板的进口从 in1 起，同自动图）。
类型换成对应的模板，连线（links）换成管道，尺寸（size，m）换成 3D 模型参数。
3D 参数的规则同前端 web/src/twin/legacy3d.js（看板画旧格式时用的就是它），两边由 web/tests/twin-legacy-upgrade.vitest.js 拿
tests/fixtures/twin_legacy_upgrade.json 核对。旧格式的 pos 本来就不用（3D 位置从 2D 推），不带过来。
"""
from __future__ import annotations

import copy
import re

from . import twin_site

# 旧格式的类型 → 模板。没列的、或者绑了模板不认识的测点的 → 读数卡片（generic.card：测点不限，名称单位跟绑定走）
TEMPLATE = {"compressor": "compressor.screw", "tank": "tank.vertical", "dryer": "dryer.refrigerated", "filter": "filter.line",
            "regulator": "regulator.frl", "header": "header.air", "workshop": "zone.workshop", "controller": "cabinet.control",
            "pump": "pump.vsd", "vent": "valve.vent", "panel": "panel.distribution", "module": "module.ai8", "gateway": "gateway.sbc",
            "chiller": "chiller.screw", "tower": "tower.crossflow", "water_header": "header.water", "zone": "zone.ahu"}
CARD = "generic.card"
META = ("label", "unit", "dp", "ma")


def _mm(v, f) -> int:
    return round((v if isinstance(v, (int, float)) and not isinstance(v, bool) else f) * 1000)


def _params(d: dict) -> dict | None:
    """3D 模型参数（legacy3d.js 的 MODEL）。没有的类型用模板自己的。"""
    size = d.get("size") if isinstance(d.get("size"), list) else []
    s = [v if isinstance(v := size[i] if i < len(size) else None, (int, float)) and not isinstance(v, bool) else None for i in range(3)]
    t = d.get("type")
    if t == "compressor":
        return {"width": _mm(s[0], 1.4), "depth": _mm(s[1], 1), "height": _mm(s[2], 1.5), "outletDn": 50}
    if t == "tank":
        return {"diameter": _mm((s[0] if s[0] is not None else 1) * 0.9, 0.9), "height": _mm(s[2], 2.5) - 450, "legHeight": 300, "inletDn": 50, "outletDn": 50}
    if t == "dryer":
        return {"width": 900, "depth": 1100, "height": 1150, "dn": 50}
    if t == "filter":
        return {"dn": 50}
    if t == "header":
        return {"path": [[-800, 0, 0], [800, 0, 0]], "dn": 80, "medium": "air"}
    if t == "workshop":
        return {"path": [[0, 0, 0], [600, 0, 0]], "dn": 80, "medium": "air", "flanges": "start"}
    if t == "controller":
        return {"width": max(400, _mm(s[0], 0.8)), "depth": max(300, _mm(s[1], 0.6)), "height": max(800, _mm(s[2], 1.9)), "doors": 1, "screen": True}
    return None


def upgrade(doc: dict, templates: dict | None = None) -> tuple[dict, list[dict]]:
    """返回 (schema 2 文档, 和原来不一样的地方)。不改入参；结构不对的项原样跳过（调用方先 reconcile、转完再 compile）。"""
    T = templates if templates is not None else twin_site.load_templates()
    doc, notes = copy.deepcopy(doc), []

    def note(i, msg):
        notes.append({"level": "warn", "code": "convert_changed", "path": f"devices[{i}]", "msg": f"devices[{i}]：{msg}"})

    devs = [d for d in doc.get("devices") or [] if isinstance(d, dict) and isinstance(d.get("id"), str)]
    assets, binds, typ = [], {}, {}
    for i, d in enumerate(devs):
        pts = d.get("points") if isinstance(d.get("points"), dict) else {}
        meta = d.get("values_meta") if isinstance(d.get("values_meta"), dict) else {}
        kind = d.get("type") if isinstance(d.get("type"), str) else None
        tpl = TEMPLATE.get(kind, CARD)
        if tpl not in T or any(k not in (T[tpl].get("points") or {}) for k in pts):
            tpl = CARD
        if tpl == CARD and kind != "sensor":
            note(i, "这台的读数比对应的图元多，改用读数卡片画" if kind in TEMPLATE else "没有对应的图元，改用读数卡片画")
        a = {k: d[k] for k in twin_site.PASS_KEYS if k in d}
        a.update(id=d["id"], template=tpl)
        if tpl != CARD and (p := _params(d)):
            a["params"] = p
        b = {}
        for k, ref in pts.items():
            m = {x: meta[k][x] for x in META if x in meta[k]} if isinstance(meta.get(k), dict) else {}
            b[k] = {"point": ref, **m} if m else ref
        if b:
            binds[a["id"]] = b
        typ[a["id"]] = tpl
        assets.append(a)

    # 连线 → 管道：进口、出口各按模板顺序取第一个空着的（储气罐 in1…in8、总管 b…b4）
    ins = lambda t: [p for p in T[t].get("ports") or [] if re.fullmatch(r"in\d*|a|suction", p)]
    outs = lambda t: [p for p in T[t].get("ports") or [] if re.fullmatch(r"out\d*|b\d*|discharge", p)]
    used: dict[str, list[str]] = {}
    pipes, lost = [], 0

    def take(aid, ports):
        p = next((x for x in ports if x not in used.get(aid, [])), None)
        return p
    for lk in doc["links"] if isinstance(doc.get("links"), list) else []:
        if not (isinstance(lk, list) and len(lk) == 2 and all(isinstance(x, str) and x in typ for x in lk)):
            continue
        a, b = lk
        pa, pb = take(a, outs(typ[a])), take(b, ins(typ[b]))
        if not pa or not pb or a == b:
            lost += 1
            continue
        used.setdefault(a, []).append(pa)
        used.setdefault(b, []).append(pb)
        pipes.append({"id": f"p{len(pipes) + 1}", "from": f"{a}:{pa}", "to": f"{b}:{pb}", "medium": "air"})
    if lost:
        notes.append({"level": "warn", "code": "convert_changed", "path": "links", "msg": f"links：{lost} 根连线没有空着的接口可接，没有带过来"})
    for a in assets:   # 没接的口收起来，免得一转就多出一串「没有连接」
        ports = T[a["template"]].get("ports") or []
        if ports and used.get(a["id"]) and len(used[a["id"]]) < len(ports):
            a["ports"] = [p for p in ports if p in used[a["id"]]]

    comps = [a["id"] for a in assets if T[a["template"]]["type"] == "compressor"]
    tank = next((a["id"] for a in assets if T[a["template"]]["type"] == "tank" and a["id"] in binds), None)
    shots = [{"id": "home"}]
    if comps:
        shots.append({"id": "compressors", "targets": comps, "caption": "auto", "dir": [-1, 0.62, 0.7]})
    if tank:
        shots.append({"id": "tank", "targets": [tank], "caption": "tank", "dir": [0.25, 0.42, 1]})
    zones = [{"name": "空压机区", "types": ["compressor"]}, {"name": "后处理区", "types": ["filter", "dryer"], "pad": 700}]
    out = {k: v for k, v in doc.items() if k not in ("version", "devices", "links", "signals", "floor")}
    out.update(schema=twin_site.SCHEMA_V2, assets=assets, bindings=binds, topology={"pipes": pipes},
               views={"3d": {"shots": shots, "zones": zones}})
    if isinstance(doc.get("signals"), list):
        out["signals"] = [x for x in doc["signals"] if isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) and y in typ for y in x)]
    return out, notes
