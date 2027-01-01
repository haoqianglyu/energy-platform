"""项目设备配置：配置包拼装、校验、import-site、等价性检查（二期第 7 段，计划 §2.3、§2.5、§2.6 第 4 步）。

配置包（gateway_config.content）自包含：内联完整点表（templates，按 key 去重），设备用 key 引用；
profiles 是溯源字段（参与哈希，不参与等价性比对）。网关拿到包不需要查型号库，回滚也可重现。

用法：
  python -m newco.siteconf import-site [--publish-missing] [config/site-*.yaml ...]   导入 buses / devices（幂等）
  python -m newco.siteconf check-site  [config/site-*.yaml ...]                       库拼包 vs load_site()，差异为零才退出 0
  python -m newco.siteconf sync-intervals                                             按点表回填平台配入设备的测点预期周期（幂等）
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import yaml
from psycopg.types.json import Jsonb

from . import cfgcheck, pointmap, registry
from .registry import HEADER, TRANSPORT_BUS_DRIVERS, load_templates, point_types_ext, template_content, transport_of

CONFIG = Path(__file__).resolve().parent.parent / "config"
PACK_SCHEMA = 1

# 每种驱动的设备地址 / 连接字段（进 device.conn）；其余设备字段（name、rssi0 这类）进 device.params。
DRIVER_CONN = {"modbus_rtu": ("unit_id",), "modbus_tcp": ("unit_id",), "lorawan_ug65": ("dev_eui", "channel_start"),
               "miot_plug": ("host", "port", "token_env")}
# 同一总线上不能撞的地址字段
ADDR_KEY = {"modbus_rtu": "unit_id", "modbus_tcp": "unit_id", "lorawan_ug65": "dev_eui", "miot_plug": "host"}
OVERRIDE_KEYS = ("params", "points", "byte_order")              # 实例覆盖白名单（§2.3）
POINT_OVERRIDE_KEYS = ("scale", "range", "interval_s", "disabled")
CONN_OPTIONAL = ("channel_start",)   # 平时不提示的地址字段：只有 UC100 分表用（cfgcheck.uc100_split）
RESERVED_TEMPLATE_KEYS = ("points", "polls", "transport", "byte_order", "interval_s")
SITE_KEYS = ("gateway", "simulator", "data_source")
MAX_BUSES, MAX_DEVICES = 16, 200


class SiteImportError(Exception):
    pass


# ---------- 纯函数 ----------
def split_device(d: dict, driver: str) -> tuple[dict, dict, dict]:
    """站点 YAML 的一条 devices[] → (conn, params, overrides)。"""
    ck = DRIVER_CONN.get(driver, ("unit_id",))
    conn = {k: d[k] for k in ck if k in d}
    ov = {"byte_order": d["byte_order"]} if d.get("byte_order") is not None else {}
    params = {k: v for k, v in d.items() if k not in ("id", "bus", "template", "byte_order") and k not in ck}
    return conn, params, ov


def check_conn(driver: str, conn: dict) -> list[str]:
    errs = []
    allowed = DRIVER_CONN.get(driver)
    if allowed is None:
        return [f"驱动 {driver} 不认识"]
    extra = sorted(set(conn) - set(allowed))
    if extra:
        errs.append(f"驱动 {driver} 的地址参数只认 {' / '.join(k for k in allowed if k not in CONN_OPTIONAL)}，多了 {extra}")
    key = ADDR_KEY[driver]
    v = conn.get(key)
    if v is None:
        errs.append(f"驱动 {driver} 缺地址参数 {key}")
    elif key == "unit_id" and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 247):
        errs.append(f"unit_id 必须是 0–247 的整数，现在是 {v!r}")
    elif key == "dev_eui" and not (isinstance(v, str) and len(v) == 16 and all(ch in "0123456789abcdefABCDEF" for ch in v)):
        errs.append(f"dev_eui 必须是 16 位十六进制，现在是 {v!r}")
    elif key == "host" and not (isinstance(v, str) and 0 < len(v) <= 253):
        errs.append("host 必须是非空字符串")
    if "channel_start" in allowed and "channel_start" in conn and not cfgcheck.DEVICE["channel_start"](conn["channel_start"]):
        errs.append(f"channel_start 必须是 1–{cfgcheck.UC100_MAX_START} 的整数，现在是 {conn['channel_start']!r}")
    return errs


def check_overrides(ov, content: dict | None) -> list[str]:
    """白名单外的项 → 错误（接口返回 422）。content 给了就再核对测点 key 存在。"""
    if not isinstance(ov, dict):
        return ["overrides 必须是对象"]
    errs = []
    extra = sorted(set(ov) - set(OVERRIDE_KEYS))
    if extra:
        errs.append(f"覆盖只允许 {' / '.join(OVERRIDE_KEYS)}，多了 {extra}（加测点、改地址和类型要出新点表版本）")
    if "byte_order" in ov:
        try:
            pointmap.parse_byte_order(ov["byte_order"])
        except Exception:   # noqa: BLE001
            errs.append(f"byte_order 不认识：{ov['byte_order']!r}")
    if "params" in ov:
        if not isinstance(ov["params"], dict):
            errs.append("overrides.params 必须是对象")
        else:
            # 模板已知键（decoder / report_interval_s / verify …）不许覆盖：它们是点表版本的一部分，改了要出新版本；
            # 其余按网关同一套规则查（键名格式、不像密钥、扁平标量），云端先拒，不等网关拒收
            bad = sorted(str(k) for k in set(ov["params"]) & (set(RESERVED_TEMPLATE_KEYS + HEADER) | set(cfgcheck.TEMPLATE)))
            if bad:
                errs.append(f"overrides.params 不能改模板已知键 {bad}")
            else:
                cfgcheck._obj(errs, "overrides.params", ov["params"], {}, free=True)
    if "points" in ov:
        pts = ov["points"]
        if not isinstance(pts, dict):
            return errs + ["overrides.points 必须是 {测点 key: {...}}"]
        keys = {p.get("key") for p in (content or {}).get("points", [])} if content else None
        for k, po in pts.items():
            if keys is not None and k not in keys:
                errs.append(f"测点 {k} 不在点表里")
            if not isinstance(po, dict):
                errs.append(f"测点 {k} 的覆盖必须是对象")
                continue
            extra = sorted(set(po) - set(POINT_OVERRIDE_KEYS))
            if extra:
                errs.append(f"测点 {k} 的覆盖只允许 {' / '.join(POINT_OVERRIDE_KEYS)}，多了 {extra}")
            if "scale" in po and (not isinstance(po["scale"], (int, float)) or isinstance(po["scale"], bool) or po["scale"] == 0):
                errs.append(f"测点 {k} 的 scale 必须是非零数")
            if "scale" in po and any(p.get("key") == k and "bit" in p for p in (content or {}).get("points", [])):
                errs.append(f"测点 {k} 按位取值，不能覆盖倍率")
            if "interval_s" in po and (not isinstance(po["interval_s"], (int, float)) or not 0.1 <= po["interval_s"] <= 86400):
                errs.append(f"测点 {k} 的 interval_s 必须在 0.1–86400")
            if "disabled" in po and not isinstance(po["disabled"], bool):
                errs.append(f"测点 {k} 的 disabled 必须是布尔")
            if "range" in po and not (isinstance(po["range"], list) and len(po["range"]) == 2
                                      and all(isinstance(x, (int, float)) for x in po["range"]) and po["range"][0] < po["range"][1]):
                errs.append(f"测点 {k} 的 range 必须是 [下限, 上限]")
    return errs


def apply_overrides(content: dict, ov: dict) -> dict:
    """点表内容套实例覆盖（params、points）。byte_order 留在设备上由 site_from_docs 套用（和 YAML 一致）。"""
    out = copy.deepcopy(content)
    if ov.get("params"):   # 实例参数并进模板 params（网关 cfgcheck 只认 params 对象，平铺到模板顶层会被网关拒收——第 13 段预检发现）
        out["params"] = {**(out.get("params") or {}), **ov["params"]}
    pts = ov.get("points") or {}
    new_pts = []
    for p in out.get("points", []):
        po = pts.get(p.get("key")) or {}
        if po.get("disabled"):
            continue
        p = dict(p)
        if "scale" in po:
            p["scale"] = po["scale"]
        if "interval_s" in po:
            p["expected_interval_s"] = po["interval_s"]
        if "range" in po:
            p["range"] = po["range"]
        new_pts.append(registry.gateway_point(p))
    out["points"] = new_pts
    return out


def point_intervals(content: dict | None, base_s: float | None = 1) -> dict[str, int]:
    """点表内容（已套实例覆盖）→ {测点 key: 预期周期秒}。实际读取周期 = 所在 poll 的 interval_s（没有 poll 的轮询型用模板
    interval_s），按 collector 的拍量化：max(1, round(周期 / 网关 poll_interval_s)) × 网关周期（poll 缺省 = 网关周期）。
    测点显式值（点表的 expected_interval_s、实例覆盖的 interval_s）只能放宽：采集只看 poll，改它读不快，填得比实际读取周期小就按实际的算，
    否则看板和告警会把正常的测点当断数。推送型（LoRa）没有轮询，用点表写的上报周期 report_interval_s（没写就不设下限）。
    point.expected_interval_s 是整数列，向上取整、至少 1。点表解析不了返回空（不改库）。"""
    if not content or not content.get("points"):
        return {}
    try:
        t = pointmap._load_templates({"templates": {"_": content}})["_"]
        report = float(t.params.get("report_interval_s") or 0) or None
    except (KeyError, ValueError, TypeError):
        return {}
    dev = pointmap.Device(id="_", bus="", unit_id=0, template=t)
    base = float(base_s or 1)
    def read(p) -> float | None:
        """多久来一个新值；不在任何 poll 里的、推送型没写上报周期的没有。"""
        if t.transport == "lorawan":
            return report
        iv = min((pl.interval_s for pl in t.polls if p in pl.points), default=None if t.polls else t.interval_s or 1)   # 落在几个轮询块里：几块都会读，按最快的
        return None if iv is None else max(1, round(iv / base)) * base

    def eff(p) -> float:
        polled = read(p)
        if p.expected_interval_s:
            return max(float(p.expected_interval_s), base, polled or 0)
        return polled or max(1, round(dev.interval(p) / base)) * base
    return {k: max(1, math.ceil(eff(p) - 1e-9)) for k, p in t.points.items()}


def sync_point_intervals(c, device_id: int | None = None) -> int:
    """平台配入（managed_by = db）设备的测点按点表写 expected_interval_s（幂等，只改不一致的行）；返回改动行数。
    YAML 设备的周期仍由 90-generic.sql 维护（同一口径，见 point_intervals）。"""
    rows = c.execute("SELECT d.id, d.overrides, p.content, g.site_params FROM device d JOIN model_profile p ON p.id = d.profile_id "
                     "LEFT JOIN gateway g ON g.id = d.gateway_id WHERE d.managed_by = 'db' AND (%s::bigint IS NULL OR d.id = %s::bigint)",
                     (device_id, device_id)).fetchall()
    n = 0
    for did, ov, content, sp in rows:
        base = ((sp or {}).get("gateway") or {}).get("poll_interval_s")
        ivs = point_intervals(apply_overrides(content or {}, ov or {}), base)
        if ivs:
            n += c.execute("UPDATE point p SET expected_interval_s = m.iv::int FROM jsonb_each_text(%s) AS m(key, iv) "
                           "WHERE p.device_id = %s AND p.key = m.key AND p.expected_interval_s <> m.iv::int",
                           (Jsonb(ivs), did)).rowcount
    return n


def pack_version(pack: dict) -> str:
    raw = json.dumps(pack, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:12]


def site_from_pack(pack: dict) -> pointmap.Site:
    return pointmap.site_from_docs(pack, {"templates": pack["templates"]}, pack_version(pack))


def address_conflicts(devices: list[dict], drivers: dict[str, str]) -> list[str]:
    """同一总线上地址重复。UC100 分表（带 channel_start）允许几台共用一个 DevEUI，通道不能重叠；其余和以前一样一台一个地址。"""
    seen: dict[tuple, list] = {}
    errs = []
    for d in devices:
        key = ADDR_KEY.get(drivers.get(d["bus"], ""))
        if key is None or d.get(key) is None:
            continue
        k = (d["bus"], key, str(d[key]).lower())
        start = d.get("channel_start") if key == "dev_eui" else None
        hit = next((code for code, other in seen.setdefault(k, []) if not cfgcheck.uc100_share(start, other)), None)
        if hit:
            errs.append(f"总线 {d['bus']} 上地址 {key}={d[key]} 被 {hit}、{d['id']} 同时使用" + ("（通道重叠）" if start is not None else ""))
        else:
            seen[k].append((d["id"], start))
    return errs


def normalize(site: pointmap.Site) -> dict:
    """等价性比对口径：去掉 cfg_version（两边哈希基础不同，单独断言）；点表 params 去掉映射头（型号库入库时剥掉了）；设备按 id 排序。"""
    d = asdict(site)
    d.pop("cfg_version")
    for dev in d["devices"]:
        dev["template"]["params"] = {k: v for k, v in dev["template"]["params"].items() if k not in HEADER}
    d["devices"].sort(key=lambda x: x["id"])
    return d


def diff(a, b, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append(f"{path}.{k}: 只在库里")
            elif k not in b:
                out.append(f"{path}.{k}: 只在 YAML 里")
            else:
                out += diff(a[k], b[k], f"{path}.{k}")
        return out
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and type(a) is type(b):
        if len(a) != len(b):
            return [f"{path}: 长度 {len(a)} ≠ {len(b)}"]
        return [x for i, (u, v) in enumerate(zip(a, b)) for x in diff(u, v, f"{path}[{i}]")]
    return [] if a == b and type(a) is type(b) else [f"{path}: YAML={a!r} 库={b!r}"]


# ---------- 库 ----------
DEVICE_RESERVED = frozenset({"id", "bus", "template", "byte_order", "driver", "channel_start"})
BUS_RESERVED = frozenset({"id", "driver"})


def build_pack(c, gateway_id: str) -> tuple[dict | None, list[str]]:
    """从库拼一个网关的配置包。返回 (配置包, 问题清单)；网关不存在 → (None, [...])。"""
    g = c.execute("SELECT g.id, g.tenant_id, s.code, g.site_params FROM gateway g JOIN station s ON s.id = g.station_id "
                  "WHERE g.id = %s", (gateway_id,)).fetchone()
    if not g:
        return None, [f"网关 {gateway_id} 不存在"]
    gid, tenant, scode, sp = g
    errs: list[str] = []
    buses = c.execute("SELECT code, driver, params FROM gateway_bus WHERE gateway_id = %s ORDER BY code", (gid,)).fetchall()
    drivers = {code: drv for code, drv, _ in buses}
    for code, _, params in buses:
        bad = sorted(set(params or {}) & BUS_RESERVED)
        if bad:
            errs.append(f"总线 {code}：params 不能含保留字段 {', '.join(bad)}")
    rows = c.execute(
        "SELECT d.code, b.code, b.driver, d.conn, d.params, d.overrides, d.profile_id, p.content, p.status, v.source_template, "
        "       p.model_id, p.version "
        "FROM device d JOIN gateway_bus b ON b.id = d.bus_id "
        "LEFT JOIN model_profile p ON p.id = d.profile_id LEFT JOIN model_variant v ON v.id = p.variant_id "
        "WHERE b.gateway_id = %s AND d.status = 'active' ORDER BY d.code", (gid,)).fetchall()
    if len(buses) > MAX_BUSES:
        errs.append(f"总线超过 {MAX_BUSES} 条")
    if len(rows) > MAX_DEVICES:
        errs.append(f"设备超过 {MAX_DEVICES} 台")
    templates, profiles, devices = {}, {}, []
    for code, bus, drv, conn, params, ov, pid, content, pst, src, mid, ver in rows:
        if pid is None:
            errs.append(f"设备 {code} 没有钉点表版本")
            continue
        if pst == "draft":   # 停用的旧版本：已钉住的设备不受影响（与点表停用接口约定一致）
            errs.append(f"设备 {code} 钉的点表版本 {pid} 还是草稿")
        if drv not in TRANSPORT_BUS_DRIVERS.get(transport_of(content or {}), ()):
            errs.append(f"设备 {code}：点表协议 {transport_of(content or {})} 不能挂到 {drv} 总线")
        bad = sorted(set(params) & DEVICE_RESERVED)
        if bad:
            errs.append(f"设备 {code}：params 不能含保留字段 {', '.join(bad)}")
        errs += [f"设备 {code}：{e}" for e in check_conn(drv, conn) + check_overrides(ov, content) + cfgcheck.uc100_device_errs(conn, content)]
        key = src or f"profile-{pid}"
        if key in profiles and profiles[key]["profile_id"] != pid:
            key = f"{key}#v{ver}"   # 同一用法钉了不同版本：带版本区分，避免后者静默覆盖前者
        if ov.get("params") or ov.get("points"):
            key = f"{key}@{code}"
        templates[key] = apply_overrides(content, ov)
        profiles[key] = {"profile_id": pid, "model_id": mid, "version": ver}
        d = {**params, **conn, "id": code, "bus": bus, "template": key}
        if ov.get("byte_order") is not None:
            d["byte_order"] = ov["byte_order"]
        devices.append(d)
    errs += address_conflicts(devices, drivers)
    gw = dict((sp or {}).get("gateway") or {})
    gw.update(id=gid, tenant=tenant, site=scode)
    pack = {"schema": PACK_SCHEMA, "gateway": gw, "data_source": (sp or {}).get("data_source", "field"),
            "simulator": (sp or {}).get("simulator") or {},
            "buses": [{**(params or {}), "id": code, "driver": drv} for code, drv, params in buses],
            "templates": templates, "profiles": profiles, "devices": devices}
    if any(pointmap.uses_ext(t) for t in templates.values()):
        if not point_types_ext():   # 开关关（含开过又关掉回退）：发布校验之外再拦一道，带新写法的点表不下发
            errs.append("点表用到 uint32 / int32 / 按位取值（bit），这类数据类型暂不支持")
        # 有 0.3.0 起才认的写法（uint32 / int32、bit）才写；老网关按这个字段整包拒收（gwconfig 收包两处都查）、保留旧配置。
        # 没有新写法时一个字节都不加：现有配置包、cfg_version、下发记录与改动前完全相同（tests/test_point_types.py 钉住）
        pack["min_gateway_version"] = pointmap.EXT_MIN_GATEWAY
    if any(cfgcheck.uc100_split(t) for t in templates.values()):   # 同上：旧网关不认 channel_start，整包拒收、留着旧配置
        if not registry.uc100_split_on():
            errs.append("一个 UC100 接多块表的功能没开（UC100_SPLIT）")
        pack["min_gateway_version"] = cfgcheck.UC100_MIN_GATEWAY
    if not errs:   # 网关收包用的同一套结构校验（newco.cfgcheck）：云端先拦，不让网关拒收（第 13 段前置 2）
        try:
            errs += [f"网关校验：{e}" for e in cfgcheck.check_config(pack, gw)]
        except Exception as e:   # noqa: BLE001
            errs.append(f"网关校验：结构错误：{type(e).__name__}")
    if not errs:
        try:
            site_from_pack(pack)
        except Exception as e:   # noqa: BLE001
            errs.append(f"配置包加载失败：{type(e).__name__}: {e}")
    return pack, errs


def _profile_for(c, template: str, tds: dict, publish_missing: bool) -> tuple[int | None, str | None]:
    if template in tds:
        # 按内容钉版本（不取最新）：YAML 改回旧内容、或界面上另发了新版本时，仍钉到与 YAML 等价的那一版
        want = json.loads(json.dumps(template_content(tds[template]), default=str))
        for pid, content in c.execute("SELECT p.id, p.content FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
                                      "WHERE v.source_template = %s AND (p.status = 'published' OR p.published_at IS NOT NULL) "   # 曾发布后停用的在用版本也认（复审）
                                      "ORDER BY (p.status = 'published') DESC, p.version DESC",
                                      (template,)).fetchall():
            if content == want:
                return pid, None
        if not publish_missing:
            return None, f"模板 {template} 没有与 YAML 内容一致的已发布（或曾发布后停用）点表版本"
    r = None if template in tds else c.execute("SELECT p.id FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
                  "WHERE v.source_template = %s AND p.status = 'published' ORDER BY p.version DESC LIMIT 1", (template,)).fetchone()
    if r:
        return r[0], None
    if publish_missing and template in tds:
        want = template_content(tds[template])
        for pid, content in c.execute("SELECT p.id, p.content FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
                                      "WHERE v.source_template = %s AND p.status = 'draft' ORDER BY p.version DESC",
                                      (template,)).fetchall():
            if content == json.loads(json.dumps(want, default=str)):
                c.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE id = %s", (pid,))
                return pid, None
    return None, f"模板 {template} 没有已发布的点表版本"


def import_site(c, path: str | Path, publish_missing: bool = False, stations: dict | None = None) -> dict:
    """导入一份站点 YAML 的 buses / devices 到库（幂等）。设备保持 managed_by = yaml，网关保持 config_source = yaml（Fable Q8）。
    任何一台设备找不到已发布点表 → 整站回滚（Fable Q4）。"""
    path = Path(path)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    tds = load_templates(path.parent / doc["pointmap"])
    gwd = doc["gateway"]
    st = stations if stations is not None else yaml.safe_load((path.parent / "stations.yaml").read_text(encoding="utf-8"))
    out = {"gateway": gwd["id"], "buses": 0, "devices": 0, "created": 0}
    with c.transaction():
        c.execute("SET LOCAL lock_timeout = '5s'")
        g = c.execute("SELECT g.id, g.tenant_id, g.station_id, s.code, g.config_source FROM gateway g JOIN station s ON s.id = g.station_id "
                      "WHERE g.id = %s FOR UPDATE OF g", (gwd["id"],)).fetchone()
        if not g:
            raise SiteImportError(f"网关 {gwd['id']} 不在库里")
        gid, tenant, sid, scode, src = g
        if scode != gwd.get("site"):
            raise SiteImportError(f"网关 {gid} 在库里属于 {scode}，YAML 写的是 {gwd.get('site')}")
        if src != "yaml":
            raise SiteImportError(f"网关 {gid} 已由管理平台管理（config_source = {src}），不能再从 YAML 导入")
        sp = {k: doc[k] for k in SITE_KEYS if k in doc}
        c.execute("UPDATE gateway SET site_params = %s WHERE id = %s AND site_params IS DISTINCT FROM %s", (Jsonb(sp), gid, Jsonb(sp)))
        bus_ids, drivers = {}, {}
        for b in doc["buses"]:
            drv = pointmap.bus_driver(b)
            params = {k: v for k, v in b.items() if k not in ("id", "driver")}
            bus_ids[b["id"]] = c.execute(
                "INSERT INTO gateway_bus (gateway_id, code, driver, params) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (gateway_id, code) DO UPDATE SET driver = EXCLUDED.driver, params = EXCLUDED.params, updated_at = now() "
                "WHERE (gateway_bus.driver, gateway_bus.params) IS DISTINCT FROM (EXCLUDED.driver, EXCLUDED.params) "
                "RETURNING id", (gid, b["id"], drv, Jsonb(params))).fetchone() \
                or c.execute("SELECT id FROM gateway_bus WHERE gateway_id = %s AND code = %s", (gid, b["id"])).fetchone()
            bus_ids[b["id"]] = bus_ids[b["id"]][0]
            drivers[b["id"]] = drv
            out["buses"] += 1
        missing, codes = [], []
        for d in doc["devices"]:
            codes.append(d["id"])
            pid, err = _profile_for(c, d["template"], tds, publish_missing)
            if err:
                missing.append(f"{d['id']}：{err}")
                continue
            conn, params, ov = split_device(d, drivers[d["bus"]])
            row = c.execute("SELECT id, managed_by FROM device WHERE station_id = %s AND code = %s FOR UPDATE", (sid, d["id"])).fetchone()
            if row and row[1] != "yaml":
                raise SiteImportError(f"设备 {d['id']} 已由管理平台管理，不能再从 YAML 导入")
            if not row:
                kind = c.execute("SELECT c.legacy_kind FROM model_profile p JOIN device_model m ON m.id = p.model_id "
                                 "JOIN device_category c ON c.code = m.category_code WHERE p.id = %s", (pid,)).fetchone()
                row = c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, managed_by) "
                                "VALUES (%s, %s, %s, %s, %s, %s, 'yaml') RETURNING id, managed_by",
                                (tenant, sid, d["id"], str(d.get("name") or d["id"]), kind[0] if kind else "other", gid)).fetchone()
                out["created"] += 1
            c.execute("UPDATE device SET gateway_id = %s, bus_id = %s, conn = %s, params = %s, overrides = %s, profile_id = %s, "
                      "status = 'active' WHERE id = %s AND (gateway_id, bus_id, conn, params, overrides, profile_id, status) "
                      "IS DISTINCT FROM (%s, %s, %s, %s, %s, %s, 'active')",
                      (gid, bus_ids[d["bus"]], Jsonb(conn), Jsonb(params), Jsonb(ov), pid, row[0],
                       gid, bus_ids[d["bus"]], Jsonb(conn), Jsonb(params), Jsonb(ov), pid))
            out["devices"] += 1
        if missing:
            raise SiteImportError("；".join(missing))
        # YAML 里已经没有的设备从总线上摘掉、YAML 里没有的总线删掉（YAML 是这些网关的唯一来源）
        c.execute("UPDATE device SET bus_id = NULL FROM gateway_bus b WHERE b.id = device.bus_id AND b.gateway_id = %s "
                  "AND NOT (device.code = ANY(%s))", (gid, codes))
        c.execute("DELETE FROM gateway_bus WHERE gateway_id = %s AND NOT (code = ANY(%s))", (gid, list(bus_ids)))
        module = (st.get("modules") or {}).get(scode)
        # 与 api._station_cfg() 同口径：登记在 site_configs 的站按站点 YAML 的 data_source 判断
        if scode in (st.get("site_configs") or {}):
            sim = doc.get("data_source") == "simulated"
        else:
            sim = scode in (st.get("simulated") or [])
        c.execute("UPDATE station SET module = %s, simulated = %s WHERE id = %s AND (module, simulated) IS DISTINCT FROM (%s, %s)",
                  (module, sim, sid, module, sim))
    return out


def check_site(c, path: str | Path) -> list[str]:
    """库拼包 vs load_site()；返回差异清单（空 = 等价）。"""
    y = pointmap.load_site(path)
    pack, errs = build_pack(c, y.gateway["id"])
    if errs:
        return errs
    return diff(normalize(y), normalize(site_from_pack(pack)))


def site_files(args: list[str]) -> list[Path]:
    return [Path(a) for a in args] if args else sorted(CONFIG.glob("site-*.yaml"))


def main(argv=None) -> int:
    import psycopg

    from .registry import _dsn
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("import-site", "check-site", "sync-intervals"):
        print(__doc__)
        return 2
    if argv[0] == "sync-intervals":
        with psycopg.connect(_dsn(), autocommit=True) as c, c.transaction():
            print(f"sync-intervals: 改了 {sync_point_intervals(c)} 个测点")
        return 0
    cmd, rest = argv[0], argv[1:]
    pub = "--publish-missing" in rest
    files = site_files([a for a in rest if not a.startswith("--")])
    rc = 0
    with psycopg.connect(_dsn(), autocommit=True) as c:
        for f in files:
            try:
                if cmd == "import-site":
                    print(f"{f.name}: {import_site(c, f, publish_missing=pub)}")
                else:
                    d = check_site(c, f)
                    print(f"{f.name}: {'差异为零' if not d else f'{len(d)} 处差异'}")
                    for x in d[:50]:
                        print(f"  {x}")
                    rc = rc or (1 if d else 0)
            except SiteImportError as e:
                print(f"{f.name}: 失败：{e}", file=sys.stderr)
                rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
