"""型号库：点表版本校验 + 从 config/pointmap.yaml 导入（设备与告警管理计划 §2.1、§2.6 第 2 步）。

    python -m newco.registry import-models [--file config/pointmap.yaml]   # 幂等：按模板名 + 内容判重

连库参数同 api（DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD），也可用 REGISTRY_DSN 覆盖。deploy.sh 在迁移后、
api 容器里调用（newco_api 账号对型号库四张表有写权限）。

点表内容（model_profile.content）就是 pointmap.yaml 的一个模板，另可带 range（测点量程）、params（实例参数）、alarms（型号默认告警）。
模板头上的 brand（品牌编码）、model（厂家型号）、type（类别编码）是映射依据，不进 content。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from . import pointmap
from .device_types import KEYS

ROOT = Path(__file__).resolve().parent.parent
POINTMAP = ROOT / "config" / "pointmap.yaml"
HEADER = ("brand", "model", "type")   # 映射字段，不进点表内容
DRIVERS = ("modbus", "lorawan", "miot")
ALARM_OPS = (">", ">=", "<", "<=")


def driver_of(content: dict) -> str:
    return str(content.get("driver") or content.get("transport") or "modbus")


def template_content(td: dict) -> dict:
    return {k: v for k, v in td.items() if k not in HEADER}


def validate_profile(content) -> list[str]:
    """发布前校验，返回问题清单（空 = 通过）。每条都指出是哪个测点 / 地址。
    形状不对（addr 是字符串、key 是列表……）时不抛异常，统一成一条错误：型号详情对每个版本都调它，抛了就整页 500。"""
    try:
        return _validate_profile(content)
    except Exception as e:   # noqa: BLE001
        return [f"点表结构错误：{type(e).__name__}: {e}"]


def _validate_profile(content) -> list[str]:
    if not isinstance(content, dict):
        return ["点表内容必须是对象"]
    errs: list[str] = []
    drv = driver_of(content)
    if drv not in DRIVERS:
        errs.append(f"driver {drv!r} 不支持（{' / '.join(DRIVERS)}）")
    pts = content.get("points")
    if not isinstance(pts, list) or not pts:
        return errs + ["points 不能为空"]
    try:   # 和网关 / 模拟器用同一段解析，解析不了的点表网关也读不了
        pointmap._load_templates({"templates": {"_": content}})
    except Exception as e:   # noqa: BLE001  解析器抛 KeyError / ValueError / TypeError 都算格式错
        errs.append(f"点表格式错误：{type(e).__name__}: {e}")
    polls = content.get("polls") or []
    seen: dict[str, int] = {}
    spans: list[tuple[object, int, int, str]] = []
    for i, p in enumerate(pts):
        if not isinstance(p, dict):
            errs.append(f"points[{i}] 必须是对象")
            continue
        key = p.get("key")
        if key not in KEYS:
            errs.append(f"测点 {key!r} 不在标准 key 字典（device_types.KEYS）里")
        elif str(p.get("unit", "")) != KEYS[key][0]:
            errs.append(f"测点 {key} 的单位 {p.get('unit', '')!r} 与字典不一致（应为 {KEYS[key][0]!r}）")
        if key in seen:
            errs.append(f"测点 {key} 重复（points[{seen[key]}] 与 points[{i}]）")
        seen.setdefault(key, i)
        rng = p.get("range")
        if rng is not None and not (isinstance(rng, list) and len(rng) == 2
                                    and all(isinstance(x, (int, float)) for x in rng) and rng[0] < rng[1]):
            errs.append(f"测点 {key} 的 range 必须是 [下限, 上限] 且下限 < 上限")
        if drv == "modbus" and "addr" in p:
            a = p["addr"]
            n = pointmap.REG_COUNT.get(p.get("type"), 1)
            fc = next((pl.get("fc") for pl in polls if pl.get("start", 0) <= a < pl.get("start", 0) + pl.get("count", 0)), None)
            if fc is None:
                errs.append(f"测点 {key} 的地址 0x{a:04X} 不在任何 polls 范围内")
            spans.append((fc, a, a + n, key))
    spans.sort(key=lambda s: (str(s[0]), s[1]))
    for x, y in zip(spans, spans[1:]):
        if x[0] == y[0] and y[1] < x[2]:
            errs.append(f"测点 {x[3]} 与 {y[3]} 地址重叠（0x{x[1]:04X} / 0x{y[1]:04X}）")
    alarms = content.get("alarms") or []
    if not isinstance(alarms, list):
        errs.append("alarms 必须是列表")
        alarms = []
    for j, al in enumerate(alarms):
        if not isinstance(al, dict):
            errs.append(f"alarms[{j}] 必须是对象")
            continue
        code = al.get("code") or f"alarms[{j}]"
        if al.get("key") not in seen:
            errs.append(f"告警 {code} 引用的测点 {al.get('key')!r} 不在本点表里")
        if al.get("type", "threshold") == "threshold" and al.get("op") not in ALARM_OPS:
            errs.append(f"告警 {code} 的 op 必须是 {' / '.join(ALARM_OPS)}")
        b = al.get("bounds")
        thr = al.get("threshold")
        if b is not None and isinstance(thr, (int, float)) and isinstance(b, list) and len(b) == 2 and not b[0] <= thr <= b[1]:
            errs.append(f"告警 {code} 的默认阈值 {thr} 不在可调范围 {b} 内")
    params = content.get("params")
    if params is not None and not isinstance(params, dict):
        errs.append("params 必须是对象")
    return errs


def load_templates(path: Path = POINTMAP) -> dict[str, dict]:
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("templates") or {}


def import_models(c, templates: dict[str, dict]) -> dict:
    """每个模板 → 一个型号（active，verify=manual）+ 一个已发布的点表版本。幂等：型号按模板名对上；
    该型号下已有内容完全相同的版本就不新增；内容变了 → 追加一个新版本（旧版本不动）。返回计数。"""
    out = {"models": 0, "profiles": 0, "unchanged": 0}
    problems = {name: validate_profile(template_content(td)) for name, td in templates.items()}
    bad = {k: v for k, v in problems.items() if v}
    if bad:
        raise ValueError("pointmap.yaml 校验不通过：" + json.dumps(bad, ensure_ascii=False))
    with c.transaction():
        for name, td in templates.items():
            for h in HEADER:
                if not td.get(h):
                    raise ValueError(f"模板 {name} 缺 {h}")
            brand = c.execute("SELECT id FROM device_brand WHERE code = %s", (td["brand"],)).fetchone()
            if not brand:
                raise ValueError(f"模板 {name}：品牌编码 {td['brand']!r} 不在 device_brand 里")
            if not c.execute("SELECT 1 FROM device_category WHERE code = %s", (td["type"],)).fetchone():
                raise ValueError(f"模板 {name}：类别 {td['type']!r} 不在 device_category 里")
            row = c.execute("SELECT id FROM device_model WHERE source_template = %s", (name,)).fetchone()
            if not row:
                row = c.execute(
                    "INSERT INTO device_model (category_code, brand_id, model_no, name, status, verify, source_template, note) "
                    "VALUES (%s, %s, %s, %s, 'active', 'manual', %s, %s) RETURNING id",
                    (td["type"], brand[0], str(td["model"]), str(td.get("manual") or td["model"]), name,
                     f"由 pointmap.yaml 模板 {name} 导入")).fetchone()
                out["models"] += 1
            mid = row[0]
            content = json.dumps(template_content(td), ensure_ascii=False)
            if c.execute("SELECT 1 FROM model_profile WHERE model_id = %s AND content = %s::jsonb", (mid, content)).fetchone():
                out["unchanged"] += 1
                continue
            c.execute("INSERT INTO model_profile (model_id, version, driver, content, status, published_at, note) "
                      "SELECT %s, COALESCE(max(version), 0) + 1, %s, %s::jsonb, 'published', now(), %s "
                      "FROM model_profile WHERE model_id = %s",
                      (mid, driver_of(td), content, f"导入自 pointmap.yaml:{name}", mid))
            out["profiles"] += 1
    return out


def _dsn() -> str:
    if os.environ.get("REGISTRY_DSN"):
        return os.environ["REGISTRY_DSN"]
    from psycopg.conninfo import make_conninfo
    return make_conninfo(host=os.environ.get("DB_HOST", "db"), port=os.environ.get("DB_PORT", "5432"),
                         dbname=os.environ.get("DB_NAME", "newco"), user=os.environ.get("DB_USER", "newco_api"),
                         password=os.environ.get("DB_PASSWORD", ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m newco.registry")
    sub = ap.add_subparsers(dest="cmd", required=True)
    im = sub.add_parser("import-models", help="把 pointmap.yaml 的模板导入型号库（幂等）")
    im.add_argument("--file", type=Path, default=POINTMAP)
    a = ap.parse_args(argv)
    import psycopg
    with psycopg.connect(_dsn(), autocommit=True) as c:
        res = import_models(c, load_templates(a.file))
    print(f"import-models: 新型号 {res['models']} · 新点表版本 {res['profiles']} · 未变 {res['unchanged']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
