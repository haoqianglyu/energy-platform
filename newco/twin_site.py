"""孪生站点配置 schema 2（「组态」格式：以后拖拽编辑器读写的就是它）编译 + 校验。

一份站点配置分三层（Fable 11-13 意见）：
  ① assets + topology：设备资产（模板 + 实例参数 + 型号）与拓扑。拓扑在数据模型里，不只在画面里：
     pipes（端口到端口的管路：哪台机供哪个罐 / 哪根母管）、power（供电）、comm（总线）。2D 的工艺连线 links、
     供电虚线 signals 都由拓扑推出来。
  ② bindings：测点绑定。按设备模板（config/twin/templates.yaml）的「标准测点名」绑到具体测点 device:key，
     画面组件只认标准测点名（类似 Ignition UDT）。
  ③ views：2D / 3D 视图。3D 由「模板（模型 + 接口）+ 拓扑」自动摆放（直连 / 对丝的件按端口自动对接），
     只有少量手工覆盖（views.3d.place：落地坐标 / 挂到货架层板、洞洞板、导轨、箱体侧面）。

compile_site(raw) 把 schema 2 编译成现有前端 / build_live 用的 layout 形状（devices + links + signals），
同时带上 topology、scene（= views.3d）、display、issues；旧格式（version 1）不经过这里，照常工作。

校验（issues，不抛异常，前端 / 编辑器显示）：
  error  未知模板、重复 id、未知测点名、悬空管道（端点设备或接口不存在 / 只有一端）、引用不存在的设备
  warn   必绑测点未绑、接口未连接、part_of / select / status_of 指向不存在的设备
命令行：python -m newco.twin_site config/twin/st-lab-01.json
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import yaml

from .device_types import KEYS

SCHEMA_V2 = "newco.twin.site/2"
CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "twin"
_TEMPLATES: dict | None = None
META_KEYS = ("label", "unit", "dp", "ma")
# 资产上这些字段原样带给前端（侧栏、2D、状态映射用）
PASS_KEYS = ("name", "tag", "device", "model", "note", "point_note", "band", "drive", "link", "alarm_subjects", "meter_tag",
             "alarm_rules", "rated_kw", "fad_m3min", "volume_m3", "role", "label_side", "short", "derived", "spec", "loop",
             "pending_label")


def load_templates(path: Path | None = None) -> dict:
    global _TEMPLATES
    if path is not None:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    if _TEMPLATES is None:
        _TEMPLATES = yaml.safe_load((CONFIG_DIR / "templates.yaml").read_text(encoding="utf-8"))
    return _TEMPLATES


BIND_ON = ("self", "meter", "ai_module")   # 模板测点 bind 提示的取点对象（newco/twin_auto.py）


def template_issues(T: dict) -> list[str]:
    """模板表自查：测点的 bind 提示应为 [{on, key}, …]，on 只能是 BIND_ON，key 必须在 device_types.KEYS 登记过。
    compile_site 不读 bind（只给自动底图用），坏提示不影响手写配置；这里给测试和命令行查。"""
    out = []
    for name, t in T.items():
        for key, spec in ((t or {}).get("points") or {}).items():
            hints = (spec or {}).get("bind")
            if hints is None:
                continue
            if not isinstance(hints, list):
                out.append(f"{name}.{key}：bind 应为数组")
                continue
            for h in hints:
                if not (isinstance(h, dict) and h.get("on") in BIND_ON and h.get("key") in KEYS):
                    out.append(f"{name}.{key}：bind 提示 {h!r} 不对（on 只能是 {' / '.join(BIND_ON)}（YAML 里要加引号），"
                               "key 要在 device_types.KEYS 里）")
    return out


def is_v2(raw: dict) -> bool:
    return raw.get("schema") == SCHEMA_V2


def is_site_config(raw: dict) -> bool:
    """带 schema 或 assets 的都按「组态格式」处理（版本不认识 → unsupported_schema），不静默掉进旧格式分支。"""
    return "schema" in raw or "assets" in raw


PIPE_KINDS = ("internal", "direct", "nipple", "hose", "pipe")
# 冷站（11-12）：带运行 / 故障信号的设备（状态由绑定的 run / fault 测点判定），其余为读数节点
EQUIP_TYPES = ("chiller", "pump", "tower")
MEDIA = ("air", "chw_s", "chw_r", "cw_s", "cw_r", "water")   # 管路介质：压缩空气、冷冻供 / 回、冷却供 / 回（2D 着色、3D 流光）
POINT_RE = re.compile(r"^[\w.-]+:[\w.-]+$")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _vec(v, n: tuple[int, ...]) -> bool:
    return isinstance(v, list) and len(v) in n and all(_num(x) for x in v)


def compile_site(raw: dict, templates: dict | None = None, quiet_ends=()) -> dict:
    """编译 + 校验。畸形输入不抛异常：记 issue（level / code / msg / path / ref）并跳过该项。
    quiet_ends：因为隐藏设备空出来的接口（"节点:接口"），不报 open_port。只由 twin_store.build 从 apply 的结果传进来，不读文档里的字段。"""
    T = templates if templates is not None else load_templates()
    issues: list[dict] = []

    def issue(level: str, code: str, msg: str, ref=None, path: str | None = None):
        issues.append({"level": level, "code": code, "msg": f"{path}：{msg}" if path else msg,
                       **({"ref": ref} if isinstance(ref, str) else {}), **({"path": path} if path else {})})

    def as_list(v, path) -> list:
        if v is None:
            return []
        if not isinstance(v, list):
            issue("error", "bad_type", "应为数组", path=path)
            return []
        return v

    def as_dict(v, path) -> dict:
        if v is None:
            return {}
        if not isinstance(v, dict):
            issue("error", "bad_type", "应为对象", path=path)
            return {}
        return v

    if raw.get("schema") != SCHEMA_V2:
        issue("error", "unsupported_schema", f"不支持的配置版本 {raw.get('schema')!r}（当前只认 {SCHEMA_V2}）", path="schema")
        return {"version": 2, "schema": raw.get("schema"), "devices": [], "links": [], "signals": [],
                "topology": {"pipes": [], "power": [], "comm": []}, "scene": {}, "display": {}, "issues": issues}

    assets, tpl = [], {}
    for i, a in enumerate(as_list(raw.get("assets"), "assets")):
        path = f"assets[{i}]"
        if not isinstance(a, dict):
            issue("error", "bad_type", "设备应为对象", path=path)
            continue
        aid = a.get("id")
        if not isinstance(aid, str) or not aid:
            issue("error", "missing_id", "设备没有 id", path=path)
            continue
        if aid in tpl:
            issue("error", "dup_id", f"设备 id 重复：{aid}", aid, path)
            continue
        t = T.get(a.get("template"))
        if t is None:
            issue("error", "unknown_template", f"{aid}：未知模板 {a.get('template')!r}", aid, path)
            continue
        if a.get("params") is not None and not isinstance(a["params"], dict):
            issue("error", "bad_type", f"{aid}.params 应为对象", aid, path)
            continue
        tpl[aid] = t
        assets.append((i, a))
    is_part = {aid: t["type"] == "part" for aid, t in tpl.items()}
    for i, a in assets:   # 一体机内含件（模板 model = null）：必须 part_of 一个带对应 parts 槽的宿主，否则 3D 里画不出来
        if tpl[a["id"]].get("model") is None:
            host, slot = a.get("part_of"), a.get("slot") or tpl[a["id"]]["type"]
            if host not in tpl or host == a["id"] or slot not in (tpl[host].get("parts") or {}):
                issue("error", "bad_part_of", f"{a['id']}：模板没有 3D 模型，需要 part_of 指向带 parts.{slot} 的宿主设备", a["id"], f"assets[{i}].part_of")

    # ---------- ② 测点绑定 ----------
    bindings = as_dict(raw.get("bindings"), "bindings")
    for bid in bindings:
        if bid not in tpl:
            issue("error", "unknown_ref", f"{bid} 不是已登记的设备", bid, f"bindings.{bid}")
    devices = []
    for i, a in assets:
        aid, t = a["id"], tpl[a["id"]]
        dev = {k: a[k] for k in PASS_KEYS if k in a}
        dev.update(id=aid, type=t["type"], template=a["template"], type_label=t.get("label"))
        if t["type"] == "part" or a.get("view") == "3d":   # 部件 / 只在 3D 里出现的设备不进 2D 工艺图
            dev["view"] = "3d"
        model = t.get("model")
        dev["model3d"] = None if model is None else {"type": model["type"], "params": {**(model.get("params") or {}), **(a.get("params") or {})}}
        for k in ("part_of", "select", "status_of", "label_mode", "slot"):
            if a.get(k):
                dev[k] = a[k]
                if k in ("part_of", "select", "status_of") and a[k] not in tpl:
                    issue("warn", "unknown_ref", f"{aid}.{k} 指向不存在的设备 {a[k]}", aid, f"assets[{i}].{k}")
        spec_pts = t.get("points") or {}
        pts, meta = {}, {}
        for key, ref in as_dict(bindings.get(aid), f"bindings.{aid}").items():
            path = f"bindings.{aid}.{key}"
            spec = spec_pts.get(key)
            if spec is None and not t.get("extra_points"):
                issue("error", "unknown_point", f"模板 {a['template']} 没有标准测点 {key}", aid, path)
                continue
            if isinstance(ref, str):
                ref = {"point": ref}
            elif not isinstance(ref, dict):
                issue("error", "bad_binding", "绑定应为 \"设备:测点\" 字符串或 {point, label, …}", aid, path)
                continue
            else:
                ref = dict(ref)
            if not isinstance(ref.get("point"), str) or not POINT_RE.fullmatch(ref["point"]):
                issue("error", "bad_binding", f"point 应为 \"设备:测点\"，现为 {ref.get('point')!r}", aid, path)
                continue
            m = {k: v for k, v in (spec or {}).items() if k in META_KEYS}
            m.update({k: v for k, v in ref.items() if k in META_KEYS})
            if "ma" in m and not (_vec(m["ma"], (2,)) and m["ma"][1] > m["ma"][0]):
                issue("error", "bad_value", f"ma 量程应为 [下限, 上限]（上限 > 下限），现为 {m['ma']!r}", aid, path)
                continue
            if "dp" in m and not (isinstance(m["dp"], int) and not isinstance(m["dp"], bool) and 0 <= m["dp"] <= 6):
                issue("error", "bad_value", f"dp 应为 0–6 的整数，现为 {m['dp']!r}", aid, path)
                continue
            pts[key] = ref["point"]
            meta[key] = m
        for key, spec in spec_pts.items():
            if (spec or {}).get("required") and key not in pts:
                issue("warn", "unbound_point", f"{aid}（{a.get('tag') or a.get('name') or ''}）：必绑测点 {key}（{spec.get('label', '')}）未绑", aid, f"bindings.{aid}.{key}")
        dev["points"] = pts
        if meta and t["type"] in ("sensor", "panel", "module", "lora_gw") + EQUIP_TYPES + ("water_header", "zone", "filter", "workshop", "dryer"):
            dev["values_meta"] = meta
        devices.append(dev)

    # ---------- ① 拓扑：管路 ----------
    topo = as_dict(raw.get("topology"), "topology")
    adict = {a["id"]: a for _, a in assets}

    def ports_of(aid: str) -> list:
        """接口：资产可以用 ports 收窄模板接口（分集水器按现场接管数，如 in1 / in2 / out1 / bp），只能是模板接口的子集。"""
        tp = tpl[aid].get("ports") or []
        own = adict[aid].get("ports")
        return [x for x in own if x in tp] if isinstance(own, list) else tp

    def resolve_port(ref) -> tuple[str, str] | None:
        if not isinstance(ref, str) or ":" not in ref:
            return None
        aid, port = ref.split(":", 1)
        t = tpl.get(aid)
        if t is None or port not in ports_of(aid):
            return None
        return aid, port

    def physical(aid: str, port: str) -> tuple[str, str]:
        """一体机内含件（part_of 宿主，模板 model = null）的接口落到宿主模型、本件所在槽的接口上。"""
        a = adict[aid]
        host = a.get("part_of")
        if host in tpl and tpl[aid].get("model") is None:
            spec = (tpl[host].get("parts") or {}).get(a.get("slot") or tpl[aid]["type"]) or {}
            mapped = (spec.get("ports") or {}).get(port)
            if mapped:
                return host, mapped
        return aid, port

    pipes, used, pids = [], {}, set()
    for i, p in enumerate(as_list(topo.get("pipes"), "topology.pipes")):
        path = f"topology.pipes[{i}]"
        if not isinstance(p, dict):
            issue("error", "bad_type", "管路应为对象", path=path)
            continue
        pid = p.get("id") or f"p{i + 1}"
        if pid in pids:
            issue("error", "dup_id", f"管路 id 重复：{pid}", pid, path)
            continue
        pids.add(pid)
        fr, to = p.get("from"), p.get("to")
        if not fr or not to:
            issue("error", "dangling_pipe", f"悬空管道 {pid}：只有一端（from={fr!r} to={to!r}）", pid, path)
            continue
        a, b = resolve_port(fr), resolve_port(to)
        if not a or not b:
            bad = fr if not a else to
            issue("error", "dangling_pipe", f"悬空管道 {pid}：端点 {bad} 的设备或接口不存在（接口见模板 ports）", pid, path)
            continue
        if a == b:
            issue("error", "self_loop", f"管路 {pid} 两端是同一个接口 {fr}", pid, path)
            continue
        kind = p.get("kind", "pipe")
        if kind not in PIPE_KINDS:
            issue("error", "bad_value", f"管路 {pid} 的 kind {kind!r} 不认识（{' / '.join(PIPE_KINDS)}）", pid, path)
            continue
        clash = [f"{e[0]}:{e[1]}（已被 {used[e]} 占用）" for e in (a, b) if e in used]
        if clash:
            issue("error", "port_conflict", f"管路 {pid}：接口 {'、'.join(clash)}；一个接口只接一根管（分支用分气块 / 三通）", pid, path)
            continue
        if p.get("medium") is not None and p["medium"] not in MEDIA:
            issue("error", "bad_value", f"管路 {pid} 的 medium {p['medium']!r} 不认识（{' / '.join(MEDIA)}）", pid, path)
            continue
        used[a] = used[b] = pid
        pa, pb = physical(*a), physical(*b)
        pipes.append({**p, "id": pid, "a": list(a), "b": list(b), "pa": list(pa), "pb": list(pb), "kind": kind})
    quiet = {e for e in quiet_ends if isinstance(e, str)}
    for _, a in assets:
        for port in ports_of(a["id"]):
            if (a["id"], port) not in used and f"{a['id']}:{port}" not in quiet:
                issue("warn", "open_port", f"{a['id']}：接口 {port} 没有连接（管路敞口或漏配拓扑）", a["id"])

    def check_pairs(key: str, pairs) -> list:
        ok = []
        for i, pr in enumerate(as_list(pairs, key)):
            if not (isinstance(pr, list) and len(pr) == 2 and all(x in tpl for x in pr)):
                issue("error", "unknown_ref", f"应为 [设备, 设备] 且都已登记，现为 {pr!r}", path=f"{key}[{i}]")
                continue
            ok.append(pr)
        return ok

    # 2D 工艺连线：管路两端都是数据设备才连（部件不进 2D）；可显式给 links 覆盖
    if "links" in raw:
        links = check_pairs("links", raw["links"])
    else:
        links, seen = [], set()
        for p in pipes:
            x, y = p["a"][0], p["b"][0]
            if p.get("bypass") and p.get("medium") in (None, "air"):   # 压缩空气的旁通（常闭）不算气路：不进工艺连线，图上单独画细虚线
                continue
            if x != y and not is_part[x] and not is_part[y] and (x, y) not in seen:
                seen.add((x, y))
                links.append([x, y])

    # ---------- ① 拓扑：供电 / 总线 ----------
    power = []
    for i, e in enumerate(as_list(topo.get("power"), "topology.power")):
        path = f"topology.power[{i}]"
        if not isinstance(e, dict):
            issue("error", "bad_type", "供电边应为对象", path=path)
            continue
        src, dst = e.get("from"), e.get("to")
        bad = [f"{k}={v!r}" for k, v in (("from", src), ("to", dst)) if v not in tpl]
        if bad:
            issue("error", "unknown_ref", f"供电边引用了不存在的设备（{'、'.join(bad)}）", src if src in tpl else None, path)
            continue
        power.append({**e, "kind": e.get("kind", "ac")})
    # 2D 供电虚线：交流供电链路上「数据设备 → 数据设备」（中间经过的插座 / 端子等部件折叠掉）
    adj: dict[str, list[str]] = {}
    for e in power:
        if e["kind"] == "ac":
            adj.setdefault(e["from"], []).append(e["to"])
    signals = []
    for s in [x for x in adj if not is_part[x]]:
        stack, seen = list(adj[s]), set()
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            if is_part[n]:
                stack.extend(adj.get(n, []))
            elif n != s:
                signals.append([s, n])
    if "signals" in raw:
        signals = check_pairs("signals", raw["signals"])
    comm = []
    for i, bus in enumerate(as_list(topo.get("comm"), "topology.comm")):
        path = f"topology.comm[{i}]"
        if not isinstance(bus, dict) or not isinstance(bus.get("members") or [], list):
            issue("error", "bad_type", "总线应为对象，members 为数组", path=path)
            continue
        refs = [bus.get("master")] + list(bus.get("members") or []) + ([bus["via"]] if bus.get("via") else [])
        bad = [r for r in refs if r not in tpl]
        if bad:
            issue("error", "unknown_ref", f"总线 {bus.get('id')} 引用了不存在的设备 {bad}", bus.get("id"), path)
            continue
        comm.append(bus)

    # ---------- ③ 视图 ----------
    views = as_dict(raw.get("views"), "views")
    v3 = as_dict(views.get("3d"), "views.3d")
    place = as_dict(v3.get("place"), "views.3d.place")
    for pid, pl in list(place.items()):
        path = f"views.3d.place.{pid}"
        if pid not in tpl:
            issue("error", "unknown_ref", f"{pid} 不是已登记的设备", pid, path)
        elif not isinstance(pl, dict):
            issue("error", "bad_type", "摆放应为对象", pid, path)
        elif "pos" in pl and not _vec(pl["pos"], (2,)):
            issue("error", "bad_value", f"pos 应为 [x, z]（mm），现为 {pl['pos']!r}", pid, path)
        elif "at" in pl and not _vec(pl["at"], (1, 2)):
            issue("error", "bad_value", f"at 应为 [u] 或 [u, v]（mm），现为 {pl['at']!r}", pid, path)
        elif any(k in pl and not _num(pl[k]) for k in ("y", "rot", "gap", "standoff")):
            issue("error", "bad_value", "y / rot / gap / standoff 应为数值", pid, path)
        elif "pos" not in pl and not pl.get("on"):
            issue("error", "bad_value", "需要 pos（落地）或 on（挂载）", pid, path)
        elif pl.get("on") and pl["on"] not in tpl:
            issue("error", "unknown_ref", f"挂载到不存在的设备 {pl['on']}", pid, path)
        elif pl.get("on") and not (pl.get("slot") or (pl.get("port") and pl.get("as"))):
            issue("error", "bad_value", "挂载需要 slot，或 port + as（端口对接）", pid, path)
        else:
            continue
        place.pop(pid)   # 坏的摆放不下发（前端按自动布局兜底），免得非有限坐标让整个 3D 降级
    for pid in place:   # 挂载成环
        seen, n = set(), pid
        while n in place and place[n].get("on") and n not in seen:
            seen.add(n)
            n = place[n]["on"]
        if n == pid and seen:
            issue("error", "mount_cycle", f"挂载关系成环：{' → '.join(seen)}", pid, f"views.3d.place.{pid}")
    for k in list(as_dict(v3.get("pipes"), "views.3d.pipes")):
        if k not in pids:
            issue("warn", "unknown_ref", f"走线覆盖 {k} 不是拓扑里的管路 id", k, f"views.3d.pipes.{k}")
    for i, c in enumerate(as_list(v3.get("cables"), "views.3d.cables")):
        path = f"views.3d.cables[{i}]"
        if not isinstance(c, dict):
            issue("error", "bad_type", "线缆应为对象", path=path)
            continue
        for k in ("from", "to"):
            if c.get(k) is not None and c[k] not in tpl:
                issue("warn", "unknown_ref", f"线缆 {c.get('id')} 的 {k} {c[k]!r} 不是已登记的设备", c.get("id"), path)
        if not all(_vec(v, (3,)) for v in c.get("via") or []):
            issue("error", "bad_value", f"线缆 {c.get('id')} 的 via 应为 [[x, y, z], …]（mm）", c.get("id"), path)
    for i, sh in enumerate(as_list(v3.get("shots"), "views.3d.shots")):
        path = f"views.3d.shots[{i}]"
        if not isinstance(sh, dict):
            issue("error", "bad_type", "分镜应为对象", path=path)
            continue
        for k in ("targets", "show"):
            v = sh.get(k)
            if v is not None and not (isinstance(v, list) and all(x in tpl for x in v)):
                issue("warn", "unknown_ref", f"分镜 {sh.get('id')} 的 {k} 含未登记设备", sh.get("id"), path)
        d = sh.get("dir")
        if d is not None and not (_vec(d, (3,)) and any(abs(x) > 1e-6 for x in d)):
            issue("error", "bad_value", f"分镜 {sh.get('id')} 的 dir 应为非零 [x, y, z]", sh.get("id"), path)
    v2d = as_dict(views.get("2d"), "views.2d")   # 坐标式 2D 工艺图（有环路的站：冷冻 / 冷却水），没有 → 前端自动排布
    for nid, pos in as_dict(v2d.get("nodes"), "views.2d.nodes").items():
        if nid not in tpl:
            issue("warn", "unknown_ref", f"2D 坐标里的 {nid} 不是已登记的设备", nid, f"views.2d.nodes.{nid}")
        elif not _vec(pos, (2, 3)):
            issue("error", "bad_value", f"2D 坐标应为 [x, y] 或 [x, y, 朝向]，现为 {pos!r}", nid, f"views.2d.nodes.{nid}")
    for k, r in as_dict(v2d.get("pipes"), "views.2d.pipes").items():
        if k not in pids:
            issue("warn", "unknown_ref", f"2D 走线 {k} 不是拓扑里的管路 id", k, f"views.2d.pipes.{k}")
        elif not (isinstance(r, list) and all(_vec(v, (2,)) for v in r)):
            issue("error", "bad_value", f"2D 走线应为 [[x, y], …]，现为 {r!r}", k, f"views.2d.pipes.{k}")
    display = as_dict(views.get("display"), "views.display")
    if display.get("kpis") not in (None, "start_stop", "default", "scene"):
        issue("warn", "bad_value", f"display.kpis {display.get('kpis')!r} 不认识（start_stop / default / scene）", path="views.display.kpis")

    keep = {k: v for k, v in raw.items() if k not in ("assets", "bindings", "topology", "views", "schema", "links", "signals")}
    return {**keep, "version": 2, "schema": SCHEMA_V2, "devices": devices, "links": links, "signals": signals,
            "topology": {"pipes": pipes, "power": power, "comm": comm, **({"pipes_mode": "manual"} if topo.get("pipes_mode") == "manual" else {})},
            "scene": {**v3, "place": place}, "display": display, **({"view2d": v2d} if v2d else {}), "issues": issues}


def main(argv: list[str]) -> int:
    rc = 0
    for m in template_issues(load_templates()):
        print(f"templates.yaml: [error] {m}")
        rc = 1
    for f in argv:
        out = compile_site(json.loads(Path(f).read_text(encoding="utf-8")))
        print(f"{f}: {len(out['devices'])} 台设备，{len(out['topology']['pipes'])} 段管路，{len(out['links'])} 条工艺连线")
        for i in out["issues"]:
            print(f"  [{i['level']}] {i['code']}: {i['msg']}")
            rc |= i["level"] == "error"
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
