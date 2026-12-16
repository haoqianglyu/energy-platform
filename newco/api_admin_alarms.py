"""告警中心与维护窗口接口（设备与告警管理计划 §5.3 / §5.6 / §5.8 / §6.2，二期第 16 段 PR-B）。无迁移，库结构见 99zc。

GET  /api/admin/alarms                              跨项目告警列表（游标分页）
GET  /api/admin/alarms/{id}                         详情：全部字段 + 时间线 events（最新 500 条）+ 覆盖它的生效窗口 + prev / next 链
GET  /api/admin/alarm-counts                        未处理告警计数（顶栏、列表页签；二期第 17 段 PR-E）
POST /api/admin/alarms/{id}/ack                     确认（同看板确认，走能力表）
GET  /api/admin/alarms/{id}/assignees               指派候选人（指派下拉框；二期第 17 段 PR-F）
POST /api/admin/alarms/{id}/assign                  指派 / 取消指派
POST /api/admin/alarms/{id}/notes                   追加备注（不能改、不能删）
POST /api/admin/alarms/{id}/close                   关闭（只能关已恢复的，原因五选一）
GET  /api/admin/maintenance-windows                 维护窗口列表（页码分页）
POST /api/admin/maintenance-windows                 新建窗口（项目级 / 设备级；带 alarm_id = 从告警上快捷屏蔽）
POST /api/admin/maintenance-windows/{id}/end        提前结束

权限：P.require_admin_scope("alarms" | "maintenance", write)。巡查员、AI 巡检账号（viewer）只读；只读账号（demo-admin）写一律 403。
写接口：同一事务里 锁行（FOR UPDATE，和 apply_alarms 的重开互斥）→ 判范围 → 业务 → 审计。对象不存在：平台管理员 404、其他人 403。
状态列的跳变（确认 / 关闭 / 屏蔽）由 99zc 的触发器记 alarm_event；指派、备注由 alarm_lifecycle 在同一事务里显式记。
窗口时长上限按本人在该站对 maintenance 有写权限的最高角色（alarm_lifecycle.MAINT_MAX_S），超了 422 window_too_long。
人员显示（二期第 18 段 PR-G）：看的人对该站是客户侧（_privileged 按站判）时，平台账号（authz.platform_account_sql）和对不上账号的历史登录名
一律显示成「刻度云平台运维」、id 给 null（口径同操作日志 api_admin.customer_view）；服务商的人照常显示。指派只接受调用者自己的候选人（_assignable）。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import alarm_lifecycle as L
from . import api as A
from . import authz, listing
from .alarm_names import user_rules
from .api_admin import PLATFORM_ACTOR_LABEL, _privileged
from .apidoc import T, perm
from .audit import audit
from .diag_task import rules_for
from .errors import ApiError

router = APIRouter()
RATE = "无单独限流（走全局会话鉴权）。"
BJ = ZoneInfo("Asia/Shanghai")
EVENTS_MAX = 500
START_SLACK_S = 300   # 窗口开始时间最多早于现在 5 分钟（表单填写的耗时）


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(feature: str, write: bool = False) -> dict:
    return {**perm.admin(feature, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有该功能的读 / 写能力、对象不在管辖范围（非平台管理员访问不存在的对象也是 403），或只读账号写"},
           404: {"description": "对象不存在（只有平台管理员会看到）"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def _iso(t: datetime | None) -> str | None:
    return t.astimezone(BJ).isoformat(timespec="seconds") if t is not None else None


def _drop_diag_cache() -> None:
    with A._cache_lock:   # 同看板确认：总览 / 场景页的告警块缓存 5 s
        for k in [k for k in A._cache if k.startswith("diag:")]:
            del A._cache[k]


# ---------- 模型 ----------
class UserRef(BaseModel):
    id: int | None = _F("账号 id；客户侧看平台账号时为 null")
    login: str = _F("登录名；客户侧看平台账号时为「刻度云平台运维」")
    display_name: str = _F("显示名；客户侧看平台账号时为「刻度云平台运维」")


_EX_USER = {"id": 12, "login": "zhang.ops", "display_name": "张工"}
_EX_ALARM = {
    "id": "1024", "station_id": 2, "station_name": "无锡实验台", "rule": "pressure_low", "rule_name": "排气压力过低",
    "subject": "", "severity": "warning", "title": "排气压力过低", "desc": "排气压力 0.52 MPa 低于 0.55 MPa（已恢复，持续 12 分钟）",
    "value": 0.52, "threshold": 0.55, "started_at": "2026-11-27T09:00:00+08:00", "ended_at": "2026-11-27T09:12:00+08:00",
    "active": False, "duration_s": 720, "acked": True, "acked_at": "2026-11-27T09:05:00+08:00", "acked_by": "zhang.ops",
    "rule_text": "排气压力 < 0.55 MPa 持续 60 s 触发", "can_ack": True,
    "station_code": "st-lab-01", "agent_id": 1, "closed": True, "closed_at": "2026-11-27T10:00:00+08:00", "closed_by": _EX_USER,
    "close_reason": "fixed", "close_note": "更换进气滤芯", "assignee": _EX_USER, "assignee_lost": False, "device_id": 31, "suppressed": False,
    "in_maintenance": False, "repeat_count": 0, "prev_alarm_id": None, "source": "platform", "can_write": True}


class AlarmItem(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_ALARM]})
    id: str = _F("告警 id（字符串，同看板）")
    station_id: int = _F("项目（站）id")
    station_name: str | None = _F("项目名称")
    rule: str = _F("规则编码")
    rule_name: str = _F("规则中文名")
    subject: str = _F("对象（设备编号 / 设备编号:测点；空串 = 整站）")
    severity: Literal["critical", "warning", "info"] = _F("级别")
    title: str = _F("标题")
    desc: str = _F("描述（已恢复的附持续时长）")
    value: float | None = _F("触发时的值")
    threshold: float | None = _F("阈值")
    started_at: str = _F("开始时间")
    ended_at: str | None = _F("恢复时间；null = 仍在触发")
    active: bool = _F("仍在触发")
    duration_s: int = _F("持续秒数（未恢复的算到现在）")
    acked: bool = _F("已确认")
    acked_at: str | None = _F("确认时间")
    acked_by: str | None = _F("确认人登录名；客户侧看平台账号（含对不上账号的历史确认人）时为「刻度云平台运维」")
    rule_text: str = _F("规则的触发 / 恢复条件")
    can_ack: bool = _F("本人在该站的角色能否确认（看板口径）")
    station_code: str = _F("项目编码")
    agent_id: int | None = _F("所属服务商 id；客户侧角色一律为 null")
    closed: bool = _F("已关闭")
    closed_at: str | None = _F("关闭时间")
    closed_by: UserRef | None = _F("关闭人；系统关闭（提示级自动关闭、超期归档、历史数据）为 null")
    close_reason: Literal["fixed", "threshold", "false_alarm", "commissioning", "other",
                          "auto_recovered", "expired", "legacy"] | None = _F(
        "关闭原因：fixed 真实故障已处理 / threshold 工况正常（阈值不合适）/ false_alarm 误报 / commissioning 调试 / other 其他；"
        "系统：auto_recovered 提示级恢复自动关闭 / expired 超期未处理 / legacy 历史数据")
    close_note: str | None = _F("关闭说明")
    assignee: UserRef | None = _F("负责人")
    assignee_lost: bool = _F("true = 有负责人，但他已停用，或在该项目上不再有运维员及以上角色（授权撤销、过期、所属服务商停用）；"
                             "只对未关闭的告警算，已关闭、没有负责人的恒为 false。负责人不会被自动清掉，可以重新指派")
    device_id: int | None = _F("设备 id（按对象尽力匹配；整站或网关级为 null）")
    suppressed: bool = _F("触发时落在维护窗口内（不计入统计，也不进未处理数）")
    in_maintenance: bool = _F("当前是否被生效中的维护窗口覆盖（实时算）")
    repeat_count: int = _F("合并窗口内的重复触发次数")
    prev_alarm_id: int | None = _F("上一条同键告警（已关闭后再触发时新建，指向旧的那条）")
    source: Literal["platform", "device"] = _F("platform 平台规则算出 / device 设备自报")
    can_write: bool = _F("本人能否在该项目上处置（告警中心写能力）")


class AlarmPage(listing.CursorPage[AlarmItem]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX_ALARM], "page_size": 20, "next_cursor": None,
                                                               "total": 1, "total_capped": False}]})


class AlarmEventOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 88, "at": "2026-11-27T09:20:00+08:00", "kind": "note",
                                                               "actor_id": 12, "actor_login": "zhang.ops", "detail": {"text": "已通知厂家"}}]})
    id: int = _F("事件 id")
    at: str = _F("时间")
    kind: Literal["triggered", "recovered", "reopened", "acked", "assigned", "note", "closed", "suppressed", "unsuppressed",
                  "escalated", "notified"] = _F("事件类型")
    actor_id: int | None = _F("操作人 id；系统事件为 null；客户侧看平台账号时为 null")
    actor_login: str = _F("操作人登录名快照；系统事件为空串；客户侧看平台账号（含对不上账号的历史记录）时为「刻度云平台运维」")
    detail: dict[str, Any] = _F("细节：note = {text}；assigned = {from, to, from_user, to_user}（from / to = 账号 id，"
                                "from_user / to_user = 读时解析的 {id, login, display_name}，没有为 null；客户侧看平台账号时 id 为 null、名字为「刻度云平台运维」）；"
                                "closed = {reason, note}；triggered = {severity, value, threshold, prev_alarm_id}")


_EX_WIN = {"id": 5, "station_id": 2, "station_code": "st-lab-01", "station_name": "无锡实验台", "device_id": 31, "device_code": "ac-1",
           "starts_at": "2026-11-27T09:00:00+08:00", "ends_at": "2026-11-27T11:00:00+08:00", "planned_ends_at": "2026-11-27T11:00:00+08:00",
           "reason": "更换进气滤芯", "source_alarm_id": 1024, "created_by_login": "zhang.ops", "created_at": "2026-11-27T09:00:00+08:00",
           "ended_by_login": None, "ended_early_at": None, "state": "active", "can_write": True}


class MaintWindowOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_WIN]})
    id: int = _F("窗口 id")
    station_id: int = _F("项目（站）id")
    station_code: str = _F("项目编码")
    station_name: str = _F("项目名称")
    device_id: int | None = _F("设备 id；null = 整个项目")
    device_code: str | None = _F("设备编号")
    starts_at: str = _F("开始时间")
    ends_at: str = _F("结束时间（提前结束后为实际结束时间；未开始就取消的等于开始时间）")
    planned_ends_at: str = _F("创建时计划的结束时间")
    reason: str = _F("原因")
    source_alarm_id: int | None = _F("从哪条告警上快捷屏蔽创建的")
    created_by_login: str = _F("创建人登录名；客户侧看平台账号时为「刻度云平台运维」")
    created_at: str = _F("创建时间")
    ended_by_login: str | None = _F("提前结束的操作人；客户侧看平台账号时为「刻度云平台运维」")
    ended_early_at: str | None = _F("提前结束的时间")
    state: Literal["active", "upcoming", "ended"] = _F("active 生效中 / upcoming 未开始 / ended 已结束")
    can_write: bool = _F("本人能否在该项目上开 / 结束窗口")


class MaintWindowPage(listing.Page[MaintWindowOut]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX_WIN], "page": 1, "page_size": 20, "total": 1}]})


class AlarmLink(BaseModel):
    id: int = _F("告警 id")
    started_at: str = _F("开始时间")
    ended_at: str | None = _F("恢复时间")
    close_reason: str | None = _F("关闭原因；null = 未关闭")


class AlarmDetail(AlarmItem):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        **_EX_ALARM, "events": [AlarmEventOut.model_config["json_schema_extra"]["examples"][0]], "events_truncated": False, "windows": [],
        "prev": None, "next": None}]})
    events: list[AlarmEventOut] = _F(f"时间线：最新的 {EVENTS_MAX} 条，按时间正序")
    events_truncated: bool = _F(f"true = 事件超过 {EVENTS_MAX} 条，更早的没有返回")
    windows: list[MaintWindowOut] = _F("当前覆盖这条告警的生效窗口")
    prev: AlarmLink | None = _F("上一条（prev_alarm_id）")
    next: AlarmLink | None = _F("下一条（prev_alarm_id 指向本条的最新一条）")


class AlarmCounts(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"open": 7, "active": 3, "unacked": 4, "critical": 1, "mine": 2}]})
    open: int = _F("未处理：未关闭、且不是在维护窗口内触发的（= 列表 closed=0&suppressed=0 的 total；列表 total 在 10000 处封顶，这里是精确值）。顶栏显示这个数")
    active: int = _F("open 里仍在触发的（再加 cond=active）")
    unacked: int = _F("open 里未确认的（再加 acked=0）")
    critical: int = _F("open 里严重级的（再加 severity=critical）")
    mine: int = _F("open 里负责人是本人的（再加 assignee_id=me）")


class AckOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": "1024", "acked": True, "acked_at": "2026-11-27T09:05:00+08:00"}]})
    id: str = _F("告警 id")
    acked: bool = _F("恒为 true")
    acked_at: str = _F("确认时间（已确认的返回原确认时间）")


class AlarmAssignBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"assignee_id": 12}, {"assignee_id": None}]})
    assignee_id: int | None = _F("负责人账号 id；null = 取消指派。必须在本人的候选人列表里（GET /api/admin/alarms/{id}/assignees）")


class AssigneeOut(BaseModel):
    id: int = _F("账号 id（即指派接口的 assignee_id）")
    login: str = _F("登录名")
    display_name: str = _F("显示名")
    role: Literal["platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator"] = _F(
        "该账号在这条告警所在项目上的最高角色（客户侧调用者只按客户侧角色算）")


class AssigneeList(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [
        {"id": 12, "login": "zhang.ops", "display_name": "张工", "role": "operator"},
        {"id": 15, "login": "li.mgr", "display_name": "李经理", "role": "site_manager"}]}]})
    items: list[AssigneeOut] = _F("候选人，按角色从高到低、再按登录名排序；不分页（只含该项目上的账号）")


class AlarmNoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"text": "已通知厂家，明早上门"}]})
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=L.NOTE_MAX)] = _F("备注，1–1000 字")


class AlarmCloseBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"reason": "fixed", "note": "更换进气滤芯"},
                                                                                {"reason": "other", "note": "客户临时停产"}]})
    reason: Literal["fixed", "threshold", "false_alarm", "commissioning", "other"] = _F(
        "关闭原因：fixed 真实故障已处理 / threshold 工况正常（阈值不合适）/ false_alarm 误报 / commissioning 调试 / other 其他（必须带 note）")
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=L.NOTE_MAX)] | None = _F("说明，≤ 1000 字", default=None)


class MaintWindowBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"station_id": 2, "device_id": 31, "ends_at": "2026-11-27T17:00:00+08:00", "reason": "更换进气滤芯"},
        {"alarm_id": 1024, "ends_at": "2026-11-27T11:00:00+08:00", "reason": "屏蔽 2 小时：等厂家上门"}]})
    station_id: int | None = _F("项目（站）id；带 alarm_id 时可不填（取自告警），填了必须一致", default=None)
    device_id: int | None = _F("设备 id；不填 = 整个项目。带 alarm_id 时取自告警，不能另填", default=None)
    starts_at: datetime | None = _F("开始时间（ISO 8601 带偏移）；不填 = 现在。不能早于现在 5 分钟以上", default=None)
    ends_at: datetime = _F("结束时间（ISO 8601 带偏移），必须晚于开始时间和现在；时长上限见 window_too_long")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] = _F("原因，1–500 字")
    alarm_id: int | None = _F("从这条告警上快捷屏蔽：站和设备取自它，还要求对它有告警中心读权限", default=None)


# ---------- 告警行 ----------
SEVERITIES = ("critical", "warning", "info")
ALARM_FROM = ("alarm a JOIN station s ON s.id = a.station_id LEFT JOIN users cu ON cu.id = a.closed_by "
              "LEFT JOIN users au ON au.id = a.assignee_id")
IN_MAINT = ("EXISTS (SELECT 1 FROM maintenance_window w WHERE w.station_id = a.station_id "
            "AND (w.device_id IS NULL OR w.device_id = a.device_id) AND w.starts_at <= now() AND now() < w.ends_at)")


def _masked_sql(uid: str, login: str) -> str:
    """客户侧要不要遮这个操作人（SQL 布尔）：有账号 id 看是不是平台账号；没有 id 但有登录名（回填的历史记录）也遮；都没有（系统）不遮。"""
    return f"(CASE WHEN {uid} IS NOT NULL THEN {authz.platform_account_sql(uid)} ELSE coalesce({login}, '') <> '' END)"


# 前 14 列 = api.ALARM_COLS 的顺序（交给看板的 _alarm_json，字段口径一致）；最后 3 列 = 确认人 / 关闭人 / 负责人是否对客户侧遮
ALARM_COLS = ("a.id, a.station_id, a.rule, a.subject, a.severity, a.title, a.descr, a.value, a.threshold, a.started_at, "
              "a.ended_at, a.acked_at, a.acked_by, a.updated_at, "
              "s.code, s.name, s.agent_id, a.closed_at, a.closed_by, cu.login, cu.display_name, a.close_reason, a.close_note, "
              f"a.assignee_id, au.login, au.display_name, a.device_id, a.suppressed, {IN_MAINT}, a.repeat_count, a.prev_alarm_id, a.source, "
              f"{_masked_sql('a.acked_by_id', 'a.acked_by')}, {authz.platform_account_sql('a.closed_by')}, "
              f"{authz.platform_account_sql('a.assignee_id')}")
MASKED_USER = {"id": None, "login": PLATFORM_ACTOR_LABEL, "display_name": PLATFORM_ACTOR_LABEL}


def _user_ref(uid, login, name, masked: bool = False) -> dict | None:
    if uid is None:
        return None
    return dict(MASKED_USER) if masked else {"id": uid, "login": login, "display_name": name}


def _customer(sc: authz.AdminScope | None, agent_id: int | None) -> bool:
    """看的人对这个站是不是客户侧（按站判，同 agent_id 字段的裁剪）：客户侧看平台账号要遮。"""
    return not (sc and _privileged(sc, agent_id))


def _lost(c, rows) -> frozenset[int]:
    """assignee_lost = true 的告警 id：未关闭、有负责人，而负责人已停用或在该站上不再有 ACK_ROLES 角色（撤销、过期、服务商停用都在
    station_users 里算掉了）。每站一次 station_users；要在归还连接之前调。"""
    by_station: dict[int, list] = {}
    for r in rows:
        if r[23] is not None and r[17] is None:
            by_station.setdefault(r[1], []).append(r)
    out: set[int] = set()
    for sid, rs in by_station.items():
        users = authz.station_users(c, sid)
        out |= {r[0] for r in rs if not users.get(r[23], frozenset()) & authz.ACK_ROLES}
    return frozenset(out)


def _users(c, rows) -> dict:
    """自动化规则的名字和说明。"""
    return user_rules(c, ((r[1], r[2]) for r in rows))


def _items(rows, P: authz.Principal, lost: frozenset[int], users: dict) -> list[dict]:
    """查询行 → 列表行。规则说明要读规则快照（db 模式会借连接），调用方在归还连接之后再调；lost = _lost(c, rows)、
    users = _users(c, rows) 在归还连接之前算。"""
    if not rows:
        return []
    raw = A._alarm_rules()
    rules_by = {r[1]: rules_for(raw, r[14]) for r in rows}
    names = {r[1]: r[15] for r in rows}
    roles = {sid: P.roles(sid) or frozenset() for sid in names}
    sc_r = P.admin_scope("alarms")
    sc_w = P.admin_scope("alarms", write=True)
    out = []
    for r in rows:
        cust = _customer(sc_r, r[16])
        d = A._alarm_json(r[:14], BJ, names, rules_by, roles, users)
        if cust and r[32]:
            d["acked_by"] = PLATFORM_ACTOR_LABEL
        d.update(station_code=r[14], agent_id=None if cust else r[16],
                 closed=r[17] is not None, closed_at=_iso(r[17]), closed_by=_user_ref(r[18], r[19], r[20], cust and r[33]),
                 close_reason=r[21], close_note=r[22], assignee=_user_ref(r[23], r[24], r[25], cust and r[34]),
                 assignee_lost=r[0] in lost, device_id=r[26],
                 suppressed=r[27], in_maintenance=r[28], repeat_count=r[29], prev_alarm_id=r[30], source=r[31],
                 can_write=bool(sc_w and sc_w.sees_station(r[1])))
        out.append(d)
    return out


def _alarm_row(c, alarm_id: int):
    return c.execute(f"SELECT {ALARM_COLS} FROM {ALARM_FROM} WHERE a.id = %s", (alarm_id,)).fetchone()


def _lock_alarm(c, P: authz.Principal, sc: authz.AdminScope, alarm_id: int):
    """锁告警行并判范围。返回 (station_id, ended_at, closed_at, assignee_id)。"""
    r = c.execute("SELECT station_id, ended_at, closed_at, assignee_id FROM alarm WHERE id = %s FOR UPDATE",
                  (alarm_id,)).fetchone()
    if r is None:
        s = P.missing_status()
        raise ApiError(s, f"alarm {alarm_id} not found or not in your scope", "not_found" if s == 404 else "out_of_scope")
    if not sc.sees_station(r[0]):
        raise ApiError(403, f"alarm {alarm_id} not found or not in your scope", "out_of_scope")
    return r


EVENT_COLS = f"e.id, e.at, e.kind, e.actor_id, e.actor_login, e.detail, {_masked_sql('e.actor_id', 'e.actor_login')}"


def _event_users(c, evs) -> dict[int, tuple]:
    """assigned 事件 detail 里 from / to 的账号 → (id, login, display_name, 是否平台账号)。读时解析，库里的事件不改。"""
    ids = {e[5].get(k) for e in evs if e[2] == "assigned" and e[5] for k in ("from", "to")} - {None}
    if not ids:
        return {}
    rows = c.execute(f"SELECT u.id, u.login, u.display_name, {authz.platform_account_sql('u.id')} FROM users u WHERE u.id = ANY(%s)",
                     (sorted(ids),)).fetchall()
    return {r[0]: r for r in rows}


def _event_json(r, cust: bool = False, users: dict | None = None) -> dict:
    """事件行（EVENT_COLS）→ 时间线条目。cust = 看的人对该站是客户侧：平台操作人和 assigned 的平台账号遮成「刻度云平台运维」。
    写接口返回的事件（RETURNING 前 6 列）操作人是本人，不遮。"""
    detail = dict(r[5] or {})
    masked = cust and len(r) > 6 and r[6]
    if r[2] == "assigned":
        for k in ("from", "to"):
            uid = detail.get(k)
            u = (users or {}).get(uid) if uid is not None else None
            if uid is None:
                detail[k + "_user"] = None
            elif cust and (u is None or u[3]):   # 对不上账号的也遮（宁可多遮）
                detail[k], detail[k + "_user"] = None, dict(MASKED_USER)
            else:
                detail[k + "_user"] = {"id": u[0], "login": u[1], "display_name": u[2]} if u else None
    return {"id": r[0], "at": _iso(r[1]), "kind": r[2], "actor_id": None if masked else r[3],
            "actor_login": PLATFORM_ACTOR_LABEL if masked else r[4], "detail": detail}


def _v422(loc: str, msg: str, code: str = "validation_failed", **extra):
    return ApiError(422, [{"loc": ["body", loc], "msg": msg, "type": code, **extra}], code)


# ---------- 列表 / 详情 ----------
@router.get("/api/admin/alarms", tags=[T.ALARM_ADMIN], response_model=AlarmPage, summary="告警中心列表",
            responses=_errs((400, "筛选、排序、游标、anchor 或时间范围不对（invalid_*）")), openapi_extra=_doc("alarms"))
def admin_alarms(request: Request,
                 station_id: int | None = Query(None, description="项目（站）id"),
                 agent_id: int | None = Query(None, description="服务商 id（只给平台和服务商管理员；服务商只能传自己管辖的；客户侧或范围外 400 invalid_filter）"),
                 tenant_id: str | None = Query(None, max_length=64, description="租户（客户）id"),
                 severity: str | None = Query(None, description="级别，逗号分隔 critical,warning,info"),
                 cond: Literal["active", "recovered"] | None = Query(None, description="条件：active 触发中 / recovered 已恢复"),
                 acked: Literal["0", "1"] | None = Query(None, description="确认：1 已确认 / 0 未确认"),
                 closed: Literal["0", "1"] | None = Query(None, description="处置：1 已关闭 / 0 未关闭"),
                 rule: str | None = Query(None, description="规则编码，逗号分隔多值"),
                 device_id: int | None = Query(None, description="设备 id"),
                 assignee_id: str | None = Query(None, max_length=20, description="负责人账号 id，或 me = 本人"),
                 suppressed: Literal["0", "1"] | None = Query(None, description="1 = 只看触发时在维护窗口内的 / 0 = 排除它们；不传 = 不过滤"),
                 since: str | None = Query(None, description="开始时间下限（含），ISO 8601 带偏移或 YYYY-MM-DD（北京时间）"),
                 until: str | None = Query(None, description="开始时间上限（不含），格式同 since"),
                 sort: str | None = Query(None, description="active（默认：触发中置顶，再按开始时间倒序）/ -started_at / started_at / -severity"),
                 q: str | None = Query(None, description="搜索标题、对象，不分大小写包含匹配"),
                 lp: listing.CursorParams = Depends(listing.cursor_params)):
    """跨项目告警列表，游标分页（同看板 /api/alarms、操作日志）。范围按角色：平台全部、服务商本服务商、租户管理员本租户、其余本项目。
    每行在看板字段之外带处置状态、负责人、屏蔽和维护窗口标记、重复次数、上一条，以及本人能否处置（can_write）。"""
    sname = listing.parse_sort(sort, A.ALARM_SORTS, "active")
    if lp.anchor and sname not in A.ALARM_TIME_SORTS:
        raise ApiError(400, "anchor only works with sort=-started_at or started_at", "invalid_anchor")
    sevs = listing.parse_multi(severity, "severity", allowed=SEVERITIES)
    rules = listing.parse_multi(rule, "rule")
    qq = listing.parse_q(q)
    t_since, t_until = listing.time_range(since, until)
    me = None
    if assignee_id is not None and assignee_id.strip() != "":
        s_ = assignee_id.strip()
        if s_ != "me" and not (s_.isascii() and s_.isdigit()):
            raise ApiError(400, "assignee_id: account id or me", "invalid_filter")
        me = s_
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms")
        if agent_id is not None and sc.kind not in ("platform", "agent"):
            raise ApiError(400, "agent_id filter is not available for customer-side roles", "invalid_filter")
        if agent_id is not None and sc.kind == "agent" and agent_id not in sc.agent_ids:
            # 服务商只能筛自己管辖的服务商：否则同时在别的站有角色时，可借有无结果反推站的归属（Opus #55 建议 2）
            raise ApiError(400, "agent_id is not one of your agents", "invalid_filter")
        args: dict = {}
        conds = []
        if sc.station_ids is not None:
            args["ids"] = list(sc.station_ids)
            conds.append("a.station_id = ANY(%(ids)s)")
        for expr, val, name in (("a.station_id", station_id, "f_sid"), ("s.agent_id", agent_id, "f_ag"),
                                ("a.tenant_id", tenant_id, "f_tid"), ("a.device_id", device_id, "f_dev")):
            if val is not None:
                args[name] = val
                conds.append(f"{expr} = %({name})s")
        if me is not None:
            args["f_asg"] = P.user["id"] if me == "me" else int(me)
            conds.append("a.assignee_id = %(f_asg)s")
        conds += [listing.multi_condition("a.severity", sevs, args, "sev"),
                  listing.multi_condition("a.rule", rules, args, "rules"),
                  {"active": "a.ended_at IS NULL", "recovered": "a.ended_at IS NOT NULL"}.get(cond),
                  {"1": "a.acked_at IS NOT NULL", "0": "a.acked_at IS NULL"}.get(acked),
                  {"1": "a.closed_at IS NOT NULL", "0": "a.closed_at IS NULL"}.get(closed),
                  {"1": "a.suppressed", "0": "NOT a.suppressed"}.get(suppressed),
                  listing.search_condition(["a.title", "a.subject"], qq, args)]
        if t_since is not None:
            args["since"] = t_since
            conds.append("a.started_at >= %(since)s")
        if t_until is not None:
            args["until"] = t_until
            conds.append("a.started_at < %(until)s")
        page = listing.fetch_cursor(c, cols=ALARM_COLS, from_sql=ALARM_FROM, conds=conds, args=args, sort=sname,
                                    keys=A.ALARM_SORTS[sname], params=lp)
        lost, users = _lost(c, page["items"]), _users(c, page["items"])
    page["items"] = _items(page["items"], P, lost, users)
    return page


@router.get("/api/admin/alarm-counts", tags=[T.ALARM_ADMIN], response_model=AlarmCounts, summary="未处理告警计数",
            responses={401: {"description": "未登录或会话过期"}, 403: {"description": "没有告警中心的读能力（含没有有效授权）"}},
            openapi_extra=_doc("alarms"))
def admin_alarm_counts(request: Request):
    """管理平台顶栏和告警中心页签用的计数，只数本人告警中心可见范围内的项目（平台管理员不过滤）。
    open = 未关闭且不是维护窗口内触发的；其余四个都是 open 的子集。每个数都等于列表带对应筛选、with_total=1 的 total（列表 total 在 10000 处封顶、total_capped=true；计数不封顶）。
    路径不放在 /api/admin/alarms/ 下，免得和 /api/admin/alarms/{id} 靠路由登记顺序区分。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms")
        args: dict = {"me": P.user["id"]}
        where = "a.closed_at IS NULL AND NOT a.suppressed"
        if sc.station_ids is not None:
            args["ids"] = list(sc.station_ids)
            where += " AND a.station_id = ANY(%(ids)s)"
        r = c.execute("SELECT count(*), count(*) FILTER (WHERE a.ended_at IS NULL), count(*) FILTER (WHERE a.acked_at IS NULL), "
                      "count(*) FILTER (WHERE a.severity = 'critical'), count(*) FILTER (WHERE a.assignee_id = %(me)s) "
                      f"FROM alarm a WHERE {where}", args).fetchone()
    return dict(zip(("open", "active", "unacked", "critical", "mine"), r))


def _link(r) -> dict | None:
    return {"id": r[0], "started_at": _iso(r[1]), "ended_at": _iso(r[2]), "close_reason": r[3]} if r else None


@router.get("/api/admin/alarms/{alarm_id}", tags=[T.ALARM_ADMIN], response_model=AlarmDetail, summary="告警详情与时间线",
            responses=_errs(), openapi_extra=_doc("alarms"))
def admin_alarm_detail(alarm_id: Annotated[int, Path(description="告警 id")], request: Request):
    """告警全部字段 + 时间线（触发、恢复、重开、确认、指派、备注、关闭、屏蔽；取最新 500 条，按时间正序，超出时 events_truncated = true）
    + 当前覆盖它的生效维护窗口
    + 前后链（prev = 它的 prev_alarm_id；next = 以它为 prev 的最新一条）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms")
        r = _alarm_row(c, alarm_id)
        if r is None:
            s = P.missing_status()
            raise ApiError(s, f"alarm {alarm_id} not found or not in your scope", "not_found" if s == 404 else "out_of_scope")
        if not sc.sees_station(r[1]):
            raise ApiError(403, f"alarm {alarm_id} not found or not in your scope", "out_of_scope")
        # 取最新的 EVENTS_MAX 条（多取 1 条判断是否截断），再翻成正序
        ev = c.execute(f"SELECT {EVENT_COLS} FROM alarm_event e WHERE e.alarm_id = %s "
                       "ORDER BY e.at DESC, e.id DESC LIMIT %s", (alarm_id, EVENTS_MAX + 1)).fetchall()
        ev_users = _event_users(c, ev[:EVENTS_MAX])
        wins = c.execute(f"SELECT {WIN_COLS} FROM {WIN_FROM} WHERE w.station_id = %s AND (w.device_id IS NULL OR w.device_id = %s) "
                         "AND w.starts_at <= now() AND now() < w.ends_at ORDER BY w.ends_at DESC, w.id DESC",
                         (r[1], r[26])).fetchall()
        prev = c.execute("SELECT id, started_at, ended_at, close_reason FROM alarm WHERE id = %s", (r[30],)).fetchone() \
            if r[30] is not None else None
        nxt = c.execute("SELECT id, started_at, ended_at, close_reason FROM alarm WHERE prev_alarm_id = %s ORDER BY id DESC LIMIT 1",
                        (alarm_id,)).fetchone()
        sc_mw = P.admin_scope("maintenance", write=True)
        lost, users = _lost(c, [r]), _users(c, [r])
    item = _items([r], P, lost, users)[0]
    cust = _customer(sc, r[16])
    return {**item, "events": [_event_json(e, cust, ev_users) for e in reversed(ev[:EVENTS_MAX])], "events_truncated": len(ev) > EVENTS_MAX,
            "windows": [_win_json(w, sc_mw, P.admin_scope("maintenance")) for w in wins],
            "prev": _link(prev), "next": _link(nxt)}


# ---------- 处置 ----------
@router.post("/api/admin/alarms/{alarm_id}/ack", tags=[T.ALARM_ADMIN], response_model=AckOut, summary="确认告警",
             responses=_errs(), openapi_extra=_doc("alarms", True))
def admin_alarm_ack(alarm_id: Annotated[int, Path(description="告警 id")], request: Request):
    """确认（幂等：已确认的返回原确认时间，不改确认人）。已关闭的也能确认（确认和处置互相独立）。响应同看板确认。审计 alarm.ack。"""
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms", write=True)
        a = _lock_alarm(c, P, sc, alarm_id)
        row = L.ack(c, alarm_id, request.state.user)
        audit(c, request, "alarm.ack", "alarm", alarm_id, station_id=a[0])
    _drop_diag_cache()
    return {"id": str(row[0]), "acked": True, "acked_at": row[1].isoformat(timespec="seconds")}


@router.post("/api/admin/alarms/{alarm_id}/assign", tags=[T.ALARM_ADMIN], response_model=AlarmItem, summary="指派告警",
             responses=_errs((409, "告警已关闭（alarm_closed）"), (422, "负责人不在本人的候选人列表里（invalid_assignee）")),
             openapi_extra=_doc("alarms", True))
def admin_alarm_assign(alarm_id: Annotated[int, Path(description="告警 id")], body: AlarmAssignBody, request: Request):
    """指派负责人或取消指派（assignee_id = null）。负责人只能是本人在这条告警上的候选人（同 GET .../assignees 的列表：启用中、在该项目上
    有运维员及以上角色、不是只读账号；客户侧只能选客户侧角色的人），否则 422 invalid_assignee。取消指派不受限。
    同一事务记 assigned 事件 {from, to} 和审计 alarm.assign。"""
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms", write=True)
        a = _lock_alarm(c, P, sc, alarm_id)
        if a[2] is not None:
            raise ApiError(409, "alarm is closed; it can no longer be assigned", "alarm_closed")
        to = body.assignee_id
        if to is not None:
            agent_id = c.execute("SELECT agent_id FROM station WHERE id = %s", (a[0],)).fetchone()[0]
            if to not in _assignable(c, sc, a[0], agent_id):
                raise _v422("assignee_id", "assignee must be one of your candidates for this alarm (GET .../assignees)",
                            "invalid_assignee")
        L.assign(c, alarm_id, a[0], to, a[3], request.state.user)
        audit(c, request, "alarm.assign", "alarm", alarm_id, {"from": a[3], "to": to}, station_id=a[0])
        r = _alarm_row(c, alarm_id)
        lost, users = _lost(c, [r]), _users(c, [r])
    _drop_diag_cache()
    return _items([r], P, lost, users)[0]


def _assignable(c, sc: authz.AdminScope, station_id: int, agent_id: int | None) -> dict[int, tuple[str, str, frozenset[str]]]:
    """这个调用者在这个站上能指派给谁（候选人接口和指派接口共用一个集合）→ {账号 id: (登录名, 显示名, 可算的角色)}。
    启用中、在该站上有 ACK_ROLES 角色、不是只读账号；调用者对该站是客户侧（_privileged 为假）时只算客户侧角色，不含平台 / 服务商的人。"""
    allowed = authz.ACK_ROLES if _privileged(sc, agent_id) else authz.ACK_ROLES & authz.CUSTOMER_ROLES
    cand = {uid: roles & allowed for uid, roles in authz.station_users(c, station_id).items() if roles & allowed}
    rows = c.execute("SELECT id, login, display_name FROM users WHERE id = ANY(%s)", (list(cand),)).fetchall() if cand else []
    return {uid: (login, name, cand[uid]) for uid, login, name in rows if login not in authz.READONLY_LOGINS}


@router.get("/api/admin/alarms/{alarm_id}/assignees", tags=[T.ALARM_ADMIN], response_model=AssigneeList, summary="指派候选人",
            responses=_errs(), openapi_extra=_doc("alarms", True))
def admin_alarm_assignees(alarm_id: Annotated[int, Path(description="告警 id")], request: Request):
    """这条告警可以指派给谁：启用中、在告警所在项目上有运维员及以上角色的账号，不含只读账号（demo-admin）。
    要求告警中心写能力（能指派的人才需要候选人）；范围判断同详情。
    客户侧调用者（对该项目不是平台、也不是它所属服务商的管理员）只看到客户侧角色（租户管理员、管理员、运维员）的人，
    不列平台管理员和服务商管理员。列表和指派接口接受的集合相同（二期第 18 段 PR-G 起，两处共用一个函数）。
    已关闭的告警照样返回列表（不判状态），但指派接口对它回 409 alarm_closed：前端只在未关闭的告警上取。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms", write=True)
        r = c.execute("SELECT a.station_id, s.agent_id FROM alarm a JOIN station s ON s.id = a.station_id WHERE a.id = %s",
                      (alarm_id,)).fetchone()
        if r is None:
            s_ = P.missing_status()
            raise ApiError(s_, f"alarm {alarm_id} not found or not in your scope", "not_found" if s_ == 404 else "out_of_scope")
        if not sc.sees_station(r[0]):
            raise ApiError(403, f"alarm {alarm_id} not found or not in your scope", "out_of_scope")
        cand = _assignable(c, sc, r[0], r[1])
    rank = {role: i for i, role in enumerate(authz.ROLE_ORDER)}
    items = [{"id": uid, "login": login, "display_name": name, "role": min(roles, key=rank.__getitem__)}
             for uid, (login, name, roles) in cand.items()]
    items.sort(key=lambda d: (rank[d["role"]], d["login"]))
    return {"items": items}


@router.post("/api/admin/alarms/{alarm_id}/notes", status_code=201, tags=[T.ALARM_ADMIN], response_model=AlarmEventOut, summary="追加告警备注",
             responses=_errs((422, "备注为空或超过 1000 字")), openapi_extra=_doc("alarms", True))
def admin_alarm_note(alarm_id: Annotated[int, Path(description="告警 id")], body: AlarmNoteBody, request: Request):
    """追加一条备注（时间线里 kind = note 的事件）。备注不能改、不能删；已关闭的告警也能加。审计 alarm.note（只记长度，正文在事件里）。"""
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms", write=True)
        a = _lock_alarm(c, P, sc, alarm_id)
        ev = L.add_note(c, alarm_id, a[0], body.text, request.state.user)
        audit(c, request, "alarm.note", "alarm", alarm_id, {"length": len(body.text), "event_id": ev[0]}, station_id=a[0])
    return _event_json(ev)


@router.post("/api/admin/alarms/{alarm_id}/close", tags=[T.ALARM_ADMIN], response_model=AlarmItem, summary="关闭告警",
             responses=_errs((409, "仍在触发中（alarm_active，改用维护窗口）或已关闭（alarm_closed）"),
                             (422, "原因不在五种人工原因里，或 other 没带 note")), openapi_extra=_doc("alarms", True))
def admin_alarm_close(alarm_id: Annotated[int, Path(description="告警 id")], body: AlarmCloseBody, request: Request):
    """关闭一条已恢复的告警并选原因（系统原因 auto_recovered / expired / legacy 不能由人选）。仍在触发的不能关：
    确属已知、暂不处理的，开维护窗口。closed 事件由触发器记；审计 alarm.close。"""
    note = body.note or None
    if body.reason == "other" and not note:
        raise _v422("note", "note is required when reason is other")
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("alarms", write=True)
        a = _lock_alarm(c, P, sc, alarm_id)
        if a[2] is not None:
            raise ApiError(409, "alarm is already closed", "alarm_closed")
        if a[1] is None:
            raise ApiError(409, "alarm is still active and cannot be closed; open a maintenance window to silence it instead",
                           "alarm_active")
        L.close(c, alarm_id, body.reason, note, request.state.user)
        audit(c, request, "alarm.close", "alarm", alarm_id, {"reason": body.reason}, station_id=a[0])
        r = _alarm_row(c, alarm_id)
        lost, users = _lost(c, [r]), _users(c, [r])
    _drop_diag_cache()
    return _items([r], P, lost, users)[0]


# ---------- 维护窗口 ----------
WIN_FROM = ("maintenance_window w JOIN station s ON s.id = w.station_id LEFT JOIN device d ON d.id = w.device_id "
            "LEFT JOIN users eu ON eu.id = w.ended_by")
WIN_STATE = ("(CASE WHEN w.ended_early_at IS NOT NULL OR w.ends_at <= now() THEN 'ended' "
             "WHEN w.starts_at > now() THEN 'upcoming' ELSE 'active' END)")
WIN_COLS = ("w.id, w.station_id, s.code, s.name, w.device_id, d.code, w.starts_at, w.ends_at, w.planned_ends_at, w.reason, "
            f"w.source_alarm_id, w.created_by_login, w.created_at, eu.login, w.ended_early_at, {WIN_STATE}, "
            f"s.agent_id, {_masked_sql('w.created_by', 'w.created_by_login')}, {_masked_sql('w.ended_by', 'eu.login')}")
WIN_STATES = {"active": f"{WIN_STATE} = 'active'", "upcoming": f"{WIN_STATE} = 'upcoming'", "ended": f"{WIN_STATE} = 'ended'"}
WIN_KEYS = (listing.SortKey("w.starts_at", True, "time"), listing.SortKey("w.id", True, "int"))


def _win_json(r, sc_w: authz.AdminScope | None, sc_r: authz.AdminScope | None) -> dict:
    """sc_w = 维护窗口写范围（can_write）；sc_r = 读范围（判客户侧：客户侧看平台账号建的 / 结束的窗口，登录名遮成「刻度云平台运维」）。"""
    cust = _customer(sc_r, r[16])
    return {"id": r[0], "station_id": r[1], "station_code": r[2], "station_name": r[3], "device_id": r[4], "device_code": r[5],
            "starts_at": _iso(r[6]), "ends_at": _iso(r[7]), "planned_ends_at": _iso(r[8]), "reason": r[9], "source_alarm_id": r[10],
            "created_by_login": PLATFORM_ACTOR_LABEL if cust and r[17] else r[11], "created_at": _iso(r[12]),
            "ended_by_login": PLATFORM_ACTOR_LABEL if cust and r[18] else r[13], "ended_early_at": _iso(r[14]),
            "state": r[15], "can_write": bool(sc_w and sc_w.sees_station(r[1]))}


@router.get("/api/admin/maintenance-windows", tags=[T.ALARM_ADMIN], response_model=MaintWindowPage, summary="维护窗口列表",
            responses=_errs(), openapi_extra=_doc("maintenance"))
def maintenance_windows(request: Request,
                        station_id: int | None = Query(None, description="项目（站）id"),
                        state: Literal["active", "upcoming", "ended"] | None = Query(None, description="active 生效中 / upcoming 未开始 / ended 已结束；不传 = 全部"),
                        params: listing.PageParams = Depends(listing.page_params)):
    """维护窗口，页码分页，按开始时间倒序。范围同告警中心（按角色）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("maintenance")
        args: dict = {}
        conds = [WIN_STATES.get(state) if state else None]
        if sc.station_ids is not None:
            args["ids"] = list(sc.station_ids)
            conds.append("w.station_id = ANY(%(ids)s)")
        if station_id is not None:
            args["f_sid"] = station_id
            conds.append("w.station_id = %(f_sid)s")
        page = listing.fetch_page(c, cols=WIN_COLS, from_sql=WIN_FROM, conds=conds, args=args, keys=WIN_KEYS, params=params)
        sc_w = P.admin_scope("maintenance", write=True)
    page["items"] = [_win_json(r, sc_w, sc) for r in page["items"]]
    return page


def _win_row(c, wid: int):
    return c.execute(f"SELECT {WIN_COLS} FROM {WIN_FROM} WHERE w.id = %s", (wid,)).fetchone()


@router.post("/api/admin/maintenance-windows", status_code=201, tags=[T.ALARM_ADMIN], response_model=MaintWindowOut, summary="新建维护窗口",
             responses=_errs((422, "超过本人在该项目上的时长上限（window_too_long，detail[0].max_s = 上限秒数）；结束不晚于开始、结束已过、"
                                   "开始早于现在 5 分钟以上、原因为空、设备不属于该项目、站与告警不一致")),
             openapi_extra=_doc("maintenance", True))
def maintenance_create(body: MaintWindowBody, request: Request):
    """新建维护窗口（项目级或设备级）。窗口内的告警照常记录，标 suppressed，不计入统计，也不进未处理数；到期自动恢复。没有永久窗口：
    时长上限按本人在该项目上的最高角色——平台管理员 30 天，服务商 / 租户管理员、管理员 7 天，运维员 24 小时。
    带 alarm_id = 从告警上快捷屏蔽，站和设备取自该告警（已在触发的这条不改 suppressed，列表里 in_maintenance 变 true）；
    该告警没有设备（device_id 为空，如站级告警）时建出的是整个项目的窗口，会屏蔽该项目所有设备的告警。
    窗口没有修改和删除：要改就提前结束再建。审计 maintenance.create。"""
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("maintenance", write=True)
        sid, dev = body.station_id, body.device_id
        if body.alarm_id is not None:
            sc_a = P.require_admin_scope("alarms")
            a = c.execute("SELECT station_id, device_id FROM alarm WHERE id = %s", (body.alarm_id,)).fetchone()
            if a is None or not sc_a.sees_station(a[0]):
                s = P.missing_status() if a is None else 403
                raise ApiError(s, f"alarm {body.alarm_id} not found or not in your scope", "not_found" if s == 404 else "out_of_scope")
            if sid is not None and sid != a[0]:
                raise _v422("station_id", "station_id does not match the alarm's project")
            if dev is not None and dev != a[1]:
                raise _v422("device_id", "device_id comes from the alarm; leave it empty")
            sid, dev = a[0], a[1]
        if sid is None:
            raise _v422("station_id", "station_id or alarm_id is required")
        st = c.execute("SELECT tenant_id FROM station WHERE id = %s", (sid,)).fetchone()
        if st is None:
            s = P.missing_status()
            raise ApiError(s, f"station {sid} not found or not in your scope", "not_found" if s == 404 else "out_of_scope")
        if not sc.sees_station(sid):
            raise ApiError(403, f"station {sid} not found or not in your scope", "out_of_scope")
        if dev is not None and not c.execute("SELECT 1 FROM device WHERE id = %s AND station_id = %s", (dev, sid)).fetchone():
            raise _v422("device_id", "device does not belong to this project")
        now = c.execute("SELECT now()").fetchone()[0]
        starts = body.starts_at or now
        ends = body.ends_at
        if starts.tzinfo is None or ends.tzinfo is None:
            raise _v422("ends_at" if ends.tzinfo is None else "starts_at", "time needs a UTC offset")
        if starts < now - timedelta(seconds=START_SLACK_S):
            raise _v422("starts_at", "starts_at cannot be more than 5 minutes in the past")
        if ends <= starts:
            raise _v422("ends_at", "ends_at must be later than starts_at")
        if ends <= now:
            raise _v422("ends_at", "ends_at is already in the past")
        cap = L.max_window_s(P.roles(sid) or ())
        if cap is None:   # 能力表里有写权限的角色都在 MAINT_MAX_S 里；防御：没有就按无权
            raise ApiError(403, "no write access to maintenance on this project", "forbidden")
        if (ends - starts).total_seconds() > cap:
            raise _v422("ends_at", f"window longer than your limit on this project ({cap} s)", "window_too_long", max_s=cap)
        wid = c.execute("INSERT INTO maintenance_window (tenant_id, station_id, device_id, starts_at, ends_at, planned_ends_at, reason, "
                        "source_alarm_id, created_by, created_by_login) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (st[0], sid, dev, starts, ends, ends, body.reason, body.alarm_id, P.user["id"], P.user["login"])).fetchone()[0]
        audit(c, request, "maintenance.create", "maintenance_window", wid,
              {"device_id": dev, "starts_at": starts.isoformat(), "ends_at": ends.isoformat(), "reason": body.reason,
               **({"alarm_id": body.alarm_id} if body.alarm_id is not None else {})}, station_id=sid)
        r = _win_row(c, wid)
    return _win_json(r, sc, P.admin_scope("maintenance"))


@router.post("/api/admin/maintenance-windows/{window_id}/end", tags=[T.ALARM_ADMIN], response_model=MaintWindowOut, summary="提前结束维护窗口",
             responses=_errs((409, "窗口已经结束（window_ended）")), openapi_extra=_doc("maintenance", True))
def maintenance_end(window_id: Annotated[int, Path(description="维护窗口 id")], request: Request):
    """提前结束：生效中的 ends_at 改成现在；未开始的直接取消（ends_at = starts_at，永不生效）。记结束人和时间；
    同一事务解除本项目仍在触发、已没有窗口覆盖的告警的屏蔽（触发器记 unsuppressed；别的项目到期的由后台任务处理）。
    审计 maintenance.end，detail.unsuppressed = 本项目解除的条数。"""
    with A.pool.connection() as c, c.transaction():
        P = authz.principal(c, request)
        sc = P.require_admin_scope("maintenance", write=True)
        w = c.execute("SELECT station_id, starts_at > now(), ended_early_at IS NOT NULL OR ends_at <= now() "
                      "FROM maintenance_window WHERE id = %s FOR UPDATE", (window_id,)).fetchone()
        if w is None:
            s = P.missing_status()
            raise ApiError(s, f"window {window_id} not found or not in your scope", "not_found" if s == 404 else "out_of_scope")
        if not sc.sees_station(w[0]):
            raise ApiError(403, f"window {window_id} not found or not in your scope", "out_of_scope")
        if w[2]:
            raise ApiError(409, "maintenance window has already ended", "window_ended")
        c.execute("UPDATE maintenance_window SET ends_at = CASE WHEN starts_at > now() THEN starts_at ELSE now() END, "
                  "ended_by = %s, ended_early_at = now() WHERE id = %s", (P.user["id"], window_id))
        n = L.unsuppress_expired(c, station_id=w[0])   # 只处理本站；别的站到期的交给 60 秒任务（Opus #55 建议 1）
        audit(c, request, "maintenance.end", "maintenance_window", window_id,
              {"cancelled": bool(w[1]), "unsuppressed": n}, station_id=w[0])
        r = _win_row(c, window_id)
    _drop_diag_cache()
    return _win_json(r, sc, P.admin_scope("maintenance"))


