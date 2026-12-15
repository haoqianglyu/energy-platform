"""孪生图版本（组态孪生图计划 §4.1–4.5、PR-3）：读某站已发布的版本，把改动层合并到自动底图上。

表见 deploy/db/init/99zn-twin-layout.sql：twin_layout_version（不可变版本）+ twin_layout（每站当前发布版本 + 一份草稿）。
本模块只读、不写（写接口在 newco/api_admin_twin.py，PR-4）。读的优先级（§4.4，Q3）：数据库已发布 > 仓库文件 > config-local > 自动底图，由
api._twin_layout 串起来；这里提供：

- published(conn, station_id, tenant_id)：本站当前发布的版本 → {"id", "mode", "content"}，没有 → None。
- apply(底图, 改动层) → (schema 2 文档, 问题清单)：overlay 模式的合并，纯函数，不改入参。
- build(版本, 底图函数, fix)：overlay → apply 到底图；full → 整份文档；之后逐项核对（fix）+ 编译，有 error 抛 LayoutError。

改动层格式 newco.twin.overlay/1（§4.1）：
  {"schema": "newco.twin.overlay/1", "title": …,
   "assets": {"hide": [id…], "patch": {id: {字段: 值 | null}}, "add": [资产…]},
   "bindings": {id: {测点: "设备:key" | {point…} | null}},      # null = 解除自动绑定
   "topology": {"pipes_mode": "auto" | "manual", "pipes": [...]},  # manual：管道整体由这里给
   "views": {"2d": {"size", "nodes": {id: [x, y(, 朝向)]}, "pipes", "labels", "notes", "areas",
                     "bars": {id: [[x1, y1], [x2, y2]]}}, "3d": {"place": {…}}}}
合并顺序：底图 → hide → patch → add → bindings → pipes → views。指向底图里已经没有的 id 的项忽略，记 overlay_orphan；
类型不对的段整段忽略，记 overlay_bad。问题项只写位置（如 assets.hide[2]、views.2d.nodes 第 3 项），不写 id / 名称。
隐藏（编辑器设计 §9 问题 B = A、§3.6）：指向隐藏节点的 patch / bindings / 坐标 / 3D 摆放静默忽略（不报 orphan），恢复后原样回来；
管道是自动的时候，隐藏的节点恰好一进一出、介质相同，前一台直接连到后一台（_bridge），其余连着隐藏节点的管道照旧去掉；
管道归人管（manual）时不自动接：连着隐藏节点的管道留在改动层里、先不画（不报），恢复后原样回来。

2D 坐标（PR-1 评审建议 1）：改动层只存人摆过的节点；没摆过的跟着底图走。底图网格坐标会随设备增删变（删掉同排中间一台，
后面的整体左移），所以合并时没摆过的节点如果和已摆的节点重叠，就沿同一行往右挪到空位；底图没给坐标的节点（空压站底图
不给坐标、或改动层 add 的节点）放在最下面一行（「未摆放」区）。底图和改动层都没有坐标时不给（空压站仍走前端自动排布）。
"""
from __future__ import annotations

import copy
import logging

from . import twin, twin_site

OVERLAY_SCHEMA = "newco.twin.overlay/1"
MODES = ("overlay", "full")
# 2D 摆放：两个节点中心点横向差 < NODE_W 且纵向差 < NODE_H 算重叠（底图网格间距 twin_auto.DX = 260、DY = 190）
NODE_W, NODE_H = 200, 150
STEP_X, STEP_Y, X0, Y0 = 260, 190, 160, 110
FIXED = ("id", "device")   # patch 改不了 id 和设备关联（设备关联只来自设备清单，免得改动层把别站设备挂上来）

log = logging.getLogger("twin")


def published(conn, station_id: int, tenant_id: str) -> dict | None:
    """本站当前发布的版本。版本行必须属于本站（库里有复合外键，这里再按站 + 租户过滤一次）。"""
    row = conn.execute(
        "SELECT v.id, v.mode, v.content FROM twin_layout t JOIN twin_layout_version v "
        "ON v.id = t.published_id AND v.station_id = t.station_id AND v.tenant_id = t.tenant_id "
        "WHERE t.station_id = %s AND t.tenant_id = %s", (station_id, tenant_id)).fetchone()
    if not row or row[0] is None or len(row) < 3:
        return None
    return {"id": row[0], "mode": row[1], "content": row[2]}


def build(version: dict, base, fix, found: list | None = None) -> dict:
    """版本 → 编译后的布局（同 twin.load_layout 的返回）。base()：现算自动底图（只在 overlay 模式调用）；fix：逐项核对。
    内容结构不对抛 ValueError / LayoutError（api 按「布局不可用」退回自动图）。found：给了就把合并的问题清单追加进去（管理接口用）。"""
    content = version.get("content")
    if not isinstance(content, dict):
        raise ValueError("已发布的布局不是 JSON 对象")
    if version.get("mode") == "overlay":
        doc, issues = apply(base(), content)
        if found is not None:
            found.extend(issues)
        if issues:
            log.warning("twin overlay v%s: %s", version.get("id"), [i["msg"] for i in issues[:5]])
    elif version.get("mode") == "full":
        doc = copy.deepcopy(content)
    else:
        raise ValueError(f"已发布的布局 mode 不认识：{version.get('mode')!r}")
    # hidden_ends 只认 apply 刚算出来的：整份（导入 / 手写）里带的一律丢掉，免得一个口永远不报 open_port
    topo = doc.get("topology")
    quiet = topo.pop("hidden_ends", None) if isinstance(topo, dict) else None
    doc = fix(doc)
    if twin_site.is_site_config(doc):
        doc = twin_site.compile_site(doc, quiet_ends=quiet if version.get("mode") == "overlay" and isinstance(quiet, list) else ())
        errs = [i for i in doc["issues"] if i["level"] == "error"]
        if errs:
            for i in errs[:5]:
                log.warning("twin published v%s: %s %s", version.get("id"), i.get("code"), i.get("path"))   # 只记位置，不记编码
            raise twin.LayoutError(f"已发布的布局有 {len(errs)} 处错误，已改用自动布局", errs)
    return doc


def pipe_ids(pipes: list) -> list:
    """手画的管道没写 id 的，按原来的位置补 p1、p2…；和别的管道写明的 id 撞了就在后面加「_」（编辑器 model.js withIds 同一规则）。"""
    taken, out = {p["id"] for p in pipes if isinstance(p, dict) and isinstance(p.get("id"), str)}, []
    for i, p in enumerate(pipes):
        if isinstance(p, dict) and not isinstance(p.get("id"), (dict, list)) and not p.get("id"):
            k = f"p{i + 1}"
            while k in taken:
                k += "_"
            taken.add(k)
            p = {**p, "id": k}
        out.append(p)
    return out


def apply(base: dict, overlay: dict, templates: dict | None = None) -> tuple[dict, list[dict]]:
    """overlay 模式：把改动层合并到底图（schema 2 原文档，未编译）上。返回 (新文档, 问题清单)，不改入参。"""
    T = templates if templates is not None else twin_site.load_templates()
    doc = copy.deepcopy(base)
    ov = copy.deepcopy(overlay) if isinstance(overlay, dict) else {}
    issues: list[dict] = []

    def note(code, path, msg):
        issues.append({"level": "warn", "code": code, "path": path, "msg": f"{path}：{msg}"})

    def section(d, key, typ, path):
        v = d.get(key) if isinstance(d, dict) else None
        if v is None:
            return typ()
        if not isinstance(v, typ):
            note("overlay_bad", path, "类型不对，整段忽略")
            return typ()
        return v

    if ov.get("schema") != OVERLAY_SCHEMA:
        note("overlay_bad", "schema", f"改动层版本不认识（只认 {OVERLAY_SCHEMA}），按空改动层处理")
        ov = {}
    assets = [a for a in doc.get("assets") or [] if isinstance(a, dict)]
    binds = doc.get("bindings") if isinstance(doc.get("bindings"), dict) else {}
    topo = doc.get("topology") if isinstance(doc.get("topology"), dict) else {}
    oa = section(ov, "assets", dict, "assets")

    # ---- hide ----
    ids = {a.get("id") for a in assets}
    hidden = set()
    for i, h in enumerate(section(oa, "hide", list, "assets.hide")):
        if isinstance(h, str) and h in ids:
            hidden.add(h)
        else:
            note("overlay_orphan", f"assets.hide[{i}]", "底图里没有这个节点，已忽略")
    assets = [a for a in assets if a.get("id") not in hidden]
    ids -= hidden
    for h in hidden:
        binds.pop(h, None)

    # ---- patch ----
    byid = {a.get("id"): a for a in assets}
    for n, (k, p) in enumerate(section(oa, "patch", dict, "assets.patch").items(), 1):
        if k in hidden:   # 指向隐藏节点的项不报（§3.6）：隐藏时编辑器不用拿掉，恢复后名字原样回来
            continue
        if k not in byid or not isinstance(p, dict):
            note("overlay_orphan", "assets.patch", f"第 {n} 项指向的节点底图里没有（或不是对象），已忽略")
            continue
        for f, v in p.items():
            if f in FIXED:
                continue
            if v is None:
                byid[k].pop(f, None)
            else:
                byid[k][f] = v

    # ---- add ----
    for i, a in enumerate(section(oa, "add", list, "assets.add")):
        if not isinstance(a, dict) or not isinstance(a.get("id"), str) or a["id"] in ids or a["id"] in hidden:
            note("overlay_orphan", f"assets.add[{i}]", "没有 id 或和底图节点同 id，已忽略")
            continue
        a = {k: v for k, v in a.items() if k != "device"}   # 人加的节点没有设备行（§4.1）
        assets.append(a)
        ids.add(a["id"])

    # ---- bindings ----
    for n, (k, b) in enumerate(section(ov, "bindings", dict, "bindings").items(), 1):
        if k in hidden:
            continue
        if k not in ids or not isinstance(b, dict):
            note("overlay_orphan", "bindings", f"第 {n} 项指向的节点图上没有（或不是对象），已忽略")
            continue
        cur = binds.setdefault(k, {})
        for key, ref in b.items():
            if ref is None:
                cur.pop(key, None)
            else:
                cur[key] = ref
        if not cur:
            binds.pop(k)

    # 底图变了（设备没了、型号换了模板）以后，改动层里嵌套的引用也逐项忽略，不让 compile_site 报 error 整份退回（§4.3）
    tpl = {a["id"]: _tpl(T, a) for a in assets if isinstance(a.get("id"), str)}

    def port_ok(e, any_port: bool = False) -> bool:   # any_port：不管底图把接口收窄成什么样，只看模板（手画的管道用）
        if not isinstance(e, str) or ":" not in e:
            return False
        aid, port = e.split(":", 1)
        own = next((a.get("ports") for a in assets if a.get("id") == aid), None)
        return aid in tpl and port in (tpl[aid].get("ports") or []) and (any_port or not isinstance(own, list) or port in own)

    def ends_ok(p, any_port: bool = False) -> bool:
        return isinstance(p, dict) and port_ok(p.get("from"), any_port) and port_ok(p.get("to"), any_port)

    for k, b in list(binds.items()):   # 绑定的 key 不在（patch 后的）模板里
        if tpl.get(k) and isinstance(b, dict) and not tpl[k].get("extra_points"):
            bad = [key for key in b if key not in (tpl[k].get("points") or {})]
            for key in bad:
                del b[key]
            if bad:
                note("overlay_orphan", "bindings", f"{len(bad)} 条绑定的测点不在节点模板里，已忽略")
            if not b:
                del binds[k]

    # ---- pipes ----
    ot, off = section(ov, "topology", dict, "topology"), set()
    if ot.get("pipes_mode") == "manual":
        # 接口按模板算：自动底图按设备台数收窄储气罐的进口，清单里少一台靠前的空压机，后面几台的管道不能跟着断
        pipes, cut, taken = [], set(), set()
        # 没写 id 的（手写导入的）先按原来的位置补 p1、p2…：去掉断管以后再补，编号会往前串，和别的管道撞或者走线指错
        rows = list(enumerate(pipe_ids(section(ot, "pipes", list, "topology.pipes"))))
        for i, p in reversed(rows):   # 倒着数：同一个接口被两根管占着时留后画的（设备从清单删掉、口接了别的管，之后设备又回来）
            if isinstance(p, dict) and isinstance(p["id"], (dict, list)):
                note("overlay_orphan", f"topology.pipes[{i}]", "id 不是文字，已忽略")
            elif ends_ok(p, True):
                if {p["from"], p["to"]} & taken:
                    note("overlay_orphan", f"topology.pipes[{i}]", "接口已经被后画的管道占用，已忽略")
                    continue
                taken |= {p["from"], p["to"]}
                pipes.insert(0, p)
            elif isinstance(p, dict) and _touches(p, hidden):   # 另一头是隐藏的节点：不报；空出来的接口也不报 open_port（同 auto）
                cut |= {e for e in (p.get("from"), p.get("to")) if port_ok(e, True)}
            else:
                note("overlay_orphan", f"topology.pipes[{i}]", "一端的节点或接口图上没有，已忽略")
                if isinstance(p, dict) and any(isinstance(e, str) and _node(e) not in ids for e in (p.get("from"), p.get("to"))):
                    cut |= {e for e in (p.get("from"), p.get("to")) if port_ok(e, True)}   # 设备从清单里删了：上面已经说了这根管，空出来的接口不再报一遍
        for a in assets:   # 用到了收窄掉的口：补回这台的 ports，compile_site 才认
            use = {e.split(":", 1)[1] for e in taken if e.split(":", 1)[0] == a.get("id")}
            if isinstance(a.get("ports"), list) and any(x not in a["ports"] for x in use):
                a["ports"] = [x for x in tpl[a["id"]]["ports"] if x in a["ports"] or x in use]
        # 没画出来的管道，手工走线也先不带（不然编译报「走线不是拓扑里的管路」）；改动层里留着，恢复后原样回来
        off = {p["id"] for _, p in rows if isinstance(p, dict) and isinstance(p.get("id"), str)} - {p.get("id") for p in pipes}
        topo["pipes"], topo["pipes_mode"] = pipes, "manual"   # 编译后带给前端：手画的图按接口走线（web/src/twin/ports.js routes2D）
        cut -= {e for p in pipes for e in (p["from"], p["to"])}
        if cut:
            topo["hidden_ends"] = sorted(cut)
    elif isinstance(topo.get("pipes"), list):   # auto：底图的管道，去掉连着隐藏节点的；patch 换了模板后接口没了的也去掉
        # 问题 B = A：隐藏的节点恰好一进一出、介质相同 → 前一台直接连到后一台（_bridge）；其余连着隐藏节点的照旧去掉。
        # 走线：两根旧管道都有走线时新管道用两段首尾相接的走线（冷站这类坐标式图只画有走线的管道），否则不带；旧 id 的走线都拿掉
        routes = []
        for v, key, join in ((ov.get("views"), "2d", _join2d), (doc.get("views"), "2d", _join2d), (doc.get("views"), "3d", _join3d)):
            vv = v.get(key) if isinstance(v, dict) else None
            if isinstance(vv, dict) and isinstance(vv.get("pipes"), dict):
                routes.append((vv["pipes"], join))
        cut = {e for p in topo["pipes"] if _touches(p, hidden) for e in (p.get("from"), p.get("to")) if isinstance(e, str) and _node(e) not in hidden}
        gone = {p.get("id") for p in topo["pipes"] if _touches(p, hidden)}
        pipes = [p for p in _bridge(topo["pipes"], hidden, routes) if not _touches(p, hidden)]
        for r, _ in routes:
            for k in gone & set(r):
                del r[k]
        topo["pipes"] = [p for p in pipes if ends_ok(p)]
        if len(topo["pipes"]) < len(pipes):
            note("overlay_orphan", "topology.pipes", f"{len(pipes) - len(topo['pipes'])} 根自动管道的接口在改过的模板里没有，已去掉")
        # 人有意隐藏了一台：原来连着它、现在空出来的接口（比如隐藏了空压机，储气罐的进气口）不报 open_port（build 交给 compile_site 的 quiet_ends）。
        # 最后再算：之后接上了的（自动接通隐藏设备两头时）不算
        cut -= {e for p in topo["pipes"] if isinstance(p, dict) for e in (p.get("from"), p.get("to"))}
        if cut:
            topo["hidden_ends"] = sorted(cut)

    # ---- views ----
    ov2 = section(section(ov, "views", dict, "views"), "2d", dict, "views.2d")
    ov3 = section(section(ov, "views", dict, "views"), "3d", dict, "views.3d")
    views = doc.get("views") if isinstance(doc.get("views"), dict) else {}
    b2d = views.get("2d") if isinstance(views.get("2d"), dict) else {}
    base_nodes = {k: v for k, v in (b2d.get("nodes") or {}).items() if k in ids}
    pinned = {}
    for n, (k, pos) in enumerate(section(ov2, "nodes", dict, "views.2d.nodes").items(), 1):
        if k in ids and _pos(pos):
            pinned[k] = pos
        elif k not in hidden:
            note("overlay_orphan", "views.2d.nodes", f"第 {n} 项的节点图上没有（或坐标不对），已忽略")
    v2d = {k: v for k, v in b2d.items() if k != "nodes"}
    for k in ("size", "pipes", "labels", "notes", "areas"):
        if k in ov2:
            v2d[k] = ov2[k]
    if off and isinstance(v2d.get("pipes"), dict):
        v2d["pipes"] = {k: v for k, v in v2d["pipes"].items() if k not in off}
    if isinstance(v2d.get("labels"), dict):
        v2d["labels"] = {k: v for k, v in v2d["labels"].items() if k in ids}
    if isinstance(ov2.get("bars"), dict):   # 长母管（编辑器设计 4.3 / 4.6）：{节点 id: [[x1, y1], [x2, y2]]}，整段替换底图的；
        bars = {}                            # 指向图上没有的节点 / 坐标不对的逐项忽略；整段类型不对记 overlay_bad，底图的保留
        for n, (k, seg) in enumerate(ov2["bars"].items(), 1):
            if k in ids and isinstance(seg, list) and len(seg) == 2 and all(_pos(p) and len(p) == 2 for p in seg):
                bars[k] = seg
            elif k not in hidden:            # 指向隐藏节点的静默忽略，恢复后原样回来（和 nodes 一样）
                note("overlay_orphan", "views.2d.bars", f"第 {n} 项的节点图上没有（或两端坐标不对），已忽略")
        if bars or not ov2["bars"]:   # 显式给 {} = 清空底图的母管
            v2d["bars"] = bars
            if not bars:
                v2d.pop("bars", None)
        elif "bars" in v2d:           # 有项但全部无效：保留底图的，免得一个写错 id 的改动层清掉整站母管（F0 Opus 第 1 轮建议 1）
            note("overlay_orphan", "views.2d.bars", "母管条全部无效，保留底图的母管")
    elif "bars" in ov2:
        note("overlay_bad", "views.2d.bars", "类型不对，整段忽略")
    if pinned or base_nodes:   # 底图带坐标（冷站等）时，人加的节点也要有坐标（否则坐标式渲染器画不出来）：一样走 _place
        flat = [a["id"] for a in assets if a.get("view") != "3d" and _tpl(T, a).get("type") != "part"]
        nodes = _place(flat, base_nodes, pinned)
        if nodes:   # 节点全改成只在 3D 里画（view: "3d"）时没有可摆的：不留空 nodes（PR-3 Codex 第 2 轮建议 1，以前 max() 空序列抛错）
            v2d["nodes"] = nodes
            w, h = v2d["size"] if _pos(v2d.get("size")) and len(v2d["size"]) == 2 else (1400, 640)
            v2d["size"] = [max(w, max(p[0] for p in nodes.values()) + X0), max(h, max(p[1] for p in nodes.values()) + Y0)]
    if v2d:
        views["2d"] = v2d
    else:
        views.pop("2d", None)
    place = ov3.get("place")
    if place is not None:
        if isinstance(place, dict):
            if not isinstance(views.get("3d"), dict):
                views["3d"] = {}
            v3d = views["3d"]
            v3d["place"] = {k: v for k, v in place.items()
                            if k in ids and not (isinstance(v, dict) and v.get("on") is not None and v["on"] not in ids)}
            lost = len([k for k, v in place.items() if k not in hidden and not (isinstance(v, dict) and v.get("on") in hidden)]) \
                - len(v3d["place"])   # 挂在隐藏节点上的也不报：恢复后原样回来
            if lost:
                note("overlay_orphan", "views.3d.place", f"{lost} 项的节点图上没有，已忽略")
        else:
            note("overlay_bad", "views.3d.place", "类型不对，整段忽略")

    doc.update(assets=assets, bindings=binds, topology=topo)
    if views:
        doc["views"] = views
    else:
        doc.pop("views", None)
    doc.pop("generated", None)   # 人发布过的图不再是「自动生成」
    doc["note"] = "自动底图 + 已发布的改动层（newco/twin_store.py）"
    if isinstance(ov.get("title"), str):
        doc["title"] = ov["title"]
    return doc, issues


def _node(e) -> str | None:
    return e.split(":", 1)[0] if isinstance(e, str) else None


def _touches(p, hidden: set) -> bool:
    return isinstance(p, dict) and (_node(p.get("from")) in hidden or _node(p.get("to")) in hidden)


def _bridge(pipes: list, hidden: set, routes: list = ()) -> list:
    """隐藏节点恰好一进一出（只连这两根管、介质相同、前后不是同一台）→ 两根换成一根：前一台的出口 → 后一台的进口。
    新管道 id = 被换掉的管道 id 用「+」连起来（相邻两台都隐藏时三根并一根），和处理顺序无关；只带 id / from / to / medium，
    kind 两根相同时保留，其它字段不带。其余情况（分支、多进多出、介质不同）不动，由调用方照旧去掉。
    routes：[(走线表, 拼接函数)]，两根都有走线时按流向拼成新管道的走线；两根的旧走线都拿掉（就地改）。"""
    out = list(pipes)
    for h in sorted(hidden):
        near = [p for p in out if _touches(p, {h})]
        ins = [p for p in near if _node(p.get("to")) == h and _node(p.get("from")) != h]
        outs = [p for p in near if _node(p.get("from")) == h and _node(p.get("to")) != h]
        if len(near) != 2 or len(ins) != 1 or len(outs) != 1:
            continue
        a, b = ins[0], outs[0]
        if a.get("medium") != b.get("medium") or _node(a.get("from")) == _node(b.get("to")):
            continue
        p = {"id": f"{a.get('id')}+{b.get('id')}", "from": a.get("from"), "to": b.get("to")}
        if a.get("medium") is not None:
            p["medium"] = a["medium"]
        if a.get("kind") is not None and a.get("kind") == b.get("kind"):
            p["kind"] = a["kind"]
        for r, join in routes:
            ra, rb = r.pop(a.get("id"), None), r.pop(b.get("id"), None)
            j = join(ra, rb) if ra is not None and rb is not None else None
            if j is not None:
                r[p["id"]] = j
        out = [p if x is a else x for x in out if x is not b]
    return out


def _join2d(a, b):
    """2D 走线 [[x, y], …] 首尾相接（a 的终点接 b 的起点），去掉重复点和同一直线上同向的中间点。格式不对 → None。"""
    if not (isinstance(a, list) and isinstance(b, list) and a and b and all(_pos(q) and len(q) == 2 for q in a + b)):
        return None
    pts = []
    for q in a + b:
        if pts and list(q) == pts[-1]:
            continue
        while len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[-2], pts[-1]
            if not ((x1 - x0) * (q[1] - y1) == (y1 - y0) * (q[0] - x1) and (x1 - x0) * (q[0] - x1) + (y1 - y0) * (q[1] - y1) > 0):
                break
            pts.pop()
        pts.append(list(q))
    return pts if len(pts) >= 2 else None


def _join3d(a, b):
    """3D 走线覆盖 {via: [[x, y, z], …], y, lead, od…}：via 两段都有就接起来；其它键两根一样才留。什么都不剩 → None。"""
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return None
    j = {k: v for k, v in a.items() if k != "via" and b.get(k) == v}
    if isinstance(a.get("via"), list) and isinstance(b.get("via"), list):
        j["via"] = a["via"] + b["via"]
    return j or None


def _tpl(T: dict, a: dict) -> dict:
    t = a.get("template")
    return (T.get(t) if isinstance(t, str) else None) or {}


def _pos(v) -> bool:
    return isinstance(v, list) and len(v) in (2, 3) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)


def _place(order: list[str], base: dict, pinned: dict) -> dict:
    """人摆过的节点（pinned）原样；其余用底图坐标，和已占的位置重叠就沿同一行往右挪；底图没坐标的放到最下面一行。"""
    out = {k: list(v) for k, v in pinned.items()}

    def free(x, y):
        while any(abs(x - p[0]) < NODE_W and abs(y - p[1]) < NODE_H for p in out.values()):
            x += STEP_X
        return x

    later = []
    for k in order:
        if k in out:
            continue
        if k not in base or not _pos(base[k]):
            later.append(k)
            continue
        x, y, *rest = base[k]
        out[k] = [free(x, y), y, *rest]
    if later:   # 「未摆放」区：所有节点下面另起一行
        y = max((p[1] for p in out.values()), default=Y0 - STEP_Y) + STEP_Y
        x = X0
        for k in later:
            x = free(x, y)
            out[k] = [x, y]
    return out
