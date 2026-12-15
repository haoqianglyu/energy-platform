"""旧格式（version 1）的孪生图文件 → schema 2 文档（编辑器设计 §4.10，F5「手画图的老站接着编辑」）。

纯函数，不连库。1、2、3 号空压站转完 2D 和转之前一样，3D 只差一处：只进一根管的储气罐，进口低约 35 厘米（模板的进口从 in1 起，同自动图）。
和原来不一样的（这一处、多绑的测点、没有对应模型的设备、接不上的线、写在图上的压力设定），一律写进返回的第二项，给编辑器提示。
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
            "plug": "plug.smart", "lora_gw": "lora_gw.indoor", "chiller": "chiller.screw", "tower": "tower.crossflow", "water_header": "header.water", "zone": "zone.ahu"}
CARD = "generic.card"
META = ("label", "unit", "dp", "ma")
QUIET = ("compressor", "tank", "header")   # 看板只画自己认识的测点：多绑的本来就不显示，去掉就行，不用换成读数卡片
EXTRA = ("view", "label_mode", "status_of", "part_of")   # 除了 PASS_KEYS，照抄的字段（schema 2 写法一样）
PRESSURE = ("load_mpa", "unload_mpa", "target_mpa")   # schema 2 只认设备台账里的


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
    doc, why = copy.deepcopy(doc), {}

    def note(d, msg):   # 同一种变化的几台合成一条
        why.setdefault(msg, []).append(str(d.get("name") or d["id"]))

    devs = [d for d in doc.get("devices") or [] if isinstance(d, dict) and isinstance(d.get("id"), str)]
    assets, binds, typ = [], {}, {}
    for d in devs:
        pts = d.get("points") if isinstance(d.get("points"), dict) else {}
        meta = d.get("values_meta") if isinstance(d.get("values_meta"), dict) else {}
        kind = d.get("type") if isinstance(d.get("type"), str) else None
        tpl = TEMPLATE.get(kind, CARD)
        more = [] if (T.get(tpl) or {}).get("extra_points") else [k for k in pts if k not in ((T.get(tpl) or {}).get("points") or {})]
        gone = []
        if more and kind in QUIET:
            gone = [pts[k] for k in more if isinstance(pts[k], str)]
            pts = {k: v for k, v in pts.items() if k not in more}
            note(d, f"多绑的测点（{'、'.join(more)}）图上本来就不显示，没有带过来；告警照旧标在这台上")
        elif tpl not in T or more:
            tpl = CARD
        if tpl == CARD:
            note(d, "改用读数卡片画，3D 里是一个柜子；没绑测点的显示「无测点」" if kind == "sensor" else
                 "读数比对应的图元多，改用读数卡片画：读数都在，但不再显示运行、故障状态，也不接管道，3D 里是一个柜子" if kind in TEMPLATE else
                 "没有对应的图元，改用读数卡片画，3D 里是一个柜子")
        elif not _params(d):
            note(d, "3D 模型换成图元自带的，大小和原来不一样")
        if kind not in QUIET and any(not isinstance(meta.get(k), dict) for k in pts):
            note(d, "有读数原来没写名称和单位，转完按图元的显示，状态也可能跟着变")
        if any(k in d for k in PRESSURE):
            note(d, "图上写的加载、卸载、目标压力没有带过来，要在设备台账里填")
        a = {k: d[k] for k in (*twin_site.PASS_KEYS, *EXTRA) if k in d}
        a.update(id=d["id"], template=tpl)
        if gone:   # 去掉的测点还关联着告警（twin.resolve_layout 按绑定算）：写明，标红照旧
            subj, rules = ([x for x in d.get(k) or [] if isinstance(x, str)] if isinstance(d.get(k), list) else [] for k in ("alarm_subjects", "alarm_rules"))
            a["alarm_subjects"] = sorted({*subj, *(r.split(":", 1)[0] for r in gone)})
            rules = {*rules, *(v for k, v in ((":p_tank", "band_wide"), (":p_outlet", "pressure_low")) if any(r.endswith(k) for r in gone))}
            if rules:
                a["alarm_rules"] = sorted(rules)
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
    pipes, lost, name = [], [], {d["id"]: str(d.get("name") or d["id"]) for d in devs}

    def take(aid, ports):
        p = next((x for x in ports if x not in used.get(aid, [])), None)
        return p
    for lk in doc["links"] if isinstance(doc.get("links"), list) else []:
        if not (isinstance(lk, list) and len(lk) == 2 and all(isinstance(x, str) and x in typ for x in lk)):
            continue
        a, b = lk
        pa, pb = take(a, outs(typ[a])), take(b, ins(typ[b]))
        if not pa or not pb or a == b:
            lost.append(f"{name[a]} → {name[b]}")
            continue
        used.setdefault(a, []).append(pa)
        used.setdefault(b, []).append(pb)
        pipes.append({"id": f"p{len(pipes) + 1}", "from": f"{a}:{pa}", "to": f"{b}:{pb}", "medium": "air"})
    for d in devs:   # 一根进气管的罐：模板从 in1 接起，比旧画法低
        if T[typ[d["id"]]]["type"] == "tank" and len([p for p in used.get(d["id"], []) if p.startswith("in")]) == 1:
            note(d, "3D 里进气管接在罐上的位置低一些，2D 不变")
    for d in devs:
        if T[typ[d["id"]]]["type"] == "header" and any(p not in ("a", "b") for p in used.get(d["id"], [])):
            note(d, "总管接了不止一个出口，3D 里只画得出第一根出口管，其余的管道和它们接的设备位置会变；2D 不变")
    notes = [{"level": "warn", "code": "convert_changed", "path": "devices", "msg": f"{'、'.join(who)}：{msg}"} for msg, who in why.items()]
    if lost:
        notes.append({"level": "warn", "code": "convert_changed", "path": "links", "msg": f"{len(lost)} 根连线没有空着的接口可接，没有带过来：{'、'.join(lost)}。要补的话，先加一个总管或换成接口更多的图元，再接管道"})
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
