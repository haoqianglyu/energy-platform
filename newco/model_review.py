"""型号提交公共库：自动检查、实测取证、快照（P2-09a，规划 phase2-model-ai.md；接口在 api_admin_review.py）。

提交的是整个型号：通过后它的规格、用法、已发布的点表全都公开，所以启用的用法下每个已发布版本都要过规范，不只是最新一版。
- 规范：profile_lint 的错误，加上「量程没写」「出处没写」（平时只是提醒，提交时算错误：没有量程判断不了实测值对不对，没有出处没法审）。
- 实测：至少一个用法的最新已发布版本，在这家服务商自己的项目里有 MIN_DEVICES 台设备，最近 HOURS 小时每个要看的测点有效率 ≥ MIN_RATIO。
  要看的测点 = 类别的必填测点（REQUIRED_KEYS）；类别没有必填测点的看点表里全部测点，不然等于没有门槛。
  有效率取两个数里小的：好数据条数 ÷ 按预期周期应有的条数（收得太稀的过不了）；有好数据的时间格 ÷ 应有的时间格（格长 = 2 倍预期周期，
  至少 1 分钟；断过一阵的过不了）。都不是好数据 ÷ 收到的数据：网关断了一天也算没数据。
  模拟站不算；这段时间里网关上跑的不一直是这一版的不算；改过倍率、量程、字节序，或停用了要看的测点的设备证明不了点表原文，也不算。
  数值超没超量程、不好的数据占多少只列给审核人看，不拦。
"""
from __future__ import annotations

import math
import os
import time
from collections import Counter
from datetime import datetime, timedelta

from psycopg import errors as pg_errors

from . import model_vis, profile_lint, registry, siteconf
from .device_types import REQUIRED_KEYS, keys
from .errors import ApiError

AS_ERROR = ("range_missing", "manual_missing")
MAX_DEVICES = 20          # 门槛最多能要这么多台；没达标的设备最多列这么多台（都会看，只是不全列）
MAX_STEP_S = 3600         # 点表写的周期再长，也按至少一小时一条要求
QUERY_MS, BUDGET_S = 5000, 20.0   # 一台设备的查询超时；一次提交取证的总时长


def enabled() -> bool:
    """提交公共库和审核（默认关）。私有型号要 AGENT_MODELS 开着才有，两个都开才算开。"""
    return os.environ.get("MODEL_REVIEW", "0") == "1" and model_vis.agent_models()


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.environ.get(name) or default)
    except ValueError:
        return default
    return v if lo <= v <= hi else default   # 配错了（含 nan）按默认，不能变成没有门槛


def thresholds() -> dict:
    """实测门槛（问题 15）：1 台设备、24 小时、95%，改 .env 就能收紧。"""
    return {"min_devices": int(_num("MODEL_REVIEW_MIN_DEVICES", 1, 1, MAX_DEVICES)), "hours": int(_num("MODEL_REVIEW_HOURS", 24, 1, 168)),
            "min_ratio": _num("MODEL_REVIEW_MIN_RATIO", 0.95, 0.5, 1)}


LOCK = 7208   # pg_advisory_xact_lock(7208, model_id)：提交拿独占、服务商改型号拿共享（命名空间同 api_admin_import.IMPORT_LOCK 7207）
BRAND_LOCK = 7210   # 同上，按品牌；提交先拿型号的再拿品牌的。7209 是 api_admin_review.EVIDENCE_LOCK


def check_frozen(c, model_id: int, lock: bool = False) -> None:
    """待审核期间服务商不能改这个型号（平台能改：通过前会重算快照比对）。lock = 在写事务里再查一次：和正在提交的排队，
    要么它等我提交完、重算快照发现变了，要么我等它建好单、在这里被拦下回滚。"""
    if lock and enabled():
        c.execute("SELECT pg_advisory_xact_lock_shared(%s, %s::int)", (LOCK, model_id))
    if enabled() and c.execute("SELECT 1 FROM model_submission WHERE model_id = %s AND status = 'pending'", (model_id,)).fetchone():
        raise ApiError(409, "这个型号已提交审核，要改请先撤回提交", "state_changed")


def write_lock(c, model_id: int) -> None:
    """平台改型号的写事务里拿共享锁：审核通过时等它提交完再重算快照，不会漏掉正在进行的改动（服务商的写走 check_frozen）。"""
    if enabled():
        c.execute("SELECT pg_advisory_xact_lock_shared(%s, %s::int)", (LOCK, model_id))


def check_brand_frozen(c, brand_id: int, lock: bool = False) -> None:
    """品牌下有待审核的型号：审核人看到的品牌要和通过后公开的一样。lock 同 check_frozen，在写事务里用。"""
    if lock and enabled():
        c.execute("SELECT pg_advisory_xact_lock_shared(%s, %s::int)", (BRAND_LOCK, brand_id))
    if enabled() and c.execute("SELECT 1 FROM model_submission s JOIN device_model m ON m.id = s.model_id WHERE m.brand_id = %s AND s.status = 'pending' LIMIT 1",
                               (brand_id,)).fetchone():
        raise ApiError(409, "这个品牌下有型号已提交审核，要改请先撤回提交", "state_changed")


_SNAP = """jsonb_build_object(
        'model', (SELECT to_jsonb(m) - ARRAY['created_by', 'created_at', 'updated_at'] FROM device_model m WHERE m.id = %(m)s),
        'brand', (SELECT to_jsonb(b) - ARRAY['locked', 'created_by', 'created_at', 'updated_at'] FROM device_brand b JOIN device_model m ON m.brand_id = b.id WHERE m.id = %(m)s),
        'specs', (SELECT coalesce(jsonb_agg(to_jsonb(s) - ARRAY['created_at', 'updated_at'] ORDER BY s.id), '[]') FROM model_spec s WHERE s.model_id = %(m)s),
        'variants', (SELECT coalesce(jsonb_agg(to_jsonb(v) - ARRAY['created_at', 'updated_at'] ORDER BY v.id), '[]') FROM model_variant v WHERE v.model_id = %(m)s),
        'profiles', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', p.id, 'variant_id', p.variant_id, 'version', p.version, 'content_hash', p.content_hash)
                                               ORDER BY p.id), '[]') FROM model_profile p WHERE p.model_id = %(m)s AND p.status = 'published'))"""


def snapshot(c, model_id: int) -> dict:
    """通过后会公开的全部内容。点表版本发布后内容不可改，记哈希就够。"""
    return c.execute(f"SELECT {_SNAP}", {"m": model_id}).fetchone()[0]


PARTS = {"model": "型号", "brand": "品牌", "specs": "规格", "variants": "用法", "profiles": "已发布的点表"}


def changed(old: dict, new: dict) -> list[str]:
    """提交后被改过的是哪几块。品牌的归属不算：同品牌另一张单通过时品牌可能已经转成公共的。"""
    cut = lambda k, v: {x: y for x, y in v.items() if x != "owner_agent_id"} if k == "brand" and v else v   # noqa: E731
    return [name for k, name in PARTS.items() if cut(k, old.get(k)) != cut(k, new.get(k))]


def similar(c, model_id: int, brand_id: int) -> list[dict]:
    """公共库里可能是同一个东西的型号：型号号相同（系列、规格互相比，不分品牌：私有品牌可能要并入），或 brand_id 下型号号开头 4 位相同、互相包含。"""
    n = registry.NORM_SQL.format
    nums = "(SELECT array_agg({f}) FROM (SELECT {m}.model_no AS no UNION SELECT s.model_no FROM model_spec s WHERE s.model_id = {m}.id AND s.suffix <> '') x)"
    rows = c.execute(f"""
        WITH me AS (SELECT {n('i.model_no')} AS no, {nums.format(f=n('x.no'), m='i')} AS nums FROM device_model i WHERE i.id = %(m)s),
        pub AS (SELECT m.id, m.model_no, m.name, m.status, m.brand_id, b.name AS brand_name, {n('m.model_no')} AS no, {nums.format(f=n('x.no'), m='m')} AS nums
                FROM device_model m JOIN device_brand b ON b.id = m.brand_id WHERE m.visibility = 'public' AND m.id <> %(m)s)
        SELECT p.id, p.model_no, p.name, p.status, p.brand_id, p.brand_name, p.nums && me.nums FROM pub p, me
        WHERE p.nums && me.nums OR p.brand_id = %(b)s AND (left(p.no, 4) = left(me.no, 4) OR strpos(p.no, me.no) > 0 OR strpos(me.no, p.no) > 0)
        ORDER BY p.brand_id = %(b)s AND p.nums && me.nums DESC, p.nums && me.nums DESC, p.model_no, p.id LIMIT 20""", {"m": model_id, "b": brand_id}).fetchall()
    return [dict(zip(("id", "model_no", "name", "status", "brand_id", "brand_name", "same_no"), r)) for r in rows]


def load(c, model_id: int) -> tuple[dict, list[dict]]:
    """快照，和要检查的点表：启用的用法下已发布的版本，每个用法新的在前，latest = 这个用法的最新一版。
    一条语句读出来，两样是同一时刻的：分两次读，中间改了又改回去，末尾比快照发现不了。"""
    snap, ps = c.execute(f"""SELECT {_SNAP}, (
        SELECT coalesce(jsonb_agg(jsonb_build_object('profile_id', p.id, 'variant', v.code, 'version', p.version, 'content', p.content, 'latest',
                                  NOT EXISTS (SELECT 1 FROM model_profile q WHERE q.variant_id = v.id AND q.status = 'published' AND q.version > p.version))
                                  ORDER BY v.id, p.version DESC), '[]')
        FROM model_profile p JOIN model_variant v ON v.id = p.variant_id WHERE p.model_id = %(m)s AND p.status = 'published' AND v.status = 'active')""",
                         {"m": model_id}).fetchone()
    return snap, ps


def lint(ps: list[dict], category: str) -> list[dict]:
    """每个版本的检查结果；提交时升成错误的也改在 level 上。"""
    return [{**{k: p[k] for k in ("profile_id", "variant", "version")},
             "items": [{**x, "level": "error"} if x["rule"] in AS_ERROR else x for x in profile_lint.lint(p["content"], category)]} for p in ps]


def lint_problems(report: list[dict]) -> list[str]:
    return [f"点表 {r['variant']} v{r['version']}：{x['msg']}" for r in report for x in r["items"] if x["level"] == "error"]


def _judged(content: dict, category: str) -> dict[str, list | None]:
    """要看的测点 → 量程 [下限, 上限]（没写为 None）。"""
    pts = {p["key"]: p for p in content.get("points") or [] if isinstance(p, dict) and isinstance(p.get("key"), str)}
    need = [k for k in REQUIRED_KEYS.get(category, ()) if k in keys()] or list(pts)
    conv = lambda p: (p.get("convert") or {}).get("out") if isinstance(p.get("convert"), dict) else None   # noqa: E731
    return {k: pts.get(k, {}).get("range") or conv(pts.get(k, {})) for k in need}


_CONFIGS = """
SELECT v.first, g.content FROM (SELECT cfg_version, min(ts_recv) AS first FROM ingest_batch WHERE gateway_id = %(g)s AND ts_recv >= %(a)s AND n_rows > 0 GROUP BY 1) v
LEFT JOIN LATERAL (SELECT jsonb_build_object('source', coalesce(content->>'data_source', 'field'), 'devices', content->'devices', 'profiles', content->'profiles',
                          'templates', content->'templates') AS content
                   FROM gateway_config WHERE gateway_id = %(g)s AND cfg_version = v.cfg_version ORDER BY id DESC LIMIT 1) g ON true"""


def _configs(c, gateway: str, start: datetime, stop: float, seen: dict) -> list[tuple[datetime, dict | None]]:
    """这台网关从窗口开头到现在上报时用过的配置：[(第一批的时间, 配置；库里找不到的 None)]。每秒一批，一天近 9 万行：一次提交里每台网关只扫一遍，结果留在 seen；
    超时的记 None，同网关的设备不再重扫、直接算没查完（QueryCanceled）；过了 stop（monotonic）也一样。
    网关上报的每一批都带着它当时在跑的配置版本号。不看下发记录的状态：顶掉的、超时的、回滚过的，网关都可能真跑过；切回本机 YAML 的，版本号在库里找不到。
    一直看到现在：窗口里采的数据只会在采样之后收到，晚补传的也在里面。批次没记采样时间，窗口刚结束就换了配置的也算进来，宁可多拦一次。"""
    if gateway not in seen:
        if time.monotonic() > stop:
            raise pg_errors.QueryCanceled("取证时间用完了")
        seen[gateway], out = None, []
        for first, g in c.execute(_CONFIGS, {"g": gateway, "a": start}).fetchall():
            if g:
                devs = g["devices"] if isinstance(g["devices"], list) else []
                g["devices"] = {d.get("id"): d for d in reversed(devs) if isinstance(d, dict)}
            out.append((first, g))
        seen[gateway] = out
    if seen[gateway] is None:
        raise pg_errors.QueryCanceled("这台网关的批次刚才没查完")
    return seen[gateway]


def _running(c, gateway: str | None, station: int, code: str, p: dict, judged, start: datetime, end: datetime, stop: float, seen: dict) -> str:
    """这段时间网关跑过的配置里，这台设备用的是不是都是这一版点表原文、读的是现场。
    遥测不记是哪台网关采的：同站别的网关这段时间下发的配置里也有这台设备，就可能有一段是它采的，不作证据。别的网关跑本机 YAML 的不用管：
    入库时设备不归上报网关的点直接丢（ingest.point_id），管理接口也不能给设备换网关，只有 YAML 导入会换。以后要加「换网关」，得记下时间在这里核对。
    ok / fresh 没一直用这一版（刚换过的，前面的数据是旧版采的）/ simulated 配置读的是模拟数据 / changed 用的是这一版，但改过倍率、字节序这些，证明不了原文。"""
    if not gateway:
        return "fresh"
    rows = _configs(c, gateway, start, stop, seen)
    if any(g and g["source"] != "field" for _, g in rows):
        return "simulated"
    got = [(g, g["devices"].get(code)) if g else (None, None) for _, g in rows]
    pid = lambda g, dev: ((g["profiles"] or {}).get(dev.get("template")) or {}).get("profile_id")   # noqa: E731
    if any(dev is None or str(pid(g, dev)) != str(p["profile_id"]) for g, dev in got):
        return "fresh"
    if not rows or min(r[0] for r in rows) > start + (end - start) * 0.05:   # 没上报，或开头一段没上报过：设备可能是刚从别的网关挪过来的，前面的数据不是这份配置采的
        return "fresh"
    others = [r[0] for r in c.execute("SELECT id FROM gateway WHERE station_id = %s AND id <> %s", (station, gateway))]
    if any(g and code in g["devices"] for o in others for _, g in _configs(c, o, start, stop, seen)):
        return "fresh"
    want = siteconf.apply_overrides(p["content"], {})

    def core(t):
        pts = {x.get("key"): {k: v for k, v in x.items() if k != "expected_interval_s"} for x in (t or {}).get("points") or []}
        return {k: v for k, v in (t or {}).items() if k in ("byte_order", "params")}, {k: pts.get(k) for k in judged}
    return "ok" if all(not dev.get("byte_order") and core(tpl) == core(want) for tpl, dev in (((g["templates"] or {}).get(dev.get("template")), dev) for g, dev in got)) else "changed"


def _device(c, dev: int, judged: dict, want_s: dict[str, int], start: datetime, hours: int) -> list[dict]:
    """一台设备每个要看的测点的统计，查 1 分钟聚合。want_s = 点表原文的周期：point.expected_interval_s 会跟着设备覆盖变，不能拿来当标准。"""
    ids = {k: (pid, min(want_s.get(k, 1), MAX_STEP_S)) for pid, k in c.execute("SELECT id, key FROM point WHERE device_id = %s AND key = ANY(%s)", (dev, list(judged)))}
    span, rows = hours * 3600, {}
    slot = {k: min(span, max(60, math.ceil(2 * iv / 60) * 60)) for k, (_, iv) in ids.items()}
    if ids:
        rows = {r[0]: r[1:] for r in c.execute(
            "SELECT k.pid, count(DISTINCT floor(extract(epoch FROM t.bucket - %(a)s) / k.slot)) "
            "FILTER (WHERE t.n_good > 0 AND t.bucket < %(a)s + make_interval(secs => (%(n)s / k.slot) * k.slot)), "   # 末尾不满一格的不算格，条数照算
            "sum(t.n)::bigint, sum(t.n_good)::bigint, min(t.min), max(t.max) "
            "FROM unnest(%(p)s::int[], %(s)s::int[]) AS k(pid, slot) JOIN telemetry_1m t ON t.point_id = k.pid "
            "AND t.bucket >= %(a)s AND t.bucket < %(a)s + make_interval(secs => %(n)s) GROUP BY k.pid",
            {"a": start, "n": span, "p": [ids[k][0] for k in ids], "s": [slot[k] for k in ids]})}
    out = []
    for k, rng in judged.items():
        good, n, n_good, lo, hi = rows.get(ids[k][0], (0, 0, 0, None, None)) if k in ids else (0, 0, 0, None, None)
        total = span // slot[k] if k in ids else 1
        ratio = min(good / total, n_good / max(1, span // max(1, ids[k][1]))) if k in ids else 0.0
        out.append({"key": k, "ratio": math.floor(ratio * 10000) / 10000, "samples": n, "bad_ratio": round(1 - n_good / n, 4) if n else None,
                    "min": lo, "max": hi, "range": rng, "in_range": None if lo is None or not rng else rng[0] <= lo and hi <= rng[1]})
    return out


def evidence(c, owner: int, category: str, ps: list[dict], now: datetime) -> dict:
    """取证结果，problems 为空 = 够门槛。只有每个用法的最新版算门槛，旧版只标有没有实测过。查不完 → 503，不当成没过。"""
    th, t0 = thresholds(), time.monotonic()
    start = now.replace(second=0, microsecond=0) - timedelta(hours=th["hours"], minutes=2)   # 最后两分钟可能还没到齐
    end = start + timedelta(hours=th["hours"])
    out, why, late, seen = [], [], False, {}
    for p in sorted(ps, key=lambda p: not p["latest"]):
        judged, devs, passed, cut, no = _judged(p["content"], category), [], 0, False, Counter()
        for did, code, name, sid, sname, gw, base in c.execute(
                "SELECT d.id, d.code, d.name, s.id, s.name, d.gateway_id, (g.site_params->'gateway'->>'poll_interval_s')::float "
                "FROM device d JOIN station s ON s.id = d.station_id LEFT JOIN gateway g ON g.id = d.gateway_id "
                "WHERE d.profile_id = %s AND d.status = 'active' AND s.agent_id = %s AND NOT coalesce(s.simulated, false) ORDER BY d.id DESC",
                (p["profile_id"], owner)).fetchall():
            if passed >= th["min_devices"]:
                break
            if time.monotonic() - t0 > BUDGET_S:
                late = cut = True
                break
            try:
                with c.transaction():
                    c.execute(f"SET LOCAL statement_timeout = {QUERY_MS}")
                    run = _running(c, gw, sid, code, p, judged, start, end, t0 + BUDGET_S, seen)
                    if run == "ok":
                        points = _device(c, did, judged, siteconf.point_intervals(p["content"], base), start, th["hours"])
            except pg_errors.QueryCanceled:
                late = cut = True
                continue
            if run != "ok":
                no[run] += 1
                continue
            ok = bool(points) and all(x["ratio"] >= th["min_ratio"] for x in points)
            passed += ok
            if not ok and len(devs) >= MAX_DEVICES:
                continue
            devs.append({"device_id": did, "code": code, "name": name, "station_id": sid, "station_name": sname, "ok": ok, "points": points})
        verified = passed >= th["min_devices"]
        out.append({**{k: p[k] for k in ("profile_id", "variant", "version", "latest")}, "verified": verified, "incomplete": cut and not verified,   # incomplete = 没查完，不等于没实测过
                    "overridden_devices": no["changed"], "fresh_devices": no["fresh"], "simulated_devices": no["simulated"], "devices": devs})
        if p["latest"] and not verified:
            why.append(_why(p, devs, no, passed, th))
    good = any(x["latest"] and x["verified"] for x in out)
    if late and not good:
        raise ApiError(503, "实测数据没查完，请过几分钟再提交", "service_unavailable")
    return {"thresholds": th, "from": start.isoformat(), "to": end.isoformat(), "profiles": out, "problems": [] if good else why}


def _why(p: dict, devs: list[dict], no: Counter, passed: int, th: dict) -> str:
    head = f"点表 {p['variant']} v{p['version']}："
    if not devs:
        why = [(no["fresh"], f"在网关上跑这一版还不满 {th['hours']} 小时，或这段时间换过配置、换过网关、网关没上报"),
               (no["simulated"], f"所在网关这段时间用过模拟数据，改成读现场后要跑满 {th['hours']} 小时"),
               (no["changed"], "改过倍率、量程或字节序，或停用了要看的测点，证明不了点表原文")]
        return head + ("用它的设备都不能作证据：" + "；".join(f"{n} 台{t}" for n, t in why if n) if any(no.values()) else "你的项目里没有设备在用这个版本（模拟站不算）")
    if passed:
        return head + f"只有 {passed} 台设备的数据够，要 {th['min_devices']} 台"
    best = max(devs, key=lambda d: min((x["ratio"] for x in d["points"]), default=0))
    low = [f"{x['key']} {math.floor(x['ratio'] * 1000) / 10:g}%" for x in best["points"] if x["ratio"] < th["min_ratio"]]
    return head + f"最近 {th['hours']} 小时的有效数据不够 {th['min_ratio'] * 100:g}%，最好的一台「{best['name'] or best['code']}」：" + "、".join(low[:5]) + (f" 等 {len(low)} 个测点" if len(low) > 5 else "")
