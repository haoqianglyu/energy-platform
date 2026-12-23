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
编辑器另写两段，合并时不出现在布局里：
  "review": {"bind:图元.测点" | "asset:图元" | "pipe:管道": {"src": "rule" | "ai", "conf", "why", "ref"}}   # 系统猜的、还没核对的；ref 只有绑定有
  "starter": {"template": "air", "params": {…}}                                                            # 上次按模板生成时答的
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
import re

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
    doc = _strip(doc, guessed(content))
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


def hand(overlay) -> dict | None:
    """改动层自带的底图（手画图转来的，编辑器设计 §4.10）：一份 schema 2 文档。没有 / 结构不对 → None（用自动底图）。"""
    b = overlay.get("base") if isinstance(overlay, dict) else None
    return b if isinstance(b, dict) and twin_site.is_v2(b) and isinstance(b.get("assets"), list) else None


def root(base: dict, overlay, found: list | None = None) -> dict:
    """改动层叠在哪份底图上：自带底图的用它，再补上自动底图里有、它没有的台账设备（按设备编码比；自动底图编的储气罐、总管、车间不补）；
    没带的就是自动底图。返回新文档。补进来的设备 id（= 设备编码）被手画的节点占了就不补，记 overlay_orphan。"""
    h = hand(overlay)
    doc = copy.deepcopy(base if h is None else h)
    if h is None:
        return doc
    if not isinstance(doc.get("bindings"), dict):
        doc["bindings"] = {}
    topo = doc.get("topology")
    if isinstance(topo, dict) and isinstance(topo.get("pipes"), list):   # 先按原来的位置补好编号：隐藏设备去掉几根以后再编，后面的会套上别人的走线
        topo["pipes"] = pipe_ids(topo["pipes"])
    nodes = [a for a in doc["assets"] if isinstance(a, dict)]
    ids, devs = {a.get("id") for a in nodes if isinstance(a.get("id"), str)}, {a.get("device") for a in nodes if isinstance(a.get("device"), str)}
    for a in base.get("assets") or []:
        if not a.get("device") or a["device"] in devs:
            continue
        if a["id"] in ids:
            if found is not None:
                found.append({"level": "warn", "code": "overlay_orphan", "path": "base.assets", "msg": "base.assets：有一台新录的设备和图上已有的节点同 id，没有补进来"})
            continue
        doc["assets"].append(copy.deepcopy(a))
        b = (base.get("bindings") or {}).get(a["id"])
        if b:
            doc["bindings"][a["id"]] = copy.deepcopy(b)
    return doc


def _with_parts(doc: dict, hidden: set, T: dict) -> set:
    """手画图里跟着宿主一起隐藏的：一体机的内含件（模板没有自己的 3D 模型）、装在它身上的部件（type: part）。"""
    views = doc.get("views") if isinstance(doc.get("views"), dict) else {}
    v3 = views.get("3d") if isinstance(views.get("3d"), dict) else {}
    place = v3.get("place") if isinstance(v3.get("place"), dict) else {}
    out, more = set(hidden), True
    while more:
        more = False
        for a in doc.get("assets") or []:
            if not isinstance(a, dict) or not isinstance(a.get("id"), str) or a["id"] in out:
                continue
            t, pl = _tpl(T, a), place.get(a["id"])
            if (t and t.get("model") is None and isinstance(a.get("part_of"), str) and a["part_of"] in out) \
                    or (t.get("type") == "part" and isinstance(pl, dict) and isinstance(pl.get("on"), str) and pl["on"] in out):
                out.add(a["id"])
                more = True
    return out


def _forget(doc: dict, hidden: set) -> None:
    """手画图里指向隐藏节点的供电、总线、连线、挂载、线缆、分镜一起拿掉（就地改）。不拿掉编译会报错，整张图退回自动图。"""
    on = lambda v: isinstance(v, str) and v in hidden
    for a in doc.get("assets") or []:
        for k in ("part_of", "select", "status_of"):
            if isinstance(a, dict) and on(a.get(k)):
                del a[k]
    topo = doc.get("topology") if isinstance(doc.get("topology"), dict) else {}
    if isinstance(topo.get("power"), list):
        topo["power"] = [e for e in topo["power"] if not (isinstance(e, dict) and (on(e.get("from")) or on(e.get("to"))))]
    if isinstance(topo.get("comm"), list):
        topo["comm"] = [{**b, "members": [m for m in b["members"] if not on(m)]} if isinstance(b, dict) and isinstance(b.get("members"), list) else b
                        for b in topo["comm"] if not (isinstance(b, dict) and (on(b.get("master")) or on(b.get("via"))))]
    for k in ("links", "signals"):
        if isinstance(doc.get(k), list):
            doc[k] = [x for x in doc[k] if not (isinstance(x, list) and any(on(y) for y in x))]
    v3 = (doc.get("views") or {}).get("3d") if isinstance(doc.get("views"), dict) else None
    if not isinstance(v3, dict):
        return
    if isinstance(v3.get("place"), dict):   # 挂在它身上的：去掉手工摆放，按自动布局落地
        v3["place"] = {k: p for k, p in v3["place"].items() if k not in hidden and not (isinstance(p, dict) and on(p.get("on")))}
    if isinstance(v3.get("cables"), list):
        v3["cables"] = [c for c in v3["cables"] if not (isinstance(c, dict) and (on(c.get("from")) or on(c.get("to"))))]
    if isinstance(v3.get("shots"), list):
        out = []
        for s in v3["shots"]:
            if isinstance(s, dict):
                s = {k: [x for x in v if not on(x)] if k in ("targets", "show") and isinstance(v, list) else v for k, v in s.items()}
                if s.get("targets") == []:   # 这个分镜只拍它
                    continue
            out.append(s)
        v3["shots"] = out


REVIEW_KEY = re.compile(r"bind:[^\s.][^\s]*\.[^\s.]+|(asset|pipe):\S+")
REVIEW_MAX, WHY_MAX, KEY_MAX = 500, 200, 210
EDITOR_ONLY = ("review", "starter")   # 只给编辑器用的两段：出布局时一律去掉


def guessed(doc) -> set[str]:
    """review 里还没核对的绑定：{"图元.测点"}（小写）。整段比，不拆：图元编号、测点 key 里都可能有点；大小写写岔了的也算标了。"""
    rv = doc.get("review") if isinstance(doc, dict) else None
    return {k[5:].strip().casefold() for k in (rv if isinstance(rv, dict) else ()) if isinstance(k, str) and k.startswith("bind:")}


def _unbind(binds: dict, marks: set[str]) -> None:
    for aid in list(binds) if marks else ():
        if isinstance(binds[aid], dict):
            for key in [k for k in binds[aid] if f"{aid}.{k}".strip().casefold() in marks]:
                binds[aid].pop(key)
            if not binds[aid]:
                binds.pop(aid)


def _strip(doc: dict, marks: set[str]) -> dict:
    """整份文档（schema 2 / 旧格式）：没核对的摘掉，编辑器用的两段去掉。改动层合并出来的也过一遍（自带底图里可能带着）。"""
    marks = marks | guessed(doc)
    if isinstance(doc.get("bindings"), dict):
        _unbind(doc["bindings"], marks)
    for d in doc["devices"] if isinstance(doc.get("devices"), list) else ():
        if isinstance(d, dict) and isinstance(d.get("points"), dict):
            d["points"] = {k: v for k, v in d["points"].items() if f"{d.get('id')}.{k}".strip().casefold() not in marks}
    for k in EDITOR_ONLY:
        doc.pop(k, None)
    return doc


def review_issues(overlay: dict) -> list[tuple[str, str]]:
    """review / starter 两段的格式：[(位置, 说明)]。它们只给编辑器用，写坏了不影响出图，但不让坏内容存进草稿。"""
    out, rv, st = [], overlay.get("review"), overlay.get("starter")
    if st is not None and not (isinstance(st, dict) and isinstance(st.get("template"), str) and isinstance(st.get("params", {}), dict)):
        out.append(("starter", "要是 { template, params }"))
    if rv is None:
        return out
    if not isinstance(rv, dict) or len(rv) > REVIEW_MAX:
        return [*out, ("review", f"要是对象，最多 {REVIEW_MAX} 条")]
    for n, (k, r) in enumerate(rv.items(), 1):   # 只写第几条，不写内容（同 apply 的问题项）
        ok = (REVIEW_KEY.fullmatch(k) and len(k) <= KEY_MAX and k.isprintable() and isinstance(r, dict) and r.get("src") in ("rule", "ai") and r.get("conf") in ("high", "mid", "low", "chosen")
              and (r.get("why") is None or (isinstance(r["why"], str) and len(r["why"]) <= WHY_MAX))
              and (isinstance(r.get("ref"), str) and twin_site.POINT_RE.fullmatch(r["ref"]) if k.startswith("bind:") else r.get("ref") is None))
        if not ok:
            out.append((f"review 第 {n} 条", "写法不对：键是 bind:图元.测点 / asset:图元 / pipe:管道，值要有 src、conf，绑定的还要有 ref"))
    return out


def convert(doc: dict, auto: dict) -> dict:
    """手画的整份文档（schema 2，逐项核对过）→ 带底图的改动层，看起来和原来一样。本站有、图上没画的设备写进 assets.hide。
    每根管道都存着走线的图（冷站）把管道和走线抄进改动层：走线是固定坐标，归人管以后挪设备它才跟着走。
    只有一部分管道存了走线、或者写死了工艺连线 links 的不抄：归人管以后每根管道都画、连线按管道重算，图会变样。"""
    ov = {"schema": OVERLAY_SCHEMA, "base": copy.deepcopy(doc)}
    have = {a.get("id") for a in doc["assets"] if isinstance(a, dict) and isinstance(a.get("id"), str)}
    extra = [a["id"] for a in root(auto, ov)["assets"] if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in have]
    if extra:
        ov["assets"] = {"hide": extra}
    v2 = (doc.get("views") or {}).get("2d") if isinstance(doc.get("views"), dict) else None
    pipes = (doc.get("topology") or {}).get("pipes") if isinstance(doc.get("topology"), dict) else None
    rows = pipe_ids(copy.deepcopy(pipes)) if isinstance(pipes, list) else []
    if rows and isinstance(v2, dict) and isinstance(v2.get("pipes"), dict) and "links" not in doc and all(isinstance(p, dict) and v2["pipes"].get(p.get("id")) for p in rows):
        ov["topology"] = {"pipes_mode": "manual", "pipes": rows}
        ov["views"] = {"2d": {"pipes": copy.deepcopy(v2["pipes"])}}
    return ov


def _at(v):
    """坐标 + 朝向，比「挪没挪过」用（同前端 model.js 的 sameAt）：-90 和 270 一样，不写、不是 90 的倍数都算 0。"""
    if not isinstance(v, list):
        return None
    r = v[2] if len(v) > 2 and isinstance(v[2], (int, float)) and not isinstance(v[2], bool) else 0
    return [*v[:2], r % 360 if r % 90 == 0 else 0]


def apply(base: dict, overlay: dict, templates: dict | None = None) -> tuple[dict, list[dict]]:
    """overlay 模式：把改动层合并到底图（schema 2 原文档，未编译）上。返回 (新文档, 问题清单)，不改入参。"""
    T = templates if templates is not None else twin_site.load_templates()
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
    own = hand(ov)   # 自带的手画底图
    if own is None and ov.get("base") is not None:
        note("overlay_bad", "base", "底图不是整份文档，改用自动底图")
    drawn = None if own is None else {a.get("id") for a in own["assets"] if isinstance(a, dict) and isinstance(a.get("id"), str)}
    doc = root(base, ov, issues)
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
    if own is not None and hidden:
        hidden = _with_parts(doc, hidden, T)
        _forget(doc, hidden)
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
    # 还没核对的绑定（review）一律当没绑：客户那边按「没接数据」画，不把猜的数给客户看。编辑器把猜的测点只写在 review 的 ref 里，
    # 这里再挡一道：只要打着标记，不管绑定写在改动层、自带底图还是自动底图里，都不生效
    _unbind(binds, guessed(ov) | guessed(own))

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
        if own is not None:
            doc.pop("links", None)   # 文件里写死的工艺连线：管道归人管以后按管道算
            v3p = ((doc.get("views") or {}).get("3d") or {}).get("pipes") if isinstance((doc.get("views") or {}).get("3d"), dict) else None
            if isinstance(v3p, dict):   # 3D 走线：管道没了、两头换了的不带
                was = {p["id"]: (p.get("from"), p.get("to")) for p in pipe_ids((own.get("topology") or {}).get("pipes") or []) if isinstance(p, dict) and isinstance(p.get("id"), str)}
                now = {p["id"]: (p.get("from"), p.get("to")) for p in pipes}
                doc["views"]["3d"]["pipes"] = {k: v for k, v in v3p.items() if k not in was or was[k] == now.get(k)}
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
    pinned, drew = {}, bool(b2d.get("nodes"))   # drew：底图自己带坐标
    for n, (k, pos) in enumerate(section(ov2, "nodes", dict, "views.2d.nodes").items(), 1):
        if k in ids and _pos(pos):
            pinned[k] = pos
        elif k not in hidden:
            note("overlay_orphan", "views.2d.nodes", f"第 {n} 项的节点图上没有（或坐标不对），已忽略")
    v2d = {k: v for k, v in b2d.items() if k != "nodes"}
    for k in ("size", "pipes", "labels", "notes", "areas"):
        if k in ov2:
            v2d[k] = ov2[k]
    if own is not None and ot.get("pipes_mode") == "manual" and "pipes" not in ov2:   # 归人管的手画图：走线只认改动层的（底图那份是没挪过的坐标，设备挪了就对不上）
        v2d.pop("pipes", None)
    if off and isinstance(v2d.get("pipes"), dict):
        v2d["pipes"] = {k: v for k, v in v2d["pipes"].items() if k not in off}
    if own is not None and isinstance(v2d.get("bars"), dict):
        v2d["bars"] = {k: v for k, v in v2d["bars"].items() if k in ids}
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
        if drawn is None:
            nodes = _place(flat, base_nodes, pinned)
        else:   # 手画的坐标原样用，不避让；只有后来补进来的、人加的排到「未摆放」行（手画图里本来就没坐标的照旧不画）
            nodes = _place([k for k in flat if k in pinned or k in base_nodes or k not in drawn or not drew], {}, {**{k: v for k, v in base_nodes.items() if _pos(v)}, **pinned})
        if own is not None and ot.get("pipes_mode") != "manual" and "pipes" not in ov2 and isinstance(v2d.get("pipes"), dict):
            # 管道没归人管的手画图：存着的走线是固定坐标，一头的设备挪了就对不上，这根退回自动走线（接长母管的自动走不了，留着）
            at = lambda k: _at(nodes.get(k)) == _at(base_nodes.get(k))
            # 底图的管道 + 图上现在的（隐藏一台以后自动接通的「a+b」也在里面）
            for p in pipe_ids((own.get("topology") or {}).get("pipes") or []) + list(topo.get("pipes") or []):
                ks = [_node(e) for e in (p.get("from"), p.get("to")) if isinstance(e, str)] if isinstance(p, dict) else []
                if any(k in pinned and not at(k) for k in ks) and not any(k in (v2d.get("bars") or {}) for k in ks):
                    v2d["pipes"] = {i: r for i, r in v2d["pipes"].items() if i != p.get("id")}
        if nodes:   # 节点全改成只在 3D 里画（view: "3d"）时没有可摆的：不留空 nodes（PR-3 Codex 第 2 轮建议 1，以前 max() 空序列抛错）
            v2d["nodes"] = nodes
            w, hh = v2d["size"] if _pos(v2d.get("size")) and len(v2d["size"]) == 2 else (1400, 640)
            far = [p for k, p in nodes.items() if drawn is None or base_nodes.get(k) != p] or [[0, 0]]   # 手画的图幅原样用，挪动过的、后加的放不下才撑大
            v2d["size"] = [max(w, max(p[0] for p in far) + X0), max(hh, max(p[1] for p in far) + Y0)]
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
            old = v3d["place"] if own is not None and isinstance(v3d.get("place"), dict) else {}   # 手画的摆放留着，改动层只盖它写了的那几台
            v3d["place"] = {k: v for k, v in place.items()
                            if k in ids and not (isinstance(v, dict) and v.get("on") is not None and v["on"] not in ids)}
            lost = len([k for k, v in place.items() if k not in hidden and not (isinstance(v, dict) and v.get("on") in hidden)]) \
                - len(v3d["place"])   # 挂在隐藏节点上的也不报：恢复后原样回来
            if lost:
                note("overlay_orphan", "views.3d.place", f"{lost} 项的节点图上没有，已忽略")
            v3d["place"] = {**old, **v3d["place"]}
        else:
            note("overlay_bad", "views.3d.place", "类型不对，整段忽略")

    doc.update(assets=assets, bindings=binds, topology=topo)
    if views:
        doc["views"] = views
    else:
        doc.pop("views", None)
    doc.pop("generated", None)   # 人发布过的图不再是「自动生成」
    if own is None:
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
