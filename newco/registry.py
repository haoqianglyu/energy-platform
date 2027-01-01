"""型号库：点表版本校验 + 从 config/pointmap.yaml 导入（设备与告警管理计划 §2.1、§2.6 第 2 步）。

    python -m newco.registry import-models [--file config/pointmap.yaml]   # 幂等：按模板名 + 最新已发布内容判重

连库参数同 api（DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD），也可用 REGISTRY_DSN 覆盖。deploy.sh 在迁移后、
api 容器里调用（newco_api 账号对型号库四张表有写权限）。

点表内容（model_profile.content）就是 pointmap.yaml 的一个模板，另可带 range（测点量程）、params（实例参数）、alarms（型号默认告警）。
模板头上的 brand（品牌编码）、model（真实厂家型号）、type（类别编码）是映射依据，不进 content；可选 variant（点表用法编码，
缺省 default）、variant_name（用法显示名）、category（型号类别，缺省取 type；例如 UC100 的运行时 type 是 th_sensor、型号类别是
lora_node）、model_name（型号显示名）。同一硬件的多份点表 = 同一型号下的多个用法（微雪 8CH ×3、DTSU666 ×2）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import yaml

from . import cfgcheck, pointmap
from .device_types import keys

ROOT = Path(__file__).resolve().parent.parent
POINTMAP = ROOT / "config" / "pointmap.yaml"
HEADER = ("brand", "model", "type", "category", "variant", "variant_name", "model_name")   # 映射字段，不进点表内容
# 点表协议层（model_profile.transport，和 pointmap.yaml 的 transport 同一词表）。同一份 modbus 点表走 RTU 还是 TCP 是现场接线
# 决定的，不是型号属性；总线驱动名只属于 site 总线配置。第 7 段用下表校验「点表能不能挂到这条总线」。
TRANSPORTS = ("modbus", "lorawan", "miot")
TRANSPORT_BUS_DRIVERS = {"modbus": ("modbus_tcp", "modbus_rtu"), "lorawan": ("lorawan_ug65",), "miot": ("miot_plug",)}
ALARM_OPS = (">", ">=", "<", "<=")


def transport_of(content: dict) -> str:
    return str(content.get("transport") or "modbus")


def norm_model_no(s) -> str:
    """入库前的型号号：去首尾空白、连续空白压成一个。唯一性另由库里的归一索引（忽略大小写 / 空白 / - / _）兜底。"""
    return " ".join(str(s).split())


def template_content(td: dict) -> dict:
    return {k: v for k, v in td.items() if k not in HEADER}


def point_types_ext() -> bool:
    """P2-27a 开关（默认关）：点表能不能用 uint32 / int32 和按位取值（bit）。没有 OTA，打开前要用到新类型的网关
    已经手工升到 pointmap.EXT_MIN_GATEWAY（deploy/gateway/push.sh）；关时发布校验和上传预演都报「暂不支持」。"""
    return os.environ.get("POINT_TYPES_EXT", "0") == "1"


CUSTOM_PREFIX = "x_"
CUSTOM_KEY_RE = re.compile(r"^x_[a-z0-9_]{1,40}$")   # 自定义点键：比网关的 [A-Za-z0-9_.-]{1,64} 更窄，进库、进引用都不用转义
CUSTOM_NAME_MAX = 40                                  # 名称上限（实时页卡片、曲线图例放得下）；单位上限同网关 cfgcheck.POINT["unit"] 32


def uc100_split_on() -> bool:
    """开关 UC100_SPLIT（默认关）：一个 UC100 接几块电表的点表能不能发布、配入、下发，低频网关能不能登记周期。"""
    return os.environ.get("UC100_SPLIT", "0") == "1"


def custom_points() -> bool:
    """P2-32 开关（默认关）：`x_` 开头的自定义点能不能发布。自定义点不查标准字典，但必须自带 name 和 unit（可为空串：无量纲），
    只显示和画曲线（名称、单位进 point 表），不参与诊断、型号默认告警、孪生图自动取点。关时照旧报「不在标准 key 字典」。"""
    return os.environ.get("CUSTOM_POINTS", "0") == "1"


def is_custom(key) -> bool:
    return isinstance(key, str) and key.startswith(CUSTOM_PREFIX)


def gateway_point(p: dict) -> dict:
    """下发给网关的测点：网关结构白名单（cfgcheck.POINT）没有 name，自定义点的名称只留在平台（point.name），下发前去掉。"""
    return {k: v for k, v in p.items() if k != "name"} if is_custom(p.get("key")) and "name" in p else p


def _custom_issues(p: dict) -> list[str]:
    key, name, unit = p.get("key"), p.get("name"), p.get("unit")
    if not CUSTOM_KEY_RE.fullmatch(key):
        return [f"自定义测点 {key!r} 的键名只能是 x_ 加 1–40 位小写字母、数字、下划线"]
    errs = []
    if not isinstance(name, str) or not name.strip() or len(name) > CUSTOM_NAME_MAX:
        errs.append(f"自定义测点 {key} 必须带名称（name，1–{CUSTOM_NAME_MAX} 个字）")
    if not isinstance(unit, str) or len(unit) > 32:
        errs.append(f"自定义测点 {key} 必须带单位（unit，没有单位写空串，最长 32 个字）")
    return errs


def _bit(p: dict):
    b = p.get("bit")
    return b if isinstance(b, int) and not isinstance(b, bool) else None


def ext_issues(p: dict) -> list[str]:
    """新类型（uint32 / int32、bit）的问题。发布校验和上传预演（newco/pollplan.py）共用。"""
    key, typ = p.get("key"), p.get("type", "float32")
    if not point_types_ext():
        return ([f"测点 {key} 的数据类型 {typ} 暂不支持"] if typ in pointmap.EXT_TYPES else []) + \
               ([f"测点 {key} 的按位取值（bit）暂不支持"] if "bit" in p else [])
    if "bit" not in p:
        return []
    if typ not in pointmap.BIT_TYPES:
        return [f"测点 {key} 的按位取值只能用在 {' / '.join(pointmap.BIT_TYPES)} 上"]
    errs = [] if _bit(p) is not None and 0 <= p["bit"] <= 15 else [f"测点 {key} 的 bit 必须是 0–15 的整数"]
    if p.get("convert") is not None or p.get("scale", 1) != 1:
        errs.append(f"测点 {key} 按位取值，不能再带倍率或换算（取出的就是 0 / 1）")
    return errs


def validate_profile(content) -> list[str]:
    """发布前校验，返回问题清单（空 = 通过）。每条都指出是哪个测点 / 地址。
    形状不对（addr 是字符串、key 是列表……）时不抛异常，统一成一条错误：型号详情对每个版本都调它，抛了就整页 500。"""
    try:
        return _validate_profile(content)
    except Exception as e:   # noqa: BLE001
        return [f"点表结构错误：{type(e).__name__}: {e}"]


def point_issues(p: dict) -> list[str]:
    """单个测点的字典校验：key 在标准字典里、单位一致、range 形状。发布校验和点表上传预演（newco/pollplan.py）共用。
    字典按开关取（device_types.keys()）：开关关着时就是 device_types.KEYS，温控器的新 key 照旧报「不在标准 key 字典」。
    `x_` 自定义点（P2-32）只在开关 CUSTOM_POINTS 开时放行，查键名、名称、单位，不查字典。"""
    errs: list[str] = []
    key = p.get("key")
    ks = keys()
    if is_custom(key) and custom_points():
        errs += _custom_issues(p)
    elif key not in ks:
        errs.append(f"测点 {key!r} 不在标准 key 字典（device_types.KEYS）里")
    elif str(p.get("unit", "")) != ks[key][0]:
        errs.append(f"测点 {key} 的单位 {p.get('unit', '')!r} 与字典不一致（应为 {ks[key][0]!r}）")
    rng = p.get("range")
    if rng is not None and not (isinstance(rng, list) and len(rng) == 2
                                and all(isinstance(x, (int, float)) for x in rng) and rng[0] < rng[1]):
        errs.append(f"测点 {key} 的 range 必须是 [下限, 上限] 且下限 < 上限")
    return errs


def _validate_profile(content) -> list[str]:
    if not isinstance(content, dict):
        return ["点表内容必须是对象"]
    errs: list[str] = []
    drv = transport_of(content)
    if drv not in TRANSPORTS:
        errs.append(f"transport {drv!r} 不支持（{' / '.join(TRANSPORTS)}）")
    pts = content.get("points")
    if not isinstance(pts, list) or not pts:
        return errs + ["points 不能为空"]
    try:   # 和网关 / 模拟器用同一段解析，解析不了的点表网关也读不了
        pointmap._load_templates({"templates": {"_": content}})
    except Exception as e:   # noqa: BLE001  解析器抛 KeyError / ValueError / TypeError 都算格式错
        errs.append(f"点表格式错误：{type(e).__name__}: {e}")
    polls = content.get("polls") or []
    # 网关收配置按 cfgcheck.TEMPLATE 拦这两个上限，发布时不拦就会发布成功、下发时整包被网关拒收
    if len(pts) > cfgcheck.MAX_POINTS:
        errs.append(f"测点 {len(pts)} 个，超过网关上限 {cfgcheck.MAX_POINTS} 个：拆成几份点表")
    if isinstance(polls, list) and len(polls) > cfgcheck.MAX_POLLS:
        errs.append(f"轮询块（polls）{len(polls)} 个，超过网关上限 {cfgcheck.MAX_POLLS} 个：地址太分散，拆成几份点表或把地址排连续")
    seen: dict[str, int] = {}
    spans: list[tuple[object, int, int, str]] = []
    for i, p in enumerate(pts):
        if not isinstance(p, dict):
            errs.append(f"points[{i}] 必须是对象")
            continue
        key = p.get("key")
        errs += point_issues(p) + ext_issues(p)
        if key in seen:
            errs.append(f"测点 {key} 重复（points[{seen[key]}] 与 points[{i}]）")
        seen.setdefault(key, i)
        if drv == "modbus" and "addr" in p:
            a = p["addr"]
            n = pointmap.REG_COUNT.get(p.get("type"), 1)
            fc = next((pl.get("fc") for pl in polls if pl.get("start", 0) <= a < pl.get("start", 0) + pl.get("count", 0)), None)
            if fc is None:
                errs.append(f"测点 {key} 的地址 0x{a:04X} 不在任何 polls 范围内")
            elif "bit" in p and sum(pl.get("start", 0) <= a < pl.get("start", 0) + pl.get("count", 0) for pl in polls) > 1:
                errs.append(f"测点 {key} 按位取值的寄存器 0x{a:04X} 被几个 polls 重复覆盖（每拍会读几遍）")
            spans.append((fc, a, a + n, key, _bit(p)))
        sc = p.get("scale")
        if type(sc) in (int, float) and sc == 0:   # 和实例覆盖（siteconf）同一口径：倍率 0 会让这个测点永远上报 0
            errs.append(f"测点 {key} 的倍率（scale）不能是 0")
    spans.sort(key=lambda s: (str(s[0]), s[1], -1 if s[4] is None else s[4]))
    for x, y in zip(spans, spans[1:]):
        same_reg_bits = x[4] is not None and y[4] is not None and x[4] != y[4] and x[1:3] == y[1:3]   # 同一寄存器的不同位不算重叠
        if x[0] == y[0] and y[1] < x[2] and not same_reg_bits:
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
        elif custom_points() and is_custom(al.get("key")):
            errs.append(f"告警 {code} 引用的是自定义测点 {al['key']}：自定义点只显示和画曲线，不能配默认告警")
        if al.get("type", "threshold") == "threshold" and al.get("op") not in ALARM_OPS:
            errs.append(f"告警 {code} 的 op 必须是 {' / '.join(ALARM_OPS)}")
        b = al.get("bounds")
        thr = al.get("threshold")
        if b is not None and isinstance(thr, (int, float)) and isinstance(b, list) and len(b) == 2 and not b[0] <= thr <= b[1]:
            errs.append(f"告警 {code} 的默认阈值 {thr} 不在可调范围 {b} 内")
    params = content.get("params")
    if params is not None and not isinstance(params, dict):
        errs.append("params 必须是对象")
    if cfgcheck.uc100_split(content):
        errs += cfgcheck.uc100_template_errs(content) if uc100_split_on() else ["UC100 分表点表（params.uc100_split）暂不支持"]
    return errs


def load_templates(path: Path = POINTMAP) -> dict[str, dict]:
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("templates") or {}


def check_headers(templates: dict[str, dict]) -> None:
    """模板头：brand / model / type 必填；(brand, 型号, variant) 全文件唯一；同一型号的类别一致。"""
    seen: dict[tuple, str] = {}
    cats: dict[tuple, str] = {}
    for name, td in templates.items():
        for h in ("brand", "model", "type"):
            if not td.get(h):
                raise ValueError(f"模板 {name} 缺 {h}")
        mk = (td["brand"], norm_model_no(td["model"]).lower())
        key = (*mk, td.get("variant") or "default")
        if key in seen:
            raise ValueError(f"模板 {name} 与 {seen[key]} 的 品牌 / 型号 / variant 重复：{key}")
        seen[key] = name
        cat = td.get("category") or td["type"]
        if cats.setdefault(mk, cat) != cat:
            raise ValueError(f"模板 {name}：同一型号 {td['model']} 的类别不一致（{cats[mk]} / {cat}）")


NORM_SQL = "lower(regexp_replace({}, '[[:space:]_-]+', '', 'g'))"   # 和 device_model_brand_no_key 同一归一规则


def brand_lock(c, brand_id: int):
    """同一品牌下「查型号号是否重复 → 写」串行（事务级咨询锁，P2-01b）：系列和规格的型号号互查只在应用层做，库里没有跨表的唯一约束。
    接口（新建 / 改型号、新建 / 改 / 批量规格）、import-models、建占位型号都拿它。"""
    c.execute("SELECT pg_advisory_xact_lock(hashtext('newco.model_no'), %s::int)", (brand_id,))


def spec_no_taken(c, brand_id: int, model_no: str, owner: int | None) -> str | None:
    """同品牌、同归属（owner 空 = 平台）下归一后相同的非默认规格型号（默认规格就是系列自己的型号号），没有返回 None。
    别的归属的不算撞：报出来等于告诉他别家有什么（P2-06b，库里的唯一索引同一口径）。"""
    r = c.execute(f"SELECT model_no FROM model_spec WHERE brand_id = %s AND suffix <> '' AND {NORM_SQL.format('model_no')} = "
                  f"{NORM_SQL.format('%s')} AND owner_agent_id IS NOT DISTINCT FROM %s LIMIT 1", (brand_id, model_no, owner)).fetchone()
    return r[0] if r else None


def ensure_default_specs(c, model_id: int | None = None) -> int:
    """给还没有默认规格的型号（model_id 为空 = 全部）补一条默认规格：后缀空、model_no / rated 抄系列、用法空（P2-01b；同 99zr 的回填）。
    新建型号、import-models、backfill-assets 建占位型号时调用，开关 MODEL_SPEC 关着也做（否则开关打开后有型号没规格）。
    只建规格，不回填已有设备 / 台账的 spec_id（空 = 按默认规格；台账守卫会拒改已报废的、会改 updated_at，补齐靠重跑 99zr）。返回新建条数。"""
    return c.execute("INSERT INTO model_spec (model_id, brand_id, suffix, model_no, rated) "
                     "SELECT m.id, m.brand_id, '', m.model_no, m.rated FROM device_model m WHERE (%(m)s::bigint IS NULL OR m.id = %(m)s) "
                     "AND NOT EXISTS (SELECT 1 FROM model_spec s WHERE s.model_id = m.id AND s.suffix = '') ORDER BY m.id "
                     "ON CONFLICT DO NOTHING", {"m": model_id}).rowcount


def import_models(c, templates: dict[str, dict]) -> dict:
    """同一 (品牌, 型号) 的模板 → 一个型号（active，verify=manual）；每个模板 → 该型号下的一个用法（variant，按模板名对上）
    + 已发布的点表版本。幂等：和该用法发布过的任一版本（含已停用）内容相同就不新增，停用的版本重新部署不会复活；A→B→A 不出 v3（YAML 要回到旧内容，请在界面发布）。
    整个导入持事务级咨询锁串行，版本号分配另对用法行加锁（和接口建草稿互斥）。返回计数。"""
    out = {"models": 0, "variants": 0, "profiles": 0, "unchanged": 0}
    problems = {name: validate_profile(template_content(td)) for name, td in templates.items()}
    bad = {k: v for k, v in problems.items() if v}
    if bad:
        raise ValueError("pointmap.yaml 校验不通过：" + json.dumps(bad, ensure_ascii=False))
    check_headers(templates)
    with c.transaction():
        c.execute("SELECT pg_advisory_xact_lock(hashtext('newco.registry.import_models'))")
        for name, td in templates.items():
            brand = c.execute("SELECT id FROM device_brand WHERE code = %s", (td["brand"],)).fetchone()
            if not brand:
                raise ValueError(f"模板 {name}：品牌编码 {td['brand']!r} 不在 device_brand 里")
            cat = td.get("category") or td["type"]
            if not c.execute("SELECT 1 FROM device_category WHERE code = %s", (cat,)).fetchone():
                raise ValueError(f"模板 {name}：类别 {cat!r} 不在 device_category 里")
            model_no = norm_model_no(td["model"])
            find = lambda: c.execute(f"SELECT id FROM device_model WHERE brand_id = %s AND {NORM_SQL.format('model_no')} = {NORM_SQL.format('%s')} "   # noqa: E731
                                     "AND owner_agent_id IS NULL", (brand[0], model_no)).fetchone()   # noqa: B023  只认平台型号：服务商私有的可以同号（99zw）
            row = find()
            if not row:
                brand_lock(c, brand[0])
                row = find()   # 等锁时别人可能刚建好，或审核通过把同号的转成了公共的（P2-09b）
            if not row:
                hit = spec_no_taken(c, brand[0], model_no, None)
                if hit:   # 和 pointmap.yaml 里的其他问题一样整批报错（事务回滚、什么都不写），部署日志里看得到；不静默跳过
                    raise ValueError(f"模板 {name}：型号 {model_no} 和该品牌已有的规格型号 {hit} 重复（P2-01b），请改模板或改规格")
                row = c.execute(
                    "INSERT INTO device_model (category_code, brand_id, model_no, name, status, verify, note) "
                    "VALUES (%s, %s, %s, %s, 'active', 'manual', %s) RETURNING id",
                    (cat, brand[0], model_no, str(td.get("model_name") or model_no), "由 pointmap.yaml 导入")).fetchone()
                out["models"] += 1
            mid = row[0]
            code = str(td.get("variant") or "default")
            v = c.execute("SELECT id FROM model_variant WHERE source_template = %s FOR UPDATE", (name,)).fetchone()
            if not v:   # 手工先建了同编码的用法：认领它
                v = c.execute("UPDATE model_variant SET source_template = %s, updated_at = now() "
                              "WHERE model_id = %s AND code = %s AND source_template IS NULL RETURNING id", (name, mid, code)).fetchone()
            if not v:
                v = c.execute("INSERT INTO model_variant (model_id, code, name, source_template, note) VALUES (%s, %s, %s, %s, %s) "
                              "RETURNING id", (mid, code, str(td.get("variant_name") or ""), name,
                                               f"由 pointmap.yaml 模板 {name} 导入")).fetchone()
                out["variants"] += 1
            vid = v[0]
            content = json.dumps(template_content(td), ensure_ascii=False)
            # 和这个用法发布过的任一版本（含已停用）相同就不再发：停用的版本重新部署不会复活
            same = c.execute("SELECT 1 FROM model_profile WHERE variant_id = %s AND published_at IS NOT NULL "
                             "AND content = %s::jsonb LIMIT 1", (vid, content)).fetchone()
            if same:
                out["unchanged"] += 1
                continue
            c.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at, note) "
                      "SELECT %s, %s, COALESCE(max(version), 0) + 1, %s, %s::jsonb, 'published', now(), %s "
                      "FROM model_profile WHERE variant_id = %s",
                      (mid, vid, transport_of(td), content, f"导入自 pointmap.yaml:{name}", vid))
            out["profiles"] += 1
        ensure_default_specs(c)   # 新导入的型号，以及 99zr 之后别处新建、还没有规格的型号（P2-01b）
    return out


# ---------- 设备库回填（第 3 段，计划 §2.6 第 3 步）----------
KIND_CATEGORY = {"compressor": "compressor", "meter": "power_meter", "ai_module": "ai_module"}   # sensor 按测点判，other 归 unknown


def _sensor_category(keys: list[str]) -> str:
    """kind = sensor 且没有 device_type 的旧设备：按测点 key 判类别；判不出（没测点 / 混合）归 unknown。"""
    ks = {k.lower() for k in keys or ()}
    if not ks:
        return "unknown"
    if all(k.startswith("p_") or "press" in k for k in ks):
        return "pressure_sensor"
    if all(k.startswith(("temp", "t_", "rh", "hum", "dew", "p_atm")) for k in ks) and any(k.startswith(("temp", "t_", "rh", "hum")) for k in ks):
        return "th_sensor"
    if all("flow" in k or k.startswith(("q_", "vol")) for k in ks):
        return "flow_meter"
    return "unknown"


def _draft_model(c, brand_id: int, category: str, model_no: str) -> tuple[int, str]:
    """「未登记」品牌下按型号号找草稿型号，没有就建（待人工归并）。同品牌型号号归一唯一，所以先按归一值查。
    返回 (型号 id, 类别)：命中已有型号时以型号的类别为准（Fable 建议）。"""
    model_no = (model_no.strip() or "未登记")[:80].strip()
    q = ("SELECT id, category_code FROM device_model WHERE brand_id = %s AND "
         "lower(regexp_replace(model_no, '[[:space:]_-]+', '', 'g')) = lower(regexp_replace(%s, '[[:space:]_-]+', '', 'g')) "
         "AND owner_agent_id IS NULL")   # 只认平台型号（99zw：唯一索引带归属）
    base = model_no
    brand_lock(c, brand_id)
    for i in range(1, 100):   # 别的类别已有同名占位型号（Codex 必修 5）：不合并，改名「型号号（类别[-n]）」，每次命中都核类别
        r = c.execute(q, (brand_id, model_no)).fetchone()
        if (r and r[1] == category) or (not r and not spec_no_taken(c, brand_id, model_no, None)):   # 撞了规格型号（P2-01b）也改名
            break
        suf = f"（{category}）" if i == 1 else f"（{category}-{i}）"
        model_no = base[:80 - len(suf)] + suf
    else:
        raise RuntimeError(f"占位型号 {base} 在类别 {category} 下消歧 99 次仍冲突")
    if r and r[1] == category:
        return r[0], r[1]
    mid = c.execute("INSERT INTO device_model (category_code, brand_id, model_no, status, note) VALUES (%s, %s, %s, 'draft', %s) "
                    "RETURNING id", (category, brand_id, model_no, "回填自现有设备，待人工归并")).fetchone()[0]
    ensure_default_specs(c, mid)   # 随后建的台账由 99zr 的触发器指到这条默认规格
    return mid, category


def _legacy_gw_sn(gid: str) -> str:
    """网关回填 SN：网关 id 全局唯一，放得下就原样用；太长截断后补 id 的摘要，截断也不撞（Codex 复审必修 2）。"""
    sn = f"LEGACY-GW-{gid}"
    # 过长的走另一个前缀 LEGACY-GWH-（第 10 位是 H，原样分支那里永远是 -），两个分支的输出不会重叠（Codex 复审 2）
    return sn if len(sn) <= 80 else f"LEGACY-GWH-{gid[:50]}-{hashlib.sha256(gid.encode()).hexdigest()[:16]}"


def backfill_assets(c) -> dict:
    """现有 device / gateway 各建一条 device_asset（sn = LEGACY-<站码>-<设备码>-D<设备 id>（网关 LEGACY-GW-<网关 id>，过长补摘要；保证唯一），sn_source = legacy，状态已安装，
    服务商 = station.agent_id），device.asset_id / gateway.asset_id 指过去。幂等：只处理 asset_id 为空的行。
    有模板的设备按 model_variant.source_template 对上型号；没有的在「未登记」品牌下建草稿型号。
    归属：类别 role = asset（空压机、冷机这类被测设备）→ customer，其余 → platform（§8 第 1 项）；
    未分类（unknown）一律 platform——归 customer 的话移出即报废、回不了在库，改类别的口子就没了（Fable 建议）。
    kind = sensor 且没有 device_type 的按测点 key 判压力 / 温湿度 / 流量，判不出才归 unknown。"""
    out = {"expected": 0, "created": 0, "skipped": 0}
    with c.transaction():
        c.execute("SET LOCAL lock_timeout = '5s'")   # 拿不到锁就失败（deploy 记 backfill-failed），不长时间堵住 ingest（关口 E Codex 建议）
        # 锁顺序和换服务商一致（先站、后资产；Codex 复审必修 1）：站行加共享锁，回填期间换服务商排队，读到的 agent_id 不会过期
        c.execute("SELECT id FROM station ORDER BY id FOR SHARE")
        brand = c.execute("SELECT id FROM device_brand WHERE code = 'unregistered'").fetchone()[0]
        brand_lock(c, brand)   # 先于台账表锁拿（P2-01b）：登记网关建占位型号也是先这把锁、后写台账，两边同序不死锁
        c.execute("LOCK TABLE device_asset IN SHARE ROW EXCLUSIVE MODE")
        cats = dict(c.execute("SELECT code, role FROM device_category").fetchall())
        tpl = dict(c.execute("SELECT source_template, model_id FROM model_variant WHERE source_template IS NOT NULL").fetchall())
        pkeys = dict(c.execute("SELECT device_id, array_agg(key ORDER BY key) FROM point GROUP BY device_id").fetchall())
        # 已移出（retired）的设备 asset_id 故意置空，不回填（关口 F Codex #3）
        out["expected"] = c.execute("SELECT (SELECT count(*) FROM device WHERE status <> 'retired') + (SELECT count(*) FROM gateway)").fetchone()[0]
        devs = c.execute("SELECT d.id, d.code, d.kind, d.device_type, d.template, coalesce(d.model, ''), s.id, s.code, s.agent_id "
                         "FROM device d JOIN station s ON s.id = d.station_id WHERE d.asset_id IS NULL AND d.status <> 'retired' ORDER BY d.id FOR UPDATE OF d").fetchall()
        for did, code, kind, dtype, template, model_txt, sid, scode, agent in devs:
            tcat = c.execute("SELECT category_code FROM device_model WHERE id = %s", (tpl[template],)).fetchone()[0] \
                if template and template in tpl else None
            if tcat and (dtype not in cats or dtype == tcat):
                mid, cat = tpl[template], tcat
            else:   # 设备自身类别和模板型号的类别不同（如水泵 / 冷却塔用 vfd_generic 采集）：以实物类别为准，建占位型号（Codex 必修 2）
                cat = dtype if dtype in cats else (_sensor_category(pkeys.get(did)) if kind == "sensor"
                                                   else KIND_CATEGORY.get(kind, "unknown"))
                mid, cat = _draft_model(c, brand, cat, model_txt or f"未登记-{cat}")
            aid = c.execute(
                "INSERT INTO device_asset (model_id, sn, sn_source, ownership, status, agent_id, station_id, device_id, note) "
                "VALUES (%s, %s, 'legacy', %s, 'installed', %s, %s, %s, '回填') RETURNING id",
                (mid, f"LEGACY-{scode}-{code}"[:80 - len(str(did)) - 2] + f"-D{did}", "customer" if cats.get(cat) == "asset" and cat != "unknown" else "platform",
                 agent, sid, did)).fetchone()[0]
            c.execute("UPDATE device SET asset_id = %s, model_id = %s WHERE id = %s", (aid, mid, did))
            c.execute("INSERT INTO device_asset_event (asset_id, action, to_status, agent_id, station_id, device_id, detail) "
                      "VALUES (%s, 'backfill', 'installed', %s, %s, %s, %s)",
                      (aid, agent, sid, did, json.dumps({"template": template, "device_code": code})))
            out["created"] += 1
        gws = c.execute("SELECT g.id, s.id, s.code, s.agent_id FROM gateway g JOIN station s ON s.id = g.station_id "
                        "WHERE g.asset_id IS NULL ORDER BY g.id FOR UPDATE OF g").fetchall()
        if gws:
            mid = _draft_model(c, brand, "edge_gateway", "未登记网关")[0]
        for gid, sid, scode, agent in gws:
            aid = c.execute(
                "INSERT INTO device_asset (model_id, sn, sn_source, ownership, status, agent_id, station_id, gateway_id, note) "
                "VALUES (%s, %s, 'legacy', 'platform', 'installed', %s, %s, %s, '回填') RETURNING id",
                (mid, _legacy_gw_sn(gid), agent, sid, gid)).fetchone()[0]
            c.execute("UPDATE gateway SET asset_id = %s WHERE id = %s", (aid, gid))
            c.execute("INSERT INTO device_asset_event (asset_id, action, to_status, agent_id, station_id, detail) "
                      "VALUES (%s, 'backfill', 'installed', %s, %s, %s)", (aid, agent, sid, json.dumps({"gateway_id": gid})))
            out["created"] += 1
        out["skipped"] = out["expected"] - out["created"]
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
    sub.add_parser("backfill-assets", help="现有设备和网关回填进设备库（幂等，要先 import-models）")
    a = ap.parse_args(argv)
    import psycopg
    with psycopg.connect(_dsn(), autocommit=True) as c:
        if a.cmd == "backfill-assets":
            res = backfill_assets(c)
            left = c.execute("SELECT (SELECT count(*) FROM device WHERE asset_id IS NULL AND status <> 'retired') + "
                             "(SELECT count(*) FROM gateway WHERE asset_id IS NULL)").fetchone()[0]
            print(f"backfill-assets: 应建 {res['expected']} · 本次新建 {res['created']} · 已有跳过 {res['skipped']} · 仍未登记 {left}")
            return 1 if left else 0
        res = import_models(c, load_templates(a.file))
    print(f"import-models: 新型号 {res['models']} · 新用法 {res['variants']} · 新点表版本 {res['profiles']} · 未变 {res['unchanged']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
