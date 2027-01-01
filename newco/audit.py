"""操作审计（99d-audit-agent.sql 的 audit_log，只追加）。

    audit.audit(c, request, "agent.create", "agent", aid, {"code": code}, agent_id=aid)

记什么见计划 §1.2 G14：管理平台全部写操作、登录成功 / 失败、退出、告警确认。普通查询不记。
操作人取 request.state.user（登录失败等没有会话的场合用 actor= 传 {"login": ...}）；角色 / 所属服务商从 authz.Principal 算。
关联站给了而租户 / 服务商没给时，按站当前的归属补上（SQL 里一并取，不多一次往返）。
"""
from __future__ import annotations

import json

from . import auth, authz

ROLE_ORDER = authz.ROLE_ORDER

INSERT_SQL = """
INSERT INTO audit_log (actor_id, actor_login, actor_role, actor_agent_id, action, target_type, target_id,
                       agent_id, station_id, tenant_id, detail, ip, result)
SELECT %(actor_id)s::bigint, %(actor_login)s, %(actor_role)s, %(actor_agent_id)s::bigint, %(action)s, %(target_type)s, %(target_id)s,
       coalesce(%(agent_id)s::bigint, s.agent_id), %(station_id)s::bigint, coalesce(%(tenant_id)s::text, s.tenant_id), %(detail)s::jsonb, %(ip)s, %(result)s
FROM (SELECT 1) one LEFT JOIN station s ON s.id = %(station_id)s::bigint
RETURNING id
"""


def actor_fields(P: authz.Principal | None, user: dict | None) -> dict:
    """操作人快照：id / 登录名 / 最高角色 / 所属服务商（多个时取最小 id）。"""
    roles = {s["role"] for s in P.scopes} if P else set()
    role = next((r for r in ROLE_ORDER if r in roles), "")
    return {"actor_id": (user or {}).get("id"), "actor_login": (user or {}).get("login", ""), "actor_role": role,
            "actor_agent_id": min(P.agent_ids) if P and P.agent_ids else None}


def audit(c, request, action: str, target_type: str = "", target_id=None, detail: dict | None = None,
          station_id: int | None = None, *, agent_id: int | None = None, tenant_id: str | None = None,
          result: str = "ok", actor: dict | None = None, principal: authz.Principal | None = None,
          platform_only: bool = False) -> int:
    """platform_only：只给平台看的记录（如 ai.chat_ask）——不记操作人所属服务商，免得同时挂着服务商授权的平台账号的记录
    经 actor_agent_id 出现在那家服务商的操作日志里（关联站、服务商也应留空，由调用方保证）。"""
    user = actor if actor is not None else getattr(request.state, "user", None)
    if principal is None and user and user.get("id") is not None:
        principal = authz.principal(c, request) if actor is None else authz.load(c, user)
    fields = actor_fields(principal, user)
    if platform_only:
        fields["actor_agent_id"] = None
    row = c.execute(INSERT_SQL, {
        **fields, "action": action, "target_type": target_type,
        "target_id": "" if target_id is None else str(target_id), "agent_id": agent_id, "station_id": station_id,
        "tenant_id": tenant_id, "detail": json.dumps(detail or {}, ensure_ascii=False, default=str),
        "ip": auth.client_ip(request), "result": result}).fetchone()
    return row[0]


# 系统自己用的账号（巡检、问答）：登录成功每小时都有，操作日志默认不列（带 system=1 才列）；登录失败照常列
SYSTEM_LOGINS = ("ai-agent", "ai-chat")

# 动作中文名（第 17 段：操作日志页和 CSV 导出共用；前端不再自带一份）。没收录的动作原样显示动作码。
ACTION_LABELS = {
    "agent.create": "新建服务商", "agent.update": "修改服务商档案", "agent.disable": "停用服务商", "agent.enable": "启用服务商",
    "agent.create_user": "新建服务商管理员", "agent.assign_station": "分配项目", "agent.unassign_station": "项目移回直营",
    "agent.attach_station": "分配项目", "agent.detach_station": "项目移回直营",
    "auth.login": "登录", "auth.logout": "退出登录", "auth.login_failed": "登录失败", "auth.password": "修改密码",
    "alarm.ack": "确认告警", "alarm.assign": "指派告警", "alarm.note": "告警备注", "alarm.close": "关闭告警",
    "maintenance.create": "新建维护窗口", "maintenance.end": "提前结束维护窗口",
    "project.submit": "提交登记", "project.withdraw": "撤回登记", "project.approve": "通过登记", "project.reject": "驳回登记",
    "project.change_agent": "换服务商", "project.sign": "标记已签合同", "project.deliver": "标记已交付",
    "license.create": "新建许可", "license.renew": "续费", "license.set_end": "改到期日",
    "license.set_products": "改开通模块",
    "user.create": "新建账号", "user.disable": "停用账号", "user.enable": "启用账号", "user.reset_password": "重置密码",
    "grant.create": "新增授权", "grant.update": "修改授权有效期", "grant.revoke": "撤销授权",
    "tenant.retention": "改数据保留天数", "station.address": "修改项目地址", "station.rename": "修改项目名称", "settings.update": "修改平台设置", "audit.export": "导出操作日志",
    "station_type.create": "新建站房类型", "station_type.update": "修改站房类型", "station_type.enable": "启用站房类型",
    "station_type.disable": "停用站房类型",
    "model.category_create": "新建设备类别", "model.category_update": "修改设备类别", "model.category_delete": "删除设备类别",
    "model.brand_create": "新建品牌", "model.brand_update": "修改品牌", "model.brand_delete": "删除品牌",
    "model.create": "新建型号", "model.update": "修改型号", "model.profile_create": "导入点表草稿",
    "model.profile_publish": "发布点表版本", "model.profile_retire": "停用点表版本",
    "model.submit": "提交型号到公共库", "model.submit_withdraw": "撤回型号提交", "model.approve": "通过型号提交", "model.reject": "驳回型号提交",
    "model.import_upload": "上传点表 AI 导入文件", "model.import_cancel": "取消点表 AI 导入",
    "gateway.register": "登记网关", "gateway.disable": "停用网关", "gateway.enable": "启用网关", "gateway.config_source": "切换网关配置来源", "gateway.low_freq": "登记低频网关周期",
    "gateway.credential.issue": "生成开通包", "gateway.credential.reset": "重置开通包", "gateway.credential.revoke": "作废开通包",
    "ota.release_upload": "上传网关程序版本", "ota.artifact_upload": "上传网关程序包", "ota.release_yank": "下架网关程序版本",
    "ota.rollout_create": "新建网关升级任务", "ota.rollout_start": "开始网关升级", "ota.rollout_advance": "放行下一批升级",
    "ota.rollout_pause": "暂停网关升级", "ota.rollout_resume": "继续网关升级", "ota.rollout_cancel": "取消网关升级",
    "ota.target_retry": "重试网关升级", "ota.target_reviewed": "确认升级后的数据质量",
    "energy_meter.update": "修改用电配置", "energy_area.create": "新建区域", "energy_area.update": "修改区域", "energy_area.delete": "删除区域",
    "energy_subitem.create": "新建用电细分", "energy_subitem.update": "修改用电细分", "energy_subitem.delete": "删除用电细分",
    "energy_category.update": "修改用电大类",
    "twin_layout.draft_save": "保存孪生图草稿", "twin_layout.draft_discard": "丢弃孪生图草稿", "twin_layout.import": "导入孪生图", "twin_layout.convert": "把手画的孪生图转成可编辑的",
    "twin_layout.publish": "发布孪生图", "twin_layout.rollback": "回滚孪生图", "twin_layout.withdraw": "撤回孪生图发布",
    "brand.update": "修改品牌设置", "brand.enable": "开通贴牌", "brand.disable": "关闭贴牌",
    "brand.image_set": "上传品牌图片", "brand.image_delete": "删除品牌图片",
    "device_alias.create": "添加设备别名", "device_alias.delete": "删除设备别名",
    "automation.rule_create": "新建规则", "automation.rule_rename": "规则改名", "automation.rule_draft_save": "保存规则草稿",
    "automation.rule_draft_discard": "丢弃规则草稿", "automation.rule_delete": "删除规则草稿",
    "automation.rule_publish": "发布规则", "automation.rule_rollback": "回滚规则", "automation.rule_disable": "停用规则", "automation.rule_enable": "启用规则",
    "ai.chat_ask": "AI 问答提问", "notify.channel_auto_disable": "通知渠道自动停用",
}

ROLE_LABELS = {"platform_admin": "平台管理员", "agent_admin": "服务商管理员", "tenant_admin": "租户管理员",
               "site_manager": "管理员", "operator": "运维员", "viewer": "巡查员"}


def action_name(action: str) -> str:
    return ACTION_LABELS.get(action, action)
