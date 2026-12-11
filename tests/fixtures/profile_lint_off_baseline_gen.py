"""P2-08a「两个开关都关」基线（#172 Codex 第 1 轮必须修 1）：型号详情、/api/admin/me、发布（成功 + 原有校验不过）的完整响应（含状态码）。

基线 profile_lint_off_baseline.json 是用合并前的 origin/main（c188f0a）代码实际跑出来冻结的；tests/test_profile_lint.py 用当前代码、
同样的输入（PROFILE_LINT=0、PROFILE_LINT_ENFORCE=0）再跑一遍，要求状态码和响应体逐字相同（响应体解析后按原键顺序重新序列化再比，
所以空白、转义写法不在比较范围内；键顺序、值都比）。重新生成（只在有意改变基线时）：

    mkdir /tmp/base && git archive c188f0a newco config deploy | tar -x -C /tmp/base
    # 临时库按 CI 顺序 initdb（10-schema → 20-roles.sh → 30-seed → [4-9]*.sql），再：
    cd /tmp/base && <venv>/bin/python <本仓库>/tests/fixtures/profile_lint_off_baseline_gen.py "<DSN>" > <本仓库>/tests/fixtures/profile_lint_off_baseline.json

本文件只用 c188f0a 上就有的接口；newco 从当前目录导入。输入：新建一个 zz 品牌 + 电表型号 + default 用法，导入一份缺
energy_imp_kwh 的点表并发布（关时照样成功），再导入一份单位写错的点表并发布（原有校验 422）；然后平台管理员、代理商管理员
各取一次型号详情和 /api/admin/me。会变的值归一：id 按 (表, 值) 首次出现编号 → "<model1>"、"<profile1>"…，时间里的数字 → 0，每次不同的后缀 → "<sfx>"；
/api/admin/me 不归一。
"""
import json
import os
import re
import sys
import uuid
from unittest import mock

ENV = {"PROFILE_LINT": "0", "PROFILE_LINT_ENFORCE": "0", "PROJECT_DEVICE_CONFIG": "0", "ENERGY_CONFIG": "0", "PROJECT_STAGE_FLOW": "0"}
WHO = ("platform-admin", "agent_demo")
_IDS = {"model_id": "model", "variant_id": "variant", "brand_id": "brand"}   # 外键字段 → 指向的表；"id" 看所在对象
_CTX = {"model": "model", "variants": "variant", "profiles": "profile"}       # 详情里各层对象是哪张表
_TS = ("created_at", "published_at")
OK = {"manual": "zz 电表说明书 V1.2", "polls": [{"fc": 3, "start": 0, "count": 4}],
      "points": [{"key": "u", "addr": 0, "type": "float32", "unit": "V", "range": [0, 500]},
                 {"key": "p_total", "addr": 2, "type": "float32", "unit": "kW"}]}
BAD = {"polls": [{"fc": 3, "start": 0, "count": 4}],
       "points": [{"key": "u", "addr": 0, "type": "float32", "unit": "kV"},
                  {"key": "p_total", "addr": 2, "type": "float32", "unit": "kW"}]}


def _norm(x, ids: dict, table: str):
    """id 按 (表, 值) 首次出现编号（<model1>、<profile2>…：同一行在各处编号相同，钉住每个字段指向哪一行）；
    时间只把数字换成 0、时区正负号换成 ±（库的时区本机是 -08:00、CI 是 +00:00；格式照样比）。table = 当前对象所在的表（它的 "id" 字段归这张表）。"""
    def ref(t, v):
        n = ids.setdefault((t, v), sum(1 for k in ids if k[0] == t) + 1)
        return f"<{t}{n}>"
    if isinstance(x, dict):
        return {k: (ref(table if k == "id" else _IDS[k], v) if (k == "id" or k in _IDS) and isinstance(v, int)
                    else re.sub(r"\d", "0", re.sub(r"[+-](?=\d\d:\d\d$)", "±", v)) if k in _TS and isinstance(v, str)
                    else _norm(v, ids, _CTX.get(k, table))) for k, v in x.items()}
    if isinstance(x, list):
        return [_norm(v, ids, table) for v in x]
    return x


def _snap(r, sfx=None, ids=None) -> dict:
    """状态码 + 响应体（解析后按原键顺序重新序列化；ids 为 None 时整份不归一）。"""
    text = r.text.replace(sfx, "<sfx>") if sfx else r.text
    body = json.loads(text)
    return {"status": r.status_code, "body": json.dumps(body if ids is None else _norm(body, ids, "profile"), ensure_ascii=False)}


def scenario(req) -> dict:
    """req(who, method, path, json=None) -> 响应。返回 {名字: {status, body}}，body 是按原键顺序序列化的文本。"""
    sfx = uuid.uuid4().hex[:8]
    out, ids = {}, {}
    with mock.patch.dict(os.environ, ENV):
        r = req("platform-admin", "POST", "/api/admin/models/brands", json={"code": f"zzbase-{sfx}", "name": f"zz基线{sfx}"})   # 不用 zz- 前缀：test_registry 会删 zz-% 品牌
        assert r.status_code == 201, r.text
        r = req("platform-admin", "POST", "/api/admin/models",
                json={"category_code": "power_meter", "brand_id": r.json()["id"], "model_no": f"ZZ-BASE-{sfx}"})
        assert r.status_code == 201, r.text
        mid = r.json()["id"]
        r = req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default", "name": "全点表"})
        assert r.status_code == 201, r.text
        vid = r.json()["id"]
        for name, content in (("publish_ok", OK), ("publish_invalid", BAD)):
            r = req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": content})
            assert r.status_code == 201, r.text
            out[name] = _snap(req("platform-admin", "POST", f"/api/admin/models/profiles/{r.json()['id']}/publish",
                                  json={"confirm": True}), sfx, ids)
        for who in WHO:
            out[f"detail[{who}]"] = _snap(req(who, "GET", f"/api/admin/models/{mid}"), sfx, ids)
            out[f"me[{who}]"] = _snap(req(who, "GET", "/api/admin/me"))
    return out


def main(dsn: str) -> None:
    sys.path.insert(0, os.getcwd())   # 用当前目录（合并前代码）的 newco
    import psycopg
    from fastapi.testclient import TestClient
    from psycopg_pool import ConnectionPool

    from newco import api, auth
    su = psycopg.connect(dsn, autocommit=True)
    pool = ConnectionPool(dsn, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                          configure=lambda conn: conn.execute("SET ROLE newco_api"))
    api.pool = pool
    client = TestClient(api.app)
    toks = {}
    for login in WHO:
        toks[login] = auth.new_token()
        su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                   "FROM users WHERE login = %s", (auth.token_hash(toks[login]), login))

    def req(who, method, path, **kw):
        client.cookies.clear()
        client.cookies.set(auth.COOKIE, toks[who])
        return client.request(method, path, **kw)

    print(json.dumps(scenario(req), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
