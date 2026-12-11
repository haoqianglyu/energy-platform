"""P2-08a「两个开关都关」基线（#172 Codex 第 1 轮必须修 1）：型号详情、/api/admin/me、发布（成功 + 原有校验不过）的完整响应（含状态码）。

基线 profile_lint_off_baseline.json 是用合并前的 origin/main（c188f0a）代码实际跑出来冻结的；tests/test_profile_lint.py 用当前代码、
同样的输入（PROFILE_LINT=0、PROFILE_LINT_ENFORCE=0）再跑一遍，要求逐字相同（响应文本按原顺序序列化后比较）。重新生成（只在有意改变基线时）：

    mkdir /tmp/base && git archive c188f0a newco config deploy | tar -x -C /tmp/base
    # 临时库按 CI 顺序 initdb（10-schema → 20-roles.sh → 30-seed → [4-9]*.sql），再：
    cd /tmp/base && <venv>/bin/python <本仓库>/tests/fixtures/profile_lint_off_baseline_gen.py "<DSN>" > <本仓库>/tests/fixtures/profile_lint_off_baseline.json

本文件只用 c188f0a 上就有的接口；newco 从当前目录导入。输入：新建一个 zz 品牌 + 电表型号 + default 用法，导入一份缺
energy_imp_kwh 的点表并发布（关时照样成功），再导入一份单位写错的点表并发布（原有校验 422）；然后平台管理员、代理商管理员
各取一次型号详情和 /api/admin/me。会变的值归一：各种 id → "<id>"，时间 → "<ts>"，每次不同的后缀 → "<sfx>"。
"""
import json
import os
import sys
import uuid
from unittest import mock

ENV = {"PROFILE_LINT": "0", "PROFILE_LINT_ENFORCE": "0", "PROJECT_DEVICE_CONFIG": "0", "ENERGY_CONFIG": "0", "PROJECT_STAGE_FLOW": "0"}
WHO = ("platform-admin", "agent_demo")
_IDS = ("id", "model_id", "variant_id", "brand_id")
_TS = ("created_at", "published_at")
OK = {"manual": "zz 电表说明书 V1.2", "polls": [{"fc": 3, "start": 0, "count": 4}],
      "points": [{"key": "u", "addr": 0, "type": "float32", "unit": "V", "range": [0, 500]},
                 {"key": "p_total", "addr": 2, "type": "float32", "unit": "kW"}]}
BAD = {"polls": [{"fc": 3, "start": 0, "count": 4}],
       "points": [{"key": "u", "addr": 0, "type": "float32", "unit": "kV"},
                  {"key": "p_total", "addr": 2, "type": "float32", "unit": "kW"}]}


def _norm(x):
    if isinstance(x, dict):
        return {k: ("<id>" if k in _IDS and isinstance(v, int) else "<ts>" if k in _TS and v else _norm(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [_norm(v) for v in x]
    return x


def _snap(r, sfx=None, norm=True) -> dict:
    text = r.text.replace(sfx, "<sfx>") if sfx else r.text
    body = json.loads(text)
    return {"status": r.status_code, "body": json.dumps(_norm(body) if norm else body, ensure_ascii=False)}


def scenario(req) -> dict:
    """req(who, method, path, json=None) -> 响应。返回 {名字: {status, body}}，body 是按原键顺序序列化的文本。"""
    sfx = uuid.uuid4().hex[:8]
    out = {}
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
                                  json={"confirm": True}), sfx)
        for who in WHO:
            out[f"detail[{who}]"] = _snap(req(who, "GET", f"/api/admin/models/{mid}"), sfx)
            out[f"me[{who}]"] = _snap(req(who, "GET", "/api/admin/me"), norm=False)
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
