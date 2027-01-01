"""权限隔离整体测试：拿别人的编号把所有接口打一遍，谁都看不到、改不了不归自己管的东西。连库走真实中间件。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_isolation_db

五套虚构数据：甲一、甲二（同一个客户、同一个服务商），乙（另一个客户、另一个服务商），丙（另一个客户、同一个服务商），
丁（同一个客户、另一个服务商）。每套把能挂在项目上的对象都建一份，名称里带各自的标记串。
接口从 app.routes 枚举，新加的接口自动进来；路径参数、带编号的请求体字段和查询参数没登记就报错。
- 编号全是别人的：不能成功、不写库、响应里没有别人的名称；只归平台的接口一律 403；
- 自己的请求里只换一个别人的编号：同上，而且和换成不存在的编号比，状态码和内容（抹掉编号、时间）都一样；
- 不带编号的列表和汇总：别的项目建出来前后，结果一字不差（抹掉时间）；
- 对照组：平台管理员用别人的编号、服务商用自己的编号打得通，打不通的逐条写明原因，说明上面是权限拦的，不是请求填错了。
整个用例在一个事务里，每个请求一个保存点，跑完回滚。
"""
import base64
import copy
import json
import os
import re
import struct
import unittest
import uuid
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from newco import api, model_review

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
SWITCHES = {k: "1" for k in (
    "PROJECT_DEVICE_CONFIG", "ENERGY_CONFIG", "CONFIG_PUSH", "MQTT_DB_AUTH", "AI_CHAT", "AI_CHAT_FILES", "AI_CHAT_SCOPE", "MODEL_SPEC",
    "PROFILE_AI_IMPORT", "TWIN_AI_SUGGEST", "AGENT_MODELS", "MODEL_REVIEW", "AUTOMATION_RULES", "GATEWAY_OTA", "DATA_MISMATCH", "GATEWAY_PROVISION",
    "PROJECT_STAGE_FLOW", "ADMIN_STATION_ADDRESS_EDIT", "CATEGORY_FORMS", "UC100_SPLIT")}
PROFILE = {"byte_order": "ABCD", "manual": "虚构手册", "polls": [{"fc": 3, "start": 0, "count": 2, "interval_s": 5}],
           "points": [{"key": "p_total", "addr": 0, "type": "float32", "unit": "kW", "range": [0, 100]}]}

def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 6, 0, 0, 0))
                        + _chunk(b"IDAT", zlib.compress(b"\0" * (64 * 257))) + _chunk(b"IEND", b"")).decode()


def rule_content(device_id) -> dict:
    return {"schema": "newco.rule/1", "trigger": {"type": "threshold", "targets": [device_id], "key": "p_total", "op": "<", "value": 0.6},
            "hold": {"for_s": 300}, "actions": [{"type": "alarm", "severity": "critical"}]}


def templates() -> list:
    """(方法, 路由模板, 路径参数名, 路由)。"""
    from fastapi.routing import APIRoute
    return [(m, r.path, re.findall(r"\{(\w+)", r.path), r) for r in api.app.routes if isinstance(r, APIRoute) for m in sorted(r.methods - {"HEAD"})]


class World:
    """一个项目和挂在它上面的一整套对象。x = 路径参数名 → 编号。"""

    def __init__(self, t, mark: str, agent: int, tenant: str, ou: int):
        q, self.mark = t.q, mark
        n = f"zz {mark}"
        sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id, address, stage) VALUES (%s, %s, %s, %s, %s, %s, 'delivered') RETURNING id",
                tenant, ou, f"st-{mark}", n, agent, n)[0]
        q("INSERT INTO station_license (station_id, kind, starts_on, note) VALUES (%s, 'internal', current_date, %s) RETURNING id", sid, n)
        gw = q("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, %s, 'active', 'db') RETURNING id", f"gw-{mark}", tenant, sid, n)[0]
        bus = q("INSERT INTO gateway_bus (gateway_id, code, driver, params) VALUES (%s, %s, 'modbus_rtu', '{\"port\": \"/dev/zz\"}') RETURNING id, code", gw, f"b-{mark}")
        cfg = q("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content, note) VALUES (%s, 1, %s, %s, %s) RETURNING id", gw, uuid.uuid4().hex[:12], json.dumps({"n": n}), n)[0]
        q("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, reason) VALUES (%s, %s, %s, 'device_unknown') RETURNING id", tenant, gw, mark)
        q("INSERT INTO gateway_config_push (gateway_id, config_id, seq, status, initiator_role, message) VALUES (%s, %s, 1, 'applied', 'platform', %s) RETURNING id", gw, cfg, n)
        brand = q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, %s, %s) RETURNING id", mark, n, agent)[0]
        sub_brand = q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, %s, %s) RETURNING id", f"{mark}s", f"{n} s", agent)[0]
        model = q("INSERT INTO device_model (category_code, brand_id, model_no, name, status, owner_agent_id, visibility) "
                  "VALUES ('power_meter', %s, %s, %s, 'active', %s, 'private') RETURNING id", brand, f"M-{mark}", n, agent)[0]
        var = q("INSERT INTO model_variant (model_id, code, name) VALUES (%s, %s, %s) RETURNING id", model, f"v{mark}", n)[0]
        spec = q("INSERT INTO model_spec (model_id, suffix, model_no) VALUES (%s, 'S', %s) RETURNING id", model, f"S-{mark}")[0]
        prof = q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, note, published_at) "
                 "VALUES (%s, %s, 1, 'modbus', %s, 'published', %s, now()) RETURNING id", model, var, json.dumps(PROFILE), n)[0]
        sub_model = q("INSERT INTO device_model (category_code, brand_id, model_no, name, status, owner_agent_id, visibility) "
                      "VALUES ('power_meter', %s, %s, %s, 'active', %s, 'private') RETURNING id", sub_brand, f"MS-{mark}", n, agent)[0]
        sub = q("INSERT INTO model_submission (model_id, agent_id, status, snapshot, lint_report) VALUES (%s, %s, 'pending', %s, %s) RETURNING id",
                sub_model, agent, json.dumps(model_review.snapshot(t.su, sub_model)), "[]")[0]
        imp = q("INSERT INTO profile_import (model_id, variant_id, agent_id, filename, mime, size, sha256, status) VALUES (%s, %s, %s, %s, 'text/csv', 1, %s, 'need_review') RETURNING id",
                model, var, agent, f"{mark}.csv", "0" * 64)[0]
        area = q("INSERT INTO station_area (station_id, name) VALUES (%s, %s) RETURNING id", sid, n)[0]
        machine = q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) VALUES (%s, %s, %s, %s, 'compressor', 'db') RETURNING id", tenant, sid, f"c-{mark}", n)[0]
        area2 = q("INSERT INTO station_area (station_id, name) VALUES (%s, %s) RETURNING id", sid, f"{n} 2")[0]
        asset = q("INSERT INTO device_asset (asset_code, model_id, sn, note) VALUES (%s, %s, %s, %s) RETURNING id", f"KD-{mark}", model, f"SN-{mark}", n)[0]
        t.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, asset))
        q("INSERT INTO device_asset_event (asset_id, action, to_status, agent_id, detail) VALUES (%s, 'allocate', 'allocated', %s, %s) RETURNING id", asset, agent, json.dumps({"n": n}))
        dev = q("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, managed_by, bus_id, conn, model_id, profile_id, area_id, measures_device_id) "
                "VALUES (%s, %s, %s, %s, 'meter', %s, 'db', %s, '{\"unit_id\": 7}', %s, %s, %s, %s) RETURNING id", tenant, sid, f"m-{mark}", n, gw, bus[0], model, prof, area, machine)[0]
        pt = q("INSERT INTO point (tenant_id, device_id, key, unit, name, status) VALUES (%s, %s, 'p_total', 'kW', %s, 'active') RETURNING id", tenant, dev, n)[0]
        # 数据停在 20 分钟前：离每个「多久没新值」「近 1 小时」的界线都远，测试跑得快慢不影响结果
        t.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - interval '20 minutes' - i * interval '10 seconds', %s, %s, 12.5, 'GOOD', 'synced' FROM generate_series(0, 5) i", (tenant, pt))
        alias = q("INSERT INTO device_alias (device_id, alias) VALUES (%s, %s) RETURNING id", dev, n)[0]
        subitem = q("INSERT INTO energy_subitem (category_code, station_id, name) VALUES ('power', %s, %s) RETURNING id", sid, n)[0]
        t.su.execute("INSERT INTO energy_meter (device_id, station_id, is_total) VALUES (%s, %s, true)", (dev, sid))
        user = q("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id", tenant, f"u-{mark}", n)[0]
        grant = q("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'operator', %s) RETURNING id", user, tenant, sid)[0]
        alarm = q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at) VALUES (%s, %s, 'point_stale', %s, 'critical', %s, %s, now()) RETURNING id",
                  tenant, sid, f"m-{mark}", n, n)[0]
        win = q("INSERT INTO maintenance_window (tenant_id, station_id, starts_at, ends_at, planned_ends_at, reason, created_by_login) "
                "VALUES (%s, %s, now(), now() + interval '1 hour', now() + interval '1 hour', %s, %s) RETURNING id", tenant, sid, n, f"u-{mark}")[0]
        rule = q("INSERT INTO auto_rule (tenant_id, station_id, name, draft) VALUES (%s, %s, %s, '{}') RETURNING id", tenant, sid, n)[0]
        ver = q("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence) VALUES (%s, %s, 1, %s, %s) RETURNING id", rule, sid, json.dumps(rule_content(dev)), n)[0]
        t.su.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s WHERE id = %s", (ver, rule))
        app = q("INSERT INTO project_application (agent_id, customer_name, address, city_code, project_name, station_type) VALUES (%s, %s, %s, '320200', %s, 'air_compressor') RETURNING id", agent, n, n, n)[0]
        tv = q("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content, note) VALUES (%s, %s, 1, 'overlay', %s, %s) RETURNING id", tenant, sid, json.dumps({"schema": "newco.twin.overlay/1"}), n)[0]
        t.su.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (%s, %s, %s)", (sid, tenant, tv))
        ins = q("INSERT INTO agent_insight (tenant_id, station_id, site, kind, period_start, period_end, status, payload) "
                "VALUES (%s, %s, %s, 'daily_report', now() - interval '1 day', now(), 'ok', %s) RETURNING id", tenant, sid, f"st-{mark}", json.dumps({"summary": n}))[0]
        chat = q("INSERT INTO agent_chat (station_id, user_id, question, status, answer) VALUES (%s, %s, %s, 'done', %s) RETURNING id", sid, t.uid["platform"], n, n)[0]
        file = q("INSERT INTO agent_chat_file (station_id, user_id, name, kind, mime, size, content) VALUES (%s, %s, %s, 'file', 'text/csv', 1, 'x') RETURNING id", sid, t.uid["platform"], n)[0]
        q("INSERT INTO audit_log (actor_login, action, target_type, target_id, agent_id, station_id, tenant_id, detail) VALUES (%s, 'device.update', 'device', %s, %s, %s, %s, %s) RETURNING id",
          f"u-{mark}", str(dev), agent, sid, tenant, json.dumps({"n": n}))
        t.su.execute("INSERT INTO agent_brand (agent_id, brand_name, enabled, logo_light) VALUES (%s, %s, true, %s) ON CONFLICT DO NOTHING", (agent, n, base64.b64decode(_PNG)))
        # 一台已经移出的设备：原硬件报修，移回时要换一台
        gone = q("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id, managed_by, conn, model_id, profile_id, status) "
                 "VALUES (%s, %s, %s, %s, 'meter', %s, 'db', '{\"unit_id\": 8}', %s, %s, 'retired') RETURNING id", tenant, sid, f"g-{mark}", n, gw, model, prof)[0]
        old = q("INSERT INTO device_asset (asset_code, model_id, sn, note) VALUES (%s, %s, %s, %s) RETURNING id", f"KD-G{mark}", model, f"SNG-{mark}", n)[0]
        t.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, old))
        t.su.execute("UPDATE device_asset SET status = 'repair' WHERE id = %s", (old,))
        q("INSERT INTO device_asset_event (asset_id, action, from_status, to_status, agent_id, station_id, device_id, detail) "
          "VALUES (%s, 'remove', 'installed', 'allocated', %s, %s, %s, '{}') RETURNING id", old, agent, sid, gone)
        extra = {}
        for key, cat in (("sensor", "pressure_sensor"), ("gw", "edge_gateway")):
            mid = extra[f"{key}_model_id"] = q("INSERT INTO device_model (category_code, brand_id, model_no, name, status, owner_agent_id, visibility) "
                                               "VALUES (%s, %s, %s, %s, 'active', %s, 'private') RETURNING id", cat, brand, f"{key}-{mark}", n, agent)[0]
            v = q("INSERT INTO model_variant (model_id, code, name) VALUES (%s, 'v1', %s) RETURNING id", mid, n)[0]
            q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, note, published_at) "
              "VALUES (%s, %s, 1, 'modbus', %s, 'published', %s, now()) RETURNING id", mid, v, json.dumps(PROFILE), n)
        batch = q("INSERT INTO asset_import_batch (filename, rows) VALUES (%s, 1) RETURNING id", f"{mark}.xlsx")[0]
        gw_asset = q("INSERT INTO device_asset (asset_code, model_id, sn, note, batch_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                     f"KD-GW-{mark}", extra["gw_model_id"], f"SNW-{mark}", n, batch)[0]
        t.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, gw_asset))
        sug = q("INSERT INTO twin_suggest (station_id, user_id, status, result) VALUES (%s, %s, 'done', %s) RETURNING id", sid, user, json.dumps({"templates": [], "points": [], "answers": {"n": n}}))[0]
        self.x = {**extra, "gw_asset_id": gw_asset, "batch_id": batch, "gone_id": gone, "station_id": sid, "site": f"st-{mark}", "station": f"st-{mark}", "gateway_id": gw, "device_id": dev, "alarm_id": alarm, "asset_id": asset, "app_id": app,
                  "window_id": win, "user_id": user, "grant_id": grant, "model_id": model, "spec_id": spec, "variant_id": var, "profile_id": prof, "brand_id": brand,
                  "submission_id": sub, "import_id": imp, "rid": rule, "seq": 1, "area_id": area, "area2_id": area2, "alias_id": alias, "subitem_id": subitem, "agent_id": agent,
                  "point_id": f"m-{mark}:p_total", "chat_id": chat, "suggest_id": sug, "file_id": str(file), "code": bus[1], "key": "p_total", "kind": "logo_light",
                  "tenant_id": tenant, "insight_id": ins, "machine_id": machine, "point_ref": f"m-{mark}:p_total", "device_code": f"m-{mark}", "machine_code": f"c-{mark}", "login": f"u-{mark}", "project_name": n, "agent_code": q("SELECT code FROM agent WHERE id = %s", agent)[0], "sn": f"SN-{mark}"}


# 写接口的请求体（"$名" = 换成 World.x 里的编号）。没列的用接口文档里的例子；编号都要写成 "$名"，单个替换的用例才换得到。
# 一个接口有几种带编号的写法时用列表，逐个试
_SOON = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()

RAW = {"POST /api/sites/{site}/ai/chat/files", "POST /api/admin/profile-imports"}   # 请求体是文件原始字节
_P, _G, _M, _R = "/api/admin/projects/{station_id}", "/api/admin/gateways/{gateway_id}", "/api/admin/models/{model_id}", "/api/admin/projects/{station_id}/automation/rules"
_NEW = {"code": "zz-new", "name": "zz 新表", "gateway_id": "$gateway_id", "bus": "$code", "conn": {"unit_id": 9}, "form": {"wiring": "3P4W", "area_id": "$area_id"}}
_SENSOR = {**_NEW, "form": {"access": "rs485", "measures_device_id": "$machine_id"}}
PATHS = {"POST /api/admin/config-devices/{device_id}/restore": {"device_id": "gone_id"}}   # 路径参数换用别的对象
BODIES = {
    "POST /api/admin/agents/{agent_id}/disable": {"confirm": "$agent_code"},
    "POST /api/admin/agents/{agent_id}/enable": {"confirm": "$agent_code"},
    "PUT /api/admin/agents/{agent_id}/brand/images/{kind}": {"png_base64": _PNG},
    "POST /api/admin/applications/{app_id}/reject": {"comment": "虚构", "confirm": "$project_name"},
    "PUT /api/admin/settings": {"values": {}, "confirm": True},
    f"POST {_P}/sign": {"confirm": "$station", "contract_no": "HT-0001", "signed_on": "2026-12-01", "license_starts_on": "2026-12-01", "license_ends_on": "2027-12-01", "products": ["ops"]},
    f"POST {_P}/deliver": {"confirm": "$station", "delivered_on": "2026-12-01"},
    f"POST {_P}/license/renew": {"confirm": "$station", "starts_on": "2026-12-01", "ends_on": "2027-12-01"},
    f"POST {_P}/license/end-date": {"confirm": "$station", "ends_on": "2027-12-01"},
    f"POST {_P}/license/products": {"confirm": "$station", "products": ["ops"]},
    "POST /api/admin/model-submissions/{submission_id}/approve": {"confirm": True, "brand": "publish"},
    "POST /api/admin/alarms/{alarm_id}/assign": {"assignee_id": "$user_id"},
    "POST /api/admin/applications": {"agent_id": "$agent_id", "address": "虚构路 1 号", "city_code": "320200", "customer_name": "虚构客户", "project_name": "虚构项目", "station_type": "air_compressor"},
    "POST /api/admin/assets": {"model_id": "$model_id", "sn": "SN-NEW-1"},
    "POST /api/admin/assets/allocate": {"agent_id": "$agent_id", "asset_ids": ["$asset_id"], "confirm": True},
    "POST /api/admin/assets/recall": {"asset_ids": ["$asset_id"], "confirm": True},
    "POST /api/admin/assets/{asset_id}/scrap": {"confirm_sn": "$sn", "reason": "虚构"},
    "PATCH /api/admin/config-devices/{device_id}": {"profile_id": "$profile_id", "bus": "$code", "overrides": {"byte_order": "CDAB"}},
    "PATCH /api/admin/config-devices/{device_id}/points/{key}": {"measures_device_id": "$machine_id"},
    "POST /api/admin/config-devices/{device_id}/remove": {"confirm": "$device_code", "reason": "虚构"},
    "POST /api/admin/config-devices/{device_id}/replace": [
        {"asset_id": "$asset_id", "old_to": "repair", "reason": "虚构"}, {"asset_id": "$asset_id", "spec_id": "$spec_id", "reason": "虚构"},
        {"model": {"model_id": "$model_id", "spec_id": "$spec_id"}, "reason": "虚构"}],
    "POST /api/admin/config-devices/{device_id}/restore": {"spec_id": "$spec_id", "bus": "$code", "asset_id": "$asset_id"},
    "POST /api/admin/gateways": [{"station_id": "$station_id", "name": "zz 新网关", "asset_id": "$gw_asset_id"}, {"station_id": "$station_id", "name": "zz 新网关", "model_id": "$gw_model_id"}],
    f"POST {_G}/config-source": {"confirm_id": "$gateway_id", "config_source": "yaml"},
    f"POST {_G}/config-push": {"confirm": "$gateway_id", "seq": 1},
    f"POST {_G}/config-rollback": {"confirm": "$gateway_id", "to_seq": 1},
    "PATCH /api/admin/grants/{grant_id}": {"expires_at": _SOON},
    "POST /api/admin/grants/{grant_id}/revoke": {"confirm": "$login"},
    "POST /api/admin/maintenance-windows": [{"station_id": "$station_id", "device_id": "$device_id", "ends_at": _SOON, "reason": "虚构"}, {"alarm_id": "$alarm_id", "ends_at": _SOON, "reason": "虚构"}],
    "POST /api/admin/model-submissions/{submission_id}/reject": {"confirm": True, "comment": "虚构"},
    "POST /api/admin/models": {"brand_id": "$brand_id", "category_code": "compressor", "model_no": "ZZ-NEW-1", "name": "zz"},
    "POST /api/admin/models/brands": {"code": "zz-new-brand", "name": "zz 虚构新品牌"},
    "PATCH /api/admin/models/brands/{brand_id}": {"name": "zz 虚构改名"},
    f"PATCH {_M}": {"brand_id": "$brand_id"},
    f"POST {_M}/profiles": {"variant_id": "$variant_id", "content": PROFILE},
    f"POST {_M}/specs": {"suffix": "-Z", "variant_id": "$variant_id"},
    f"POST {_M}/specs/batch": {"items": [{"suffix": "-Z", "variant_id": "$variant_id"}]},
    f"PATCH {_M}/specs/{{spec_id}}": {"variant_id": "$variant_id"},
    f"POST {_P}/agent": {"agent_id": "$agent_id", "confirm": "$station"},
    f"PATCH {_P}/retention": {"days": 180, "confirm": "$station"},
    f"POST {_P}/areas": {"name": "zz 新区", "parent_id": "$area_id"},
    f"PATCH {_P}/areas/{{area_id}}": [{"name": "zz 改名"}, {"parent_id": "$area2_id"}],
    f"POST {_P}/config-devices": [{**_NEW, "asset_id": "$asset_id"}, {**_NEW, "model": {"model_id": "$model_id", "spec_id": "$spec_id"}, "profile_id": "$profile_id"},
                                  {**_NEW, "customer": {"model_id": "$model_id"}}, {**_SENSOR, "model": {"model_id": "$sensor_model_id"}}],
    f"PATCH {_P}/energy-meters": {"items": [{"device_id": "$device_id", "is_total": False, "area_id": "$area_id", "category_code": "power", "subitem_id": "$subitem_id", "measures_device_id": "$machine_id"}]},
    f"PATCH {_P}/energy-meters/{{device_id}}": {"is_total": False, "area_id": "$area_id", "category_code": "power", "subitem_id": "$subitem_id", "measures_device_id": "$machine_id"},
    f"PUT {_P}/twin/draft": {"content": {"schema": "newco.twin.overlay/1"}, "draft_rev": 0, "mode": "overlay"},
    f"POST {_P}/twin/rollback": {"confirm": "$station", "seq": 1},
    f"POST {_P}/twin/withdraw": {"confirm": "$station"},
    f"POST {_R}": {"name": "zz 新规则", "content": rule_content("$device_id")},
    f"PUT {_R}/{{rid}}/draft": {"draft_rev": 0, "content": rule_content("$device_id")},
    f"POST {_R}/{{rid}}/rollback": {"seq": 1, "seen_seq": 1, "seen_status": "enabled"},
    "POST /api/admin/users": {"display_name": "zz", "login": "zz-new-login", "password": "zz-new-password-1", "role": "viewer", "station_id": "$station_id"},
    "POST /api/admin/users/{user_id}/grants": {"role": "viewer", "station_id": "$station_id"},
    "POST /api/admin/users/{user_id}/disable": {"confirm": "$login"},
    "POST /api/admin/users/{user_id}/enable": {"confirm": "$login"},
    "POST /api/admin/users/{user_id}/reset-password": {"password": "zz-new-password-1", "confirm": "$login"},
    "POST /api/alarms/ack": {"ids": ["$alarm_id"]},
    "POST /api/sites/{site}/ai/chat": {"question": "现在功率多少", "session_id": "s-zz", "picked_device_id": "$device_id"},
    "POST /api/sites/{site}/ai/feedback": {"insight_id": "$insight_id", "useful": True},
}
for _x in ("credentials", "credentials/revoke", "disable", "enable"):
    BODIES[f"POST {_G}/{_x}"] = {"confirm_id": "$gateway_id"}
# 查询参数的值："$名" 是编号
QUERY = {"address": "虚构路", "draft_rev": "0", "points": "$point_ref", "start": str(int(datetime.now(timezone.utc).timestamp() * 1000) - 3600_000), "filename": "a.csv", "q": "表",
         "since": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), "confirm": "true", "scope": "虚构",
         "station_id": "$station_id", "agent_id": "$agent_id", "tenant_id": "$tenant_id", "device_id": "$device_id", "assignee_id": "$user_id",
         "model_id": "$model_id", "variant_id": "$variant_id", "brand_id": "$brand_id", "gateway_id": "$gateway_id", "area_id": "$area_id", "machine": "$machine_code", "batch_id": "$batch_id", "subitem": "$subitem_id", "station": "$station", "target_id": "$device_id"}


# 不在这里测：登录相关、存活检查、网关凭升级令牌下载（不认会话，用例在 test_api_ota_db）
OUT = {"/api/auth/login", "/api/auth/logout", "/api/auth/password", "/api/health", "/api/gateway/ota/a/{sha256}"}
# 只归平台的对象（升级版本、升级任务）：这里不建，非平台账号一律进不去
PLATFORM_IDS = {"release_id", "rollout_id", "sha256"}
# 不是谁家的编号：第几版、测点键、图片种类；{code} 在总线以外的接口里是平台字典的编码
SHARED_IDS = {"seq", "key", "kind"}
_TIME = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?([+-]\d\d:?\d\d|Z)?")
VOLATILE = {"duration_s", "computed_at", "generated_at", "age_s", "now", "server_time", "ts", "asof", "energy_today_kwh"}   # 每次请求都会变的字段（今日电量按读数估到此刻，每秒都在长）


def scrub(v):
    """抹掉时间，两次请求才比得了。"""
    if isinstance(v, dict):
        return {k: None if k in VOLATILE else scrub(w) for k, w in v.items()}
    if isinstance(v, list):
        return [scrub(w) for w in v]
    if isinstance(v, int) and v > 10**12:   # 毫秒时间戳
        return "T"
    return _TIME.sub("T", v) if isinstance(v, str) else v


def shape(text: str, x: dict) -> str:
    """响应内容，抹掉填进去的编号、标记和所有数字：剩下的不一样 = 能看出差别。"""
    for v in sorted((str(v) for v in x.values()), key=len, reverse=True):
        if not v.isdigit():
            text = text.replace(v, "#")
    return re.sub(r'(?<!"total":)(?<!\d)\d+', "0", text)   # 条数留着
# 平台对照组里打不通的，逐条写明原因
NOT_FOR_PLATFORM = {
    "POST /api/admin/models/{model_id}/submissions": "只有型号所属的服务商能提交",
    "POST /api/admin/model-submissions/{submission_id}/withdraw": "只能撤回自己的提交",
    "POST /api/admin/models/{model_id}/copy": "复制是给服务商用的",
    "POST /api/admin/models": "平台不能用服务商的私有品牌",
    "DELETE /api/admin/agents/{agent_id}/stations/{station_id}": "项目里有私有型号的设备，不能转走",
    "POST /api/admin/projects/{station_id}/license/end-date": "没有付费许可",
    "POST /api/admin/projects/{station_id}/agent": "已经属于该服务商",
}
# 只归平台的接口，路径或请求体里是平台自己的对象（升级版本、升级任务、平台字典）：这里不建，直接断言非平台账号 403
PLATFORM_ONLY = {f"{m} {p}" for m, p in (
    ("GET", "/api/admin/system/status"),
    ("PATCH", "/api/admin/models/categories/{code}"), ("DELETE", "/api/admin/models/categories/{code}"), ("PATCH", "/api/admin/station-types/{code}"),
    ("POST", "/api/admin/station-types/{code}/enable"), ("POST", "/api/admin/station-types/{code}/disable"), ("PATCH", "/api/admin/energy-categories/{code}"),
    ("POST", "/api/admin/energy-categories/{code}/subitems"), ("PATCH", "/api/admin/energy-subitems/{subitem_id}"),
    ("POST", "/api/admin/ota/rollouts/preview"), ("POST", "/api/admin/ota/rollouts"), ("POST", "/api/admin/ota/releases"))}
# 409 = 过了权限、卡在对象的状态上（路径里的编号照样和不存在的编号比过）。对照组只认这里列的，多一个、少一个都报错
STATE_409 = {
    *(f"POST {_P}/{x}" for x in ("sign", "deliver", "twin/convert", "twin/publish", "twin/rollback")), f"DELETE {_P}/areas/{{area_id}}",
    *(f"POST {_R}/{{rid}}/{x}" for x in ("publish", "rollback", "enable")), f"DELETE {_R}/{{rid}}",
    *(f"POST {_G}/{x}" for x in ("credentials", "credentials/revoke", "enable", "config-push", "config-rollback", "low-freq")), f"DELETE {_G}/buses/{{code}}",
    "DELETE /api/admin/models/brands/{brand_id}", "POST /api/admin/models/profiles/{profile_id}/publish",
    "POST /api/admin/assets/allocate", "POST /api/admin/assets/{asset_id}/return", "POST /api/admin/config-devices/{device_id}/sync-spec",
    "POST /api/admin/alarms/{alarm_id}/close",
    "GET /api/admin/profile-imports/{import_id}/review", "POST /api/admin/profile-imports/{import_id}/review", "POST /api/admin/profile-imports/{import_id}/draft",
}
# 服务商用不了的写接口（请求体里带编号的）：换编号测不到什么，只断言 403
NOT_FOR_AGENT = {
    f"PATCH {_P}/retention", *(f"POST {_P}/{x}" for x in ("agent", "sign", "deliver", "license/renew", "license/end-date", "license/products")),
    "POST /api/admin/gateways", *(f"POST {_G}/{x}" for x in ("config-source", "credentials/revoke", "disable", "enable", "low-freq")),
    "POST /api/admin/agents/{agent_id}/disable", "POST /api/admin/agents/{agent_id}/enable", "POST /api/admin/applications/{app_id}/reject",
    "POST /api/admin/assets", "POST /api/admin/assets/allocate", "POST /api/admin/assets/recall", "POST /api/admin/assets/{asset_id}/scrap",
    "POST /api/sites/{site}/ai/chat",
}
# 带编号、但没有登记进 BODIES / QUERY 的字段：写明为什么不用测
UNMAPPED = {
    "POST /api/sites/{site}/ai/chat session_id": "浏览器自己起的会话名，不是库里的编号",
    "POST /api/admin/model-submissions/{submission_id}/approve brand_id": "只给平台管理员",
    f"PATCH {_P}/energy-meters/{{device_id}} parent_meter_id": "还不支持，填了一律 400",
    f"PATCH {_P}/energy-meters items.parent_meter_id": "同上",
}
# 只换一个编号也回 2xx 的写接口，写明为什么没事；没列 WRITES 的照样断言没写库
OK_FOREIGN = {
    ("POST /api/alarms/ack", "alarm_id"): "批量确认逐条判权限，没权限的列在 skipped",
    (f"POST {_R}", "device_id"): "草稿能存认不出的设备，发布时按本项目校验（见 test_rule_on_foreign_device_is_not_publishable）",
    (f"PUT {_R}/{{rid}}/draft", "device_id"): "同上",
}
WRITES = {(f"POST {_R}", "device_id"), (f"PUT {_R}/{{rid}}/draft", "device_id")}
# 同一个客户的账号可以加到自己管的项目里（接口说明：同租户的账号才行）
SAME_TENANT = {("POST /api/admin/users/{user_id}/grants", "user_id")}


def _schemas() -> dict:
    return json.loads((ROOT / "docs/api/openapi.json").read_text())


def sample(s, S):
    """请求体的例子：文档里有 example 就用，没有就按类型凑一个过得了校验的。"""
    if "$ref" in s:
        s = S[s["$ref"].split("/")[-1]]
    if s.get("examples"):
        return s["examples"][0]
    for k in ("example", "const"):
        if k in s:
            return s[k]
    if "enum" in s:
        return s["enum"][0]
    for k in ("anyOf", "oneOf"):
        if k in s:
            return sample(s[k][0], S)
    t = s.get("type")
    if t == "object":
        return {k: sample(v, S) for k, v in s.get("properties", {}).items() if k in s.get("required", ())}
    return {"array": [], "integer": 1, "number": 1, "boolean": True}.get(t, "2030-01-01" if s.get("format") == "date" else "zz-sample-1")


def id_fields(s, S, pre="", seen=()) -> set:
    """请求体里名字以 _id / _ids 结尾的字段路径。"""
    if "$ref" in s:
        name = s["$ref"].split("/")[-1]
        return set() if name in seen else id_fields(S[name], S, pre, (*seen, name))
    out = set()
    for sub in (*s.get("anyOf", ()), *s.get("oneOf", ()), *([s["items"]] if isinstance(s.get("items"), dict) else ())):
        out |= id_fields(sub, S, pre, seen)
    for k, v in s.get("properties", {}).items():
        path = f"{pre}.{k}" if pre else k
        out |= ({path} if k.endswith(("_id", "_ids")) else set()) | id_fields(v, S, path, seen)
    return out


def query_names(route, required=False) -> set:
    def walk(d):
        return {p.alias for p in d.query_params if p.required or not required}.union(*map(walk, d.dependencies))
    return walk(route.dependant)


def fill(v, x):
    if isinstance(v, dict):
        return {k: fill(w, x) for k, w in v.items()}
    if isinstance(v, list):
        return [fill(w, x) for w in v]
    return x[v[1:]] if isinstance(v, str) and v.startswith("$") else v


def names(v) -> set:
    """请求体 / 查询里用到的编号名。"""
    if isinstance(v, dict):
        return set().union(*map(names, v.values())) if v else set()
    if isinstance(v, list):
        return set().union(*map(names, v)) if v else set()
    return {v[1:]} if isinstance(v, str) and v.startswith("$") else set()


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class IsolationTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)
        doc = _schemas()
        cls.S, cls.samples, cls.fields = doc["components"]["schemas"], {}, {}
        for p, ms in doc["paths"].items():
            for m, o in ms.items():
                j = (o.get("requestBody") or {}).get("content", {}).get("application/json")
                if j:
                    cls.samples[f"{m.upper()} {p}"] = sample(j["schema"], cls.S)
                    if ids := id_fields(j["schema"], cls.S):
                        cls.fields[f"{m.upper()} {p}"] = ids

    def setUp(self):
        from tests.test_model_spec_db import _OnePool
        self.enterContext(self.su.transaction(force_rollback=True))
        for p in (mock.patch.object(api, "pool", _OnePool(self.su)), mock.patch.dict(os.environ, SWITCHES),
                  mock.patch("newco.mqttauth.refresh")):
            p.start()
            self.addCleanup(p.stop)
        self.tok, self.uid = {}, {}
        self.user("platform", "platform_admin")
        tag = uuid.uuid4().hex[:5]
        self.ag = [self.q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-{k}-{tag}", f"zz iso{k}{tag}")[0] for k in "abd"]
        self.tn, self.ou = [f"zz-iso{k}{tag}" for k in "ab"], []
        for t in self.tn:
            self.su.execute("INSERT INTO tenant (id, name) VALUES (%s, %s)", (t, f"zz {t}"))
            self.ou.append(self.q("INSERT INTO org_unit (tenant_id, name) VALUES (%s, %s) RETURNING id", t, f"zz {t}")[0])
        sub = self.q("INSERT INTO org_unit (tenant_id, name, parent_id) VALUES (%s, 'zz 分厂', %s) RETURNING id", self.tn[0], self.ou[0])[0]
        self.tag = tag
        self.a1 = World(self, f"isoa1{tag}", self.ag[0], self.tn[0], sub)
        self.user("agent", "agent_admin", agent_id=self.ag[0])
        self.user("tenant", "tenant_admin", tenant_id=self.tn[0])
        self.user("org", "site_manager", tenant_id=self.tn[0], org_unit_id=sub)   # 只管甲一所在的分厂
        for r in ("site_manager", "operator", "viewer"):
            self.user(r, r, tenant_id=self.tn[0], station_id=self.a1.x["station_id"])

    def others(self):
        self.b = getattr(self, "b", None) or World(self, f"isob0{self.tag}", self.ag[1], self.tn[1], self.ou[1])
        self.a2 = World(self, f"isoa2{self.tag}", self.ag[0], self.tn[0], self.ou[0])
        self.c = getattr(self, "c", None) or World(self, f"isoc0{self.tag}", self.ag[0], self.tn[1], self.ou[1])
        self.d = World(self, f"isod0{self.tag}", self.ag[2], self.tn[0], self.ou[0])

    @staticmethod
    def ghost(w: "World") -> dict:
        """和 w 长得一样、但都不存在的编号。"""
        return {k: 2_000_000_000 if isinstance(v, int) else v.replace(w.mark, "isox000000") for k, v in w.x.items()} | {"seq": 1, "file_id": str(uuid.uuid4())}

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def user(self, who, role, **kw):
        login = f"zz-iso-{who}-{uuid.uuid4().hex[:6]}"
        uid = self.q("INSERT INTO users (login, display_name, password_hash, tenant_id) VALUES (%s, %s, 'x', %s) RETURNING id", login, login, kw.get("tenant_id"))[0]
        cols = {"user_id": uid, "role": role, **kw}
        self.su.execute(f"INSERT INTO user_scopes ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", tuple(cols.values()))
        self.uid[who], self.tok[who] = uid, self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (self.auth.token_hash(self.tok[who]), uid))

    # ---------- 发请求 ----------
    def written(self) -> dict:
        """本事务里各表写过的行数（审计、会话不算）。"""
        return {r[0]: r[1] for r in self.su.execute("SELECT relname, n_tup_ins + n_tup_upd + n_tup_del FROM pg_stat_xact_user_tables "
                                                    "WHERE schemaname = 'public' AND relname NOT IN ('audit_log', 'auth_session') AND n_tup_ins + n_tup_upd + n_tup_del > 0")}

    @contextmanager
    def _savepoint(self):
        with self.su.transaction(force_rollback=True):
            yield

    def call(self, who, m, tmpl, path_x: dict, body_x: dict | None = None, query: dict | None = None, body=None):
        """发一个请求；写的东西随保存点回滚。返回 (响应, 写过的表)。"""
        from fastapi.testclient import TestClient
        cl = TestClient(api.app, raise_server_exceptions=False)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tok[who])
        alt = PATHS.get(f"{m} {tmpl}", {})
        path = re.sub(r"\{(\w+)(?::\w+)?\}", lambda g: str(path_x.get(alt.get(g.group(1), g.group(1)), "1")), tmpl)
        kw = {} if body is None else {"json": fill(copy.deepcopy(body), body_x or path_x)}
        if f"{m} {tmpl}" in RAW:
            kw = {"content": "地址,名称\n1,虚构\n".encode(), "headers": {"Content-Type": "application/octet-stream"}}
        api.limiter = self.auth.FailLimiter()
        with self._savepoint():
            before = self.written()
            r = cl.request(m, path, params=query, **kw)
            wrote = {t for t, n in self.written().items() if n != before.get(t, 0)}
        if wrote and r.status_code >= 400:   # 计数含接口自己回滚掉的：再发一次，比表里的内容
            with self._savepoint():
                before = {t: self.content(t) for t in wrote}
                cl.request(m, path, params=query, **kw)
                wrote = {t for t in wrote if self.content(t) != before[t]}
        return r, wrote

    def content(self, table: str):
        return self.q(f"SELECT count(*), md5(string_agg(t::text, '|' ORDER BY t::text)) FROM {table} t")

    def bodies(self, m, tmpl) -> list:
        b = None if m == "GET" else BODIES.get(f"{m} {tmpl}", self.samples.get(f"{m} {tmpl}"))
        return b if isinstance(b, list) else [b]

    def query(self, m, tmpl, route, x) -> dict:
        """这个接口至少要带的查询参数：必填的；看板接口另带站（不带就是默认站，打不到要测的对象）。"""
        need = query_names(route, required=True)
        if "station_id" in query_names(route) and not tmpl.startswith("/api/admin/"):
            need |= {"station_id"}
        self.assertLessEqual(need, set(QUERY), f"{m} {tmpl}：必填查询参数要在 QUERY 里登记")
        if tmpl == "/api/admin/profile-imports" and m == "POST":
            need |= {"confirm", "scope"}
        if tmpl.endswith("/devices/find"):
            need |= {"q"}
        return {k: fill(QUERY[k], x) for k in need}

    def every(self):
        """要测的接口 × 请求体写法。"""
        for m, tmpl, ps, route in templates():
            if tmpl in OUT:
                continue
            for body in self.bodies(m, tmpl):
                yield m, tmpl, ps, route, body

    def not_leaked(self, r, w: World, what: str):
        """响应里不能有 w 的名称；w 的编号只有自己填进请求里的才能原样回显。"""
        self.assertNotIn(f"zz {w.mark}", r.text, what)
        sent = str(r.request.url) + r.request.content.decode("utf-8", "replace")
        if w.mark not in sent:
            self.assertNotIn(w.mark, r.text, what)

    # ---------- 用例 ----------
    def test_not_logged_in(self):
        for m, tmpl, _, route, body in self.every():
            r, wrote = self.call(None, m, tmpl, self.a1.x, query=self.query(m, tmpl, route, self.a1.x), body=body)
            self.assertEqual((r.status_code, wrote), (401, set()), f"{m} {tmpl}")

    def test_everything_is_registered(self):
        """新接口用了新的编号：在 World.x、BODIES、QUERY 里补上，或者在 UNMAPPED 写明为什么不用测。"""
        known, unknown = {k for v in PATHS.values() for k in v} | set(self.a1.x), []
        for m, tmpl, ps, route, _ in self.every():
            unknown += [f"{m} {tmpl} 路径 {p}" for p in ps if p not in known | PLATFORM_IDS]
            unknown += [f"{m} {tmpl} 查询 {q}" for q in sorted(query_names(route)) if q.endswith("_id") and q not in QUERY and f"{m} {tmpl} {q}" not in UNMAPPED]
            key = f"{m} {tmpl}"
            if key in PLATFORM_ONLY or set(ps) & PLATFORM_IDS or key not in self.fields:
                continue
            have = set().union(*(self.placed(b) for b in self.bodies(m, tmpl)))
            unknown += [f"{key} 请求体 {f}" for f in sorted(self.fields[key] - have) if f"{key} {f}" not in UNMAPPED]
        self.assertEqual(unknown, [])

    @staticmethod
    def placed(v, pre="") -> set:
        """请求体里填了 "$名" 的字段路径。"""
        if isinstance(v, dict):
            return set().union(*(IsolationTest.placed(w, f"{pre}.{k}" if pre else k) for k, w in v.items())) if v else set()
        if isinstance(v, list):
            return set().union(*(IsolationTest.placed(w, pre) for w in v)) if v else set()
        return {pre} if isinstance(v, str) and v.startswith("$") else set()

    def controls(self, who, x, skip=(), only_bodies=False):
        bad, stale = [], set(STATE_409)
        for m, tmpl, ps, route, body in self.every():
            key = f"{m} {tmpl}"
            if set(ps) & PLATFORM_IDS or key in PLATFORM_ONLY or only_bodies and not names(body):
                continue
            r, _ = self.call(who, m, tmpl, x, query=self.query(m, tmpl, route, x), body=body)
            if who == "agent" and key in NOT_FOR_AGENT:
                self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), key)
                continue
            stale -= {key} if r.status_code == 409 else set()
            if key not in skip and (r.status_code >= 400 and (r.status_code != 409 or key not in STATE_409)):
                bad.append(f"{key}: {r.status_code} {r.text[:160]}")
        return bad, stale

    def test_control_platform(self):
        """平台管理员用乙的编号、同样的请求体，能过校验、找得到对象。"""
        self.others()
        bad, stale = self.controls("platform", self.b.x, NOT_FOR_PLATFORM)
        self.assertEqual((bad, stale), ([], set()))

    def test_control_agent(self):
        """服务商用自己的编号打请求体里带编号的写接口，能成功：只换一个编号时，拦下来的就是那个编号。"""
        self.assertEqual(self.controls("agent", self.a1.x, only_bodies=True)[0], [])

    def attacks(self):
        """(谁, 自己的项目, 别人的项目)。"""
        a, b, c, d = self.a2, self.b, self.c, self.d
        for who, ws in (("agent", (b, d)), ("tenant", (b, c)), ("org", (a, d)), ("site_manager", (b, a)), ("operator", (b, a)), ("viewer", (b, a))):
            for w in ws:
                yield who, self.a1, w

    def test_all_ids_foreign(self):
        self.others()
        for who, own, other in self.attacks():
            for m, tmpl, ps, route, body in self.every():
                key = f"{m} {tmpl}"
                what = f"{who} → {other.mark} {key}"
                r, wrote = self.call(who, m, tmpl, other.x, query=self.query(m, tmpl, route, other.x), body=body)
                self.not_leaked(r, other, what)
                self.assertLess(r.status_code, 500, what)
                if key in PLATFORM_ONLY or set(ps) & PLATFORM_IDS:
                    self.assertEqual((r.status_code, wrote), (403, set()), what)
                elif {p for p in ps if other.x[p] != own.x[p]} - SHARED_IDS:
                    self.assertGreaterEqual(r.status_code, 400, what)
                    self.assertEqual(wrote, set(), what)

    def test_one_foreign_id(self):
        self.others()
        bad = []
        for who, own, other in self.attacks():
            ghost = self.ghost(other)
            for m, tmpl, ps, route, body in self.every():
                key, base = f"{m} {tmpl}", self.query(m, tmpl, route, own.x)
                if key in PLATFORM_ONLY or set(ps) & PLATFORM_IDS:
                    continue
                alt = PATHS.get(key, {})
                spots = [("path", alt.get(p, p)) for p in ps if p not in SHARED_IDS] + [("body", b) for b in sorted(names(body))] + \
                        [("query", k) for k in sorted(query_names(route)) if str(QUERY.get(k, "")).startswith("$")]
                for where, name in spots:
                    val = QUERY[name][1:] if where == "query" else name
                    if other.x[val] == own.x[val] or (key, name) in SAME_TENANT and other.x["tenant_id"] == own.x["tenant_id"]:
                        continue
                    what, got = f"{who} → {other.mark} {key} {where}.{name}", []
                    for x in (other.x, ghost):
                        px, bx, q = dict(own.x), dict(own.x), dict(base)
                        if where == "query":
                            q[name] = fill(QUERY[name], x)
                            if name == "station":
                                q.pop("station_id", None)
                        else:
                            (px if where == "path" else bx)[name] = x[name]
                        got.append((*self.call(who, m, tmpl, px, bx, q, body), x))
                    (r, wrote, _), (r0, _, _) = got
                    self.not_leaked(r, other, what)
                    if r.status_code != r0.status_code or shape(r.text, other.x) != shape(r0.text, ghost):
                        bad.append(f"{what}: 别人的 {r.status_code} {r.text[:120]} / 不存在的 {r0.status_code} {r0.text[:120]}")
                    if m != "GET" and ((key, name) not in OK_FOREIGN and r.status_code < 400 or (key, name) not in WRITES and wrote):
                        bad.append(f"{what}: {r.status_code} {r.text[:120]} 写了 {sorted(wrote)}")
        self.assertEqual(bad, [])

    def test_lists_and_counts_ignore_other_projects(self):
        """不带编号的 GET（列表、概览、角标、用量）：别的项目建出来之前和之后，看到的一样。"""
        def snap(whos):
            api._cache.clear()
            out = {}
            for who in whos:
                for m, tmpl, ps, route, _ in self.every():
                    if m == "GET" and not ps and tmpl != "/api/runs":   # /api/runs 是一台机器到此刻为止的运行时间，每秒都在变
                        r, _ = self.call(who, m, tmpl, {}, query=self.query(m, tmpl, route, self.a1.x))
                        out[who, tmpl] = (r.status_code, scrub(r.json()) if "json" in r.headers.get("content-type", "") else _TIME.sub("T", r.text))
            return out

        def same(before, after):
            for k in before:
                self.assertEqual(before[k], after[k], k)
        everyone, station = ("agent", "tenant", "org", "site_manager", "viewer"), ("org", "site_manager", "viewer")
        first = snap(everyone)
        self.assertGreater(sum(v[0] == 200 for v in first.values()), 60)
        self.b = World(self, f"isob0{self.tag}", self.ag[1], self.tn[1], self.ou[1])
        same(first, snap(everyone))      # 另一个客户、另一个服务商的项目：谁都不受影响
        self.c = World(self, f"isoc0{self.tag}", self.ag[0], self.tn[1], self.ou[1])
        same({k: v for k, v in first.items() if k[0] != "agent"}, snap(("tenant", *station)))   # 同一服务商、别的客户的项目：客户的人不受影响
        with self._savepoint():
            mine = snap(("agent",))
            World(self, f"isod0{self.tag}", self.ag[2], self.tn[0], self.ou[0])
            same(mine, snap(("agent",)))   # 同一客户、别的服务商的项目：服务商不受影响
        self.others()
        same({k: v for k, v in first.items() if k[0] in station}, snap(station))   # 只管甲一的人都不受影响

    def test_disabled_agent_sees_nothing(self):
        self.su.execute("UPDATE agent SET status = 'disabled' WHERE id = %s", (self.ag[0],))
        for m, tmpl, ps, route, body in self.every():
            r, wrote = self.call("agent", m, tmpl, self.a1.x, query=self.query(m, tmpl, route, self.a1.x), body=body)
            self.not_leaked(r, self.a1, f"{m} {tmpl}")
            self.assertEqual(wrote, set(), f"{m} {tmpl}")
            if ps and not set(ps) & PLATFORM_IDS:
                self.assertGreaterEqual(r.status_code, 400, f"{m} {tmpl}")

    def test_rule_on_foreign_device_is_not_publishable(self):
        """规则草稿可以存没写完的内容（含认不出的设备），发布时按本项目的设备校验。"""
        self.others()
        own, body = self.a1.x, rule_content(self.b.x["device_id"])
        self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (json.dumps(body), own["rid"]))
        rev = self.q("SELECT draft_rev FROM auto_rule WHERE id = %s", own["rid"])[0]
        r, wrote = self.call("agent", "POST", f"{_R}/{{rid}}/publish", own, body={"draft_rev": rev, "seen_seq": 1, "seen_status": "enabled"})
        self.assertEqual((r.status_code, wrote), (422, set()), r.text)
        self.not_leaked(r, self.b, "publish")


if __name__ == "__main__":
    unittest.main()
