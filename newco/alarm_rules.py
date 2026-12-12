"""告警规则入库（二期第 15 段，设备与告警管理计划 §5.1）。

- 表：alarm_level / alarm_rule_def / alarm_rule_override（deploy/db/init/99zb-alarm-rules.sql）。
- 种子：`python -m newco.alarm_rules seed` 把 config/alarm-rules.yaml + 场景配置的 alarms 写进库。
  - ALARM_RULES_SOURCE = yaml（缺省）：YAML 是真相，全量同步（新增、更新、删掉 YAML 里已没有的种子行），之后 check 应恒为零差异。
  - ALARM_RULES_SOURCE = db：库是真相，只插新规则；已有行没人改过（params = seed_params）时跟随 YAML，改过的保留并报告。
- 解析：load_db(c) 从库拼出与 alarm-rules.yaml 同形的快照（另带 `_scenes`），交给 diag_task.rules_for 合并——两种来源走同一个
  合并函数，判定逻辑不变。
- 比对：`python -m newco.alarm_rules check` 逐站比 rules_for(YAML) 与 rules_for(库)，有差异非零退出（关口 H 切换前的硬条件）。

ALARM_RULES_SOURCE 只决定评估 / 显示读哪一边；eval_interval_s、merge_window_s 两个全局参数仍读 YAML。
场景规则（冷站）的阈值本段已入库，但判定仍读场景 YAML（scene.eval_alarms），库里只用于防抖参数和显示文案；第 19 段再改。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import time as _time

from . import scene as scene_mod
from .diag_task import RULE_MODULE, load_yaml, rules_for

log = logging.getLogger("alarm_rules")
SOURCES = ("yaml", "db")
USER_RULE_PREFIX = "ur_"   # 自动化规则产出的告警 rule = ur_<规则 id>；diag_task.open_alarms 排除它们


def source() -> str:
    v = (os.environ.get("ALARM_RULES_SOURCE") or "yaml").strip().lower()
    if v not in SOURCES:
        log.warning("ALARM_RULES_SOURCE=%r 不认识，按 yaml", v)
        return "yaml"
    return v


# ---------------- YAML → 种子行（纯函数，单测直接测） ----------------
def scene_stations() -> list[str]:
    """stations.yaml:modules 里非默认模块、且有场景配置的站码。"""
    mods = scene_mod._stations_cfg().get("modules") or {}
    return [c for c, m in mods.items() if m != scene_mod.DEFAULT_MODULE and scene_mod.load_scene(c)]


def scene_rule_rows(code: str, sc: dict) -> list[dict]:
    """场景配置 alarms → 每个规则名一行（同名多条取第一条的键；数值类键各条不一致 → ValueError）。"""
    rows, first, bad = [], {}, []
    for r in sc.get("alarms") or []:
        k = r["rule"]
        if k not in first:
            first[k] = r
            rows.append({"code": k, "scope": "scene", "module": scene_mod.module_of(code), "scene": code,
                         "sort": len(rows), "params": {p: r[p] for p in scene_mod.RULE_PARAM_KEYS if p in r}})
        else:
            for p in scene_mod.RULE_CONSISTENT_KEYS:
                if r.get(p) != first[k].get(p):
                    bad.append(f"{code}:{k}.{p}（{first[k].get(p)!r} ≠ {r.get(p)!r}，subject {r.get('subject')}）")
    if bad:
        raise ValueError("场景规则同名多条参数不一致，入库会丢信息：" + "；".join(bad))
    return rows


def seed_rows(rules_yaml: dict, scenes: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """→ (规则定义行, 站级覆盖行)。覆盖行带 station_code，入库时换成 station_id。"""
    defs = []
    for i, (k, v) in enumerate(rules_yaml["rules"].items()):
        if k not in RULE_MODULE:
            raise ValueError(f"规则 {k} 没在 diag_task.RULE_MODULE 里登记模块，不能入库")
        m = RULE_MODULE[k]
        defs.append({"code": k, "scope": "platform" if m == "platform" else "scene", "module": m, "scene": None,
                     "sort": i, "params": dict(v)})
    for code, sc in scenes.items():
        defs.extend(scene_rule_rows(code, sc))
    for d in defs:   # ur_ 前缀留给自动化规则（alarm.rule = 'ur_<规则 id>'，自动化 A 期 §4.3），内置 / 场景规则不能占用
        if d["code"].startswith(USER_RULE_PREFIX):
            raise ValueError(f"规则 {d['code']} 以 {USER_RULE_PREFIX} 开头，这个前缀留给自动化规则，不能入库")
    ovs = []
    for code, rs in (rules_yaml.get("stations") or {}).items():
        for k, v in (rs or {}).items():
            ovs.append({"rule_code": k, "station_code": code, "params": dict(v) if v is not None else {},
                        "enabled": v is not None})
    return defs, ovs


def snapshot_from_rows(defs: list[dict], ovs: list[dict]) -> dict:
    """库里的行（已按 sort、id 排好）→ 与 alarm-rules.yaml 同形的快照。停用的规则定义不进快照。"""
    snap: dict = {"rules": {}, "stations": {}, "_scenes": {}}
    for d in defs:
        if not d.get("enabled", True) or d["scope"] == "model":   # 型号默认规则第 19 段才求值
            continue
        if d["scope"] == "scene" and d.get("scene"):
            snap["_scenes"].setdefault(d["scene"], {})[d["code"]] = dict(d["params"])
        else:
            snap["rules"][d["code"]] = {**d["params"], "_module": d["module"]}
    for o in ovs:
        snap["stations"].setdefault(o["station_code"], {})[o["rule_code"]] = dict(o["params"]) if o["enabled"] else None
    return snap


def yaml_snapshot() -> dict:
    return load_yaml("alarm-rules.yaml")


# ---------------- 库 ----------------
DEF_COLS = "code, scope, module, scene, sort, params, enabled"


def load_db(c) -> dict:
    defs = [dict(zip(("code", "scope", "module", "scene", "sort", "params", "enabled"), r)) for r in c.execute(
        f"SELECT {DEF_COLS} FROM alarm_rule_def ORDER BY sort, id").fetchall()]
    ovs = [dict(zip(("rule_code", "station_code", "params", "enabled"), r)) for r in c.execute(
        "SELECT o.rule_code, s.code, o.params, o.enabled FROM alarm_rule_override o JOIN station s ON s.id = o.station_id "
        "WHERE o.scope_type = 'station' ORDER BY o.id").fetchall()]
    return snapshot_from_rows(defs, ovs)


def _j(v):
    from psycopg.types.json import Jsonb
    return Jsonb(v)


def seed(c, mode: str | None = None, rules_yaml: dict | None = None, scenes: dict | None = None) -> dict:
    """YAML → 库（一个事务）。mode 缺省 = 当前 ALARM_RULES_SOURCE。返回计数和「库里改过、没跟随 YAML」的清单。"""
    mode = mode or source()
    rules_yaml = rules_yaml if rules_yaml is not None else yaml_snapshot()
    if scenes is None:
        scenes = {code: scene_mod.load_scene(code) for code in scene_stations()}
    defs, ovs = seed_rows(rules_yaml, scenes)
    st_ids = dict(c.execute("SELECT code, id FROM station").fetchall())
    out = {"mode": mode, "def_insert": 0, "def_update": 0, "def_delete": 0, "ov_insert": 0, "ov_update": 0, "ov_delete": 0,
           "kept_edited": [], "skipped_station": []}
    with c.transaction():
        c.execute("SELECT pg_advisory_xact_lock(%s)", (0x6E6172_15,))
        keys = set()
        for d in defs:
            key = (d["code"], d["scope"], d["scene"] or "")
            keys.add(key)
            row = c.execute("SELECT id, params, seed_params, enabled FROM alarm_rule_def WHERE code = %s AND scope = %s "
                            "AND coalesce(scene, '') = %s AND model_variant_id IS NULL FOR UPDATE", key).fetchone()
            if row is None:
                c.execute("INSERT INTO alarm_rule_def (code, scope, module, scene, sort, params, seed_params) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                          (d["code"], d["scope"], d["module"], d["scene"], d["sort"], _j(d["params"]), _j(d["params"])))
                out["def_insert"] += 1
                continue
            rid, params, seed_params, enabled = row
            follow = mode == "yaml" or (params == seed_params and enabled)
            if not follow:
                if seed_params != d["params"]:
                    out["kept_edited"].append(f"规则 {d['code']}（{d['scene'] or d['scope']}）")
                c.execute("UPDATE alarm_rule_def SET seed_params = %s WHERE id = %s AND seed_params IS DISTINCT FROM %s",
                          (_j(d["params"]), rid, _j(d["params"])))
                continue
            n = c.execute("UPDATE alarm_rule_def SET module = %s, sort = %s, params = %s, seed_params = %s, enabled = true "
                          "WHERE id = %s AND (module, sort, params, seed_params, enabled) IS DISTINCT FROM (%s, %s, %s, %s, true)",
                          (d["module"], d["sort"], _j(d["params"]), _j(d["params"]), rid,
                           d["module"], d["sort"], _j(d["params"]), _j(d["params"]))).rowcount
            out["def_update"] += n
        if mode == "yaml":   # YAML 里已经没有的种子行删掉（只删种子写的 seed_params 非空的行；型号默认规则不归种子管）
            for rid, code, scope, scene in c.execute(
                    "SELECT id, code, scope, coalesce(scene, '') FROM alarm_rule_def WHERE scope <> 'model' "
                    "AND seed_params IS NOT NULL ORDER BY id").fetchall():
                if (code, scope, scene) not in keys:
                    c.execute("DELETE FROM alarm_rule_def WHERE id = %s", (rid,))
                    out["def_delete"] += 1
        okeys = set()
        for o in ovs:
            sid = st_ids.get(o["station_code"])
            if sid is None:
                out["skipped_station"].append(o["station_code"])
                continue
            okeys.add((o["rule_code"], sid))
            row = c.execute("SELECT id, params, enabled, seed_params, seed_enabled FROM alarm_rule_override "
                            "WHERE rule_code = %s AND station_id = %s AND device_id IS NULL FOR UPDATE",
                            (o["rule_code"], sid)).fetchone()
            if row is None:
                c.execute("INSERT INTO alarm_rule_override (rule_code, scope_type, station_id, params, enabled, seed_params, "
                          "seed_enabled, reason) VALUES (%s, 'station', %s, %s, %s, %s, %s, '种子：config/alarm-rules.yaml')",
                          (o["rule_code"], sid, _j(o["params"]), o["enabled"], _j(o["params"]), o["enabled"]))
                out["ov_insert"] += 1
                continue
            rid, params, enabled, sp, se = row
            follow = mode == "yaml" or (params == sp and enabled == se)
            if not follow:
                if (sp, se) != (o["params"], o["enabled"]):
                    out["kept_edited"].append(f"覆盖 {o['station_code']}:{o['rule_code']}")
                c.execute("UPDATE alarm_rule_override SET seed_params = %s, seed_enabled = %s WHERE id = %s "
                          "AND (seed_params, seed_enabled) IS DISTINCT FROM (%s, %s)",
                          (_j(o["params"]), o["enabled"], rid, _j(o["params"]), o["enabled"]))
                continue
            n = c.execute("UPDATE alarm_rule_override SET params = %s, enabled = %s, seed_params = %s, seed_enabled = %s "
                          "WHERE id = %s AND (params, enabled, seed_params, seed_enabled) IS DISTINCT FROM (%s, %s, %s, %s)",
                          (_j(o["params"]), o["enabled"], _j(o["params"]), o["enabled"], rid,
                           _j(o["params"]), o["enabled"], _j(o["params"]), o["enabled"])).rowcount
            out["ov_update"] += n
        if mode == "yaml":   # 只删种子写的站级覆盖（seed_params 非空）；第 19 段界面写的覆盖 seed_params 为空，不动
            for rid, rc, sid in c.execute("SELECT id, rule_code, station_id FROM alarm_rule_override "
                                          "WHERE scope_type = 'station' AND seed_params IS NOT NULL ORDER BY id").fetchall():
                if (rc, sid) not in okeys:
                    c.execute("DELETE FROM alarm_rule_override WHERE id = %s", (rid,))
                    out["ov_delete"] += 1
    return out


def diff(a: dict, b: dict) -> list[str]:
    """两份生效规则（rule → 参数）的逐项差异。"""
    out = []
    for k in sorted(set(a) | set(b)):
        if k not in a:
            out.append(f"{k}: 只在库里")
        elif k not in b:
            out.append(f"{k}: 只在 YAML 里")
        elif a[k] != b[k]:
            for p in sorted(set(a[k]) | set(b[k])):
                if a[k].get(p, "<无>") != b[k].get(p, "<无>"):
                    out.append(f"{k}.{p}: YAML {a[k].get(p, '<无>')!r} ≠ 库 {b[k].get(p, '<无>')!r}")
    return out


def check(c, codes: list[str] | None = None) -> dict[str, list[str]]:
    """逐站比 rules_for(YAML) 与 rules_for(库)。codes 缺省 = 库里全部站。返回 {站码: 差异}（只含有差异的站）。"""
    y, d = yaml_snapshot(), load_db(c)
    codes = codes if codes is not None else [r[0] for r in c.execute("SELECT code FROM station ORDER BY id").fetchall()]
    return {code: x for code in codes if (x := diff(rules_for(y, code), rules_for(d, code)))}


# ---------------- 运行时：评估 / 显示读哪边 ----------------
class Source:
    """每轮评估取一次快照。db 模式读库失败：沿用上一份；从没读成过就退回 YAML（都记日志）。
    snapshot() 返回 (快照, fresh)：fresh = False 表示这是回退值，调用方不要据此判断「参数变了」。"""

    def __init__(self, pool=None, mode: str | None = None):
        self.pool, self.mode = pool, mode or source()
        self.last: dict | None = None
        self.yaml = yaml_snapshot() if self.mode != "db" else None   # yaml 模式同上线前：进程启动时读一次

    def snapshot(self, c=None) -> tuple[dict, bool]:
        if self.mode != "db":
            return self.yaml, True
        try:
            if c is not None:
                snap = load_db(c)
            else:
                with self.pool.connection() as conn:
                    snap = load_db(conn)
            self.last = snap
            return snap, True
        except Exception:  # noqa: BLE001
            log.exception("读告警规则库失败，%s", "沿用上一份" if self.last else "退回 YAML")
            if self.last is None and self.yaml is None:
                self.yaml = yaml_snapshot()
            return (self.last if self.last is not None else self.yaml), False


_api_cache: dict = {"t": 0.0, "snap": None}


def api_snapshot(pool) -> dict:
    """api 显示用的快照（yaml 模式每次读 YAML，同现状；db 模式缓存 10 s）。"""
    if source() != "db":
        return yaml_snapshot()
    now = _time.monotonic()
    if _api_cache["snap"] is None or now - _api_cache["t"] > 10:
        snap, _ = Source(pool, "db").snapshot()
        _api_cache.update(t=now, snap=snap)
    return _api_cache["snap"]


def fingerprint(rules: dict) -> dict[str, str]:
    """生效规则 → {rule: 参数哈希}（参数变了才变）。"""
    return {k: hashlib.sha1(json.dumps(v, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
            for k, v in rules.items()}


def changed_rules(old: dict[str, str] | None, new: dict[str, str]) -> set[str]:
    """参数变了的规则。第一次见（old 为空）不算变；新出现 / 被停用的规则不算「参数变了」。"""
    if not old:
        return set()
    return {k for k, h in new.items() if k in old and old[k] != h}


def reset_debounce(changed: set[str], first_true: dict, last_true: dict, open_keys, now_mono: float) -> None:
    """§5.1：规则参数改了 → 这条规则各实例的防抖计时清零重来；已开的告警不关，恢复计时从现在起重算。"""
    if not changed:
        return
    for k in [k for k in first_true if k[0] in changed]:
        first_true.pop(k, None)
    for k in open_keys:
        if k[0] in changed:
            last_true[k] = now_mono


# ---------------- 命令行 ----------------
def _connect():
    from psycopg import connect

    from .registry import _dsn   # 与 import-models / siteconf 同一套连接参数（REGISTRY_DSN、DB_PORT）
    return connect(_dsn(), autocommit=True)


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("seed", "check"):
        print("用法：python -m newco.alarm_rules seed|check（在 api 容器里跑，用 api 库账号）", file=sys.stderr)
        return 2
    with _connect() as c:
        if argv[0] == "seed":
            r = seed(c)
            print(f"alarm-rules seed（{r['mode']}）：规则 +{r['def_insert']} ~{r['def_update']} -{r['def_delete']}，"
                  f"站级覆盖 +{r['ov_insert']} ~{r['ov_update']} -{r['ov_delete']}")
            for x in r["kept_edited"]:
                print(f"  库里改过、没跟随 YAML：{x}")
            for x in sorted(set(r["skipped_station"])):
                print(f"  库里没有站 {x}，它的覆盖没入库")
            return 0
        bad = check(c)
        if not bad:
            print("alarm-rules check：各站库里的生效规则与 YAML 逐项相同")
            return 0
        for code, lines in bad.items():
            print(f"alarm-rules check：{code} 有 {len(lines)} 处不同")
            for x in lines:
                print(f"  {x}")
        if source() == "db":   # 库已是真相：差异是界面上改过的，只报告
            print("alarm-rules check：ALARM_RULES_SOURCE = db，库为准，以上差异仅供参考")
            return 0
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
