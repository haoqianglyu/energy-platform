"""场景模块（方案 v3 修订 §4）：站点 → 模块（config/stations.yaml:modules，缺省 aircomp），模块站点配置 config/scenes/{站码}.yaml。

一份场景配置（以冷站为例，config/scenes/st-chiller-01.yaml）：
  module    模块名（chiller）
  notice    站点常驻提示（如「模拟数据 · 夏季设计日工况」）
  refs      角色名 → 测点 device:key（公式只认角色名，换站只改这里）
  derived   派生测点 {id: {label, unit, dp, expr, kind, basis, agg?}}：expr 是受限表达式（不是 eval，只允许四则、比较、
            and/or/not、条件表达式和白名单函数），可引用 refs 角色名和其它派生测点；任一输入缺失 / 质量差 → 结果为空（None），
            分母过小 → 空。agg: {num, den} 表示历史聚合时按「分子均值 / 分母均值」（∫Q / ∫P，Codex 6），否则取均值。
  kpis      总览 KPI 卡；process 实时工况条；trends 总览趋势图；alarms 模块告警规则（newco/diag_task.py 评估）
派生测点在 api 里有三种用法（同一套表达式）：实时（最新值）、历史曲线（按时间格逐格算）、告警（diag_task）。
"""
from __future__ import annotations

import ast
import math
import operator
from functools import lru_cache
from pathlib import Path

import yaml

from .psychro import wet_bulb_stull

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
DEFAULT_MODULE = "aircomp"


@lru_cache(maxsize=1)
def _stations_cfg() -> dict:
    return yaml.safe_load((CONFIG_DIR / "stations.yaml").read_text(encoding="utf-8")) or {}


def module_of(code: str) -> str:
    return (_stations_cfg().get("modules") or {}).get(code, DEFAULT_MODULE)


@lru_cache(maxsize=16)
def load_scene(code: str) -> dict | None:
    """站点场景配置（没有 → None：空压站等老站点走原逻辑）。配置错误直接抛（启动 / 单测时就能发现）。"""
    f = CONFIG_DIR / "scenes" / f"{code}.yaml"
    if not f.is_file():
        return None
    sc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    sc.setdefault("refs", {})
    sc.setdefault("derived", {})
    sc["_compiled"] = {k: compile_expr(v["expr"]) for k, v in sc["derived"].items()}
    order = _topo(sc)
    sc["_order"] = order
    return sc


# ---------------- 受限表达式 ----------------
def _ratio(a, b, min_den=1e-9):
    """a / b；分母 |b| < min_den → None（停机、低负荷时不给 COP 之类的比值）。"""
    if a is None or b is None or abs(b) < min_den:
        return None
    return a / b


def _when(cond, v, other=None):
    return v if cond else other


def _agg(fn):
    def f(*xs):
        xs = [x for x in xs if x is not None]
        return fn(xs) if xs else None
    return f


FUNCS = {
    "ratio": _ratio, "when": _when, "wetbulb": lambda t, rh: wet_bulb_stull(t, rh),
    "abs": abs, "max": _agg(max), "min": _agg(min), "sum": _agg(sum), "avg": _agg(lambda xs: sum(xs) / len(xs)),
    "on": lambda x, thr=0.5: 1.0 if x >= thr else 0.0,   # 运行状态 0/1（读数可能是 0.0 / 1.0）
}
_NULL_OK = {"when", "max", "min", "sum", "avg", "ratio"}   # 这些函数自己处理 None；其它函数 / 运算遇 None → None
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow}
_CMP = {ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Eq: operator.eq, ast.NotEq: operator.ne}


class ExprError(ValueError):
    pass


def compile_expr(src: str) -> ast.AST:
    tree = ast.parse(src, mode="eval")
    for n in ast.walk(tree):
        ok = isinstance(n, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name,
                            ast.Constant, ast.Load, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, *_BIN, *_CMP))
        if not ok:
            raise ExprError(f"表达式不允许 {type(n).__name__}：{src}")
        if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id in FUNCS and not n.keywords):
            raise ExprError(f"只允许函数 {sorted(FUNCS)}：{src}")
        if isinstance(n, ast.Constant) and not isinstance(n.value, (int, float)):
            raise ExprError(f"只允许数字常量：{src}")
    return tree.body


def names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id not in FUNCS}


def evaluate(node: ast.AST, env: dict):
    """env：名字 → 数值或 None。None 传播；除零 / 溢出 / 非有限 → None。"""
    def ev(n):
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Name):
            return env.get(n.id)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.Not):
                return None if v is None else float(not v)
            return None if v is None else (-v if isinstance(n.op, ast.USub) else v)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            try:
                r = _BIN[type(n.op)](a, b)
            except (ZeroDivisionError, OverflowError, ValueError):
                return None
            return r if isinstance(r, (int, float)) and math.isfinite(r) else None
        if isinstance(n, ast.Compare):
            a = ev(n.left)
            for op, rhs in zip(n.ops, n.comparators):
                b = ev(rhs)
                if a is None or b is None:
                    return None
                if not _CMP[type(op)](a, b):
                    return 0.0
                a = b
            return 1.0
        if isinstance(n, ast.BoolOp):
            vals = [ev(v) for v in n.values]
            if any(v is None for v in vals):
                return None
            return float(all(vals)) if isinstance(n.op, ast.And) else float(any(vals))
        if isinstance(n, ast.IfExp):
            c = ev(n.test)
            if c is None:
                return None
            return ev(n.body) if c else ev(n.orelse)
        if isinstance(n, ast.Call):
            fname = n.func.id
            args = [ev(a) for a in n.args]
            if fname not in _NULL_OK and any(a is None for a in args):
                return None
            if fname == "when" and args and args[0] is None:
                return None
            try:
                r = FUNCS[fname](*args)
            except (ZeroDivisionError, OverflowError, ValueError, TypeError):
                return None
            return None if r is None or not math.isfinite(r) else float(r)
        raise ExprError(type(n).__name__)
    return ev(node)


def _topo(sc: dict) -> list[str]:
    """派生测点按依赖排序；依赖环 / 未知名字 → 抛错（配置校验，Codex 5）。"""
    comp, refs = sc["_compiled"], sc["refs"]
    order, state = [], {}

    def visit(k, path):
        if state.get(k) == 2:
            return
        if state.get(k) == 1:
            raise ExprError(f"派生测点依赖成环：{' → '.join(path + [k])}")
        state[k] = 1
        for nm in names_in(comp[k]):
            if nm in comp:
                visit(nm, path + [k])
            elif nm not in refs:
                raise ExprError(f"派生测点 {k} 引用了未知名字 {nm}（refs / derived 里都没有）")
        state[k] = 2
        order.append(k)
    for k in comp:
        visit(k, [])
    return order


def inputs_of(sc: dict, ids: list[str]) -> set[str]:
    """计算这些派生测点需要的 refs 角色名（递归）。"""
    comp, out, seen = sc["_compiled"], set(), set()

    def walk(k):
        if k in seen:
            return
        seen.add(k)
        for nm in names_in(comp[k]):
            if nm in comp:
                walk(nm)
            else:
                out.add(nm)
    for k in ids:
        walk(k)
    return out


def compute_all(sc: dict, values: dict) -> dict:
    """values：角色名 → 数值 / None。返回 角色名 + 派生 id → 数值 / None（派生按依赖顺序算）。"""
    env = dict(values)
    for k in sc["_order"]:
        env[k] = evaluate(sc["_compiled"][k], env)
    return env


def ref_values(sc: dict, latest: dict) -> dict:
    """latest：device:key → 数值（已按质量 / 新鲜度筛过，坏值 None）。→ 角色名 → 数值。"""
    return {role: latest.get(ref) for role, ref in sc["refs"].items()}


def derived_meta(sc: dict, did: str) -> dict:
    d = sc["derived"][did]
    return {"id": f"calc:{did}", "key": did, "name": d["label"], "unit": d.get("unit", ""), "dp": d.get("dp", 2),
            "kind": d.get("kind", "computed"), "basis": d.get("basis") or d["expr"], "agg": d.get("agg")}


def fmt(v, dp=1):
    return None if v is None else round(float(v), dp)


def grade(v, scale: list | None):
    """标尺：[[上限, 名称, 色], …]（按值从小到大），返回第一个 v < 上限的。"""
    if v is None or not scale:
        return None
    for hi, name, tone in scale:
        if hi is None or v < hi:
            return {"name": name, "tone": tone}
    return None


# ---------------- 历史：派生测点逐格计算（api 历史曲线、诊断发现共用） ----------------
def derived_series(c, station_id: int, sc: dict, did: str, t0, t1, bucket: int) -> list[list]:
    """派生测点历史：在基础格（≤ 2 h：原始数据 10 s 对齐；更长：telemetry_1m 每分钟）上逐格代公式，再聚合到显示粒度。
    带 agg（比值类：EER、COP、kW/RT）的按「分子之和 / 分母之和」聚合（∫Q / ∫P），其余取均值（Codex 6）。"""
    d = sc["derived"][did]
    agg = d.get("agg")
    want = [did] + ([agg["num"], agg["den"]] if agg else [])
    roles = inputs_of(sc, [w for w in want if w in sc["derived"]]) | {w for w in want if w in sc["refs"]}
    if not roles:
        return []
    refs = {r: sc["refs"][r] for r in roles}
    pid = {f"{a}:{b}": i for i, a, b in c.execute(
        "SELECT p.id, d.code, p.key FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s "
        "AND d.code || ':' || p.key = ANY(%s)", (station_id, list(set(refs.values())))).fetchall()}
    ids = list(pid.values())
    if not ids:
        return []
    base = 10 if bucket == 0 else 60
    if bucket == 0:
        rows = c.execute(
            "SELECT point_id, (extract(epoch FROM time_bucket(INTERVAL '10 seconds', time)) * 1000)::bigint, "
            "  avg(value) FILTER (WHERE quality = 'GOOD') FROM telemetry WHERE point_id = ANY(%s) AND time >= %s AND time < %s "
            "GROUP BY 1, 2", (ids, t0, t1)).fetchall()
    else:
        rows = c.execute(
            "SELECT point_id, (extract(epoch FROM bucket) * 1000)::bigint, avg FROM telemetry_1m "
            "WHERE point_id = ANY(%s) AND bucket >= %s AND bucket < %s", (ids, t0, t1)).fetchall()
    by_t: dict[int, dict] = {}
    rid = {v: k for k, v in pid.items()}
    for p, t, v in rows:
        by_t.setdefault(t, {})[rid[p]] = None if v is None else float(v)
    comp = sc["_compiled"]
    out_b: dict[int, list] = {}
    step = (bucket or base) * 1000
    for t in sorted(by_t):
        vals = {role: by_t[t].get(ref) for role, ref in refs.items()}
        env = compute_all(sc, vals) if comp else vals
        v = env.get(did)
        bk = t - t % step
        cell = out_b.setdefault(bk, [[], 0.0, 0.0])
        if agg:
            n_, d_ = env.get(agg["num"]), env.get(agg["den"])
            if n_ is not None and d_ is not None and v is not None:
                cell[1] += n_
                cell[2] += d_
                cell[0].append(v)
        elif v is not None:
            cell[0].append(v)
    res = []
    for bk in sorted(out_b):
        vs, sn, sd = out_b[bk]
        if not vs:
            continue
        if agg:
            r = sn / sd if sd else None
            if r is not None and agg.get("scale"):
                r *= agg["scale"]
        else:
            r = sum(vs) / len(vs)
        res.append([bk, r, min(vs), max(vs), float(len(vs) * base)])
    return res


# ---------------- 告警（diag_task 每 eval_interval_s 调一次） ----------------
_OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


@lru_cache(maxsize=256)
def _cexpr(src: str):
    return compile_expr(src)


def eval_alarms(sc: dict, env: dict, open_keys: set, staging_recent: bool) -> tuple[dict, set]:
    """场景告警（三态，Codex 7）：返回 (成立的 {(rule, subject): 告警内容}, 未知的 {(rule, subject)})。
    - when 不成立 → 不成立（例如停机后供水温度告警自动恢复）；when / value 缺数 → 未知（已开的保持，不新开、不恢复）
    - 已开的告警用恢复阈值 clear 判断（滞回）
    - suppress_after_staging_s：最近加减机 → 未知（Fable 10）"""
    active, unknown = {}, set()
    for r in sc.get("alarms") or []:
        k = (r["rule"], r["subject"])
        if r.get("suppress_after_staging_s") and staging_recent:
            unknown.add(k)
            continue
        if r.get("when"):
            w = evaluate(_cexpr(r["when"]), env)
            if w is None:
                unknown.add(k)
                continue
            if not w:
                continue
        v = evaluate(_cexpr(str(r["value"])), env)
        if v is None:
            unknown.add(k)
            continue
        is_open = k in open_keys
        thr = float(r["clear"] if is_open and r.get("clear") is not None else r["threshold"])
        if not _OPS[r["op"]](v, thr):
            continue
        u = r.get("unit", "")
        if r.get("bool"):
            desc = f"{r.get('label', '')}：故障信号 = 1"
        elif r.get("pct"):
            desc = f"{r.get('label', '')} {v * 100:.0f} %（{r['op']} {float(r['threshold']) * 100:.0f} %）"
        else:
            desc = f"{r.get('label', '')} {v:.1f} {u}（阈值 {r['op']} {float(r['threshold']):g} {u}）".replace("  ", " ")
        if active.get(k) is None or r["severity"] == "critical":
            active[k] = {"severity": r["severity"], "title": r["title"], "desc": desc, "value": round(v, 3),
                         "threshold": float(r["threshold"])}
    return active, unknown - set(active)


# 场景规则入库（第 15 段）：同名规则按第一条存这些键；数值类键各条必须一致（种子时校验，不一致报错）
RULE_PARAM_KEYS = ("title", "severity", "op", "threshold", "clear", "unit", "label", "when", "bool", "pct",
                   "min_duration_s", "clear_after_s", "suppress_after_staging_s")
RULE_CONSISTENT_KEYS = ("severity", "op", "threshold", "clear", "min_duration_s", "clear_after_s", "suppress_after_staging_s")


def rule_param_entry(r: dict) -> dict:
    """一条场景告警（或库里存的同名规则原始参数）→ {min_duration_s, clear_after_s, text, clear_text, suppress}。"""
    u = r.get("unit", "")
    cond = "故障信号 = 1" if r.get("bool") else f"{r.get('label', '')} {r['op']} {r['threshold']:g}{(' ' + u) if u else ''}"
    clr = "故障信号 = 0" if r.get("bool") else f"回到 {r.get('clear', r['threshold']):g}{(' ' + u) if u else ''}"
    return {"min_duration_s": r.get("min_duration_s", 0), "clear_after_s": r.get("clear_after_s", 30),
            "text": f"{cond}{'（' + r['when'] + ' 时才判）' if r.get('when') else ''}", "clear_text": clr,
            "suppress": r.get("suppress_after_staging_s")}


def alarm_rule_params(sc: dict) -> dict:
    """rule → {min_duration_s, clear_after_s}（同名规则取第一条；给 apply_alarms 做防抖）。"""
    out = {}
    for r in sc.get("alarms") or []:
        if r["rule"] not in out:
            out[r["rule"]] = rule_param_entry(r)
    return out


def latest_env(c, station_id: int, sc: dict) -> dict:
    """场景派生量（最新 GOOD 值，超时视为缺数）。diag_task 用；api 有带缓存的同口径版本。"""
    refs = sorted(set(sc["refs"].values()))
    rows = c.execute(
        "SELECT d.code || ':' || p.key, l.value, l.quality, extract(epoch FROM now() - l.time), p.expected_interval_s "
        "FROM point p JOIN device d ON d.id = p.device_id "
        "LEFT JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
        "  AND t.time > now() - interval '5 minutes' ORDER BY time DESC LIMIT 1) l ON true "
        "WHERE d.station_id = %s AND d.code || ':' || p.key = ANY(%s)", (station_id, refs)).fetchall()
    latest = {r[0]: (float(r[1]) if r[1] is not None and r[2] == "GOOD" and r[3] is not None
                     and float(r[3]) <= max(15.0, 3 * float(r[4] or 1)) else None) for r in rows}
    return compute_all(sc, ref_values(sc, latest))


def staging_recent(c, station_id: int, sc: dict, window_s: float = 900) -> bool:
    """最近 window_s 内运行台数有变化（任一 staging_refs 测点出现过不同取值）。"""
    refs = [sc["refs"][r] for r in sc.get("staging_refs") or [] if r in sc["refs"]]
    if not refs:
        return False
    n = c.execute(
        "SELECT count(*) FROM (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
        "JOIN telemetry t ON t.point_id = p.id AND t.time > now() - make_interval(secs => %s) AND t.quality = 'GOOD' "
        "WHERE d.station_id = %s AND d.code || ':' || p.key = ANY(%s) GROUP BY p.id HAVING count(DISTINCT round(t.value)) > 1) x",
        (window_s, station_id, refs)).fetchone()[0]
    return n > 0
