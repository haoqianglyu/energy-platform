"""数字孪生：布局（静态）+ 实时状态（动态）的数据契约和状态映射。纯函数，api.py 负责取数。

口径（twin/fable-review-v1.md 第 2–4 条）：
- 每个量带 kind：measured（实测，有测点）/ estimated（估算，由实测推算，例如按标定 FAD 的产气量）/
  illustrative（示意，由状态推断，例如支路通断、风扇转动），以及 quality、单位。
- 定频螺杆机：运行加载 / 运行卸载 / 停机 / 离线（数据超时）/ UNKNOWN；变频机：运行（按功率比例显示负载）/ 停机；
  启停机（实验台）：运行 / 停机。卸载时主机转速不变、该机支路无气流。故障只在有故障信号时显示（一期没有）。
- 储气罐按压力带着色：低于下限 LOW（红）、带内 NORMAL、超上限 HIGH（警示）；另给加载 / 卸载两条设定线。
- 无测点设备（冷干机、过滤器、联控柜）state = NO_POINT，静态显示。
"""
from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path

import yaml

from . import cfglocal, twin_site

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "twin"
LAYOUT_VERSION = 1

# 状态判定阈值只有一处：config/diag.yaml:state。孪生实时状态、/api/overview、诊断（加载率 / 加卸载次数 / 卸载电量）、
# 告警（加卸载频繁）和侧栏曲线的加载 / 卸载着色都用这一套，保证三处数字一致（fable-review-impl-v1 第 1 条）。
_STATE = yaml.safe_load((CONFIG_DIR.parent / "diag.yaml").read_text(encoding="utf-8"))["state"]
LOAD_RATIO, STOP_RATIO = float(_STATE["load_ratio"]), float(_STATE["stop_ratio"])
STALE_S = 15          # 最新有效数据超过 15 s → 离线（数据超时）
DROP_WARN_MPA = 0.05  # 处理段压降（罐压 − 总管压力）超过它 → 提示滤芯可能堵塞

STATE_LABEL = {
    "LOAD": "运行加载", "UNLOAD": "运行卸载", "RUN": "运行", "STOP": "停机", "OFFLINE": "离线",
    "UNKNOWN": "UNKNOWN", "FAULT": "故障", "NO_POINT": "无测点",
    "NORMAL": "压力正常", "LOW": "低于下限", "HIGH": "超上限", "MEASURED": "实测", "NONE": "",
}
DRIVES = {"fixed": "定频", "vsd": "变频", "start_stop": "启停式"}
TYPES = {"compressor", "tank", "filter", "dryer", "joint", "header", "workshop", "controller", "sensor",
         # 11-12 实验台：调压过滤器、放气球阀、配电箱、采集模块、网关、LoRa 网关、插座、货架
         "regulator", "vent", "panel", "module", "gateway", "lora_gw", "plug", "shelf",
         # 11-13 schema 2：只在 3D 里出现的无数据部件（导轨器件、端子、交换机、插线板、货架…）
         "part",
         # 11-12 冷站：冷水机组、水泵、冷却塔（有运行 / 故障信号）；分集水器、末端负荷区域（读数节点）
         "chiller", "pump", "tower", "water_header", "zone"}
EQUIP_TYPES = {"chiller", "pump", "tower"}
FLOW_UNIT = re.compile(r"N?(m³|m3|L|l)/(h|min|s)")   # 流量单位（换一种写法只差倍数的那些）
NO_POINT_TYPES = {"filter", "dryer", "controller", "regulator", "vent", "shelf", "part", "joint"}
SEV_RANK = {"critical": 3, "warning": 2, "info": 1}


def _r(v, dp=3):
    return None if v is None else round(float(v), dp)


# ---------------------------------------------------------------- 布局
_SAFE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class LayoutError(ValueError):
    """手写站点配置校验不通过（issues 里有 error）。"""

    def __init__(self, msg: str, issues: list[dict]):
        super().__init__(msg)
        self.issues = issues


def load_layout(code: str, tenant: str | None = None, config_dir: Path = CONFIG_DIR, *,
                fix: Callable[[dict], dict] | None = None, where: list | None = None, raw_only: bool = False) -> dict | None:
    """按「租户 + 站码」找手写布局：先 config/twin/{tenant}/{code}.json，再 config/twin/{code}.json（文件里的
    "tenant" 必须等于该租户）。站码只在租户内唯一，另一租户的同名站不会套用这份布局（codex-review-v1 第 6 条）。
    仓库里都没有时再找主机叠加目录 config-local/twin/{tenant}/{code}.json（newco/cfglocal.py，只补不盖）。
    没有返回 None（api 会按设备清单生成一份默认布局）。tenant=None 只给测试用。
    fix：编译前作用在原始文档上（两种格式都过），api 传逐项核对 reconcile（组态孪生图计划 §4.3）。
    where：给了就追加用的是哪一处（"repo" 仓库 / "local" 主机叠加目录，孪生图管理接口的状态条用）；文件有 error 时也追加。
    raw_only：只要文件原文，不核对、不编译（转成可编辑的图用）。"""
    if not _SAFE.fullmatch(code or "") or (tenant is not None and not _SAFE.fullmatch(tenant)):
        return None
    local = cfglocal.twin_file(tenant, code)
    for f in ([config_dir / tenant / f"{code}.json"] if tenant else []) + [config_dir / f"{code}.json"] + ([local] if local else []):
        if not f.is_file():
            continue
        fixed = False
        if f is local:   # 主机上的文件：读不了 / 不是对象 / 过不了 resolve_layout 的结构校验 → 记日志、当没有（用自动布局）
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("不是 JSON 对象")
                if raw.get("station") not in (None, code):   # 拷错文件时好查（仓库文件照旧静默跳过）
                    cfglocal.warn_limited(("twin-station", tenant, code), "config-local twin %s/%s 忽略：文件里 station=%r",
                                          tenant, code, raw.get("station"))
                    continue
                if fix is not None:   # 先逐项核对再做结构校验：一端没了的连线只删这一根，不让整份文件被忽略（同仓库文件）
                    raw, fixed = fix(raw), True
                chk = twin_site.compile_site(raw) if twin_site.is_site_config(raw) else raw
                if not any(i["level"] == "error" for i in chk.get("issues") or []):   # 有 error 的照仓库文件处理（下面抛 LayoutError）
                    resolve_layout(chk, [], {})
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                cfglocal.warn_limited(("twin", tenant, code), "config-local twin %s/%s 忽略：%s", tenant, code, e)
                continue
        else:
            raw = json.loads(f.read_text(encoding="utf-8"))
        if tenant is not None and f.parent == config_dir and raw.get("tenant") != tenant:
            continue
        if raw.get("station") not in (None, code):
            continue
        if where is not None:
            where.append("local" if f is local else "repo")
        if raw_only:
            return raw
        if fix is not None and not fixed:
            raw = fix(raw)
        if twin_site.is_site_config(raw):   # 组态格式（schema 2）：编译成前端 / build_live 用的形状，附 topology / scene / issues
            raw = twin_site.compile_site(raw)
            errs = [i for i in raw["issues"] if i["level"] == "error"]
            if errs:   # 有 error 的配置不进正常展示（不下发删掉坏项后的残缺布局）：api 回退自动布局并提示
                for i in errs:
                    logging.getLogger("twin").warning("twin site %s: %s", code, i["msg"])
                raise LayoutError(f"站点配置有 {len(errs)} 处错误（如：{errs[0]['msg']}），已改用自动布局", errs)
        return raw
    return None


def _nodes(raw: dict) -> tuple[list[dict], Callable[[dict], dict]]:
    """布局里的节点和取某节点测点绑定的函数：schema 2 原文档是 assets + bindings[id]，旧格式 / 编译后是 devices[].points。
    结构不对的部分当没有（交给 compile_site / resolve_layout 报错）。"""
    if "assets" in raw:
        nodes, binds = raw.get("assets"), raw.get("bindings")
        binds = binds if isinstance(binds, dict) else {}

        def pts(n):
            b = binds.get(n.get("id")) if isinstance(n.get("id"), str) else None
            return b if isinstance(b, dict) else {}
    else:
        nodes = raw.get("devices")

        def pts(n):
            return n.get("points") if isinstance(n.get("points"), dict) else {}
    return [n for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else [], pts


def _point_of(ref):
    return ref.get("point") if isinstance(ref, dict) else ref


def _foreign(raw: dict, db_devices: list[dict], point_status: dict[str, str]) -> list[tuple[dict, str | None]]:
    """不属于本站的引用：(节点, None) = 节点的 device，(节点, 测点名) = 它的一条绑定。值不是字符串（null、数字、数组…）
    也算不属于本站（以前这类坏值让整份作废；现在逐项摘掉，不会在后面 resolve_layout 里抛异常）。"""
    codes = {d["code"] for d in db_devices}
    nodes, pts = _nodes(raw)
    out: list[tuple[dict, str | None]] = []
    for n in nodes:
        v = n.get("device")
        if v and not (isinstance(v, str) and v in codes):
            out.append((n, None))
        out += [(n, k) for k, ref in pts(n).items() if not (isinstance(r := _point_of(ref), str) and r in point_status)]
    return out


def check_ownership(raw: dict, db_devices: list[dict], point_status: dict[str, str]) -> list[str]:
    """布局里引用的设备 / 测点必须属于本站（db_devices / point_status 都是按站查的）。返回不匹配项，空 = 通过。
    两种格式（含 schema 2 原文档）都认；reconcile 按同一份清单（_foreign）逐项摘。"""
    pts = _nodes(raw)[1]
    return [f"device {n['device']}" if k is None else f"point {_point_of(pts(n)[k])}" for n, k in _foreign(raw, db_devices, point_status)]


def reconcile(raw: dict, db_devices: list[dict], point_status: dict[str, str]) -> tuple[dict, list[dict]]:
    """逐项降级（组态孪生图计划 §4.3），取代「有一项不属于本站就整份作废」。返回 (新文档, 问题清单)，不改入参：
    - 设备不在本站（删了、移到别的站、拷错文件）→ 整个节点摘掉（节点的 id / 名称 / 型号本身可能就是别站的），连同引用它的
      管道 / 连线 / 供电边 / 总线成员 / 2D 坐标 / 3D 摆放等，记 device_gone；
    - 绑定的测点不在本站 → 去掉这一条绑定，记 point_gone；
    - 管道 / 连线一端的节点在文档里没有 → 只删这一根（schema 2 的 topology.pipes / 旧格式的 links），记 pipe_dropped；
    - 悬空引用（文件里本来就指向图上没有的 id：part_of / select / status_of、2D 坐标 / 标签 / 母管 / 走线、3D 走线 / 线缆 /
      分镜、旧格式的 signals）→ 逐项去掉，记 ref_dangling（PR-9a，#132 Opus 老问题 1：这些以前原样进看板布局和编译提醒）。
    已移出（retired）的设备和测点仍算本站的（调用方传全部设备），同以前。文档结构坏、模板没了、一端没写接口的悬空管道
    （from / to 缺一个或不是「设备:接口」）不在这里修：compile_site 报 error，api 整份退回自动图。
    问题项只写文件里的位置（如 devices[3]）和条数，不写设备编码、节点 id、名称、型号、测点引用、管道 id（会进日志）。"""
    doc = copy.deepcopy(raw)
    v2 = "assets" in doc
    key = "assets" if v2 else "devices"
    pts = _nodes(doc)[1]
    bad: dict[int, list[str | None]] = {}
    for n, k in _foreign(doc, db_devices, point_status):
        bad.setdefault(id(n), []).append(k)
    issues: list[dict] = []

    def note(code, path, msg):
        issues.append({"level": "warn", "code": code, "path": path, "msg": f"{path}：{msg}"})

    keep, at, gone = [], [], set()   # at：留下的节点在文件里的下标（问题项写文件里的位置）
    for i, n in enumerate(doc[key] if isinstance(doc.get(key), list) else []):
        b = bad.get(id(n), []) if isinstance(n, dict) else []
        if None in b:
            if isinstance(n.get("id"), str):
                gone.add(n["id"])
            note("device_gone", f"{key}[{i}]", "关联的设备不在本站，已整个摘掉（连同它的管道 / 连线）")
            continue
        keep.append(n)
        at.append(i)
        if b:
            p = pts(n)
            for k in b:
                p.pop(k, None)
            note("point_gone", f"{key}[{i}]", f"{len(b)} 条绑定的测点不在本站，已去掉")
    if isinstance(doc.get(key), list):
        doc[key] = keep
    ids = {n["id"] for n in keep if isinstance(n, dict) and isinstance(n.get("id"), str)}
    gone -= ids   # 和留下的节点同 id 的不算（重复 id 交给 compile_site 报错）

    def on_gone(v) -> bool:
        return isinstance(v, str) and v in gone

    def pairs(path):   # [a, b] 形式的连线：一端摘掉了就删
        lst = doc.get(path)
        if isinstance(lst, list):
            doc[path] = [x for x in lst if not (isinstance(x, list) and any(isinstance(y, str) and y in gone for y in x))]

    if not v2:
        if isinstance(doc.get("links"), list):
            out = []
            for i, lk in enumerate(doc["links"]):
                if isinstance(lk, list) and len(lk) == 2 and any(not isinstance(x, str) or x not in ids for x in lk):
                    note("pipe_dropped", f"links[{i}]", "一端的设备不在图上，已删掉这一根")
                else:
                    out.append(lk)
            doc["links"] = out
        if isinstance(doc.get("signals"), list):   # 连着被摘节点的静默删（device_gone 已记）；其余悬空的按文件里的下标记
            out = []
            for i, x in enumerate(doc["signals"]):
                ends = [y for y in x if isinstance(y, str)] if isinstance(x, list) else []
                if any(y in gone for y in ends):
                    continue
                if any(y not in ids for y in ends):
                    note("ref_dangling", f"signals[{i}]", "一端的设备不在图上，已删掉这一根")
                    continue
                out.append(x)
            doc["signals"] = out
        return doc, issues

    dropped = set()
    topo = doc.get("topology") if isinstance(doc.get("topology"), dict) else {}
    if isinstance(topo.get("pipes"), list):
        out = []
        for i, p in enumerate(topo["pipes"]):
            ends = [p.get("from"), p.get("to")] if isinstance(p, dict) else []
            if ends and all(isinstance(e, str) and ":" in e for e in ends) and any(e.split(":", 1)[0] not in ids for e in ends):
                dropped.add(p.get("id") or f"p{i + 1}")
                note("pipe_dropped", f"topology.pipes[{i}]", "一端的设备不在图上，已删掉这一根")
            else:
                out.append((i, p))
        if dropped:   # 没写 id 的管道按序号编号：删了前面一根，后面的保留原编号（views 里按 id 对应走线）
            topo["pipes"] = [{**p, "id": p.get("id") or f"p{i + 1}"} if isinstance(p, dict) else p for i, p in out]
    if gone:
        if isinstance(doc.get("bindings"), dict):
            for g in gone:
                doc["bindings"].pop(g, None)
        for n in keep:
            for k in ("part_of", "select", "status_of"):
                if isinstance(n, dict) and isinstance(n.get(k), str) and n[k] in gone:
                    del n[k]
        if isinstance(topo.get("power"), list):
            topo["power"] = [e for e in topo["power"] if not (isinstance(e, dict) and (on_gone(e.get("from")) or on_gone(e.get("to"))))]
        if isinstance(topo.get("comm"), list):
            buses = []
            for bus in topo["comm"]:
                if isinstance(bus, dict) and (on_gone(bus.get("master")) or on_gone(bus.get("via"))):
                    continue
                if isinstance(bus, dict) and isinstance(bus.get("members"), list):
                    bus["members"] = [m for m in bus["members"] if not (isinstance(m, str) and m in gone)]
                buses.append(bus)
            topo["comm"] = buses
        pairs("links")
        pairs("signals")
    views = doc.get("views") if isinstance(doc.get("views"), dict) else {}
    v2d = views.get("2d") if isinstance(views.get("2d"), dict) else {}
    v3d = views.get("3d") if isinstance(views.get("3d"), dict) else {}
    for d, drop in ((v2d.get("nodes"), gone), (v2d.get("labels"), gone), (v2d.get("bars"), gone), (v2d.get("pipes"), dropped),
                    (v3d.get("pipes"), dropped), (v3d.get("place"), gone)):
        if isinstance(d, dict):
            for k in [k for k in d if k in drop]:
                del d[k]
    if gone:
        if v2d.get("nodes") == {}:   # 坐标全是被摘节点的：去掉空的 nodes，前端回到自动排布（空 nodes 会走坐标式渲染器画成空图）
            del v2d["nodes"]
        if isinstance(v3d.get("place"), dict):   # 挂在被摘设备上的件：去掉手工摆放，按自动布局落地
            for k in [k for k, pl in v3d["place"].items() if isinstance(pl, dict) and on_gone(pl.get("on"))]:
                del v3d["place"][k]
        for sh in v3d.get("shots") if isinstance(v3d.get("shots"), list) else []:
            for k in ("targets", "show"):
                if isinstance(sh, dict) and isinstance(sh.get(k), list):
                    sh[k] = [x for x in sh[k] if not (isinstance(x, str) and x in gone)]
    _dangling(doc, list(zip(at, keep)), ids, gone, topo, v2d, v3d, note)
    return doc, issues


def _dangling(doc: dict, keep: list[tuple[int, dict]], ids: set, gone: set, topo: dict, v2d: dict, v3d: dict, note) -> None:
    """schema 2 的悬空引用（指向图上没有的节点 / 管道）逐项去掉：compile_site 记 warn、会原样进布局的那些，另外 2D 标签 / 母管
    （views.2d.labels / bars，compile_site 不校验，前端会把键当名字画出来）。记 error 的（绑定 / 供电 / 总线 / 3D 摆放 / links 指向
    没有的设备）照旧整份退回自动图。在摘别站节点之后做，同一项不重复记。keep = [(文件里的下标, 节点)]；线缆在这里一起按文件下标处理：
    连着被摘节点的静默删（device_gone 已记），其余悬空的记原下标（#140 Opus 细节 1）。"""
    for i, n in keep:
        for k in ("part_of", "select", "status_of"):
            if isinstance(n, dict) and isinstance(n.get(k), str) and n[k] and n[k] not in ids:
                del n[k]
                note("ref_dangling", f"assets[{i}].{k}", "指向图上没有的设备，已去掉")
    pipes = topo.get("pipes") if isinstance(topo.get("pipes"), list) else []
    pids = {p.get("id") or f"p{i + 1}" for i, p in enumerate(pipes) if isinstance(p, dict)}
    for path, d, valid in (("views.2d.nodes", v2d.get("nodes"), ids), ("views.2d.labels", v2d.get("labels"), ids),
                           ("views.2d.bars", v2d.get("bars"), ids), ("views.2d.pipes", v2d.get("pipes"), pids),
                           ("views.3d.pipes", v3d.get("pipes"), pids)):
        bad = [k for k in d if k not in valid] if isinstance(d, dict) else []
        for k in bad:
            del d[k]
        if bad:
            note("ref_dangling", path, f"{len(bad)} 处对应的{'管道' if 'pipes' in path else '设备'}不在图上，已去掉")
            if path == "views.2d.nodes" and not d:
                del v2d["nodes"]   # 同摘别站节点：坐标全没了就回到自动排布
    if isinstance(v3d.get("cables"), list):
        out = []
        for i, c in enumerate(v3d["cables"]):
            ends = [c.get(k) for k in ("from", "to") if isinstance(c.get(k), str)] if isinstance(c, dict) else []
            if any(e in gone for e in ends):
                continue
            if any(e not in ids for e in ends):
                note("ref_dangling", f"views.3d.cables[{i}]", "一端的设备不在图上，已删掉这根线缆")
            else:
                out.append(c)
        v3d["cables"] = out
    for i, sh in enumerate(v3d.get("shots") if isinstance(v3d.get("shots"), list) else []):
        for k in ("targets", "show"):
            if isinstance(sh, dict) and isinstance(sh.get(k), list):
                left = [x for x in sh[k] if not (isinstance(x, str) and x not in ids)]
                if len(left) != len(sh[k]):
                    note("ref_dangling", f"views.3d.shots[{i}].{k}", f"{len(sh[k]) - len(left)} 台设备不在图上，已去掉")
                    sh[k] = left


def default_layout(code: str, db_devices: list[dict]) -> dict:
    """没有手写布局的站：按设备清单生成「空压机 → 储气罐 → 总管 → 车间」的最简布局（无坐标，前端自动排）。"""
    meters = {d["measures"]: d["code"] for d in db_devices if d["kind"] == "meter" and d.get("measures")}
    ai = next((d["code"] for d in db_devices if d["kind"] == "ai_module"), None)
    devs = [{"id": d["code"], "type": "compressor", "device": d["code"],
             "points": {"p_kw": f"{meters[d['code']]}:p_total"} if d["code"] in meters else {}}
            for d in db_devices if d["kind"] == "compressor"]
    devs += [{"id": "v1", "type": "tank", "name": "储气罐", "tag": "V-01", "points": {"p": f"{ai}:p_tank"} if ai else {}},
             {"id": "hdr", "type": "header", "name": "总管", "tag": "PT-101", "points": {"p": f"{ai}:p_outlet"} if ai else {}},
             {"id": "ws", "type": "workshop", "name": "用气车间"}]
    links = [[d["id"], "v1"] for d in devs if d["type"] == "compressor"] + [["v1", "hdr"], ["hdr", "ws"]]
    return {"version": LAYOUT_VERSION, "station": code, "generated": True, "devices": devs, "links": links}


def resolve_layout(raw: dict, db_devices: list[dict], point_status: dict[str, str]) -> dict:
    """合并数据库里的设备信息（名称、型号、额定参数），校验测点映射，补齐告警关联。

    db_devices: [{code, name, kind, model, rated, measures}]；point_status: "device:key" → pending / active。
    返回给前端的 layout（静态，前端只加载一次）。
    """
    db = {d["code"]: d for d in db_devices}
    ids = set()
    out_devs = []
    for d in raw.get("devices", []):
        if d.get("type") not in TYPES:
            raise ValueError(f"unknown twin device type {d.get('type')!r}")
        if d["id"] in ids:
            raise ValueError(f"duplicate twin device id {d['id']!r}")
        ids.add(d["id"])
        dev = dict(d)
        src = db.get(d.get("device") or "")
        if src:
            dev.setdefault("name", src["name"])
            dev.setdefault("model", src.get("model"))
            rated = src.get("rated") or {}
            if d["type"] == "compressor":
                dev["drive"] = d.get("drive") or rated.get("drive", "fixed")
                for k in ("rated_kw", "fad_m3min", "load_mpa", "unload_mpa", "target_mpa"):
                    if k in rated and k not in dev:
                        dev[k] = rated[k]
        dev.setdefault("name", d["id"])
        if d["type"] == "compressor":
            dev.setdefault("drive", "fixed")
            dev["drive_name"] = DRIVES.get(dev["drive"], dev["drive"])
        pts = {}
        for key, ref in (d.get("points") or {}).items():
            pts[key] = {"point": ref, "status": point_status.get(ref, "missing")}
        dev["points"] = pts
        dev["has_points"] = bool(pts)
        if dev.get("band"):   # 压力带 / 加卸载设定值是人工录入的（联控柜一期只读，读不到设定值），前端要标出来
            dev["band"] = {**dev["band"], "source": dev["band"].get("source", "manual")}
        # 告警关联：设备本身 + 测点所在设备（电表 / 采集模块）；压力规则按测点 key 关联
        subj = {d.get("device") or d["id"]} | {p.split(":", 1)[0] for p in (d.get("points") or {}).values()}
        dev["alarm_subjects"] = sorted(set(d.get("alarm_subjects") or []) | subj)
        rules = set(d.get("alarm_rules") or [])
        refs = list((d.get("points") or {}).values())
        if any(r.endswith(":p_tank") for r in refs):
            rules.add("band_wide")
        if any(r.endswith(":p_outlet") for r in refs):
            rules.add("pressure_low")
        dev["alarm_rules"] = sorted(rules)
        out_devs.append(dev)
    for a, b in raw.get("links", []):
        if a not in ids or b not in ids:
            raise ValueError(f"twin link {a}->{b} refers to unknown device")
    return {**{k: v for k, v in raw.items() if k != "devices"}, "version": raw.get("version", LAYOUT_VERSION),
            "devices": out_devs, "links": raw.get("links", [])}


# ---------------------------------------------------------------- 状态映射
def compressor_state(drive: str, rated_kw: float, p_kw: float | None, quality: str | None, age_s: float | None,
                     *, pending: bool = False, gateway_online: bool | None = True, fault: bool | None = None,
                     stale_s: float = STALE_S) -> dict:
    """空压机状态。返回 {state, label, reason?, load_pct?, delivering, running, basis}。

    - delivering：该机支路是否有气流（只有加载 / 运行时为 True；卸载时进气阀关闭，支路无气流）
    - running：主电机是否在转（加载、卸载、运行）；三维里风扇转动只作「运行」示意，不代表转速
    """
    drive = drive if drive in DRIVES else "fixed"
    base = {"delivering": False, "running": False, "load_pct": None}

    def res(state, **kw):
        return {**base, "state": state, "label": STATE_LABEL[state], **kw}

    if pending:
        return res("OFFLINE", reason="pending", label="离线（未接入）", basis="电表测点尚未接入")
    if gateway_online is False:
        return res("OFFLINE", reason="gateway", basis="网关离线")
    if age_s is None or age_s > stale_s:
        return res("OFFLINE", reason="timeout", basis=f"电表超过 {stale_s:g} s 无数据")
    if quality != "GOOD" or p_kw is None or not rated_kw:
        return res("UNKNOWN", basis="电表数据质量不是 GOOD，判不出状态")
    if fault:   # 一期没有故障信号；接入后才可能走到这里
        return res("FAULT", basis="故障信号")
    ratio = max(0.0, p_kw / rated_kw)
    if ratio < STOP_RATIO:
        return res("STOP", basis=f"功率 < {STOP_RATIO:.0%} 额定")
    if drive == "vsd":
        return res("RUN", delivering=True, running=True, load_pct=round(min(ratio, 1.2) * 100, 1),
                   basis="变频机：负载按功率 / 额定功率显示，不代表实际转速或流量")
    if drive == "start_stop":
        return res("RUN", delivering=True, running=True, basis=f"启停机：功率 ≥ {STOP_RATIO:.0%} 额定为运行")
    if ratio >= LOAD_RATIO:
        return res("LOAD", delivering=True, running=True, basis=f"功率 ≥ {LOAD_RATIO:.0%} 额定为加载")
    return res("UNLOAD", running=True, basis=f"功率在 {STOP_RATIO:.0%}–{LOAD_RATIO:.0%} 额定为卸载（主机转速不变，进气阀关闭）")


def tank_band(p_mpa: float | None, band: dict | None) -> str:
    """储气罐压力带：LOW（< 下限，红）/ NORMAL / HIGH（> 上限，警示）/ UNKNOWN（无有效数据或没配压力带）。
    到加载 / 卸载设定线是正常循环，不变色。"""
    if p_mpa is None:
        return "UNKNOWN"
    if not band:
        return "MEASURED"   # 没配压力带：只显示读数，不着色
    lo, hi = band.get("low_mpa"), band.get("high_mpa")
    if lo is not None and p_mpa < lo:
        return "LOW"
    if hi is not None and p_mpa > hi:
        return "HIGH"
    return "NORMAL"


def flow_estimate(c: dict, st: dict) -> dict | None:
    """单机产气量估算（无流量计）：定频机加载时 = 标定 FAD × [0.9, 1.0]；卸载 / 停机 = 0；变频机不可估。"""
    fad = c.get("fad_m3min")
    if not fad:
        return None
    if c.get("drive") == "vsd":
        if st["state"] != "RUN":
            return {"value": 0.0, "range": [0.0, 0.0], "note": "停机"} if st["state"] == "STOP" else None
        return {"value": None, "range": None, "note": "变频机：没有性能曲线或流量计，不可估"}
    if st["state"] in ("LOAD", "RUN"):
        return {"value": round(fad, 2), "range": [round(fad * 0.9, 2), round(fad, 2)],
                "note": "按标定 FAD，未做排气压力 / 磨损修正"}
    if st["state"] in ("UNLOAD", "STOP"):
        return {"value": 0.0, "range": [0.0, 0.0], "note": "卸载 / 停机不产气"}
    return None


def _val(key, label, value, unit, kind, *, quality=None, age_s=None, point=None, dp=3, **extra):
    v = {"key": key, "label": label, "value": value if isinstance(value, str) else _r(value, dp), "unit": unit,
         "kind": kind, "quality": quality, "age_s": _r(age_s, 1), "point": point}
    v.update({k: x for k, x in extra.items() if x is not None})
    return v


def device_alarms(dev: dict, alarms: list[dict]) -> list[dict]:
    """当前未恢复的告警里和这台设备相关的（按 subject 或规则），严重的排前面。"""
    out = [a for a in alarms if a.get("active") and (
        (a.get("subject") and a["subject"] in dev.get("alarm_subjects", [])) or
        (not a.get("subject") and a.get("rule") in dev.get("alarm_rules", [])))]
    return sorted(out, key=lambda a: -SEV_RANK.get(a.get("severity"), 0))


def machine_diag(drive: str, md: dict, window: dict) -> dict:
    """侧栏「诊断（近 1 h）」按机型给能支撑的指标（codex-review-v1 第 4 条）：
    定频：加载率、加卸载次数、卸载电量；变频：运行率（没有加 / 卸载二态）；启停机：启停次数、运行率。
    电量是功率按采样间隔积分（不是电能表读数差），标「估算」（第 5 条）。"""
    base = {"drive": drive, "kwh": md.get("kwh"), "kwh_basis": "有功功率按采样间隔积分（未用电能表累计值）",
            "coverage_pct": md.get("coverage_pct"), **window}
    if drive == "vsd":
        return {**base, "mode": "vsd", "run_pct": md.get("run_pct"), "sp": None,
                "sp_note": md.get("sp_note") or "变频机没有性能曲线，不可估"}
    if drive == "start_stop":
        return {**base, "mode": "start_stop", "run_pct": md.get("run_pct"), "starts": md.get("starts"),
                "starts_per_h": md.get("starts_per_h")}
    return {**base, "mode": "load_unload", "load_rate_pct": md.get("load_unload_pct"),
            "load_total_pct": md.get("load_total_pct"), "cycles": md.get("cycles"),
            "cycles_per_h": md.get("cycles_per_h"), "unload_kwh": md.get("unload_kwh"),
            "sp": md.get("sp"), "sp_note": md.get("sp_note")}


def to_ma(value, ma, dp=2):
    """工程值反算回通道电流（4–20 mA ↔ 量程 ma = [下限, 上限]）。"""
    return _r(4 + (float(value) - ma[0]) / (ma[1] - ma[0]) * 16, dp)


def last_shown(dev: dict, key: str, value: float):
    """断数后写的「上次读数」：和实时值走同样的换算（采集模块反算成 mA，插座写通电 / 断电），不然数和单位对不上。"""
    meta = (dev.get("values_meta") or {}).get(key) or {}
    if dev.get("type") == "plug" and key == "on":
        return "通电" if value >= 0.5 else "断电"
    if meta.get("ma") and dev.get("type") not in {"filter", "workshop", "dryer", "tank", "header", "compressor"} | EQUIP_TYPES:   # 实时值只在读数卡上反算
        return to_ma(value, meta["ma"], meta.get("dp", 2))
    return round(value, 3)


def build_live(layout: dict, latest: dict[str, tuple], *, gateway_online: bool | None, gateway_age_s: float | None,
               diag_1h: dict | None, alarms: list[dict], stale_s: float = STALE_S, diag_at: str | None = None,
               waste: dict | None = None, start_stop: dict | None = None, energy_today_kwh: float | None = None,
               extra_values: dict[str, list[dict]] | None = None) -> dict:
    """动态部分。latest: "device:key" → (value, quality, age_s, status)；status = pending / active。

    质量码：只有 GOOD 且未超时的值才给 value；BAD / UNCERTAIN 等 value = None、quality 原样带回（codex 第 2 条）。
    总功率：任一台有电表的机组读不到有效功率 → 总功率不可用，另给 subtotal + 覆盖台数（codex 第 3 条）。"""
    mdiag = {m["id"]: m for m in (diag_1h or {}).get("machines", [])}
    window = {"window_s": (diag_1h or {}).get("window_s"), "computed_at": diag_at,
              "thresholds": {"load_ratio": LOAD_RATIO, "stop_ratio": STOP_RATIO}}
    devices: dict[str, dict] = {}
    total_kw, n_kw, n_meter, supply, supply_ok, flows = 0.0, 0, 0, 0.0, True, []
    states = []

    def pt(dev, key):
        p = dev["points"].get(key)
        if not p:
            return None, None, None, None, None
        v = latest.get(p["point"])
        if v is None:
            return p["point"], None, None, None, p["status"]
        return p["point"], v[0], v[1], v[2], v[3] if len(v) > 3 else p["status"]

    def point_stale_s(ref):
        """测点离线阈值 = max(stale_s, 3 × 预期周期)：1 s 测点仍是 15 s；温湿度 10 s → 30 s；LoRa 60 s → 180 s。"""
        v = latest.get(ref)
        iv = v[4] if v is not None and len(v) > 4 and v[4] else 1
        return max(stale_s, 3 * float(iv))

    def mval(dev, key, label, unit, dp=3, keep_bad=False):
        ref, value, q, age, status = pt(dev, key)
        if ref is None:
            return None
        fresh = age is not None and age <= point_stale_s(ref)
        if not fresh:
            q = "PENDING" if status == "pending" else "STALE"
        show = fresh and (q == "GOOD" or (keep_bad and q in ("BAD_OPEN", "BAD_OVER")))
        return _val(key, label, value if show else None, unit, "measured", point=ref, dp=dp, quality=q, age_s=age)

    def unit_of(dev, key, unit):
        """流量按测点自己的单位写：现场流量计有 m³/h 的、也有 m³/min 的，写成模板的单位会差 60 倍。"""
        v = latest.get((dev["points"].get(key) or {}).get("point"))
        own = v[5] if v is not None and len(v) > 5 else None
        return own if own and FLOW_UNIT.fullmatch(own.strip()) and FLOW_UNIT.fullmatch(unit or "") else unit

    def meta_values(dev, d):
        for key, meta in (dev.get("values_meta") or {}).items():
            ma = meta.get("ma") if dev["type"] not in ("filter", "workshop", "dryer") else None   # 反算电流是给采集模块的；过滤器、车间写了量程也照出工程值
            unit = unit_of(dev, key, meta.get("unit"))
            dp = meta.get("dp", 1) if unit == meta.get("unit") else max(2, meta.get("dp", 1))   # 换成 m³/min 这类大单位，数小：至少两位小数
            v = mval(dev, key, meta.get("label", key), unit, dp, keep_bad=bool(ma))
            if v and ma and v["value"] is not None:   # 采集模块：工程值反算回通道电流（4–20 mA ↔ 量程）
                lo, hi = ma
                v["value"] = to_ma(v["value"], ma, meta.get("dp", 2))
                v["basis"] = f"由 {lo}–{hi} MPa 读数反算（4–20 mA 线性）"
            if v:
                d["values"].append(v)

    def any_bad(d):
        return next((v for v in d["values"] if v.get("quality") in ("BAD_OPEN", "BAD_OVER")), None)

    for dev in layout["devices"]:
        t, alist = dev["type"], device_alarms(dev, alarms)
        d = {"values": [], "alarm": None}
        if alist:
            a = alist[0]
            d["alarm"] = {"severity": a["severity"], "title": a["title"], "desc": a.get("desc"), "count": len(alist)}
            d["alarms"] = [{"id": x.get("id"), "severity": x["severity"], "title": x["title"], "desc": x.get("desc"),
                            "time": x.get("time"), "acked": x.get("acked")} for x in alist]
        if t == "compressor":
            ref, p, q, age, status = pt(dev, "p_kw")
            st = compressor_state(dev.get("drive", "fixed"), float(dev.get("rated_kw") or 0), p, q, age,
                                  pending=status == "pending", gateway_online=gateway_online, stale_s=stale_s)
            d.update(st)
            if ref:
                d["values"].append(mval(dev, "p_kw", "有功功率", "kW", 2))
                n_meter += 1
            if st["state"] in ("LOAD", "UNLOAD", "RUN", "STOP"):
                total_kw += p
                n_kw += 1
            if st["load_pct"] is not None:
                d["values"].append(_val("load_pct", "负载（功率 / 额定）", st["load_pct"], "%", "estimated", dp=1,
                                        basis="按功率比例，不代表转速或流量"))
            fe = flow_estimate(dev, st)
            if fe is not None:
                d["values"].append(_val("flow_est", "产气量", fe["value"], "m³/min", "estimated", dp=2,
                                        range=fe["range"], basis=fe["note"]))
                if fe["value"] is None:
                    supply_ok = False
                else:
                    supply += fe["value"]
            elif st["state"] not in ("STOP",):
                supply_ok = False
            d["values"].append(_val("airflow", "支路气流", "通" if st["delivering"] else "断", None, "illustrative",
                                    basis="由运行状态推断（卸载 / 停机时支路无气流），不是流量测量"))
            md = mdiag.get(dev.get("device") or dev["id"])
            if md:
                d["diag"] = machine_diag(dev.get("drive", "fixed"), md, window)
            states.append(st["state"])
            if st["delivering"]:
                flows.append(dev["id"])
        elif t in ("tank", "header"):
            v = mval(dev, "p", "压力", "MPa(G)", 3)
            if v is None:
                d.update(state="NO_POINT", label=STATE_LABEL["NO_POINT"])
            else:
                d["values"].append(v)
                good = v["value"] if v["quality"] == "GOOD" else None
                if v["quality"] in ("BAD_OPEN", "BAD_OVER"):
                    s, label = "FAULT", "变送器断线" if v["quality"] == "BAD_OPEN" else "变送器超量程"
                elif v["quality"] in ("STALE", "PENDING"):   # pending_label：布局里写明为什么没接（如实验台罐压「未接（待装三通）」）
                    s, label = "OFFLINE", (dev.get("pending_label") or "离线（未接入）") if v["quality"] == "PENDING" else "离线"
                elif good is None:
                    s, label = "UNKNOWN", STATE_LABEL["UNKNOWN"]
                elif t == "tank":
                    s = tank_band(good, dev.get("band"))
                    label = STATE_LABEL.get(s, s)
                else:
                    s, label = "MEASURED", "实测"
                d.update(state=s, label=label)
                if s == "FAULT":
                    d["basis"] = "4–20 mA 质量码 BAD_OPEN（< 3.8 mA）/ BAD_OVER（> 20.5 mA），读数无效"
            if t == "header":
                d["_needs_supply"] = True
        elif t in EQUIP_TYPES or (t == "dryer" and {"run", "fault"} & set(dev["points"])):   # 冷站设备、绑了运行或故障信号的干燥机：run / fault 测点判状态，其余绑定测点按 values_meta 列出
            ref, run, q, age, status = pt(dev, "run")
            fref, flt, fq, fage, _ = pt(dev, "fault")
            if t == "dryer" and not (fref and fage is not None and fage <= point_stale_s(fref)):
                flt = None   # 故障信号断了：旧的 1 不当成现在还在故障（冷站设备照旧）
            fresh = age is not None and age <= point_stale_s(ref) if ref else False
            for key, meta in (dev.get("values_meta") or {}).items():
                if key in ("run", "fault"):
                    continue
                v = mval(dev, key, meta.get("label", key), meta.get("unit"), meta.get("dp", 1))
                if v:
                    d["values"].append(v)
            if ref is None and t == "dryer" and flt is not None and fq == "GOOD" and gateway_online is not False:   # 只绑了故障信号
                d.update(state="FAULT", label="故障停机", running=False, basis="设备故障信号 = 1") if flt >= 0.5 else d.update(state="MEASURED", label="实测")
            elif ref is None and t == "dryer":
                ok = [v for v in d["values"] if v["value"] is not None]
                d.update(state="MEASURED" if ok else "OFFLINE", label="实测" if ok else "离线")
            elif ref is None:
                d.update(state="NO_POINT", label=STATE_LABEL["NO_POINT"])
            elif status == "pending":
                d.update(state="OFFLINE", label="离线（未接入）", running=False)
            elif gateway_online is False or not fresh or q != "GOOD" or run is None:
                d.update(state="OFFLINE", label="离线", running=False, basis="运行信号超时或质量差")
            elif flt is not None and fq == "GOOD" and flt >= 0.5:
                d.update(state="FAULT", label="故障停机", running=False, basis="设备故障信号 = 1")
            else:
                on = run >= 0.5
                d.update(state="RUN" if on else "STOP", label="运行" if on else "停机", running=on, delivering=on,
                         basis="设备运行信号（控制器 / 变频器读数）")
            if d.get("running") and t != "dryer":   # 干燥机不产气，不算进供气台数
                flows.append(dev["id"])
        elif t in ("water_header", "zone"):
            meta_values(dev, d)
            ok = [v for v in d["values"] if v["value"] is not None and v["quality"] == "GOOD"]
            d.update(state="MEASURED" if ok else ("NONE" if not d["values"] else "OFFLINE"),
                     label="实测" if ok else ("" if not d["values"] else "离线"))
        elif dev.get("template") == "generic.card" and not dev["points"]:
            # 自动底图里一个测点都没绑的通用卡片：无测点，不是离线（下面的分支 all([]) 为真会判成离线）。
            # 只限 generic.card：手写布局里其他无绑定节点保持原来的显示（开关关时响应逐字段不变）
            d.update(state="NO_POINT", label=STATE_LABEL["NO_POINT"])
        elif t in ("sensor", "panel", "module", "lora_gw") or (t in ("filter", "workshop", "dryer") and dev["points"] and dev.get("values_meta")):
            # 过滤器压差、车间流量（编辑器里绑上才有，F4）：和单读数传感器同一套判法；没绑的走最后一支
            meta_values(dev, d)
            ok = [v for v in d["values"] if v["value"] is not None and v["quality"] == "GOOD"]
            stale = all(v["quality"] in ("STALE", "PENDING") for v in d["values"])
            pend = d["values"] and all(v["quality"] == "PENDING" for v in d["values"])
            bad = any_bad(d)
            if bad:
                d.update(state="FAULT", label=f"{str(bad['label'] or bad['key']).split(' ')[0]} 断线" if bad["quality"] == "BAD_OPEN" else "超量程",
                         basis="通道电流 < 3.8 mA 判断线（BAD_OPEN），> 20.5 mA 超量程")
            elif t == "lora_gw":
                n = len(d["values"])
                d.update(state="MEASURED" if ok else "OFFLINE", label=f"{len(ok)}/{n} 节点在线" if not pend else "离线（未接入）",
                         basis="节点在线 = 3 × 上报周期内有上行（EM300-TH 60 s、UC100 30 s）")
            else:
                d.update(state="MEASURED" if ok else "OFFLINE" if stale else "UNKNOWN",
                         label=("实测" if ok else "离线（未接入）" if pend else "离线" if stale else "数据质量差"))
                if dev.get("link") == "lora" and not ok and stale and not pend:
                    d["label"] = "LoRa 离线"
        elif t == "plug":
            v = mval(dev, "on", "插座", None, 0)
            if v is None:
                d.update(state="NO_POINT", label=STATE_LABEL["NO_POINT"])
            else:
                on = v["value"]
                v = {**v, "value": None if on is None else ("通电" if on >= 0.5 else "断电")}
                d["values"].append(v)
                if on is None:
                    d.update(state="OFFLINE", label="离线（未接入）" if v["quality"] == "PENDING" else "离线")
                else:
                    d.update(state="RUN" if on >= 0.5 else "STOP", label="通电" if on >= 0.5 else "断电",
                             basis="小米插座开关状态（只读，一期不控制）")
        elif t == "gateway":
            if gateway_online is None:
                d.update(state="OFFLINE", label="离线（未接入）")
            else:
                d.update(state="MEASURED" if gateway_online else "OFFLINE", label="在线" if gateway_online else "离线")
                d["values"].append(_val("age", "最近上报", gateway_age_s, "s 前", "measured", dp=0,
                                        quality="GOOD" if gateway_online else "STALE"))
        else:   # 没绑点的 filter / workshop，和没有测点的 dryer / controller / regulator / vent / shelf
            d.update(state="NO_POINT" if t != "workshop" else "NONE",
                     label=STATE_LABEL["NO_POINT"] if t != "workshop" else "")
        devices[dev["id"]] = d

    supply_v = round(supply, 2) if supply_ok and states else None
    for dev_id, d in devices.items():
        if d.pop("_needs_supply", False) and states:
            d["values"].append(_val("flow_est", "供气量（各机估算之和）", supply_v, "m³/min", "estimated", dp=2,
                                    range=None if supply_v is None else [round(supply_v * 0.9, 2), supply_v],
                                    basis="无流量计：加载机组标定 FAD 之和" if supply_v is not None
                                    else "含运行中的变频机或状态未知的机组，不可估"))
    for dev_id, extra in (extra_values or {}).items():   # 场景派生值（COP、逼近度…），追加在设备读数后面
        if dev_id in devices:
            devices[dev_id]["values"].extend(extra)
    for d in devices.values():
        d["values"] = [v for v in d["values"] if v is not None]
    worst = max((SEV_RANK.get(a["severity"], 0) for a in alarms if a.get("active")), default=0)
    partial = n_kw < n_meter
    total = _val("total_kw", "总功率", total_kw if n_kw and not partial else None, "kW", "measured", dp=2,
                 covered=[n_kw, n_meter], subtotal=_r(total_kw, 2) if partial and n_kw else None,
                 basis=f"{n_meter - n_kw} 台机组读不到有效功率，总功率不可用；小计只含 {n_kw} 台" if partial else None)
    return {
        "gateway": {"online": gateway_online, "age_s": _r(gateway_age_s, 1)},
        "summary": {
            "total_kw": total,
            "treatment_drop": treatment_drop(layout, devices),
            "waste": None if not waste else {
                "kwh_wan": waste.get("kwh_wan"), "cny_wan": waste.get("cny_wan"),
                "sample_days": waste.get("sample_days"), "estimate": True},
            "alarms_unacked": sum(1 for a in alarms if not a.get("acked")),
            "supply_est": _val("supply_est", "供气量", supply_v, "m³/min", "estimated", dp=2),
            "running": sum(1 for s in states if s in ("LOAD", "UNLOAD", "RUN")),
            "delivering": len(flows), "compressors": len(states),
            "alarms_active": sum(1 for a in alarms if a.get("active")),
            "alarms_active_unacked": sum(1 for a in alarms if a.get("active") and not a.get("acked")),
            "worst_severity": next((k for k, v in SEV_RANK.items() if v == worst), None),
            # 启停式小机（实验台）：大屏指标改用这组（年省电费对 0.6 kW 的机子没有意义）
            "start_stop": None if not start_stop else {
                "energy_today_kwh": _r(energy_today_kwh, 3), "window_s": start_stop.get("window_s"),
                "starts": start_stop.get("starts"), "starts_per_h": start_stop.get("starts_per_h"),
                "avg_fill_s": start_stop.get("avg_fill_s"), "fills": start_stop.get("fills"),
                "run_pct": start_stop.get("run_pct"), "coverage_pct": start_stop.get("coverage_pct")},
        },
        "devices": devices,
    }


def pressure_of(layout: dict, live: dict, kind: str, marks=frozenset()) -> tuple[str, float | None]:
    """看板顶上的罐压（kind = tank）、总管压力（header）：和工艺图同一个来源。返回 (状态, 值)：
    ok 有读数；lost 接了但现在没有有效读数；unbound 图上没绑（调用方可以退回本站标准测点）；pending 图上系统猜了、还没人核对（不给值，也不许退回）。
    几个罐时取图上第一个绑了压力的（湿罐在前，同处理段压降）。marks：还没核对的绑定（twin_store.guessed）。"""
    devs = [d for d in layout["devices"] if d["type"] == kind]
    d = next((d for d in devs if (d["points"].get("p") or {}).get("status", "missing") != "missing"), None)   # 默认图会写上本站没有的标准测点，不算绑了
    if d is None:
        return ("pending" if any(f"{d['id']}.p".casefold() in marks for d in devs) else "unbound"), None
    v = next((x for x in (live["devices"].get(d["id"]) or {}).get("values") or [] if x and x["key"] == "p"), None)
    if v is None or v["quality"] == "PENDING":   # 测点还没接入：没有数可写
        return "unbound", None
    return ("lost", None) if v["value"] is None else ("ok", v["value"])


def treatment_drop(layout: dict, devices: dict[str, dict]) -> dict | None:
    """处理段压降 = 储气罐（湿罐，工艺上游第一个有压力测点的罐）− 总管压力，两端都是实测且 GOOD 才给值。
    不加传感器就能多出的一条诊断：超过 drop_warn_mpa（缺省 0.05 MPa）提示过滤器滤芯可能堵塞（fable 第 10 条）。"""
    def first(t):
        for dev in layout["devices"]:
            if dev["type"] == t and dev.get("has_points"):
                v = next((x for x in devices.get(dev["id"], {}).get("values", []) if x and x["key"] == "p"), None)
                return dev, v
        return None, None
    tk, tv = first("tank")
    hd, hv = first("header")
    if not tk or not hd:
        return None
    if not any(d["type"] in ("filter", "dryer") for d in layout["devices"]):
        return None
    warn = float(layout.get("drop_warn_mpa", DROP_WARN_MPA))
    ok = tv and hv and tv["value"] is not None and hv["value"] is not None
    v = round(tv["value"] - hv["value"], 3) if ok else None
    return {"value": v, "unit": "MPa", "kind": "measured", "from": tk["id"], "to": hd["id"],
            "from_tag": tk.get("tag"), "to_tag": hd.get("tag"), "threshold": warn,
            "warn": v is not None and v > warn,
            "basis": f"{tk.get('tag') or tk['id']} 罐压 − {hd.get('tag') or hd['id']} 总管压力（两端实测相减）"}
