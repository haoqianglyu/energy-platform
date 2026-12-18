"""平台设置（计划第 17 段）。

GET  /api/admin/settings          能力表「平台设置」（只有平台管理员）：可编辑项（库里）+ 只读项（运行中的进程实际值）
PUT  /api/admin/settings          同上，写；body {"values": {...}, "confirm": true}；整批校验，一条不过全部不写；记 settings.update
GET  /api/admin/settings/public   任何有有效授权的账号：服务联系方式（许可卡片 / 无授权页显示）

一期只有「服务联系方式」四项能在界面上改（platform_setting 表，99j-settings.sql）。会改变执行行为的开关（LICENSE_ENFORCE）、
在多处重复的阈值（提醒 / 宽限天数：license.py、99g 视图、web/src/license.js）只读展示，改法写在 effect / note 里。
只读清单是代码里的白名单，不遍历环境变量；不出现任何密码、密钥、token。
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from .errors import ApiError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, StrictBool

from . import api as A
from . import auth, authz, license
from .audit import audit

from .apidoc import T

router = APIRouter()

# 可编辑项：key → (中文名, 最大长度, 校验)
_PHONE = re.compile(r"^[0-9+\- ]*$")
EDITABLE = {
    "support.name": ("联系人称呼", 40, None),
    "support.phone": ("服务电话", 20, lambda v: bool(_PHONE.match(v)) or "只能填数字、+、- 和空格"),
    "support.email": ("服务邮箱", 100, lambda v: not v or v.count("@") == 1 or "邮箱格式不对"),
    "support.hours": ("服务时间", 40, None),
}

# 库脚本里的保留周期（99i-telemetry-retention.sql / 98-llm.sql / 99-agent.sql 为准；这里只用于展示）
DB_RETENTION = (("telemetry_1m", "1 分钟聚合", "25 个月"), ("telemetry_1h_1d", "1 小时 / 1 天聚合", "永久"),
                ("audit_log", "操作日志", "永久，只追加"), ("agent_insight_patrol", "AI 小时巡检", "1 年"),
                ("llm_call", "大模型调用记录", "180 天"), ("ingest_batch", "入库批次", "30 天"))


def _ro(group, key, label, value, display, source, effect, note=""):
    return {"group": group, "key": key, "label": label, "value": value, "display": display, "source": source,
            "effect": effect, "note": note}


def readonly_items() -> list[dict]:
    on = license.enforce()
    ro_logins = sorted(authz.READONLY_LOGINS)
    origins = sorted(A.ALLOWED_ORIGINS) if A.ALLOWED_ORIGINS else []
    items = [
        _ro("年费许可", "LICENSE_ENFORCE", "到期停服", on, "开启" if on else "关闭（只提醒，不停服）", "env", "restart",
            "打开后，过期超过宽限期的项目会停报告和 AI"),
        _ro("年费许可", "license.remind_days", "到期提醒", 30, "到期前 30 天", "code", "release", "license.py / 99g 视图 / 看板三处一致，随版本发布改"),
        _ro("年费许可", "license.urgent_days", "紧急提醒", 7, "到期前 7 天", "code", "release"),
        _ro("年费许可", "license.grace_days", "宽限期", 15, "到期后 15 天", "code", "release", "宽限期内照常使用，过后停服"),
        _ro("年费许可", "license.archive_months", "停服后归档", 6, "停服 6 个月后", "code", "release"),
        _ro("数据保留", "raw_retention_days.default", "原始数据（默认）", 90, "90 天", "db", "db", "按客户单独设置：项目详情 → 数据保留"),
    ]
    items += [_ro("数据保留", f"retention.{k}", label, v, v, "db", "db", "以库脚本为准") for k, label, v in DB_RETENTION]
    items += [
        _ro("账号与安全", "SESSION_HOURS", "登录有效期", auth.SESSION_HOURS, f"{auth.SESSION_HOURS:g} 小时", "env", "restart",
            "登录时没勾「保持登录」"),
        _ro("账号与安全", "REMEMBER_DAYS", "保持登录有效期", auth.REMEMBER_DAYS, f"{auth.REMEMBER_DAYS:g} 天", "env", "restart",
            "登录时勾了「记住我 / 在此设备上保持登录」；改密码、停用账号立刻失效"),
        _ro("账号与安全", "ADMIN_READONLY_LOGINS", "只读账号", ro_logins, "、".join(ro_logins) or "无", "env", "restart",
            "这些账号在管理平台只能看，不能写"),
        _ro("账号与安全", "ALLOWED_ORIGINS", "允许的写请求来源", origins, "、".join(origins) or "同源", "env", "restart"),
        _ro("账号与安全", "COOKIE_SECURE", "登录 Cookie 仅 HTTPS", auth.COOKIE_SECURE, "是" if auth.COOKIE_SECURE else "否", "env", "restart"),
        _ro("账号与安全", "MAX_GRANTS_PER_STATION", "每个项目授权上限", authz.MAX_GRANTS_PER_STATION,
            f"{authz.MAX_GRANTS_PER_STATION} 个", "code", "release"),
    ]
    return items


def _load(c) -> dict:
    rows = c.execute("SELECT s.key, s.value, s.updated_at, u.login FROM platform_setting s "
                     "LEFT JOIN users u ON u.id = s.updated_by WHERE s.key = ANY(%s)", (list(EDITABLE),)).fetchall()
    return {k: {"value": v if isinstance(v, str) else "", "updated_at": at.isoformat(timespec="seconds") if at else None,
                "updated_by": by} for k, v, at, by in rows}


def _payload(c) -> dict:
    cur = _load(c)
    return {"editable": [{"key": k, "label": lab, "max_len": n, "value": cur.get(k, {}).get("value", ""),
                          "updated_at": cur.get(k, {}).get("updated_at"), "updated_by": cur.get(k, {}).get("updated_by")}
                         for k, (lab, n, _) in EDITABLE.items()],
            "readonly": readonly_items()}


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, str]
    confirm: StrictBool | None = None   # 只认 JSON 的 true；1 / "true" / "yes" → 422


@router.get("/api/admin/settings", tags=[T.SETTINGS])
def settings_get(request: Request):
    with A.pool.connection() as c:
        authz.principal(c, request).require_admin_scope("settings")
        return _payload(c)


@router.put("/api/admin/settings", tags=[T.SETTINGS])
def settings_put(body: SettingsBody, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("settings", write=True)
        if body.confirm is not True:
            raise ApiError(400, "confirm: 请求体要带 confirm: true", code="confirm_required")
        clean, errs = {}, []
        for k, v in body.values.items():
            if k not in EDITABLE:
                errs.append(f"{k}: 不能在界面上修改")
                continue
            label, n, check = EDITABLE[k]
            v = (v or "").strip()
            if len(v) > n:
                errs.append(f"{label}: 最多 {n} 个字")
            elif check and (r := check(v)) is not True:
                errs.append(f"{label}: {r}")
            clean[k] = v
        if errs:
            raise HTTPException(400, "；".join(errs))
        with c.transaction():
            # 串行化并发保存：先拿事务级咨询锁再读旧值，否则两个请求读到同一份旧值，审计的 before 会错（Codex 第 17 段 3）
            c.execute("SELECT pg_advisory_xact_lock(hashtext('platform_setting'))")
            cur = _load(c)
            before = {k: cur.get(k, {}).get("value", "") for k in clean}
            changed = {k: v for k, v in clean.items() if before[k] != v}
            for k, v in changed.items():
                c.execute("INSERT INTO platform_setting (key, value, updated_at, updated_by) VALUES (%s, %s, now(), %s) "
                          "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), updated_by = EXCLUDED.updated_by",
                          (k, Jsonb(v), P.user["id"]))
            if changed:
                audit(c, request, "settings.update", "settings", None,
                      {"before": {k: before[k] for k in changed}, "after": changed}, principal=P)
        return _payload(c)


@router.get("/api/admin/settings/public", tags=[T.SETTINGS])
def settings_public(request: Request):
    # 任何已登录账号都能读（登录由中间件保证）：「没有有效授权」页正是要给无授权账号看联系方式，
    # 内容只有对外公开的客服信息（评审第 2 轮 Codex 建议，偏离第 17 段原定的「需有效授权」）
    with A.pool.connection() as c:
        cur = _load(c)
    return {"support": {k.split(".", 1)[1]: cur.get(k, {}).get("value", "") for k in EDITABLE}}


