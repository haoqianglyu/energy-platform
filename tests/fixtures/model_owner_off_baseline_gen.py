"""P2-06a「开关 AGENT_MODELS 关着时响应与合并前相同」的基线：可见范围过滤用到的每个入口（型号列表 / 详情 / 规格、类别 / 品牌列表、
设备库按型号 / 品牌筛、建台账、配入三种给法、原位更换、孪生自动底图取的型号字段），平台管理员和代理商管理员各跑一遍。
基线 model_owner_off_baseline.json 用合并前 main（29cb0c1）的代码实际跑出来冻结（只在有意改变基线时重新生成）：

    mkdir /tmp/base && git archive 29cb0c1 | tar -x -C /tmp/base && cp tests/fixtures/model_owner_off_baseline_gen.py /tmp/base/tests/fixtures/
    # 用 /tmp/base 的 deploy/db/init 建临时库，再：
    cd /tmp/base && TEST_DB_DSN=... python tests/fixtures/model_owner_off_baseline_gen.py <本仓库>/tests/fixtures/model_owner_off_baseline.json

只用 29cb0c1 上就有的东西；整个场景在 force_rollback 的事务里，列表只留本场景建的行，动态值按首次出现的顺序换成占位符再比。
"""
import json
import os
import re
import sys
from unittest import mock

ENV = {"AGENT_MODELS": "0", "PROJECT_DEVICE_CONFIG": "1", "MODEL_SPEC": "1", "CATEGORY_FORMS": "0", "PROFILE_LINT": "0",
       "ENERGY_CONFIG": "0", "PROJECT_STAGE_FLOW": "0"}
WHO = ("platform-admin", "agent_demo")
POINTS = {"polls": [{"fc": 3, "start": 0, "count": 2, "interval_s": 5}],
          "points": [{"key": "p_total", "addr": 0, "type": "float32", "unit": "kW"}]}


def run(su) -> list:
    from fastapi.testclient import TestClient

    from newco import api, auth
    from tests.category_forms_off_scenario import normalize
    from tests.test_model_spec_db import _OnePool
    out = []
    q = lambda sql, *a: su.execute(sql, a).fetchone()   # noqa: E731
    with su.transaction(force_rollback=True), mock.patch.dict(os.environ, ENV), mock.patch.object(api, "pool", _OnePool(su)):
        toks = {}
        for login in WHO:
            toks[login] = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = %s", (auth.token_hash(toks[login]), login))
        tenant, ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        agent = q("SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id WHERE u.login = 'agent_demo' AND s.role = 'agent_admin'")[0]
        su.execute("INSERT INTO device_category (code, name, role, legacy_kind) VALUES ('zz_ownb', 'zz 归属基线', 'acq', 'meter')")
        brand = q("INSERT INTO device_brand (code, name, aliases) VALUES ('zzownb', 'zz 归属基线', '{zz-ob}') RETURNING id")[0]
        mids = []
        for no, status in (("ZZ-OWNB-1", "active"), ("ZZ-OWNB-2", "active"), ("ZZ-OWNB-D", "draft")):
            mids.append(q("INSERT INTO device_model (category_code, brand_id, model_no, status, twin_template) "
                          "VALUES ('zz_ownb', %s, %s, %s, 'meter') RETURNING id", brand, no, status)[0])
            su.execute("INSERT INTO model_spec (model_id, brand_id, suffix, model_no) VALUES (%s, %s, '', %s)", (mids[-1], brand, no))
            vid = q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", mids[-1])[0]
            su.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                       "VALUES (%s, %s, 1, 'modbus', %s, 'published', now())", (mids[-1], vid, json.dumps(POINTS)))
        m1, m2, md = mids
        sid, scode = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-ownb-st', '归属基线站', %s) "
                       "RETURNING id, code", tenant, ou, agent)
        assets = [q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", m, sn)[0]
                  for m, sn in ((m1, "ZZ-OWNB-SN1"), (m2, "ZZ-OWNB-SN2"), (m1, "ZZ-OWNB-SN3"))]
        su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = ANY(%s)", (agent, assets))
        cl = TestClient(api.app)

        def call(who, method, path, **kw):
            cl.cookies.clear()
            cl.cookies.set(auth.COOKIE, toks[who])
            r = cl.request(method, path, **kw)
            body = r.json()
            if method == "GET" and path.endswith(("/categories", "/brands")):   # 全表随共用测试库变，只比本场景建的
                body = {**body, "items": [i for i in body["items"] if i["code"] in ("zz_ownb", "zzownb")]}
            if "brand" in (body.get("facets") or {}):   # 维度计数的键是品牌 id
                body["facets"]["brand"] = {("<brand>" if k == str(brand) else k): n for k, n in body["facets"]["brand"].items()}
            out.append([who, method, re.sub(r"/\d+", "/<n>", path), r.status_code, body])
            return body

        for who in WHO:
            call(who, "GET", "/api/admin/models", params={"q": "ZZ-OWNB", "facets": "category,brand,status", "page_size": 100})
            call(who, "GET", "/api/admin/models", params={"brand_id": str(brand), "category": "zz_ownb"})
            call(who, "GET", "/api/admin/models/categories")
            call(who, "GET", "/api/admin/models/brands")
            for m in mids:
                call(who, "GET", f"/api/admin/models/{m}")
                call(who, "GET", f"/api/admin/models/{m}/specs")
            call(who, "GET", "/api/admin/models/999999999")
            call(who, "GET", "/api/admin/assets", params={"model_id": m1, "q": "ZZ-OWNB"})
            call(who, "GET", "/api/admin/assets", params={"brand_id": brand, "q": "ZZ-OWNB"})
            call(who, "POST", "/api/admin/assets", json={"model_id": m2, "sn": f"ZZ-OWNB-NEW-{who}"})
        dev = f"/api/admin/projects/{sid}/config-devices"
        d1 = call("agent_demo", "POST", dev, json={"model": {"model_id": m1}, "code": "zz-ob-1", "name": "基线 1"})
        call("agent_demo", "POST", dev, json={"customer": {"model_id": m2}, "code": "zz-ob-2", "name": "基线 2"})
        call("agent_demo", "POST", dev, json={"asset_id": assets[0], "code": "zz-ob-3", "name": "基线 3"})
        call("agent_demo", "POST", dev, json={"model": {"model_id": md}, "code": "zz-ob-4", "name": "草稿型号"})
        call("platform-admin", "POST", dev, json={"model": {"model_id": m2}, "code": "zz-ob-5", "name": "基线 5"})
        call("agent_demo", "POST", f"/api/admin/config-devices/{d1['id']}/replace", json={"asset_id": assets[1], "reason": "换型号"})
        call("agent_demo", "POST", f"/api/admin/config-devices/{d1['id']}/replace", json={"asset_id": assets[2], "reason": "又换回"})
        ctx = api._twin_compose({"id": sid, "code": scode, "name": "归属基线站", "tenant_id": tenant}, pick="auto", conn=su)[1]["ctx"]
        out.append(["twin", "ctx.every", sorted(ctx["every"], key=lambda d: d["code"])])
    out = json.loads(json.dumps(out, ensure_ascii=False, default=str))
    ids: dict = {}
    return [normalize(e, ids, ctx=f"{e[0]} {e[1]} {e[2]}") for e in out]


if __name__ == "__main__":
    import psycopg
    sys.path.insert(0, os.getcwd())   # 用当前目录（合并前代码）的 newco 和 tests
    with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as su:
        res = run(su)
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"wrote {sys.argv[1]}: {len(res)} entries")
