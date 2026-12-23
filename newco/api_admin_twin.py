"""组态孪生图 PR-4：孪生图管理接口（计划 §2、§4.3–4.5；页签界面见 docs/platform-plan/组态孪生图-界面设计.md 第 1 节）。

GET    /api/admin/projects/{id}/twin            状态：客户现在看到的来源、已发布版本、草稿、问题数、设备上图 / 未摆放 / 隐藏数
GET    /api/admin/projects/{id}/twin/preview    预览 ?source=current|draft|published|auto 或 ?seq=N：编译后的布局 + 问题清单
GET    /api/admin/projects/{id}/twin/versions   已发布的版本（页码分页，新在前）
GET    /api/admin/projects/{id}/twin/draft      草稿全文 + draft_rev（编辑器打开；409 后「载入对方的」）
GET    /api/admin/projects/{id}/twin/export     导出 JSON 原文 ?source=draft|published|auto 或 ?seq=N（可原样再导入）
GET    /api/admin/projects/{id}/twin/library    编辑器用：图元模板清单（接口、标准测点）+ 本站可绑的测点（带最新值），只给有写权限的人
PUT    /api/admin/projects/{id}/twin/draft      存草稿：带 draft_rev，和库里不一致 → 409 draft_conflict（detail 带对方和时间）
DELETE /api/admin/projects/{id}/twin/draft      丢弃草稿 ?draft_rev=
POST   /api/admin/projects/{id}/twin/import     导入 JSON 进草稿（不直接发布）；有 error → 422 逐项；check_only 只校验
POST   /api/admin/projects/{id}/twin/publish    发布草稿：服务端重新合并 + 校验，别站引用 / 编译 error → 422 逐项清单
POST   /api/admin/projects/{id}/twin/rollback   回滚（confirm = 站码）：用旧版本的内容发一个新版本，rollback_of 指向它
POST   /api/admin/projects/{id}/twin/withdraw   撤回发布（confirm = 站码）：看板回到仓库文件 / 主机文件 / 自动图

权限：能力 twin_layout（authz.ADMIN_CAPS）。读：6 个角色都有（客户侧只读）；写：平台管理员（全部项目）、服务商管理员（本服务商名下
项目）；演示账号（只读名单）写一律 403。草稿 / 版本原文（GET draft、export 草稿 / 版本）没经过逐项核对，也只给有写权限的人；
只读角色看布局走预览（已逐项核对），问题清单只留不含外部信息的项（_for_reader）。看不到的项目一律 404（同 api_admin_devcfg._station）。写操作都记审计 twin_layout.*。
问题清单（逐项）只在这里下发；看板布局接口仍只给一句 layout_warning（计划 §4.3）。
发布 / 回滚 / 撤回在一个事务里写版本行 + 每站一行，提交后清本进程的 twin-layout / twin-live 缓存（api 单进程，计划 §9.2 第 2 条），
看板布局接口立即返回新内容。草稿、版本内容上限 512 KB（UTF-8 紧凑 JSON），超了 413 too_large。
"""
from __future__ import annotations

import json
from collections import Counter
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import api as A
from . import authz, listing, twin, twin_auto, twin_legacy, twin_site, twin_store, twin_suggest
from .api_admin import PLATFORM_ACTOR_LABEL, _privileged
from .apidoc import T, perm
from .audit import audit
from .device_types import KEYS
from .errors import ApiError

FEATURE = "twin_layout"
MAX_BYTES = 512 * 1024
router = APIRouter()
RATE = "无单独限流（走全局会话鉴权）。"
FOREIGN = ("device_gone", "point_gone")                                  # 引用了不在本站的设备 / 测点：发布时是 error
INFO = ("device_gone", "point_gone", "pipe_dropped", "ref_dangling", "overlay_orphan")   # 已自动处理、告诉一声（界面设计 1.4「提示」）
Sid = Annotated[int, Path(description="项目（站）id")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有孪生图能力（写：只给平台 / 服务商管理员；演示账号不能写）"},
           404: {"description": "项目不存在或不在管辖范围（服务商只能看本服务商名下项目）"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


# ---------- 模型 ----------
class VersionOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 31, "seq": 7, "mode": "overlay", "note": "移动 2 台", "created_at": "2026-12-10T10:00:00+08:00", "created_by": "张工", "rollback_of_seq": None, "current": True}]})
    id: int = _F("版本 id")
    seq: int = _F("本站第几版（从 1 起）")
    mode: Literal["overlay", "full"] = _F("overlay = 改动层（合并到自动底图上）；full = 整份文档")
    note: str = _F("备注（发布时没填 = 自动生成的改动摘要）")
    created_at: str = _F("发布时间")
    created_by: str | None = _F("发布人（客户侧看平台账号显示为「刻度云平台运维」）")
    rollback_of_seq: int | None = _F("回滚自第几版；不是回滚为 null")
    current: bool = _F("是不是当前发布（看板显示）的版本")


class VersionPage(listing.Page[VersionOut]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [{"id": 31, "seq": 7, "mode": "overlay", "note": "移动 2 台", "created_at": "2026-12-10T10:00:00+08:00", "created_by": "张工", "rollback_of_seq": None, "current": True}], "page": 1, "page_size": 20, "total": 1}]})


class DraftMeta(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"mode": "overlay", "by": "张工", "at": "2026-12-10T10:00:00+08:00", "base_seq": 7, "changes": 3, "summary": "移动 2 台、隐藏 1 台"}]})
    mode: Literal["overlay", "full"] = _F("草稿格式")
    by: str | None = _F("最后保存人")
    at: str | None = _F("最后保存时间")
    base_seq: int | None = _F("草稿是从第几版改出来的；从没发布过为 null")
    changes: int = _F("和当前发布的版本比改了几处（整份替换算 1 处）")
    summary: str = _F("自动生成的改动摘要")


class Issue(BaseModel):
    level: Literal["error", "warn", "info"] = _F("error = 不能发布；warn = 能画但不完整（提醒）；info = 系统已自动处理（提示）")
    code: str = _F("问题码（device_gone / point_gone / pipe_dropped / overlay_orphan / new_device / compile_site 的码等）")
    msg: str = _F("给人看的说明（含位置）")
    path: str | None = _F("文档里的位置，如 assets.add[0]", default=None)
    ref: str | None = _F("相关的节点 / 管道 id（编译问题才有）", default=None)
    device: str | None = _F("设备编码（new_device 才有）", default=None)
    name: str | None = _F("设备名称（new_device 才有）", default=None)


class Counts(BaseModel):
    error: int = _F("错误条数")
    warn: int = _F("提醒条数")
    info: int = _F("提示条数")


class DeviceCounts(BaseModel):
    total: int = _F("本站应上图的设备台数（自动底图里有设备行的节点）")
    on_map: int = _F("已上图台数")
    unplaced: int = _F("未摆放台数（改动层摆过坐标时，排在「未摆放」行的；整份文档里没有的新设备）")
    hidden: int = _F("改动层隐藏的台数")


class IssueCounts(Counts):
    of: Literal["draft", "current"] = _F("计的是哪一份：有草稿 = 草稿（决定能不能发布），否则 = 客户现在看到的")


class StatusOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"station_id": 12, "station_code": "st-demo-01", "twin_auto": False, "source": "db", "fallback": None, "published": {"id": 31, "seq": 7, "mode": "overlay", "note": "移动 2 台", "created_at": "2026-12-10T10:00:00+08:00", "created_by": "张工", "rollback_of_seq": None, "current": True}, "draft_rev": 4, "draft": None, "issues": {"of": "current", "error": 0, "warn": 1, "info": 0}, "devices": {"total": 9, "on_map": 9, "unplaced": 1, "hidden": 0}, "can_edit": True}]})
    station_id: int = _F("项目（站）id")
    station_code: str = _F("站码（回滚 / 撤回的 confirm 填它）")
    twin_auto: bool = _F("自动图开关 TWIN_AUTO 是否打开（关时没有文件的站显示老的默认图）")
    source: Literal["db", "repo", "local", "auto", "default"] = _F("客户现在看到的来源：db 平台已发布 / repo 仓库文件 / local 主机文件 / auto 自动图 / default 默认图（只画空压机）")
    fallback: str | None = _F("排在前面的来源用不了、退回自动图的原因；正常为 null")
    published: VersionOut | None = _F("当前发布的版本；没发布过或已撤回为 null")
    draft_rev: int = _F("草稿乐观锁：存草稿 / 丢弃 / 导入 / 发布时带上")
    draft: DraftMeta | None = _F("草稿；没有为 null")
    issues: IssueCounts = _F("问题条数")
    devices: DeviceCounts = _F("设备上图情况（按客户现在看到的那份算）")
    can_edit: bool = _F("当前账号能不能在这个项目上编辑 / 发布")


class PreviewOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"source": "draft", "seq": None, "used": "pick", "fallback": None, "layout": {"version": 2, "devices": [], "links": []}, "issues": [{"level": "warn", "code": "new_device", "msg": "新录入的设备还没摆到图上（排在「未摆放」行）", "device": "c4", "name": "4 号机"}], "counts": {"error": 0, "warn": 1, "info": 0}, "devices": {"total": 4, "on_map": 4, "unplaced": 1, "hidden": 0}}]})
    source: Literal["current", "draft", "published", "auto", "version", "base"] = _F("看的是哪一份（带 seq 时为 version）")
    seq: int | None = _F("看某一版时的版本号")
    used: Literal["db", "repo", "local", "pick", "auto", "default"] = _F("实际画出来的：pick = 就是要看的那份；auto / default = 那份画不出来、退回了自动图 / 默认图")
    fallback: str | None = _F("画不出来的原因；正常为 null")
    layout: dict[str, Any] = _F("编译后的布局（形状同看板 GET /api/stations/{station}/twin/layout）")
    issues: list[Issue] = _F("问题清单（逐项）")
    counts: Counts = _F("各级问题条数")
    devices: DeviceCounts = _F("设备上图情况")


class DraftOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"draft_rev": 4, "mode": "overlay", "content": {"schema": "newco.twin.overlay/1"}, "by": "张工", "at": "2026-12-10T10:00:00+08:00", "base_seq": 7}]})
    draft_rev: int = _F("草稿乐观锁")
    mode: Literal["overlay", "full"] | None = _F("草稿格式；没有草稿为 null")
    content: dict[str, Any] | None = _F("草稿原文；没有草稿为 null")
    by: str | None = _F("最后改动草稿的人（含发布 / 丢弃）")
    at: str | None = _F("最后改动时间")
    base_seq: int | None = _F("草稿是从第几版改出来的")


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 3, "mode": "overlay", "content": {"schema": "newco.twin.overlay/1", "views": {"2d": {"nodes": {"c1": [120, 200]}}}}}]})
    draft_rev: int = _F("上次读到的 draft_rev（没有草稿时用状态接口给的）", ge=0)
    mode: Literal["overlay", "full"] = _F("overlay = 改动层（schema 为 newco.twin.overlay/1）；full = 整份 schema 2 / 旧格式文档")
    content: dict[str, Any] = _F("草稿原文（≤ 512 KB）；可以带问题，发布时再校验")


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 3, "content": {"schema": "newco.twin.site/2", "assets": []}, "check_only": True}]})
    draft_rev: int = _F("上次读到的 draft_rev（导入会替换现有草稿）", ge=0)
    content: dict[str, Any] = _F("要导入的 JSON（≤ 512 KB）：改动层、schema 2 整份文档或旧格式（version 1）文档")
    mode: Literal["overlay", "full"] | None = _F("不填按内容判断（schema 为改动层 → overlay，其余 → full）", default=None)
    check_only: bool = _F("true = 只校验、返回问题清单，不存", default=False)


class ImportOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"saved": True, "mode": "full", "draft_rev": 4, "issues": [], "counts": {"error": 0, "warn": 0, "info": 0}}]})
    saved: bool = _F("是否已存进草稿（check_only 时为 false）")
    mode: Literal["overlay", "full"] = _F("按哪种格式导入")
    draft_rev: int = _F("现在的 draft_rev")
    issues: list[Issue] = _F("问题清单（只有提醒 / 提示；有错误时是 422）")
    counts: Counts = _F("各级问题条数")


class ConvertBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 3}]})
    draft_rev: int = _F("上次读到的 draft_rev（转换会替换现有草稿）", ge=0)


class DraftSaved(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"draft_rev": 4, "at": "2026-12-10T10:00:00+08:00"}]})
    draft_rev: int = _F("新的 draft_rev（下次存时带它）")
    at: str | None = _F("保存时间")


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 4, "note": "按现场调整走管"}]})
    draft_rev: int = _F("上次读到的 draft_rev（发布的就是这一份）", ge=0)
    note: Note = _F("备注（选填，≤ 200 字；不填用自动生成的改动摘要）", default="")


class RollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"seq": 5, "confirm": "st-demo-01", "note": ""}]})
    seq: int = _F("回滚到第几版", ge=1)
    confirm: str = _F("输入站码确认")
    note: Note = _F("备注（选填；不填为「回滚到第 N 版」）", default="")


class WithdrawBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "st-demo-01"}]})
    confirm: str = _F("输入站码确认")


class PublishOut(VersionOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 32, "seq": 8, "mode": "overlay", "note": "移动 2 台", "created_at": "2026-12-10T10:00:00+08:00", "created_by": "张工", "rollback_of_seq": None, "current": True, "summary": "移动 2 台", "draft_rev": 5, "issues": []}]})
    summary: str = _F("自动生成的改动摘要（和上一个发布的版本比）")
    draft_rev: int = _F("现在的 draft_rev")
    issues: list[Issue] = _F("带着发布的提醒 / 提示（回滚、撤回为空）")


class WithdrawOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ok": True, "source": "auto"}]})
    ok: bool = _F("成功")
    source: Literal["repo", "local", "auto", "default"] = _F("撤回后看板显示的来源")


class OkOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ok": True, "draft_rev": 5}]})
    ok: bool = _F("成功")
    draft_rev: int = _F("现在的 draft_rev")

class TplPoint(BaseModel):
    key: str = _F("标准测点名（绑定 bindings[节点][key]）")
    label: str = _F("中文名")
    unit: str = _F("单位")
    dp: int | None = _F("显示小数位", default=None)
    required: bool = _F("必绑：没绑时问题清单报「必绑测点未绑」（unbound_point）")


class TplOut(BaseModel):
    name: str = _F("模板名（assets[].template）")
    label: str = _F("中文名")
    type: str = _F("孪生语义类型（决定 2D 图元；part = 只在 3D 里画的部件）")
    ports: list[str] = _F("管路接口名（管道两端只能接这些）")
    points: list[TplPoint] = _F("标准测点，按模板里的顺序")
    extra_points: bool = _F("能不能绑模板外的测点（key 随现场）")
    band: bool = _F("有没有压力带（储气罐类：加载 / 卸载 / 下限 / 上限，存在 assets.patch[id].band）")
    model: dict[str, Any] | None = _F("3D 模型 { type, params }；null = 一体机内含件，要有宿主，不能单独上图", default=None)


class StationPoint(BaseModel):
    ref: str = _F("绑定写法「设备编码:key」")
    device: str = _F("测点所在设备的编码")
    device_name: str = _F("测点所在设备的名称")
    key: str = _F("测点 key")
    name: str = _F("测点中文名（测点没填名称时用标准字典的说明，都没有为空串）")
    unit: str = _F("单位（测点没填时用标准字典的）")
    status: Literal["active", "pending"] = _F("active = 已接入；pending = 已建未接（没有读数）")
    measures: str | None = _F("这个测点量的是本站哪台设备（测点或所在设备的计量关联，如电表量的空压机）；没有为 null", default=None)
    value: float | None = _F("最新值（近 max(5 分钟, 3 × 预期周期) 内的最后一条）；没有为 null", default=None)
    quality: str | None = _F("最新值的质量码（GOOD / STALE / BAD_OPEN …）；没有为 null", default=None)
    age_s: float | None = _F("最新值距现在几秒；没有为 null", default=None)


class LibraryOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "templates": [{"name": "header.air", "label": "压缩空气总管", "type": "header", "ports": ["a", "b", "b2", "b3", "b4"],
                       "points": [{"key": "p", "label": "压力", "unit": "MPa(G)", "dp": 3, "required": True}], "extra_points": False, "band": False, "model": {"type": "pipe", "params": {"dn": 80}}}],
        "points": [{"ref": "meter-c1:p_total", "device": "meter-c1", "device_name": "1 号机电表", "key": "p_total", "name": "总有功功率",
                    "unit": "kW", "status": "active", "measures": "c1", "value": 42.5, "quality": "GOOD", "age_s": 3.2}]}]})
    templates: list[TplOut] = _F("图元模板清单（config/twin/templates.yaml，按文件顺序）")
    points: list[StationPoint] = _F("本站在用设备的全部测点（按设备、key 排序）；不含别的站、已移出的设备")
    ai_suggest: bool = _F("能不能让 AI 提建议（开关 TWIN_AI_SUGGEST）", default=False)


class SuggestTemplate(BaseModel):
    device: str = _F("设备编码")
    template: str = _F("建议的图元模板")
    conf: Literal["high", "mid", "low"] = _F("把握")
    why: str = _F("一句理由")


class SuggestPoint(BaseModel):
    ref: str = _F("测点（设备编码:key）")
    role: str = _F("角色：wet_p 湿罐压力 / dry_p 干罐压力 / main_p 总管压力 / dew 露点 / flow 某一路流量 / main_flow 总流量")
    outlet: str | None = _F("出口名（只有 role = flow 有）", default=None)
    conf: Literal["high", "mid", "low"] = _F("把握")
    why: str = _F("一句理由")


class SuggestResult(BaseModel):
    templates: list[SuggestTemplate] = _F("设备 → 图元模板")
    points: list[SuggestPoint] = _F("测点 → 标准测点 / 属于哪一路")
    answers: dict[str, Any] = _F("向导答案的预填：wet / dry / bypass（真假）、pre / post（几级过滤）；看不出来的没有")


class SuggestOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 7, "status": "done", "message": None, "result": {"templates": [{"device": "ad-2", "template": "dryer.adsorption", "conf": "mid", "why": "名称里有吸干"}], "points": [], "answers": {"dry": True}}}]})
    id: int = _F("任务编号")
    status: Literal["queued", "running", "done", "failed"] = _F("状态")
    message: str | None = _F("没成时给人看的一句话", default=None)
    result: SuggestResult | None = _F("建议；每一条都要人核对才生效", default=None)


# ---------- 范围、读写的共用部分 ----------
def _station(c, request, write: bool, lock: bool = False) -> tuple[dict, authz.AdminScope]:
    """能力 + 站可见范围。写的范围只含持有可写角色的站：服务商管理员 = 本服务商名下项目，混合角色在别处只是客户 / 巡查员的站
    不算（authz.admin_scope 按「对该功能有所需权限的角色」算 station_ids，同 api_admin_devcfg._visible 的效果）。"""
    sid = request.path_params["station_id"]
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    r = c.execute("SELECT id, tenant_id, code, name, agent_id FROM station WHERE id = %s" + (" FOR SHARE" if lock else ""), (sid,)).fetchone()
    if not r or not sc.sees_station(r[0]):
        raise ApiError(404, "项目不存在", "not_found")
    return {"id": r[0], "tenant_id": r[1], "code": r[2], "name": r[3], "agent_id": r[4]}, sc


def _can_edit(c, request, st: dict) -> bool:
    sc = authz.principal(c, request).admin_scope(FEATURE, True)
    return bool(sc and sc.sees_station(st["id"]))


def _row(c, st: dict, lock: bool = False) -> dict:
    """每站一行（twin_layout）；写之前先补一行（没有时），再 FOR UPDATE 锁住：同站的存草稿 / 发布 / 回滚 / 撤回排队。"""
    if lock:
        c.execute("INSERT INTO twin_layout (station_id, tenant_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (st["id"], st["tenant_id"]))
    r = c.execute("SELECT t.published_id, t.draft, t.draft_mode, t.draft_rev, coalesce(u.display_name, u.login), t.draft_at, b.seq, "
                  + authz.platform_account_sql("t.draft_by") + " "
                  "FROM twin_layout t LEFT JOIN users u ON u.id = t.draft_by "
                  "LEFT JOIN twin_layout_version b ON b.id = t.draft_base_id AND b.station_id = t.station_id "
                  "WHERE t.station_id = %s AND t.tenant_id = %s" + (" FOR UPDATE OF t" if lock else ""), (st["id"], st["tenant_id"])).fetchone()
    keys = ("published_id", "draft", "draft_mode", "draft_rev", "by", "at", "base_seq", "by_platform")
    out = dict(zip(keys, r)) if r else dict.fromkeys(keys)
    out["draft_rev"] = out["draft_rev"] or 0
    out["at"] = out["at"].isoformat() if out["at"] else None
    return out


def _by(row: dict, privileged: bool) -> str | None:
    """草稿最后改动人：客户侧看平台账号显示「刻度云平台运维」（同版本列表的发布人，api_admin.customer_view 口径）。"""
    return PLATFORM_ACTOR_LABEL if row["by_platform"] and not privileged else row["by"]


V_COLS = ("v.id, v.seq, v.mode, v.note, v.created_at, v.created_by, r.seq, v.content, "
          "coalesce(u.display_name, u.login), " + authz.platform_account_sql("v.created_by"))
V_LIST_COLS = V_COLS.replace("v.content", "NULL")   # 列表不取内容（每版可达 512 KB）
V_FROM = ("twin_layout_version v LEFT JOIN twin_layout_version r ON r.id = v.rollback_of AND r.station_id = v.station_id "
          "LEFT JOIN users u ON u.id = v.created_by")


def _version(c, st: dict, *, seq: int | None = None, vid: int | None = None) -> tuple | None:
    cond, arg = ("v.seq = %s", seq) if seq is not None else ("v.id = %s", vid)
    return c.execute(f"SELECT {V_COLS} FROM {V_FROM} WHERE v.station_id = %s AND v.tenant_id = %s AND {cond}",
                     (st["id"], st["tenant_id"], arg)).fetchone()


def _vout(r, published_id, privileged: bool = True) -> dict:
    by = PLATFORM_ACTOR_LABEL if r[9] and not privileged else r[8]
    return {"id": r[0], "seq": r[1], "mode": r[2], "note": r[3], "created_at": r[4].isoformat(), "created_by": by,
            "rollback_of_seq": r[6], "current": r[0] == published_id}


def _size_ok(content: dict) -> None:
    n = len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode())
    if n > MAX_BYTES:
        raise ApiError(413, f"内容 {n // 1024} KB，超过上限 {MAX_BYTES // 1024} KB", "too_large")


def _base_bad(b: dict) -> list[dict]:
    """改动层自带的底图写坏了、合并时没法用的：某一段不是对象 / 数组，设备、管道的编号和引用不是文字。其余的照旧交给编译逐项报。"""
    d = lambda v: v if isinstance(v, dict) else {}
    bad = [p for p, v, t in (("bindings", b.get("bindings"), dict), ("topology", b.get("topology"), dict), ("views", b.get("views"), dict),
                             *((f"views.{k}", d(b.get("views")).get(k), dict) for k in ("2d", "3d")),
                             *((f"views.2d.{k}", d(d(b.get("views")).get("2d")).get(k), dict) for k in ("nodes", "pipes", "bars", "labels")),
                             ("topology.pipes", d(b.get("topology")).get("pipes"), list)) if v is not None and not isinstance(v, t)]
    ls = lambda v: v if isinstance(v, list) else []
    t, v3 = d(b.get("topology")), d(d(b.get("views")).get("3d"))
    for path, rows, keys in (("topology.power", t.get("power"), ("from", "to", "kind")), ("topology.comm", t.get("comm"), ("id", "master", "via")),
                             ("views.3d.cables", v3.get("cables"), ("from", "to")), ("views.3d.shots", v3.get("shots"), ("id",)),
                             ("assets", b.get("assets"), ("id", "template", "device", "part_of", "slot", "select", "status_of")),
                             ("topology.pipes", d(b.get("topology")).get("pipes"), ("id", "from", "to", "medium", "kind"))):
        bad += [f"{path}[{i}].{k}" for i, a in enumerate(rows if isinstance(rows, list) else []) if isinstance(a, dict)
                for k in keys if isinstance(a.get(k), (dict, list))]
    for path, refs in (*((k, r) for k in ("links", "signals") for r in ls(b.get(k))), *(("topology.comm", d(x).get("members")) for x in ls(t.get("comm"))),
                       *((f"views.3d.shots.{k}", d(x).get(k)) for x in ls(v3.get("shots")) for k in ("targets", "show")),
                       *((f"views.3d.place.{k}", [d(x).get("on")]) for k, x in d(v3.get("place")).items())):
        bad += [path for r in ls(refs) if isinstance(r, (dict, list))]
    if not bad:   # 上面没列到的写法：试着编译一次，编译不了的也算写坏了，不留到转换、发布时报 500
        try:
            twin_site.compile_site(b)
        except Exception:   # noqa: BLE001
            return [_issue("error", "bad_type", "底图里有写坏的地方，编译不了", "base")]
    return [_issue("error", "bad_type", "底图里这一项的类型不对", f"base.{p}") for p in list(dict.fromkeys(bad))[:50]]


def _shape(content: dict, mode: str | None, st: dict) -> str:
    """格式：改动层 / 整份（schema 2 或旧格式）。认不出、和给的 mode 对不上、文件写着别的站 → 422 逐项。"""
    got = ("overlay" if content.get("schema") == twin_store.OVERLAY_SCHEMA else
           "full" if twin_site.is_site_config(content) or isinstance(content.get("devices"), list) else None)
    bad = []
    if got is None:
        bad.append(_issue("error", "unknown_format", f"认不出格式：要么是改动层（schema = {twin_store.OVERLAY_SCHEMA}），"
                                                     "要么是 schema 2 文档（assets），要么是旧格式（devices）", "schema"))
    elif mode is not None and mode != got:
        bad.append(_issue("error", "mode_mismatch", f"内容是 {got} 格式，和 mode = {mode} 对不上", "schema"))
    for k, want in (("station", st["code"]), ("tenant", st["tenant_id"])):
        if content.get(k) not in (None, want):
            bad.append(_issue("error", "other_station", f"文件里的 {k} 不是本项目（拷错文件了？）", k))
    if got == "overlay" and content.get("base") is not None:   # 自带的底图同整份导入：只认 schema 2，站码、租户要对得上
        if not twin_store.hand(content):
            bad.append(_issue("error", "unknown_format", "底图要是一份 schema 2 文档（assets）", "base"))
        else:
            bad += [_issue("error", "other_station", f"底图里的 {k} 不是本项目（拷错文件了？）", f"base.{k}")
                    for k, want in (("station", st["code"]), ("tenant", st["tenant_id"])) if content["base"].get(k) not in (None, want)]
            bad += _base_bad(content["base"])
    if got == "overlay":
        bad += [_issue("error", "bad_review", m, p) for p, m in twin_store.review_issues(content)]
    whole = [("", content)] if got == "full" else [("base.", content["base"])] if isinstance(content.get("base"), dict) else []
    bad += [_issue("error", "bad_review", "待核对和向导的答案只能写在改动层里，整份的图不能带", p + k) for p, doc in whole for k in twin_store.EDITOR_ONLY if k in doc]
    if bad:
        raise ApiError(422, bad, "twin_invalid")
    return got


# 只读角色（客户侧、演示账号）看问题清单（界面设计 1.8）：只留不含外部信息的项。逐项核对 / 改动层合并 / new_device 的说明只写位置和
# 本站设备；compile_site 的问题、画不出来的原因可能带节点 id、引用、原文片段（PR-4 Codex 第 1 轮必须修 1）→ 只给级别、问题码和一句通用说明
SAFE_CODES = ("device_gone", "point_gone", "pipe_dropped", "ref_dangling", "overlay_orphan", "overlay_bad", "new_device")
READER_MSG = {"error": "这一份有错误，画不出来或不能发布（详情只给能编辑的人看）", "warn": "有一处不完整（详情只给能编辑的人看）",
              "info": "系统已自动处理一处（详情只给能编辑的人看）"}
READER_FALLBACK = "这一份画不出来，已改用自动图"
READER_PARTIAL = "这一份有几处与本站对不上，已逐项摘除，其余照常显示"


def _reader_note(meta: dict) -> str | None:
    """只读角色的 fallback / layout_warning：一律是固定说明（白名单）。原文可能来自 LayoutError（含第一条编译错误：节点 id、
    模板名、原文片段）或异常文本（PR-4 Codex 第 2 轮必须修 1），只给能编辑的人。"""
    if not meta["error"]:
        return None
    return READER_FALLBACK if meta["source"] in ("auto", "default") else READER_PARTIAL


def _for_reader(issues: list[dict]) -> list[dict]:
    return [{k: v for k, v in i.items() if k != "ref"} if i["code"] in SAFE_CODES else
            {"level": i["level"], "code": i["code"], "msg": READER_MSG[i["level"]]} for i in issues]


def _issue(level, code, msg, path=None, **kw) -> dict:
    return {"level": level, "code": code, "msg": msg, **({"path": path} if path else {}), **kw}


def _band_ok(b) -> bool:
    num = lambda v: all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < 1e3 for x in v)
    v = [b.get(k) for k in ("low_mpa", "load_mpa", "unload_mpa", "high_mpa")] if isinstance(b, dict) else [None]
    s = b.get("scale") if isinstance(b, dict) else None   # 刻度的两头，选填（手写文件里才有）
    return num(v) and v[0] <= v[1] < v[2] <= v[3] and (s is None or (isinstance(s, list) and len(s) == 2 and num(s) and s[0] < s[1]))


def _pending(content: dict) -> tuple[int, int]:
    """还没核对的：(总数, 其中绑定数)。"""
    rv, assets = content.get("review"), content.get("assets")
    hide = assets.get("hide") if isinstance(assets, dict) else None
    gone = {x for x in hide if isinstance(x, str)} if isinstance(hide, list) else set()   # 隐藏了的图元：图上没有，右栏也不列
    who = lambda k: k[5:].rpartition(".")[0] if k.startswith("bind:") else k.partition(":")[2]   # noqa: E731
    ks = [k for k in rv if isinstance(k, str) and who(k) not in gone] if isinstance(rv, dict) else []
    return len(ks), sum(k.startswith("bind:") for k in ks)


def _evaluate(c, st: dict, pick, strict: bool, content: dict | None = None) -> dict:
    """编译一份布局（pick 同 api._twin_compose）并整理问题清单和设备上图情况。strict（草稿 / 导入）：引用了不在本站的设备 / 测点
    记 error（发布时拦）；否则记 info（已自动摘掉）。"""
    lay, meta = A._twin_compose(st, pick, conn=c)
    fell = pick is not None and meta["source"] in ("auto", "default") and pick != "auto"
    issues = []
    for i in meta["issues"]:
        lv = "error" if strict and i["code"] in FOREIGN else "info" if i["code"] in INFO else "warn"
        msg = (f"{i.get('path')}：引用了不在本站的{'设备' if i['code'] == 'device_gone' else '测点'}，不能发布" if lv == "error" else i["msg"])
        issues.append(_issue(lv, i["code"], msg, i.get("path")))
    if meta["error"] and (fell or pick is None):
        issues += [_issue("error", i.get("code", "bad_structure"), i["msg"], i.get("path"),
                          **({"ref": i["ref"]} if isinstance(i.get("ref"), str) else {})) for i in meta["fail_issues"]]
        if not meta["fail_issues"]:
            issues.append(_issue("error", "unusable", meta["error"]))
        if pick is None:   # 看板那份：已经退回自动图，客户看到的是自动图——记成提醒，不算「不能发布」
            issues = [{**i, "level": "warn"} if i["level"] == "error" else i for i in issues]
    if not fell:
        issues += [_issue("warn", i["code"], i["msg"], i.get("path"), **({"ref": i["ref"]} if isinstance(i.get("ref"), str) else {}))
                   for i in lay.get("issues") or [] if i.get("level") == "warn"]
        ov_mode = isinstance(content, dict) and content.get("schema") == twin_store.OVERLAY_SCHEMA
        for d in lay["devices"]:   # 压力带少一个数、顺序反了：2D / 3D 的罐画不出来（F4c）
            if d.get("type") == "tank" and d.get("band") is not None and not _band_ok(d["band"]):
                issues.append(_issue("error" if strict else "warn", "bad_band", f"{d['id']}：压力带要有下限、加载、卸载、上限四个数，从小到大（MPa）",
                                     f"assets.patch.{d['id']}.band" if ov_mode else f"assets.{d['id']}.band", ref=d["id"]))
        n_all, n_bind = _pending(content) if ov_mode else (0, 0)
        if n_all:   # 放在错误后面、别的提醒前面；系统已经猜了测点、只差核对的，不再报「必绑测点没绑」
            marks = twin_store.guessed(content)
            issues = [i for i in issues if not (i["code"] == "unbound_point" and str(i.get("path") or "").removeprefix("bindings.").casefold() in marks)]
            issues.insert(max((k + 1 for k, i in enumerate(issues) if i["level"] == "error"), default=0), _issue("warn", "review_pending", f"还有 {n_all} 处没核对" + (f"，其中 {n_bind} 个读数客户暂时看不到（按没接数据画）" if n_bind else "")))
    ctx = meta["ctx"]
    stype = ctx["stype"] if ctx["stype"] is not None else c.execute("SELECT station_type FROM station WHERE id = %s", (st["id"],)).fetchone()[0]
    base = twin_auto.generate(st["code"], ctx["devs"], ctx["pstat"], stype)
    names = {d["code"]: d["name"] for d in ctx["devs"]}
    ov = content if isinstance(content, dict) and content.get("schema") == twin_store.OVERLAY_SCHEMA and not fell else None
    if ov is not None and twin_store.hand(ov):   # 改动层自带手画的底图：节点 id 不一定等于设备编码，下面都按它算
        base = twin_store.root(base, ov)
    nodes = [a for a in base.get("assets") or [] if isinstance(a, dict)]
    want = [a["device"] for a in nodes if isinstance(a.get("device"), str) and a["device"] in names]
    on = {d.get("device") for d in lay["devices"]}
    on_map = [x for x in want if x in on]
    hidden = set()
    if ov is not None:   # 改动层：隐藏的；摆过坐标时排在「未摆放」行的（底图和改动层都没给坐标，twin_store._place）
        oa = ov.get("assets") if isinstance(ov.get("assets"), dict) else {}
        hide = oa.get("hide")   # 坏草稿（hide 不是数组）按空处理：合并时 twin_store 已整段忽略并记 overlay_bad
        dev_of = {a["id"]: a.get("device") for a in nodes if isinstance(a.get("id"), str)}
        hidden = {dev_of[h] for h in hide if isinstance(h, str) and dev_of.get(h) in names} if isinstance(hide, list) else set()
        v2 = ov["views"].get("2d") if isinstance(ov.get("views"), dict) else None
        pinned = set((v2 or {}).get("nodes") or {}) if isinstance(v2, dict) and isinstance(v2.get("nodes"), dict) else set()
        base_xy = set(((base.get("views") or {}).get("2d") or {}).get("nodes") or {})
        placed = set((lay.get("view2d") or {}).get("nodes") or {})
        new = [d["device"] for d in lay["devices"] if d.get("device") in names and d["id"] in placed
               and d["id"] not in pinned and d["id"] not in base_xy]
        msg = "新录入的设备还没摆到图上（排在「未摆放」行）"
    elif meta["source"] in ("auto", "default") and not fell:
        new, msg = [], ""
    else:   # 整份文档 / 文件：本站有、图上没有的设备
        new, msg = [x for x in want if x not in on], "本站有这台设备，图上没有（整份文档不会自动加新设备）"
    issues += [_issue("warn", "new_device", msg, device=x, name=names.get(x)) for x in new]
    counts = {k: sum(i["level"] == k for i in issues) for k in ("error", "warn", "info")}
    return {"layout": lay, "meta": meta, "issues": issues, "counts": counts, "base2d": (base.get("views") or {}).get("2d") or {},
            "devices": {"total": len(want), "on_map": len(on_map), "unplaced": len(new), "hidden": len(hidden)}}


def _diff(old: dict | None, old_mode: str | None, new: dict, new_mode: str, base2d: dict | None = None) -> tuple[int, str]:
    """改动摘要：和当前发布的版本比。两边都是改动层时按段数改了几处；其余（整份 / 格式变了）算整份替换。
    「移动」只数位置真变了的：一台原来在哪 = 旧改动层里的坐标，没有就是自动位置（编辑器固化时记在 views.2d.auto；
    底图自带坐标的站用 base2d.nodes；base2d = 底图的 views.2d）。第一次拖动会把整张图固化进 nodes，没挪的那些不算（E3d 修 3）。
    示意图元（assets.add）按 id 比：新加 / 删掉的只记一次「加 / 删示意图元」，它自己的坐标、属性、绑定、标签不再另算；
    两边都有、内容变了（改名、改位号）算「改属性」。图幅（views.2d.size）是挪设备、加图元时自动撑大的，有这些改动时不单独算一处。
    文字、区域框按条数（改一条算 1 处）；改动层里没有这一段时是底图自带的那些，第一次改会把它们抄进来，没变的不算。"""
    turned = new_mode == "overlay" and new.get("base") is not None and (old_mode != "overlay" or (old or {}).get("base") != new["base"])
    if not turned and (new_mode != "overlay" or (old is not None and old_mode != "overlay")):
        return (0, "无改动") if old == new else (1, "整份替换")
    if turned:   # 手画图转成可编辑的：转的时候自己写进去的隐藏、管道、走线不算改动，只算之后挪的、改的
        old = {"topology": new.get("topology")}
        for ks in (("assets", "hide"), ("views", "2d", "pipes")):
            v = new
            for k in ks:
                v = v.get(k) if isinstance(v, dict) else None
            for k in reversed(ks):
                v = {k: v}
            old.update(v)
    old = old or {}

    def g(d, *ks):
        for k in ks:
            d = d.get(k) if isinstance(d, dict) else None
        return d

    def keyed(a, b):
        a, b = (a if isinstance(a, dict) else {}), (b if isinstance(b, dict) else {})
        return sum(a.get(k) != b.get(k) for k in set(a) | set(b))

    def listed(a, b):
        a, b = (a if isinstance(a, list) else []), (b if isinstance(b, list) else [])
        sa, sb = {json.dumps(x, sort_keys=True) for x in a}, {json.dumps(x, sort_keys=True) for x in b}
        return len(sa ^ sb)

    def added(d):
        a = g(d, "assets", "add")
        out = {}
        for x in a if isinstance(a, list) else []:
            if isinstance(x, dict) and isinstance(x.get("id"), str):
                out.setdefault(x["id"], x)   # id 重复时 twin_store.apply 只认第一个
        return out
    add0, add1 = added(old), added(new)
    once = add0.keys() ^ add1.keys()   # 只在一边有的示意图元：整个算加 / 删一次

    def rest(d, *ks):
        """这一段去掉只在一边有的示意图元；去掉后空了 = 没有这一段（本来就写着 {} 的照留：那是清空底图的这一段）。"""
        v = g(d, *ks)
        if not isinstance(v, dict) or not v.keys() & once:
            return v
        return {k: x for k, x in v.items() if k not in once} or None

    def patched():
        a, b = (x if isinstance(x, dict) else {} for x in (rest(old, "assets", "patch"), rest(new, "assets", "patch")))
        return len({k for k in a.keys() | b.keys() if a.get(k) != b.get(k)} | {k for k in add0.keys() & add1.keys() if add0[k] != add1[k]})

    def view3d(d):
        v = g(d, "views", "3d")
        p = rest(d, "views", "3d", "place")
        if not isinstance(v, dict) or p == v.get("place"):
            return v
        return {k: x for k, x in ({**v, "place": p}).items() if not (k == "place" and x is None)} or None

    def moved(a, b):
        a, b = (a if isinstance(a, dict) else {}), (b if isinstance(b, dict) else {})
        auto = {**(g(base2d, "nodes") or {})}
        for d in (old, new):
            x = g(d, "views", "2d", "auto")
            auto.update(x if isinstance(x, dict) else {})
        at = lambda d, k: list(d[k]) if k in d and isinstance(d[k], list) else d.get(k, auto.get(k))
        return sum(at(a, k) != at(b, k) for k in set(a) | set(b))
    def marks(k):
        a, b = (Counter(json.dumps(x, sort_keys=True) for x in (v if isinstance(v, list) else g(base2d, k) or []))
                for v in (g(old, "views", "2d", k), g(new, "views", "2d", k)))
        return max((a - b).total(), (b - a).total())
    def topo(d):   # 没写 id 的管道两边都补上再比：编辑器打开时会补，这不算改了管道
        t = g(d, "topology")
        return {**t, "pipes": twin_store.pipe_ids(t["pipes"])} if isinstance(t, dict) and isinstance(t.get("pipes"), list) else t
    parts = [("手画图转成可编辑的", int(turned), "份"),
             ("移动", n_moved := moved(rest(old, "views", "2d", "nodes"), rest(new, "views", "2d", "nodes")), "台"),
             ("隐藏 / 恢复", listed(g(old, "assets", "hide"), g(new, "assets", "hide")), "台"),
             ("改属性", patched(), "台"),
             ("加示意图元", len(add1.keys() - add0.keys()), "个"),
             ("删示意图元", len(add0.keys() - add1.keys()), "个"),
             ("改绑定", keyed(rest(old, "bindings"), rest(new, "bindings")), "台"),
             ("改管道", int(topo(old) != topo(new)), "处"),
             ("改走线", int(rest(old, "views", "2d", "pipes") != rest(new, "views", "2d", "pipes")), "处"),
             ("改文字和区域框", marks("notes") + marks("areas"), "处"),
             ("改标题", int(old.get("title") != new.get("title")), "处"),
             ("改图幅 / 3D 等", sum(rest(old, "views", "2d", k) != rest(new, "views", "2d", k) for k in ("labels", "bars"))
              + int(not (n_moved or once) and g(old, "views", "2d", "size") != g(new, "views", "2d", "size"))
              + int(view3d(old) != view3d(new)), "处")]
    n = sum(x for _, x, _ in parts)
    return n, "、".join(f"{a} {x} {u}" for a, x, u in parts if x) or "无改动"


def _published_content(c, st: dict, published_id) -> tuple[dict | None, str | None]:
    if published_id is None:
        return None, None
    r = _version(c, st, vid=published_id)
    return (r[7], r[2]) if r else (None, None)


def _conflict(row: dict, rev: int) -> None:
    if row["draft_rev"] != rev:
        raise ApiError(409, {"message": "别人刚改过这张图的草稿，两份不能自动合并", "draft_rev": row["draft_rev"],
                             "by": row["by"], "at": row["at"]}, "draft_conflict")


def _drop_cache(sid: int) -> None:
    """清本进程的看板布局缓存（api.drop_cached）。"""
    A.drop_cached(f"twin-layout:{sid}", f"twin-live:{sid}", f"twin-marks:{sid}")


# ---------- 读 ----------
@router.get("/api/admin/projects/{station_id}/twin", tags=[T.TWIN_ADMIN], response_model=StatusOut, summary="孪生图状态",
            responses=_errs(), openapi_extra=_doc())
def twin_admin_status(station_id: Sid, request: Request):
    """页签状态条：客户现在看到的是哪份（平台已发布 / 仓库文件 / 主机文件 / 自动图 / 默认图）、当前发布的版本、草稿（谁、什么时候、
    改了几处）、问题条数（有草稿按草稿算，决定能不能发布）、设备上图 / 未摆放 / 隐藏台数。"""
    with A.pool.connection() as c:
        st, sc = _station(c, request, False)
        row = _row(c, st)
        cur = _evaluate(c, st, None, False)
        pub_content, pub_mode = _published_content(c, st, row["published_id"])
        if cur["meta"]["source"] == "db":   # 上图情况按客户看到的那份算：改动层要拿原文判断隐藏 / 未摆放
            cur = _evaluate(c, st, {"id": row["published_id"], "mode": pub_mode, "content": pub_content}, False, pub_content)
            cur["meta"]["source"] = "db"
        pv = _version(c, st, vid=row["published_id"]) if row["published_id"] else None
        draft, counts, of = None, cur["counts"], "current"
        if row["draft"] is not None:
            n, text = _diff(pub_content, pub_mode, row["draft"], row["draft_mode"], cur["base2d"])
            draft = {"mode": row["draft_mode"], "by": _by(row, _privileged(sc, st["agent_id"])), "at": row["at"], "base_seq": row["base_seq"], "changes": n, "summary": text}
            counts, of = _evaluate(c, st, {"id": None, "mode": row["draft_mode"], "content": row["draft"]}, True, row["draft"])["counts"], "draft"
        priv, editor = _privileged(sc, st["agent_id"]), _can_edit(c, request, st)
        fallback = cur["meta"]["error"] if editor else _reader_note(cur["meta"])
        return {"station_id": st["id"], "station_code": st["code"], "twin_auto": A._twin_auto_on(), "source": cur["meta"]["source"],
                "fallback": fallback, "published": _vout(pv, row["published_id"], priv) if pv else None,
                "draft_rev": row["draft_rev"], "draft": draft, "issues": {"of": of, **counts}, "devices": cur["devices"],
                "can_edit": editor}


def _pick(c, st: dict, row: dict, source: str, seq: int | None):
    """预览 / 导出要的那一份 → (pick, 原文, 格式)。"""
    if seq is not None:
        r = _version(c, st, seq=seq)
        if not r:
            raise ApiError(404, "版本不存在", "not_found")
        return {"id": r[0], "mode": r[2], "content": r[7]}, r[7], r[2]
    if source == "draft":
        if row["draft"] is None:
            raise ApiError(404, "没有草稿", "not_found")
        return {"id": None, "mode": row["draft_mode"], "content": row["draft"]}, row["draft"], row["draft_mode"]
    if source == "published":
        content, mode = _published_content(c, st, row["published_id"])
        if content is None:
            raise ApiError(404, "还没有发布过（或已撤回）", "not_found")
        return {"id": row["published_id"], "mode": mode, "content": content}, content, mode
    if source == "base":   # 编辑器叠改动用的底图：草稿（没有就已发布的）自带手画底图的是它，其余是自动底图
        content, mode = (row["draft"], row["draft_mode"]) if row["draft"] is not None else _published_content(c, st, row["published_id"])
        if mode == "overlay" and twin_store.hand(content):
            only = {"schema": twin_store.OVERLAY_SCHEMA, "base": content["base"]}
            return {"id": None, "mode": "overlay", "content": only}, only, "overlay"
        source = "auto"
    return ("auto", None, None) if source == "auto" else (None, None, None)


@router.get("/api/admin/projects/{station_id}/twin/preview", tags=[T.TWIN_ADMIN], response_model=PreviewOut, summary="孪生图预览",
            responses=_errs((404, "项目不存在 / 没有草稿 / 没发布过 / 版本不存在")), openapi_extra=_doc())
def twin_preview(station_id: Sid, request: Request,
                 source: Literal["current", "draft", "published", "auto", "base"] = Query("current", description="current = 客户现在看到的（同看板）；draft 草稿；published 当前发布的版本；auto 通用自动底图（不看 TWIN_AUTO）；base 编辑器叠改动用的底图（手画图转来的是手画的那份，其余同 auto）"),
                 seq: int | None = Query(None, ge=1, description="看某一版（给了就不看 source）")):
    """编译后的布局（和看板同一套渲染）+ 逐项问题清单。草稿里引用了不在本站的设备 / 测点、编译有 error 记 error（发布会被拦）；
    已发布的版本这类问题已自动摘掉，记 info。那一份画不出来时 used 为 auto / default，fallback 写原因。
    布局都经过逐项核对（不属于本站的设备 / 测点已摘掉）。只读角色：问题清单只留不含外部信息的项（其余只给级别、问题码和通用说明），
    fallback 和 layout.layout_warning 只给固定的通用说明，布局里不带编译问题清单。"""
    with A.pool.connection() as c:
        st, _ = _station(c, request, False)
        pick, content, _mode = _pick(c, st, _row(c, st), source, seq)
        ev = _evaluate(c, st, pick, source == "draft" and seq is None, content)
        lay, issues, fallback = ev["layout"], ev["issues"], ev["meta"]["error"]
        if source == "base" and seq is None and content is not None and isinstance(lay.get("view2d"), dict) and ev["base2d"].get("nodes"):
            # 底图只给手画的坐标：后来补进来的设备还没摆，坐标由编辑器排（同 twin_store.apply）
            lay = {**lay, "view2d": {**lay["view2d"], "nodes": {k: v for k, v in (lay["view2d"].get("nodes") or {}).items() if k in ev["base2d"]["nodes"]},
                                     **({"size": ev["base2d"]["size"]} if ev["base2d"].get("size") else {})}}
        if not _can_edit(c, request, st):
            # 布局里带原文的只有编译问题清单 issues 和提示 layout_warning（其余是布局本身，同看板）
            fallback = _reader_note(ev["meta"])
            lay = {**{k: v for k, v in lay.items() if k != "issues"}, "layout_warning": fallback}
            issues = _for_reader(issues)
        return {"source": "version" if seq is not None else source, "seq": seq, "used": ev["meta"]["source"], "fallback": fallback,
                "layout": lay, "issues": issues, "counts": ev["counts"], "devices": ev["devices"]}


@router.get("/api/admin/projects/{station_id}/twin/versions", tags=[T.TWIN_ADMIN], response_model=VersionPage, summary="孪生图版本列表",
            responses=_errs(), openapi_extra=_doc())
def twin_versions(station_id: Sid, request: Request, params: listing.PageParams = Depends(listing.page_params)):
    """已发布的版本（不可变），页码分页，新在前。current 标出看板正在显示的那一版。"""
    with A.pool.connection() as c:
        st, sc = _station(c, request, False)
        pid, priv = _row(c, st)["published_id"], _privileged(sc, st["agent_id"])
        return listing.fetch_page(c, cols=V_LIST_COLS, from_sql=V_FROM, conds=["v.station_id = %(s)s", "v.tenant_id = %(t)s"],
                                  args={"s": st["id"], "t": st["tenant_id"]}, keys=(listing.SortKey("v.seq", True),), params=params,
                                  row=lambda r: _vout(r, pid, priv))


@router.get("/api/admin/projects/{station_id}/twin/draft", tags=[T.TWIN_ADMIN], response_model=DraftOut, summary="孪生图草稿",
            responses=_errs(), openapi_extra=_doc(True))
def twin_draft(station_id: Sid, request: Request):
    """草稿原文和 draft_rev（编辑器打开时、409 后「载入对方的」）。没有草稿时 content 为 null，draft_rev 照给（存草稿要带）。
    原文没经过逐项核对（草稿可以暂存别站引用，发布时才拦），只给有写权限的人；只读角色 403，看草稿走预览（已核对）。"""
    with A.pool.connection() as c:
        st, sc = _station(c, request, True)
        row = _row(c, st)
        return {"draft_rev": row["draft_rev"], "mode": row["draft_mode"], "content": row["draft"], "by": _by(row, _privileged(sc, st["agent_id"])),
                "at": row["at"],
                "base_seq": row["base_seq"]}


@router.get("/api/admin/projects/{station_id}/twin/export", tags=[T.TWIN_ADMIN], response_model=dict[str, Any], summary="导出孪生图 JSON",
            responses=_errs((403, "没有孪生图能力；导出草稿 / 版本原文要写权限（只读角色只能导出自动底图）"),
                            (404, "项目不存在 / 没有草稿 / 没发布过 / 版本不存在")),
            openapi_extra={**_doc(), "responses": {"200": {"description": "JSON 原文（附件下载）", "content": {"application/json": {
                "schema": {"type": "object", "description": "改动层 / schema 2 文档 / 旧格式文档原文"},
                "example": {"schema": "newco.twin.overlay/1", "views": {"2d": {"nodes": {"c1": [120, 200]}}}}}}}}})
def twin_export(station_id: Sid, request: Request,
                source: Literal["draft", "published", "auto", "base"] = Query("published", description="draft 草稿；published 当前发布的版本；auto 通用自动底图（schema 2，可改了再整份导入）；base 编辑器叠改动用的底图（同预览的 base，要写权限）"),
                seq: int | None = Query(None, ge=1, description="导出某一版（给了就不看 source）")):
    """原文，可原样再导入。仓库 / 主机文件不从这里导（在仓库里）。读接口，不记审计。
    草稿 / 版本原文没经过逐项核对（可能含别站引用：草稿暂存的、或版本发布后设备移了站），只给有写权限的人；
    自动底图只由本站设备现算，6 个角色都能导。"""
    with A.pool.connection() as c:
        st, _ = _station(c, request, source != "auto" or seq is not None)
        _p, content, _mode = _pick(c, st, _row(c, st), source, seq)
        if content is None:   # auto
            ev = A._twin_compose(st, "auto", conn=c)[1]["ctx"]
            stype = c.execute("SELECT station_type FROM station WHERE id = %s", (st["id"],)).fetchone()[0]
            content = twin_auto.generate(st["code"], ev["devs"], ev["pstat"], stype)
        elif source == "base" and seq is None:
            content = content["base"]
        name = f"twin-{st['code']}-{f'v{seq}' if seq else source}.json"
        return JSONResponse(content, headers={"Content-Disposition": f'attachment; filename="{name}"'})


# measures：测点自己填了量哪台就只认它（指向别站 / 已移出 → null，不退回设备级的，F0 Codex 第 1 轮建议 1）；没填才用设备级的
# 测点最新值的取法同看板实时（api._twin_live）：只看近 max(5 分钟, 3 × 预期周期) 内的，更早的算没有
LIB_POINTS_SQL = (
    "SELECT d.code, d.name, p.key, p.name, p.unit, p.status, CASE WHEN p.measures_device_id IS NULL THEN dm.code ELSE pm.code END, l.value, l.quality, "
    "  extract(epoch FROM now() - l.time) "
    "FROM point p JOIN device d ON d.id = p.device_id "
    "LEFT JOIN device pm ON pm.id = p.measures_device_id AND pm.station_id = d.station_id AND " + A.IN_USE.format(d="pm") + " "
    "LEFT JOIN device dm ON dm.id = d.measures_device_id AND dm.station_id = d.station_id AND " + A.IN_USE.format(d="dm") + " "
    "LEFT JOIN LATERAL (SELECT time, value, quality FROM telemetry t WHERE t.point_id = p.id "
    "  AND t.time > now() - make_interval(secs => greatest(300, 3 * p.expected_interval_s)) ORDER BY time DESC LIMIT 1) l ON true "
    "WHERE d.station_id = %s AND d.tenant_id = %s AND " + A.IN_USE.format(d="d") + " ORDER BY d.code, p.key")


def _templates() -> list[dict]:
    out = []
    for name, t in twin_site.load_templates().items():
        t = t or {}
        pts = [{"key": k, "label": (s or {}).get("label") or k, "unit": (s or {}).get("unit") or "", "dp": (s or {}).get("dp"),
                "required": bool((s or {}).get("required"))} for k, s in (t.get("points") or {}).items()]
        out.append({"name": name, "label": t.get("label") or name, "type": t.get("type") or "", "ports": list(t.get("ports") or []),
                    "points": pts, "extra_points": bool(t.get("extra_points")), "band": t.get("type") == "tank", "model": t.get("model")})
    return out


@router.get("/api/admin/projects/{station_id}/twin/library", tags=[T.TWIN_ADMIN], response_model=LibraryOut, summary="孪生图编辑器的模板和测点清单",
            responses=_errs(), openapi_extra=_doc(True))
def twin_library(station_id: Sid, request: Request):
    """编辑器左栏设备库、右栏绑点位下拉用（编辑器设计 4.3 / 4.4）：图元模板清单（接口、标准测点及是否必绑、有没有压力带）+ 本站可绑的测点
    （设备、key、中文名、单位、量的是哪台、最新值）。只给能编辑这个项目的人（同草稿原文：平台管理员、本服务商名下项目的服务商管理员），
    只读角色和演示账号 403，看不到的项目 404。只列本站在用设备的测点。读接口，不记审计。"""
    with A.pool.connection() as c:
        st, _ = _station(c, request, True)
        rows = c.execute(LIB_POINTS_SQL, (st["id"], st["tenant_id"])).fetchall()
    points = [{"ref": f"{r[0]}:{r[2]}", "device": r[0], "device_name": r[1] or r[0], "key": r[2],
               "name": r[3] or (KEYS.get(r[2]) or ("", ""))[1], "unit": r[4] or (KEYS.get(r[2]) or ("", ""))[0], "status": r[5], "measures": r[6],
               "value": r[7], "quality": r[8], "age_s": None if r[9] is None else round(float(r[9]), 1)} for r in rows]
    return {"templates": _templates(), "points": points, "ai_suggest": twin_suggest.enabled()}


# ---------- AI 建议（规划 G4，开关 TWIN_AI_SUGGEST） ----------
SUGGEST_LOCK = 7211   # pg_advisory_xact_lock(7211, station_id)


def _suggest_on() -> None:
    if not twin_suggest.enabled():
        raise ApiError(404, "没有这个接口", "not_found")


def _suggest_out(r) -> dict:
    """r = (id, status, fail_reason, result, 建任务到现在的秒数)。agent 没在跑、没人清理超时的，这里按失败返回（只算不写库）。"""
    status, reason = r[1], r[2]
    if status in ("queued", "running") and r[4] > twin_suggest.TOTAL_TIMEOUT_S:
        status, reason = "failed", "timeout"
    return {"id": r[0], "status": status, "message": twin_suggest.FAIL_TEXTS.get(reason or "internal") if status == "failed" else None,
            "result": r[3] if status == "done" else None}


@router.post("/api/admin/projects/{station_id}/twin/suggest", status_code=202, tags=[T.TWIN_ADMIN], response_model=SuggestOut, summary="让 AI 提建议（建任务）",
             responses=_errs((404, "没开 AI 建议（开关 TWIN_AI_SUGGEST），或项目不存在"), (429, "这个站今天的次数或费用到上限（daily_quota_exceeded）")), openapi_extra=_doc(True))
def twin_suggest_start(station_id: Sid, request: Request):
    """把本站的设备名、型号、测点名和单位（去掉客户名和站名，不带读数）交给模型，只要四类建议：图元模板、标准测点、流量计属于哪一路、向导预填。
    只提建议，不改草稿。一个任务只调一次模型；清单和上次一样时（7 天内）直接给上次的结果，不再调。只给能编辑这个项目的人。审计 twin_layout.suggest。"""
    _suggest_on()
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (SUGGEST_LOCK, st["id"]))   # 同一个站的排队：数上限、找上次的结果、插入不能交错
            n, cost, wait = c.execute("SELECT count(*), coalesce(sum(cost_cny_est), 0), "
                                "ceil(extract(epoch FROM (date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') + interval '1 day') AT TIME ZONE 'Asia/Shanghai' - now()))::int FROM twin_suggest WHERE station_id = %s "
                                "AND created_at >= date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai'", (st["id"],)).fetchone()
            names = [r[0] for r in c.execute("SELECT s.name FROM station s WHERE s.id = %s UNION SELECT t.name FROM tenant t WHERE t.id = %s "
                                             "UNION SELECT o.name FROM org_unit o WHERE o.tenant_id = %s", (st["id"], st["tenant_id"], st["tenant_id"])).fetchall()]
            devs = [{"code": r[0], "name": r[1], "model": r[2], "type": r[3]} for r in c.execute(
                f"SELECT d.code, d.name, d.model, coalesce(d.device_type, d.kind) FROM device d WHERE d.station_id = %s AND {A.IN_USE.format(d='d')} ORDER BY d.code", (st["id"],)).fetchall()]
            pts = [{"ref": f"{r[0]}:{r[2]}", "device": r[0], "name": r[3] or (KEYS.get(r[2]) or ("", ""))[1], "unit": r[4] or (KEYS.get(r[2]) or ("", ""))[0]}
                   for r in c.execute(LIB_POINTS_SQL, (st["id"], st["tenant_id"])).fetchall()]
            inp, back = twin_suggest.build_input(devs, pts, names)
            box = Jsonb({"input": inp, "back": back})
            # 清单没变：用上次的结果（正在跑的接着等），不再调模型。跑了太久没人收尾的不算
            old = c.execute("SELECT id, status, fail_reason, result, extract(epoch FROM now() - created_at)::float8 FROM twin_suggest WHERE station_id = %s AND input = %s "
                            "AND (status = 'done' OR (status IN ('queued', 'running') AND created_at > now() - make_interval(secs => %s))) ORDER BY id DESC LIMIT 1",
                            (st["id"], box, twin_suggest.TOTAL_TIMEOUT_S)).fetchone()
            if old:
                return _suggest_out(old)
            if n >= twin_suggest.DAILY_MAX or float(cost) >= twin_suggest.DAILY_CAP_CNY:
                raise ApiError(429, twin_suggest.FAIL_TEXTS["cap"], "daily_quota_exceeded", headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
            r = c.execute("INSERT INTO twin_suggest (station_id, user_id, input) VALUES (%s, %s, %s) RETURNING id, status, fail_reason, result, 0",
                          (st["id"], request.state.user["id"], box)).fetchone()
            c.execute("SELECT pg_notify(%s, %s)", (twin_suggest.CHANNEL, str(r[0])))
            audit(c, request, "twin_layout.suggest", "station", st["id"], {"id": r[0], "devices": len(inp["devices"]), "points": len(inp["points"])}, station_id=st["id"])
    return _suggest_out(r)


@router.get("/api/admin/projects/{station_id}/twin/suggest/{suggest_id}", tags=[T.TWIN_ADMIN], response_model=SuggestOut, summary="AI 建议的结果",
            responses=_errs((404, "没开 AI 建议、项目不存在，或不是这个项目的任务")), openapi_extra=_doc())
def twin_suggest_get(station_id: Sid, suggest_id: Annotated[int, Path(ge=1, description="任务编号（建任务时返回的 id）")], request: Request):
    """编辑器每秒取一次，直到 done / failed。读接口，不记审计。"""
    _suggest_on()
    with A.pool.connection() as c:
        st, _ = _station(c, request, True)
        r = c.execute("SELECT id, status, fail_reason, result, extract(epoch FROM now() - created_at)::float8 FROM twin_suggest WHERE id = %s AND station_id = %s", (suggest_id, st["id"])).fetchone()
    if r is None:
        raise ApiError(404, "没有这个任务", "not_found")
    return _suggest_out(r)


# ---------- 写 ----------
def _draft_write(c, request, st: dict, rev: int, mode: str, content: dict, action: str, extra: dict) -> dict:
    row = _row(c, st, lock=True)
    _conflict(row, rev)
    try:
        r = c.execute("UPDATE twin_layout SET draft = %s, draft_mode = %s, draft_rev = draft_rev + 1, draft_by = %s, draft_at = now(), "
                      "draft_base_id = CASE WHEN draft IS NULL THEN published_id ELSE draft_base_id END "
                      "WHERE station_id = %s RETURNING draft_rev, draft_at", (Jsonb(content), mode, request.state.user["id"], st["id"])).fetchone()
    except pg_errors.CheckViolation:   # 库里按 jsonb 存储大小（pg_column_size）限 512 KB，个别内容文本没超、jsonb 超了
        raise ApiError(413, f"内容存进库后超过上限 {MAX_BYTES // 1024} KB", "too_large") from None
    audit(c, request, action, "station", st["id"], {"mode": mode, "draft_rev": r[0], **extra}, station_id=st["id"])
    return {"draft_rev": r[0], "at": r[1].isoformat()}


@router.put("/api/admin/projects/{station_id}/twin/draft", tags=[T.TWIN_ADMIN], response_model=DraftSaved, summary="保存孪生图草稿",
            responses=_errs((409, "draft_rev 不一致（draft_conflict，detail 带对方和时间）"), (413, "超过 512 KB"),
                            (422, "格式认不出 / 和 mode 对不上 / 文件写着别的站（twin_invalid，逐项）")), openapi_extra=_doc(True))
def twin_draft_save(station_id: Sid, body: DraftBody, request: Request):
    """整份替换草稿（编辑器手动保存 + 30 秒自动保存）。只查格式和大小，内容问题在预览 / 发布时查。
    409 时前端可「用我的覆盖」：先 GET 草稿拿最新 draft_rev 再存。审计 twin_layout.draft_save。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            _size_ok(body.content)
            _shape(body.content, body.mode, st)
            return _draft_write(c, request, st, body.draft_rev, body.mode, body.content, "twin_layout.draft_save", {})


@router.delete("/api/admin/projects/{station_id}/twin/draft", tags=[T.TWIN_ADMIN], response_model=OkOut, summary="丢弃孪生图草稿",
               responses=_errs((409, "draft_rev 不一致（draft_conflict）")), openapi_extra=_doc(True))
def twin_draft_discard(station_id: Sid, request: Request, draft_rev: int = Query(..., ge=0, description="上次读到的 draft_rev")):
    """清掉草稿（已发布的版本不受影响）。没有草稿时什么都不做。审计 twin_layout.draft_discard。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            row = _row(c, st, lock=True)
            _conflict(row, draft_rev)
            if row["draft"] is None:
                return {"ok": True, "draft_rev": row["draft_rev"]}
            rev = c.execute("UPDATE twin_layout SET draft = NULL, draft_mode = NULL, draft_base_id = NULL, draft_rev = draft_rev + 1, "
                            "draft_by = %s, draft_at = now() WHERE station_id = %s RETURNING draft_rev",
                            (request.state.user["id"], st["id"])).fetchone()[0]
            audit(c, request, "twin_layout.draft_discard", "station", st["id"], {"draft_rev": rev, "mode": row["draft_mode"]}, station_id=st["id"])
            return {"ok": True, "draft_rev": rev}


@router.post("/api/admin/projects/{station_id}/twin/import", tags=[T.TWIN_ADMIN], response_model=ImportOut, summary="导入孪生图 JSON",
             responses=_errs((409, "draft_rev 不一致（draft_conflict）"), (413, "超过 512 KB"),
                             (422, "格式认不出、引用了不在本站的设备 / 测点、编译有 error（twin_invalid，逐项）")), openapi_extra=_doc(True))
def twin_import(station_id: Sid, body: ImportBody, request: Request):
    """导入进草稿（替换现有草稿），不直接发布。校验和发布相同：有 error → 422 逐项、不存；只有提醒 / 提示 → 存，返回清单。
    check_only = true 只校验不存（导入弹窗先列问题，用户点「仍然导入为草稿」再存）。审计 twin_layout.import（只校验不记）。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            _size_ok(body.content)
            mode = _shape(body.content, body.mode, st)
            ev = _evaluate(c, st, {"id": None, "mode": mode, "content": body.content}, True, body.content)
            if ev["counts"]["error"]:
                raise ApiError(422, ev["issues"], "twin_invalid")
            if body.check_only:
                return {"saved": False, "mode": mode, "draft_rev": _row(c, st)["draft_rev"], "issues": ev["issues"], "counts": ev["counts"]}
            out = _draft_write(c, request, st, body.draft_rev, mode, body.content, "twin_layout.import",
                               {"warn": ev["counts"]["warn"], "info": ev["counts"]["info"]})
            return {"saved": True, "mode": mode, "draft_rev": out["draft_rev"], "issues": ev["issues"], "counts": ev["counts"]}


@router.post("/api/admin/projects/{station_id}/twin/convert", tags=[T.TWIN_ADMIN], response_model=ImportOut, summary="把手画的孪生图转成可编辑的草稿",
             responses=_errs((409, "draft_rev 不一致（draft_conflict）/ 这个站没有手画图，或者已经能编辑（nothing_to_convert）"), (413, "超过 512 KB"),
                             (422, "手画图本身有错误，画不出来（twin_invalid，逐项）")), openapi_extra=_doc(True))
def twin_convert(station_id: Sid, body: ConvertBody, request: Request):
    """仓库 / 主机文件管的、整份导入的图 → 改动层草稿，手画的那份当底图（编辑器设计 §4.10）。图看起来不变，以后能在编辑器里接着改。
    从哪份转：草稿是整份的用草稿；否则已发布的是整份的用它；否则用仓库 / 主机文件。不在本站的设备 / 测点先摘掉。
    本站有、图上没画的设备放进「已隐藏」。只存草稿（替换现有草稿），不发布。审计 twin_layout.convert。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            row = _row(c, st, lock=True)
            _conflict(row, body.draft_rev)
            ctx = A._twin_compose(st, "auto", conn=c)[1]["ctx"]
            pub, pub_mode = _published_content(c, st, row["published_id"])
            if row["draft"] is not None and row["draft_mode"] == "full":
                raw, src = row["draft"], "draft"
            elif pub is not None:
                raw, src = (pub, "published") if pub_mode == "full" else (None, "")
            else:
                where: list[str] = []
                try:
                    raw = twin.load_layout(st["code"], st["tenant_id"], where=where, raw_only=True)
                except (OSError, ValueError, AttributeError) as e:   # 仓库文件打不开、不是 JSON、最外层不是对象
                    raise ApiError(422, [_issue("error", "bad_type", "这份文件打不开" if isinstance(e, OSError) else "这份文件不是合法的 JSON，读不了")], "twin_invalid") from e
                src = where[-1] if where else ""
            if raw is None:
                raise ApiError(409, "这个站没有手画图，或者已经能在编辑器里改", "nothing_to_convert")
            bad = [_issue(i["level"], i["code"], i["msg"].replace("底图", "文件"), i["path"].removeprefix("base").removeprefix(".")) for i in _base_bad(raw)] if twin_site.is_v2(raw) else []   # 先看类型：核对、编译不认编号是数组、对象的
            if twin_site.is_v2(raw) and not isinstance(raw.get("assets"), list):
                bad = [_issue("error", "bad_type", "assets：应是设备清单（数组）", "assets")]
            if bad:
                raise ApiError(422, bad, "twin_invalid")
            changed: list[dict] = []   # 旧格式升上来和原来画得不一样的地方（正常没有）
            try:
                doc, _found = twin.reconcile(raw, ctx["every"], ctx["every_pstat"])
                nodes, points = twin._nodes(doc)
                mine = {d["code"] for d in ctx["every"]}
                if any(i["code"] == "device_gone" for i in _found) and not any(n.get("device") in mine or points(n) for n in nodes):   # 同看板（api._twin_compose）：整份拷错了站
                    raise ApiError(422, [_issue("error", "device_gone", "文件里的设备都不在本站，不能转")], "twin_invalid")
                if not twin_site.is_v2(doc):
                    if twin_site.is_site_config(doc) or not isinstance(doc.get("devices"), list):
                        raise ApiError(409, "这份文件的格式认不出来，不能转", "nothing_to_convert")
                    try:   # 看板画不出来的旧文件（类型不认识、缺编号、连线悬空）：客户现在看到的是自动图，不能说「照现在的图转」
                        twin.resolve_layout(doc, ctx["devs"], {})
                    except (TypeError, ValueError, KeyError, AttributeError) as e:
                        raise ApiError(422, [_issue("error", "bad_structure", "这份旧文件看板画不出来，不能转")], "twin_invalid") from e
                    doc, changed = twin_legacy.upgrade(doc)
            except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError) as e:   # 手写的文件写坏了（上面没列到的写法）
                raise ApiError(422, [_issue("error", "bad_type", "这份文件有写坏的地方，读不了")], "twin_invalid") from e
            if not isinstance(doc.get("assets"), list):
                raise ApiError(409, "这份文件的格式认不出来，不能转", "nothing_to_convert")
            bad = [_issue("error", i["code"], i["msg"], i.get("path")) for i in twin_site.compile_site(doc)["issues"] if i["level"] == "error"]
            if bad:
                raise ApiError(422, bad, "twin_invalid")
            stype = c.execute("SELECT station_type FROM station WHERE id = %s", (st["id"],)).fetchone()[0]
            ov = twin_store.convert(doc, twin_auto.generate(st["code"], ctx["devs"], ctx["pstat"], stype))
            _size_ok(ov)
            _shape(ov, "overlay", st)
            ev = _evaluate(c, st, {"id": None, "mode": "overlay", "content": ov}, True, ov)
            if ev["counts"]["error"]:
                raise ApiError(422, ev["issues"], "twin_invalid")
            out = _draft_write(c, request, st, body.draft_rev, "overlay", ov, "twin_layout.convert",
                               {"source": src, "hidden": len((ov.get("assets") or {}).get("hide") or [])})
            issues = changed + ev["issues"]
            return {"saved": True, "mode": "overlay", "draft_rev": out["draft_rev"], "issues": issues, "counts": {k: sum(i["level"] == k for i in issues) for k in ("error", "warn", "info")}}


def _new_version(c, request, st: dict, mode: str, content: dict, note: str, rollback_of: int | None) -> int:
    seq = c.execute("SELECT coalesce(max(seq), 0) + 1 FROM twin_layout_version WHERE station_id = %s", (st["id"],)).fetchone()[0]
    return c.execute("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content, rollback_of, note, created_by) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                     (st["tenant_id"], st["id"], seq, mode, Jsonb(content), rollback_of, note[:200], request.state.user["id"])).fetchone()[0]


@router.post("/api/admin/projects/{station_id}/twin/publish", status_code=201, tags=[T.TWIN_ADMIN], response_model=PublishOut,
             summary="发布孪生图草稿",
             responses=_errs((409, "没有草稿（state_changed）或 draft_rev 不一致（draft_conflict）"),
                             (422, "引用了不在本站的设备 / 测点、编译有 error、整份画不出来（twin_invalid，逐项）")), openapi_extra=_doc(True))
def twin_publish(station_id: Sid, body: PublishBody, request: Request):
    """服务端重新合并 + 校验（不信前端的校验结果）→ 写一个新版本 → 设为当前发布、清空草稿 → 审计 twin_layout.publish，一个事务；
    提交后清本进程的布局缓存，看板立即显示新版本。备注不填用自动生成的改动摘要。提醒 / 提示可以带着发布。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, sc = _station(c, request, True, lock=True)
            row = _row(c, st, lock=True)
            if row["draft"] is None:
                raise ApiError(409, "没有草稿可发布", "state_changed")
            _conflict(row, body.draft_rev)
            ev = _evaluate(c, st, {"id": None, "mode": row["draft_mode"], "content": row["draft"]}, True, row["draft"])
            if ev["counts"]["error"]:
                raise ApiError(422, ev["issues"], "twin_invalid")
            old, old_mode = _published_content(c, st, row["published_id"])
            _n, summary = _diff(old, old_mode, row["draft"], row["draft_mode"], ev["base2d"])
            vid = _new_version(c, request, st, row["draft_mode"], row["draft"], body.note or summary, None)
            rev = c.execute("UPDATE twin_layout SET published_id = %s, draft = NULL, draft_mode = NULL, draft_base_id = NULL, "
                            "draft_rev = draft_rev + 1, draft_by = %s, draft_at = now() WHERE station_id = %s RETURNING draft_rev",
                            (vid, request.state.user["id"], st["id"])).fetchone()[0]
            v = _vout(_version(c, st, vid=vid), vid)
            audit(c, request, "twin_layout.publish", "station", st["id"],
                  {"version_id": vid, "seq": v["seq"], "mode": row["draft_mode"], "note": body.note, "summary": summary,
                   "warn": ev["counts"]["warn"]}, station_id=st["id"])
    _drop_cache(st["id"])   # 连接已还回连接池（事务已提交）再清
    return {**v, "summary": summary, "draft_rev": rev, "issues": ev["issues"]}


@router.post("/api/admin/projects/{station_id}/twin/rollback", status_code=201, tags=[T.TWIN_ADMIN], response_model=PublishOut,
             summary="回滚孪生图",
             responses=_errs((400, "confirm 不是站码（confirm_required）"), (404, "项目或版本不存在"), (409, "已经是当前显示的版本（state_changed）")),
             openapi_extra=_doc(True))
def twin_rollback(station_id: Sid, body: RollbackBody, request: Request):
    """用第 seq 版的内容发一个新版本（rollback_of 指向它）并设为当前发布；中间的版本都还在，草稿不受影响。
    不重新校验（那一版发布时校验过；之后设备变了由看板逐项降级）。撤回后回滚到最近一版 = 重新发布。审计 twin_layout.rollback。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            if body.confirm != st["code"]:
                raise ApiError(400, "confirm 要填项目的站码", "confirm_required")
            row = _row(c, st, lock=True)
            src = _version(c, st, seq=body.seq)
            if not src:
                raise ApiError(404, "版本不存在", "not_found")
            if src[0] == row["published_id"]:
                raise ApiError(409, f"第 {body.seq} 版就是当前显示的版本", "state_changed")
            vid = _new_version(c, request, st, src[2], src[7], body.note or f"回滚到第 {body.seq} 版", src[0])
            c.execute("UPDATE twin_layout SET published_id = %s WHERE station_id = %s", (vid, st["id"]))
            v = _vout(_version(c, st, vid=vid), vid)
            audit(c, request, "twin_layout.rollback", "station", st["id"],
                  {"version_id": vid, "seq": v["seq"], "rollback_of": src[0], "rollback_of_seq": body.seq, "from_id": row["published_id"]},
                  station_id=st["id"])
    _drop_cache(st["id"])   # 连接已还回连接池（事务已提交）再清
    return {**v, "summary": f"回滚到第 {body.seq} 版", "draft_rev": row["draft_rev"], "issues": []}


@router.post("/api/admin/projects/{station_id}/twin/withdraw", tags=[T.TWIN_ADMIN], response_model=WithdrawOut, summary="撤回孪生图发布",
             responses=_errs((400, "confirm 不是站码（confirm_required）"), (409, "没有已发布的版本（state_changed）")), openapi_extra=_doc(True))
def twin_withdraw(station_id: Sid, body: WithdrawBody, request: Request):
    """published_id 置空：看板回到仓库文件 / 主机文件 / 自动图（计划 §4.4）。版本记录都保留，之后可以回滚到任何一版重新发布。
    审计 twin_layout.withdraw。"""
    with A.pool.connection() as c:
        with c.transaction():
            st, _ = _station(c, request, True, lock=True)
            if body.confirm != st["code"]:
                raise ApiError(400, "confirm 要填项目的站码", "confirm_required")
            row = _row(c, st, lock=True)
            if row["published_id"] is None:
                raise ApiError(409, "没有已发布的版本", "state_changed")
            seq = _version(c, st, vid=row["published_id"])[1]
            c.execute("UPDATE twin_layout SET published_id = NULL WHERE station_id = %s", (st["id"],))
            audit(c, request, "twin_layout.withdraw", "station", st["id"], {"version_id": row["published_id"], "seq": seq}, station_id=st["id"])
        src = _evaluate(c, st, None, False)["meta"]["source"]   # 提交之后算：撤回后看板会用哪份
    _drop_cache(st["id"])   # 连接已还回连接池（事务已提交）再清
    return {"ok": True, "source": src}
