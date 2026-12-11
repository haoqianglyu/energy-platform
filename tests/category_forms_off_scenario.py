"""开关 CATEGORY_FORMS 关时的旧接口对照场景（P2-03b 评审第 1 轮）：同一串请求在 P2-03b 之前的代码和现在的代码上跑，
响应、状态码和相关库写入（类别、型号、点表、设备、台账、审计）逐条相同。

基线 tests/fixtures/category-forms-off.json 由 P2-03b 的新基底 b85a018（已含 #159 规格、#151 AI 问询；P2-03b 之前）生成：

    git worktree add --detach /tmp/base b85a018 && cp tests/category_forms_off_scenario.py /tmp/base/tests/
    cd /tmp/base && TEST_DB_DSN=... python -m tests.category_forms_off_scenario <本仓库>/tests/fixtures/category-forms-off.json

本文件只用 P2-03b 之前就有的东西（newco.api、newco.auth、tests.test_model_spec_db._OnePool），两边都能跑。
整个场景在 force_rollback 的事务里，接口走同一条连接（SET ROLE newco_api）。动态值（自增 id、生成的资产编码 / SN、时间戳）
按首次出现的顺序换成占位符再比，其余原值比。

逐字版（P2-05 补评审第 1 轮）：run(su, text=True) 只回各请求的 [方法, 路径, 状态码, 响应原文]，原文就是 r.text，只做两处改动：
  1. 类别列表 GET 只留本场景建的 zz_off* 几项：从原文里把其余各项（连同它前面的逗号）整段切掉，留下的各项原样；
  2. 动态值就地换成占位符：按 normalize 的规则（和上面同一套，占位符编号也相同）找出要换的叶子值，在原文里只替换那个值本身的
     字符（数字或带引号的字符串），换成 json.dumps(占位符)。
  键的顺序、空白、转义（含中文是否转义）、数字写法、没被换的值都按原文逐字比。基线 tests/fixtures/category-forms-off-text.json
  由 P2-05 补的基底 c5f8acd 生成（库里没跑规格参数种子；测试在跑过种子的库上比）：

    git worktree add --detach /tmp/base c5f8acd && cp tests/category_forms_off_scenario.py /tmp/base/tests/
    cd /tmp/base && TEST_DB_DSN=... python -m tests.category_forms_off_scenario --text <本仓库>/tests/fixtures/category-forms-off-text.json
"""
import json
import os
import re
import sys
from unittest import mock

TS = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
GEN_KEYS = ("asset_code", "sn")
POINTS = {"polls": [{"fc": 3, "start": 0, "count": 2, "interval_s": 5}],
          "points": [{"key": "p_total", "addr": 0, "type": "float32", "unit": "kW"}]}


def normalize(x, ids=None, key="", ctx=""):
    """自增 id 按（命名空间, 值）首次出现的顺序换成占位符：xx_id 的命名空间是 xx；裸 id 和审计的 target_id 按所在上下文
    （请求路径加嵌套的键 / 表名 / target_type）分开，免得不同表的 id 碰巧同值时占位符串号。"""
    ids = {} if ids is None else ids
    if isinstance(x, dict):
        return {k: normalize(v, ids, k, f"{ctx}:{x.get('target_type')}" if k == "target_id" else
                             f"{ctx}/{k}" if isinstance(v, (dict, list)) else ctx) for k, v in x.items()}
    if isinstance(x, list):
        return [normalize(v, ids, key, ctx) for v in x]
    if (key == "id" or key.endswith("_id")) and isinstance(x, (int, str)) and str(x).isdigit():
        ns = ctx + "." + key if key in ("id", "target_id") else key.removesuffix("_id")
        return ids.setdefault((ns, str(x)), f"<{key}#{sum(1 for n, _ in ids if n == ns)}>")
    if key in GEN_KEYS and isinstance(x, str):
        return "<generated>"
    if isinstance(x, str) and TS.match(x):
        return "<ts>"
    return x


_TOK = re.compile(r'\s*(?:("(?:[^"\\]|\\.)*")|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null)|([{}\[\]:,]))')


def spans(text: str):
    """按原文解析出带位置的树：叶子 ("leaf", 起, 止)；对象 ("obj", 起, 止, [(键, 子)])；数组 ("arr", 起, 止, [子])。"""
    toks, pos = [], 0
    while pos < len(text.rstrip()):
        m = _TOK.match(text, pos)
        if not m:
            raise ValueError(f"bad json at {pos}")
        pos = m.end()
        toks.append((m.group(1) or m.group(2) or m.group(3), m.start(m.lastindex), pos, m.lastindex == 3))
    i = 0

    def node():
        nonlocal i
        tok, a, b, punct = toks[i]
        i += 1
        if not punct:
            return ("leaf", a, b)
        kids = []
        close = "}" if tok == "{" else "]"
        while toks[i][0] != close:
            if toks[i][0] == ",":
                i += 1
            if tok == "{":
                key = json.loads(toks[i][0])
                i += 2                                          # 键和冒号
                kids.append((key, node()))
            else:
                kids.append(node())
        i += 1
        return ("obj" if tok == "{" else "arr", a, toks[i - 1][2], kids)
    tree = node()
    assert i == len(toks)
    return tree


def leaves(t):
    """原文里的叶子位置，按文档顺序。"""
    if t[0] == "leaf":
        yield t[1], t[2]
    for k in t[3] if t[0] != "leaf" else ():
        yield from leaves(k[1] if t[0] == "obj" else k)


def values(x):
    """解析后的叶子值，按同一顺序（dict 保留原文键序）。"""
    if isinstance(x, dict):
        for v in x.values():
            yield from values(v)
    elif isinstance(x, list):
        for v in x:
            yield from values(v)
    else:
        yield x


def only_zz_items(text: str) -> str:
    """类别列表原文里只留 zz_off* 几项，其余各项连同分隔的逗号整段切掉。"""
    tree = spans(text)
    arr = dict(tree[3])["items"]
    items = arr[3]
    if not items:
        return text
    is_zz = [json.loads(text[dict(k[3])["code"][1]:dict(k[3])["code"][2]]).startswith("zz_off") for k in items]
    # 原文的开头空白、结尾空白和每个保留项前面原有的分隔符（逗号连同空白）都原样留着；只切掉非 zz_off 项和它前面的分隔符
    out, first = [text[:items[0][1]]], True
    for i, (k, z) in enumerate(zip(items, is_zz)):
        if z:
            out += [("" if first or i == 0 else text[items[i - 1][2]:k[1]]), text[k[1]:k[2]]]
            first = False
    return "".join(out) + text[items[-1][2]:]


def normalize_text(text: str, ids: dict, ctx: str) -> str:
    """原文里按 normalize 换掉的叶子就地换成占位符，其余字节不动。"""
    body = json.loads(text)
    new = list(values(normalize(body, ids, ctx=ctx)))
    old = list(values(body))
    pos = list(leaves(spans(text)))
    assert len(new) == len(old) == len(pos)
    out, last = [], 0
    for (a, b), o, n in zip(pos, old, new):
        if n != o or type(n) is not type(o):
            out += [text[last:a], json.dumps(n, ensure_ascii=False)]
            last = b
    return "".join(out) + text[last:]


def run(su, text: bool = False) -> list:
    from fastapi.testclient import TestClient

    from newco import api, auth
    from tests.test_model_spec_db import _OnePool
    out = []
    with su.transaction(force_rollback=True), mock.patch.dict(os.environ, {"CATEGORY_FORMS": "0", "PROJECT_DEVICE_CONFIG": "1",
                                                                                    "ENERGY_CONFIG": "0", "PROJECT_STAGE_FLOW": "0"}), \
            mock.patch.object(api, "pool", _OnePool(su)):
        tok = auth.new_token()
        su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                   "FROM users WHERE login = 'platform-admin'", (auth.token_hash(tok),))
        a0 = su.execute("SELECT coalesce(max(id), 0) FROM audit_log").fetchone()[0]
        brand = su.execute("SELECT id FROM device_brand WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]
        tenant, ou, agent = su.execute("SELECT tenant_id, org_unit_id, agent_id FROM station WHERE code = 'st-demo-01'").fetchone()
        sid = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-off-st', '测试站·关时对照', %s) "
                         "RETURNING id", (tenant, ou, agent)).fetchone()[0]
        cl = TestClient(api.app)
        cl.cookies.set(auth.COOKIE, tok)

        raw = []

        def call(method, path, full=True, **kw):
            r = cl.request(method, path, **kw)
            body, txt = r.json(), r.text
            if path.endswith("/categories") and method == "GET":   # 全表随共用测试库变，只比本场景建的
                body = {**body, "items": [i for i in body["items"] if i["code"].startswith("zz_off")]}
                txt = only_zz_items(txt)
            out.append([method, re.sub(r"/\d+", "/<n>", path), r.status_code, body if full else body.get("code")])
            raw.append([method, re.sub(r"/\d+", "/<n>", path), r.status_code, txt])
            return body

        call("GET", "/api/admin/me")
        cats = "/api/admin/models/categories"
        call("POST", cats, json={"code": "zz_off_gw", "name": "zz 网关", "role": "gateway"})
        call("POST", cats, json={"code": "zz_off_a", "name": "zz 采集", "role": "acq", "group_name": "电气", "sort": 7})
        for extra in ({"form_kind": None}, {"model_scope": None}, {"spec_schema": None}, {"form_kind": "device"},
                      {"spec_schema": [], "form_kind": "x", "role": "bad"}):   # 关时新字段 = 未知字段，完整的 422 响应（含同请求里别的错误）
            call("POST", cats, json={"code": "zz_off_x", "name": "x", "role": "acq", **extra})
            call("PATCH", f"{cats}/zz_off_a", json=extra)
        call("PATCH", f"{cats}/zz_off_a", json={"name": "zz 采集 2"})
        call("PATCH", f"{cats}/zz_off_a", json={"role": "gateway"})                  # 跨网关改角色
        call("PATCH", f"{cats}/zz_off_gw", json={"code": "zz_off_gw2"})              # 改普通类别的编码（没跑温控器种子）
        call("GET", cats)
        meter = call("POST", "/api/admin/models", json={"category_code": "power_meter", "brand_id": brand, "model_no": "ZZ-OFF-M1"})["id"]
        call("POST", "/api/admin/models", json={"category_code": "pressure_sensor", "brand_id": brand, "model_no": "ZZ-OFF-S1"})
        call("PATCH", f"/api/admin/models/{meter}", json={"rated": {"x": 1}, "name": "关时改名"})
        vid = call("POST", f"/api/admin/models/{meter}/variants", json={"code": "zzoff", "name": "关时"})["id"]
        pid = call("POST", f"/api/admin/models/{meter}/profiles", json={"variant_id": vid, "content": POINTS})["id"]
        call("POST", f"/api/admin/models/profiles/{pid}/publish", json={"confirm": True})
        call("GET", f"/api/admin/models/{meter}")
        dev = f"/api/admin/projects/{sid}/config-devices"
        call("POST", dev, json={"model": {"model_id": meter}, "code": "zz-off-m", "name": "关时电表"})
        call("POST", dev, json={"model": {"model_id": meter}, "code": "zz-off-m2", "name": "x", "form": None})
        call("POST", dev, json={"model": {"model_id": meter}, "code": "zz-off-m3", "name": "x", "form": {"wiring": "1P2W"}})
        call("POST", dev, json={"model": {"model_id": meter}, "code": "zz off", "name": "x", "form": {}, "bus": 1})
        call("GET", dev)

        def rows(sql, *a):
            cur = su.execute(sql, a)
            names = [d.name for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
        out.append(["db", "device_category", rows("SELECT code, name, group_name, role, legacy_kind, sort, status, locked FROM device_category "
                                                  "WHERE code LIKE 'zz_off%%' ORDER BY code")])
        out.append(["db", "device_model", rows("SELECT id, category_code, brand_id, model_no, name, rated, status, verify, note FROM device_model "
                                               "WHERE model_no LIKE 'ZZ-OFF%%' ORDER BY model_no")])
        out.append(["db", "model_profile", rows("SELECT id, model_id, variant_id, version, transport, content, content_hash, status "
                                                "FROM model_profile WHERE model_id = %s", meter)])
        out.append(["db", "device", rows("SELECT id, code, name, kind, model, model_id, rated, area_id, measures_device_id, gateway_id, conn, "
                                         "params, overrides, profile_id, status, managed_by FROM device WHERE station_id = %s", sid)])
        out.append(["db", "point", rows("SELECT p.key, p.unit, p.measures_device_id, p.expected_interval_s FROM point p JOIN device d ON d.id = p.device_id "
                                        "WHERE d.station_id = %s ORDER BY p.key", sid)])
        out.append(["db", "device_asset", rows("SELECT id, model_id, sn, sn_source, ownership, status, station_id FROM device_asset "
                                               "WHERE station_id = %s", sid)])
        out.append(["db", "audit_log", rows("SELECT action, target_type, target_id, detail, station_id, result, actor_login FROM audit_log "
                                            "WHERE id > %s ORDER BY id", a0)])
    if text:
        ids: dict = {}
        return [[m, p, st, normalize_text(t, ids, f"{m} {p}")] for m, p, st, t in raw]
    out = json.loads(json.dumps(out, ensure_ascii=False, default=str))
    ids = {}
    return [normalize(e, ids, ctx=f"{e[0]} {e[1]}") for e in out]


if __name__ == "__main__":
    import psycopg
    text = sys.argv[1] == "--text"
    with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as su:
        res = run(su, text=text)
    with open(sys.argv[-1], "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"wrote {sys.argv[-1]}: {len(res)} entries")
