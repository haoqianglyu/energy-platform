"""型号库接口（设备与告警管理计划第 1 段，§2.1、§6.2 第一行）。能力表 ADMIN_CAPS["models"]：平台管理员写全部；
服务商管理员只读，且只看已启用的类别 / 品牌 / 型号和已发布的点表版本（配设备时要选）；客户侧四个角色 403。
开关 AGENT_MODELS（默认关）开时，服务商管理员也能建、改自己的私有型号（能力 models_own，归属判定在 _writer）；类别、品牌仍只给平台。

GET    /api/admin/models/categories              类别列表
POST   /api/admin/models/categories              新建类别
PATCH  /api/admin/models/categories/{code}       改类别；被型号引用（locked）后只能改名称 / 分组 / 排序 / 启停，改编码等 → 409
DELETE /api/admin/models/categories/{code}       删类别；locked → 409
GET    /api/admin/models/brands                  品牌列表
POST   /api/admin/models/brands                  新建品牌；名称 / 别名和已有品牌撞上 → 409（防「正泰 / CHINT」录成两条）
PATCH  /api/admin/models/brands/{id}             改品牌；locked 后不能改编码（可停用 / 启用）
DELETE /api/admin/models/brands/{id}             删品牌；locked → 409
GET    /api/admin/models[?category=&brand_id=&status=]   型号列表
GET    /api/admin/models/twin-templates          3D 图元模板清单（新建 / 编辑型号的下拉；twin_template 只收清单里的名字）
POST   /api/admin/models                         新建型号（草稿）
GET    /api/admin/models/{id}                    型号详情 + 点表用法（variant）+ 点表版本
POST   /api/admin/models/{id}/variants           新建点表用法（同一硬件的另一份点表）
PATCH  /api/admin/models/{id}/variants/{vid}     改用法名称 / 备注 / 停用
PATCH  /api/admin/models/{id}                    改型号；有已发布点表后不能改类别 / 品牌 / 型号字符串
POST   /api/admin/models/{id}/profiles           导入点表（JSON，指定 variant_id）→ 该用法的新草稿版本，返回校验结果
POST   /api/admin/models/profiles/{id}/publish   发布；校验不过 → 422 并列出问题；发布后内容不可改（库层触发器兜底）
POST   /api/admin/models/profiles/{id}/retire    停用一个已发布版本（已钉住它的设备不受影响）
POST   /api/admin/models/profile-plan            点表上传预演：逐行校验 + 按地址连续自动生成轮询块，只算不存（规划 3.9）
GET    /api/admin/models/{id}/specs              规格列表（P2-01b，开关 MODEL_SPEC，关时 404；下同）
POST   /api/admin/models/{id}/specs              新建规格
PATCH  /api/admin/models/{id}/specs/{sid}        改规格；默认规格（后缀空）跟随系列，只能改排序
POST   /api/admin/models/{id}/specs/batch        批量粘贴规格（≤ 200 行，全部成功才写入）
规格：现有型号当「系列」，规格是系列下的一个具体型号（后缀、完整型号、额定参数、默认用法）。每个系列有一条默认规格（后缀空），
新建型号 / 导入时自动建（开关关着也建），改系列的型号号 / 额定参数时同步过去。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import deque
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from pydantic_core import PydanticCustomError

from . import api as A
from . import authz, category_forms, device_spec, listing, model_review, model_vis, pollplan, profile_import, profile_lint, registry, twin_site
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError, db_msg

router = APIRouter()
FEATURE = "models"
OWN = "models_own"   # 服务商写自己的私有型号（P2-06b，开关 AGENT_MODELS）
RATE = "无单独限流（走全局会话鉴权）。"
CAT_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
BRAND_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False, own: bool = False) -> dict:
    """own = 开关 AGENT_MODELS 开时服务商也能写（只限自己的私有型号）。"""
    d = {**perm.admin(FEATURE, write), "x-rate-limit": RATE}
    return {**d, "x-own-models": OWN_NOTE} if own else d


OWN_NOTE = "开关 AGENT_MODELS（默认关）开时，服务商管理员也能调用，只限自己的私有型号、私有品牌（能力 models_own）；公共的、别家的、不存在的都是 403。"


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有「型号库」能力（客户侧四个角色）；写接口另要平台管理员"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


# ---------- 模型 ----------
class CategoryOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "code": "power_meter", "name": "电表", "group_name": "电气", "role": "acq", "legacy_kind": "meter", "sort": 50,
        "status": "active", "locked": True, "model_count": 3}]})
    code: str = _F("类别编码（沿用 device_types.DEVICE_TYPES 的键）")
    name: str = _F("中文名")
    group_name: str = _F("分组：冷站 / 空压站 / 电气 / 网关 / 传感器")
    role: str = _F("asset 被测设备 / acq 采集设备 / gateway 网关")
    legacy_kind: str = _F("映射到 device.kind 的旧值")
    sort: int = _F("排序")
    status: str = _F("active / disabled")
    locked: bool = _F("已被型号引用：只能改名称、分组、排序、启停")
    model_count: int = _F("引用它的型号数")
    form_kind: str | None = _F("表单族 meter / device / thermostat / sensor / gateway（开关 CATEGORY_FORMS 开时才有这个字段）", default=None)
    model_scope: str | None = _F("型号谁能建 platform / agent（开关开时才有）", default=None)
    spec_schema: list[dict] | None = _F("规格额定参数的表单定义（开关开时才有）", default=None)


class SpecOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = _F("存的值（首尾不能有空格：表单提交时会去掉）", min_length=1, max_length=40, pattern=r"^\S(?:.*\S)?$")
    label: str = _F("显示的文字", min_length=1, max_length=40)


class SpecField(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = _F("额定参数键名", pattern=r"^[a-z][a-z0-9_]{0,39}$")
    name: str = _F("显示名", min_length=1, max_length=40)
    unit: str = _F("单位", default="", max_length=20)
    required: bool = _F("是否必填", default=False)
    type: Literal["number", "text", "choice"] | None = _F(
        "取值类型：number 只收数，text 一律存字符串，choice 从 options 里选一个（存 value）；不带 = 数字样子的存数，其余存字符串", default=None)
    options: list[SpecOption] | None = _F("choice 的选项（1–20 个，value 不重复）；别的类型不收", default=None, max_length=20)

    @model_validator(mode="after")
    def _choice(self):
        if (self.type == "choice") != (self.options is not None):
            raise ValueError("type 是 choice 时要给 options，别的类型不收 options")
        if self.options is not None and (not self.options or len({o.value for o in self.options}) != len(self.options)):
            raise ValueError("options 至少一个，value 不能重复")
        return self


class CategoriesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": CategoryOut.model_config["json_schema_extra"]["examples"]}]})
    items: list[CategoryOut] = _F("类别，按排序（字典，不分页）")


class CategoryBodyV0(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"code": "air_dryer", "name": "冷干机", "group_name": "空压站", "role": "asset", "legacy_kind": "other", "sort": 15}]})
    code: str = _F("类别编码：小写字母开头，字母 / 数字 / 下划线，2–40 位", max_length=40)
    name: str = _F("中文名", min_length=1, max_length=40)
    group_name: str = _F("分组", default="", max_length=20)
    role: Literal["asset", "acq", "gateway"] = _F("角色")
    legacy_kind: Literal["compressor", "meter", "ai_module", "sensor", "other"] = _F("device.kind 旧值", default="other")
    sort: int = _F("排序", default=0, ge=0, le=100000)


class CategoryPatchV0(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "电能表", "sort": 55}]})
    code: str | None = _F("新编码（只有未锁定的类别能改）", default=None, max_length=40)
    name: str | None = _F("中文名", default=None, min_length=1, max_length=40)
    group_name: str | None = _F("分组", default=None, max_length=20)
    role: Literal["asset", "acq", "gateway"] | None = _F("角色（锁定后不能改）", default=None)
    legacy_kind: Literal["compressor", "meter", "ai_module", "sensor", "other"] | None = _F("device.kind 旧值（锁定后不能改）", default=None)
    sort: int | None = _F("排序", default=None, ge=0, le=100000)
    status: Literal["active", "disabled"] | None = _F("启用 / 停用（锁定后也能改）", default=None)


class CategoryBody(CategoryBodyV0):
    """开关 CATEGORY_FORMS 开时才收三列（P2-03b）。关时带了其中任何一个（显式 null 也算），整个请求体按 P2-03b 之前的模型
    （extra="forbid"）重新校验，422 的响应和以前逐字相同。表单族不能写成 thermostat（只由种子建）。"""
    form_kind: Literal["meter", "device", "sensor", "gateway"] | None = _F(
        "表单族（开关开时才收）；新建不填按角色取：gateway → gateway，其余 → device。网关角色和 gateway 表单族要对应", default=None)
    model_scope: Literal["platform", "agent"] | None = _F("型号谁能建（开关开时才收）", default=None)
    spec_schema: list[SpecField] | None = _F("规格额定参数的表单定义（开关开时才收）", default=None, max_length=50)

    @model_validator(mode="wrap")
    @classmethod
    def _off_gate(cls, data, handler):
        return category_forms.off_gate(cls.__mro__[1], data, handler)


class CategoryPatch(CategoryPatchV0):
    """开关 CATEGORY_FORMS 开时才收三列（P2-03b）。关时带了其中任何一个（显式 null 也算），整个请求体按 P2-03b 之前的模型
    （extra="forbid"）重新校验，422 的响应和以前逐字相同。表单族不能写成 thermostat（只由种子建）。"""
    form_kind: Literal["meter", "device", "sensor", "gateway"] | None = _F(
        "表单族（开关开时才收）；新建不填按角色取：gateway → gateway，其余 → device。网关角色和 gateway 表单族要对应", default=None)
    model_scope: Literal["platform", "agent"] | None = _F("型号谁能建（开关开时才收）", default=None)
    spec_schema: list[SpecField] | None = _F("规格额定参数的表单定义（开关开时才收）", default=None, max_length=50)

    @model_validator(mode="wrap")
    @classmethod
    def _off_gate(cls, data, handler):
        return category_forms.off_gate(cls.__mro__[1], data, handler)


class BrandOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 1, "code": "chint", "name": "正泰", "aliases": ["CHINT", "CHNT"], "status": "active", "locked": True, "model_count": 3}]})
    id: int = _F("品牌 id")
    code: str = _F("品牌编码")
    name: str = _F("名称")
    aliases: list[str] = _F("别名（查重用）")
    status: str = _F("active / disabled")
    locked: bool = _F("已被型号引用：不能改编码、不能删")
    model_count: int = _F("引用它的型号数")
    visibility: str | None = _F("public 公共 / private 服务商私有（开关 AGENT_MODELS 开时才有这几个字段，只在列表和详情里）", default=None)
    mine: bool | None = _F("是不是自己的私有品牌（能改）", default=None)
    owner_name: str | None = _F("私有品牌的归属服务商名（只给平台管理员；其他情况为 null）", default=None)
    owner_id: int | None = _F("私有品牌的归属服务商 id（公共的为 null）：私有型号只能挂公共的或同一归属的品牌", default=None)


class BrandsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": BrandOut.model_config["json_schema_extra"]["examples"]}]})
    items: list[BrandOut] = _F("品牌，按编码（字典，不分页）")


class BrandBodyV0(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"code": "delixi", "name": "德力西", "aliases": ["DELIXI"]}]})
    code: str = _F("品牌编码", max_length=40)
    name: str = _F("名称", min_length=1, max_length=40)
    aliases: list[str] = _F("别名", default_factory=list, max_length=20)


class BrandBody(BrandBodyV0):
    code: str | None = _F("品牌编码：小写字母开头，字母 / 数字 / 连字符 / 下划线，2–40 位。平台建必填；服务商建自己的品牌不填，由平台生成", default=None, max_length=40)

    @model_validator(mode="wrap")
    @classmethod
    def _off_gate(cls, data, handler):
        if not model_vis.agent_models() and isinstance(data, dict) and data.get("code") is None:   # 关时必填，422 同之前逐字相同
            BrandBodyV0.model_validate(data)
        return handler(data)


class BrandPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"aliases": ["CHINT", "CHNT", "正泰电器"]}]})
    code: str | None = _F("新编码（只有未锁定的品牌能改）", default=None, max_length=40)
    name: str | None = _F("名称", default=None, min_length=1, max_length=40)
    aliases: list[str] | None = _F("别名（整组替换）", default=None, max_length=20)
    status: Literal["active", "disabled"] | None = _F("启用 / 停用（锁定后也能改）", default=None)


class ModelOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 3, "category_code": "power_meter", "category_name": "电表", "brand_id": 1, "brand_name": "正泰",
        "model_no": "DDSU666", "name": "DDSU666.004 单相导轨电表", "rated": {}, "status": "active", "verify": "manual",
        "twin_template": None, "note": "", "latest_version": 1, "profile_count": 1}]})
    id: int = _F("型号 id")
    category_code: str = _F("类别编码")
    category_name: str = _F("类别名")
    brand_id: int = _F("品牌 id")
    brand_name: str = _F("品牌名")
    model_no: str = _F("厂家型号")
    name: str = _F("显示名")
    rated: dict = _F("额定参数")
    status: str = _F("draft 草稿 / active 启用 / retired 停产")
    verify: str = _F("核对方式：manual 按手册 / capture 抓包 / field 现场")
    twin_template: str | None = _F("3D 图元模板名（config/twin/templates.yaml），可空")
    note: str = _F("备注")
    latest_version: int | None = _F("最新已发布点表版本号；没有为空")
    profile_count: int = _F("点表版本数（服务商只计已发布的）")
    variant_count: int = _F("点表用法数（服务商只计启用的）")
    visibility: str | None = _F("public 公共 / private 服务商私有（开关 AGENT_MODELS 开时才有这几个字段，只在列表和详情里）", default=None)
    mine: bool | None = _F("是不是自己的私有型号（能改）", default=None)
    owner_name: str | None = _F("私有型号的归属服务商名（只给平台管理员；其他情况为 null）", default=None)
    owner_id: int | None = _F("私有型号的归属服务商 id（公共的为 null）", default=None)


class ModelCreatedOut(ModelOut):
    hint: str | None = _F("服务商建私有型号时（开关 AGENT_MODELS 开）：公共型号库里已有同号的就提醒一句，没有为 null；平台建时没有这个字段", default=None)


class ModelsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": ModelOut.model_config["json_schema_extra"]["examples"],
                                                              "page": 1, "page_size": 20, "total": 1, "facets": {"status": {"active": 1}}}]})
    items: list[ModelOut] = _F("型号（本页）")
    page: int = _F("当前页码，从 1 开始")
    page_size: int = _F("每页条数")
    total: int = _F("筛选后的总数（精确；翻到超出末尾时照样是真实总数）")
    facets: dict[str, dict[str, int]] | None = _F("按 facets 参数返回的各维度计数", default=None)


class ProfileOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 9, "model_id": 3, "variant_id": 4, "variant_code": "default", "version": 1, "transport": "modbus",
        "content": {"polls": [], "points": []}, "content_hash": "9f2c…", "status": "published", "note": "",
        "created_at": "2026-11-16T10:00:00+08:00", "published_at": "2026-11-16T10:00:00+08:00", "errors": []}]})
    id: int = _F("点表版本 id")
    model_id: int = _F("型号 id")
    variant_id: int = _F("点表用法 id")
    variant_code: str = _F("点表用法编码")
    version: int = _F("版本号（每个用法从 1 递增）")
    transport: str = _F("点表协议：modbus / lorawan / miot（RTU / TCP 是总线的事）")
    content: dict = _F("点表内容（pointmap.yaml 模板结构，另可带 range / params / alarms）")
    content_hash: str = _F("内容哈希（sha256）")
    status: str = _F("draft / published / retired")
    note: str = _F("备注")
    created_at: str = _F("创建时间")
    published_at: str | None = _F("发布时间")
    errors: list[str] = _F("当前内容的校验问题（空 = 可发布）")


class VariantOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 4, "model_id": 3, "code": "plant_lite", "name": "冷站精简点表", "note": "", "source_template": "dtsu666_plant",
        "status": "active"}]})
    id: int = _F("点表用法 id")
    model_id: int = _F("型号 id")
    code: str = _F("用法编码（型号内唯一；只有一种用法的型号是 default）")
    name: str = _F("显示名")
    note: str = _F("备注")
    source_template: str | None = _F("来自 pointmap.yaml 的模板名（YAML 管理）；手工建的为空")
    status: str = _F("active / retired")


class LintItemOut(BaseModel):
    rule: str = _F("规则：validate / required_key / range_missing / manual_missing / manual_version（docs/model-profile-spec.md）")
    level: Literal["error", "warn"] = _F("error 不合规范 / warn 提醒")
    where: str = _F("位置：content（整份）/ points / points[i] / manual")
    msg: str = _F("说明")


class ProfileLintOut(ProfileOut):
    lint: list[LintItemOut] | None = _F("《型号与点表规范》检查结果；只在开关 PROFILE_LINT=1 时有这个字段", default=None)
    source: str | None = _F("来源：manual 手写 / file 模板上传 / ai_import AI 导入；下面三项只在开关 PROFILE_AI_IMPORT=1 时有", default=None)
    verified_at: str | None = _F("第一次在真网关上试读通过的时间（只说明现场读通了，不代表倍率、字节序核对过）；空 = 未实测", default=None)
    ai_mark: str | None = _F("AI 导入且还没实测时为「AI 整理，未实测」，否则为空（摘了也不代表数值核对过，见 verified_at）", default=None)


class VariantDetailOut(VariantOut):
    profiles: list[ProfileLintOut] = _F("该用法的点表版本，新的在前（服务商只看已发布的）")


class ModelDetailOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "model": ModelOut.model_config["json_schema_extra"]["examples"][0],
        "variants": [{**VariantOut.model_config["json_schema_extra"]["examples"][0],
                      "profiles": ProfileOut.model_config["json_schema_extra"]["examples"]}],
        "profiles": ProfileOut.model_config["json_schema_extra"]["examples"]}]})
    model: ModelOut = _F("型号")
    variants: list[VariantDetailOut] = _F("点表用法及其版本（服务商只看启用且有已发布版本的）")
    profiles: list[ProfileLintOut] = _F("全部点表版本（扁平），新的在前（服务商只看已发布的）")
    specs: list[SpecOut] | None = _F("规格（开关 MODEL_SPEC 开时才有这个字段；服务商只看启用的）", default=None)
    ai_mark: str | None = _F("型号的标记：有可见的点表版本是 AI 导入且还没实测时为「AI 整理，未实测」，否则为空；只在开关 PROFILE_AI_IMPORT=1 时有",
                             default=None)


class SpecOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 21, "model_id": 3, "suffix": "-H", "model_no": "DTSU666-H", "rated": {"ct_ratio": 100}, "variant_id": None,
        "status": "active", "sort": 0, "is_default": False}]})
    id: int = _F("规格 id")
    model_id: int = _F("系列（型号）id")
    suffix: str = _F("规格后缀；空 = 默认规格")
    model_no: str = _F("完整型号（同品牌唯一，也不和别的系列的型号号重复）")
    rated: dict = _F("额定参数（配入时抄到设备的 rated）")
    variant_id: int | None = _F("默认点表用法；空 = 取系列最新发布的点表")
    status: str = _F("active 启用 / retired 停用（停用后不能再配入）")
    sort: int = _F("排序")
    is_default: bool = _F("是否默认规格（后缀空，跟随系列，只能改排序）")


class SpecsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": SpecOut.model_config["json_schema_extra"]["examples"]}]})
    items: list[SpecOut] = _F("规格：默认规格在前，其余按排序、id（服务商只看启用的）")


class SpecBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"suffix": "-H", "rated": {"ct_ratio": 100}}]})
    suffix: str = _F("规格后缀（非空；同一系列下忽略大小写、空白、- 和 _ 后唯一）", min_length=1, max_length=40)
    model_no: str | None = _F("完整型号；不填 = 系列型号号 + 后缀", default=None, min_length=1, max_length=80)
    rated: dict = _F("额定参数", default_factory=dict)
    variant_id: int | None = _F("默认点表用法（须属于该系列且启用）", default=None)
    sort: int = _F("排序", default=0, ge=0, le=100000)


class SpecPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rated": {"ct_ratio": 200}}]})
    suffix: str | None = _F("规格后缀", default=None, min_length=1, max_length=40)
    model_no: str | None = _F("完整型号", default=None, min_length=1, max_length=80)
    rated: dict | None = _F("额定参数（整体替换）", default=None)
    variant_id: int | None = _F("默认点表用法；null = 取系列最新发布的", default=None)
    status: Literal["active", "retired"] | None = _F("启用 / 停用", default=None)
    sort: int | None = _F("排序", default=None, ge=0, le=100000)


class SpecBatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"items": [
        {"suffix": "-H", "rated": {"ct_ratio": 100}}, {"suffix": "-M", "model_no": "DTSU666-M", "rated": {"ct_ratio": 200}}]}]})
    items: list[SpecBody] = _F("规格行（1–200 行）；有一行不对整批不写，响应 detail 逐行列出问题", min_length=1, max_length=200)


class VariantBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"code": "plant_lite", "name": "冷站精简点表"}]})
    code: str = _F("用法编码：小写字母开头，字母 / 数字 / 下划线，1–40 位", max_length=40)
    name: str = _F("显示名", default="", max_length=60)
    note: str = _F("备注", default="", max_length=500)


class VariantPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "冷站精简点表（12 点）"}]})
    name: str | None = _F("显示名", default=None, max_length=60)
    note: str | None = _F("备注", default=None, max_length=500)
    status: Literal["active", "retired"] | None = _F("启用 / 停用（停用后不能再建草稿，已发布版本不受影响）", default=None)


class ModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"category_code": "power_meter", "brand_id": 1, "model_no": "DTSU666-H", "name": "DTSU666-H 三相导轨电表"}]})
    category_code: str = _F("类别编码（须启用）", max_length=40)
    brand_id: int = _F("品牌 id（须启用）")
    model_no: str = _F("厂家型号", min_length=1, max_length=80)
    name: str = _F("显示名", default="", max_length=80)
    rated: dict = _F("额定参数", default_factory=dict)
    verify: Literal["manual", "capture", "field"] = _F("核对方式", default="manual")
    twin_template: str | None = _F("3D 图元模板名", default=None, max_length=60)
    note: str = _F("备注", default="", max_length=500)


class ModelPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"status": "active"}]})
    category_code: str | None = _F("类别（有已发布点表后不能改）", default=None, max_length=40)
    brand_id: int | None = _F("品牌（有已发布点表后不能改）", default=None)
    model_no: str | None = _F("厂家型号（有已发布点表后不能改）", default=None, min_length=1, max_length=80)
    name: str | None = _F("显示名", default=None, max_length=80)
    rated: dict | None = _F("额定参数", default=None)
    status: Literal["draft", "active", "retired"] | None = _F("状态", default=None)
    verify: Literal["manual", "capture", "field"] | None = _F("核对方式", default=None)
    twin_template: str | None = _F("3D 图元模板名", default=None, max_length=60)
    note: str | None = _F("备注", default=None, max_length=500)


class TwinTemplateOut(BaseModel):
    name: str = _F("模板名（存进 device_model.twin_template）")
    label: str = _F("中文名")
    type: str = _F("孪生语义类型（part = 只在 3D 里出现的部件）")


class TwinTemplatesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [
        {"name": "panel.distribution", "label": "配电箱（含导轨电表）", "type": "panel"}]}]})
    items: list[TwinTemplateOut] = _F("模板，按 templates.yaml 里的顺序")


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "content": {"polls": [{"fc": 3, "start": 0, "count": 2, "interval_s": 5}],
                    "points": [{"key": "flow_m3h", "addr": 0, "type": "float32", "unit": "m³/h", "range": [0, 500]}]},
        "note": "按手册 V2.1", "variant_id": 4}]})
    variant_id: int = _F("点表用法 id（须属于该型号且启用）")
    content: dict = _F("点表内容（JSON）")
    note: str = _F("备注", default="", max_length=500)


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": True}]})
    confirm: StrictBool = _F("必须为 true：发布 / 停用不可撤销")


class DeletedOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"deleted": "air_dryer"}]})
    deleted: str = _F("被删对象的编码")


# ---------- 读 ----------
def _with_owner(c, sc, table: str, items: list[dict]) -> list[dict]:
    """开关 AGENT_MODELS 开时给型号 / 品牌带上归属（页面分「公共」「我的」）；关时不带，响应和之前一样。归属服务商名只给平台。"""
    if model_vis.agent_models() and items:
        private = "o.visibility = 'private'" if table == "device_model" else "o.owner_agent_id IS NOT NULL"
        own = model_vis.args(sc)["vis_mine"]
        got = {r[0]: r[1:] for r in c.execute(f"SELECT o.id, {private}, o.owner_agent_id, a.name FROM {table} o LEFT JOIN agent a ON a.id = o.owner_agent_id "
                                              "WHERE o.id = ANY(%s)", ([x["id"] for x in items],))}
        items = [x for x in items if x["id"] in got]   # 两次查询之间刚被删掉的，不列
        for x in items:
            priv, oid, name = got[x["id"]]
            x.update(visibility="private" if priv else "public", mine=priv and oid in own, owner_name=name if priv and _full(sc) else None,
                     owner_id=oid if priv and (oid in own or _full(sc)) else None)
    return items


def _scope(c, request, write=False) -> authz.AdminScope:
    return authz.principal(c, request).require_admin_scope(FEATURE, write)


def _full(sc) -> bool:
    return sc.kind == "platform"


def _storable(body: BaseModel):
    """写库前统一查：空字符、半个 emoji（孤立代理项）、NaN / Infinity，jsonb 和 text 都不收，放过去就是 500。"""
    try:
        s = json.dumps(body.model_dump(), ensure_ascii=False, allow_nan=False)
        s.encode()
    except ValueError:   # UnicodeEncodeError 也是 ValueError
        raise ApiError(422, "内容里有存不了的值（NaN、无穷大或残缺的字符），请改掉再提交", "validation_failed") from None
    if "\\u0000" in s.replace("\\\\", ""):   # 先去掉转义的反斜杠：正文里写着 \\u0000 这几个字的不算
        raise ApiError(422, "内容里有空字符（\\u0000），请去掉再提交", "validation_failed")


def _writer(c, request, model_id: int | None = None, profile_id: int | None = None,
            brand_id: int | None = None, body: BaseModel | None = None, submitting: bool = False) -> tuple[authz.Principal, authz.AdminScope]:
    """写型号库：平台管理员照旧。开关 AGENT_MODELS 开时服务商也能写，给了型号 / 点表版本 / 品牌的，必须是自己私有的，
    公共的、别家的、不存在的都 403（看不出区别）。类别不走这里，仍只给平台。
    服务商已提交审核的型号 409，要先撤回（P2-09a，开关 MODEL_REVIEW）；submitting = 提交 / 撤回本身，不查这条。"""
    P = authz.principal(c, request)
    own = model_vis.agent_models() and not P.admin_scope(FEATURE, True)
    sc = P.require_admin_scope(OWN if own else FEATURE, True)
    if own and profile_id is not None:
        r = c.execute("SELECT model_id FROM model_profile WHERE id = %s", (profile_id,)).fetchone()
        model_id = r[0] if r else 0
    if own and model_id is not None and not model_vis.is_mine(c, sc, model_id):
        raise ApiError(403, "只能改自己的私有型号", "out_of_scope")
    if own and model_id is not None and not submitting:
        model_review.check_frozen(c, model_id)
        request.state.model_own_write = sc.agent_ids   # _audit 在写事务里再查一次
    if own and brand_id is not None and not c.execute(f"SELECT 1 FROM device_brand b WHERE b.id = %(id)s AND {model_vis.mine_brand_sql()}",
                                              {"id": brand_id, **model_vis.args(sc)}).fetchone():
        raise ApiError(403, "只能改自己的私有品牌", "out_of_scope")
    if own and brand_id is not None:
        model_review.check_brand_frozen(c, brand_id)
        request.state.model_own_write = sc.agent_ids
    if body is not None:   # 先鉴权再看内容
        _storable(body)
    return P, sc


def _audit(c, request, action: str, target_type: str, target_id, model_id: int, detail: dict):
    """型号库的写审计。私有型号的记在归属服务商名下：它看得到（包括平台改的），别家看不到。不传的话按操作人的服务商放行，
    管多家的账号改 B 家的会漏给 A 家（P2-06b 评审）。公共型号的只给平台看，平台账号兼着服务商授权也不落到那家的日志里。
    每个写型号的事务都会走到这里，所以服务商的写也在这里拦「同时正在提交审核」（P2-09a）、「刚通过、已经转成公共的」（P2-09b）：抛错，整个事务回滚。"""
    own = getattr(request.state, "model_own_write", None)
    if own is not None:
        model_review.check_frozen(c, model_id, lock=True)
    else:
        model_review.write_lock(c, model_id)
    r = c.execute("SELECT owner_agent_id FROM device_model WHERE id = %s AND visibility = 'private'", (model_id,)).fetchone()
    if own is not None and (r is None or r[0] not in own):
        raise ApiError(403, "只能改自己的私有型号", "out_of_scope")
    audit(c, request, action, target_type, target_id, detail, agent_id=r[0] if r else None, platform_only=r is None)


def _new_owner(sc) -> int | None:
    """新建的型号、品牌归谁：平台建的是公共的；服务商建的归自己。"""
    if _full(sc):
        return None
    if len(sc.agent_ids) != 1:
        raise ApiError(409, "这个账号管着多家服务商，判断不了归哪一家，请用只管一家的账号", "conflict")
    return next(iter(sc.agent_ids))


def _refs_allowed(c, owner: int | None, category_code: str | None, brand_id: int | None):
    """owner = 型号的归属。服务商的型号只能建在 model_scope = agent 的类别下；私有品牌只能给同一归属的型号用。"""
    if owner is not None and category_code is not None and not c.execute(
            "SELECT 1 FROM device_category WHERE code = %s AND model_scope = 'agent'", (category_code,)).fetchone():
        raise ApiError(403, f"类别 {category_code} 的型号只能由平台建", "forbidden")
    if brand_id is not None and c.execute("SELECT 1 FROM device_brand WHERE id = %s AND owner_agent_id IS NOT NULL "
                                          "AND owner_agent_id IS DISTINCT FROM %s", (brand_id, owner)).fetchone():
        raise ApiError(403, "没有权限使用这个品牌", "out_of_scope")


def _iso(v):
    return v.isoformat(timespec="seconds") if v else None


_NO_OWN = {"vis_own": [], "vis_mine": []}   # 按平台口径查（full = True）时的占位
_CAT_SEL = ("SELECT c.code, c.name, c.group_name, c.role, c.legacy_kind, c.sort, c.status, c.locked, "
            "(SELECT count(*) FROM device_model m JOIN device_brand b ON b.id = m.brand_id WHERE m.category_code = c.code "
            "AND (%(full)s OR " + model_vis.mine_sql() + " OR (m.status = 'active' AND b.status = 'active' AND " + model_vis.model_sql() + ")))")   # 服务商只数看得见的（关口 E Codex 建议；P2-06a 加归属）
CAT_SQL = _CAT_SEL + " FROM device_category c"
_CAT_NEW = ("form_kind", "model_scope", "spec_schema")
CAT_FORMS_SQL = _CAT_SEL + ", c.form_kind, c.model_scope, c.spec_schema FROM device_category c"   # 开关开时带出三列（P2-03b）
BRAND_SQL = ("SELECT b.id, b.code, b.name, b.aliases, b.status, b.locked, "
             "(SELECT count(*) FROM device_model m JOIN device_category c ON c.code = m.category_code WHERE m.brand_id = b.id "
             "AND (%(full)s OR " + model_vis.mine_sql() + " OR (m.status = 'active' AND c.status = 'active' AND " + model_vis.model_sql() + "))) FROM device_brand b")
_ALL = "%(full)s OR " + model_vis.mine_sql()   # 平台看全部；服务商对自己的私有型号也看全部（草稿、停用、没发布的）
MODEL_SQL = ("SELECT m.id, m.category_code, c.name, m.brand_id, b.name, m.model_no, m.name, m.rated, m.status, m.verify, "
             "m.twin_template, m.note, (SELECT max(p.version) FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
             "WHERE p.model_id = m.id AND p.status = 'published' AND (" + _ALL + " OR v.status = 'active')), "
             # 服务商的计数和详情同一可见条件：启用的用法下已发布的版本；有已发布版本的启用用法（关口 E Codex 建议）
             "(SELECT count(*) FROM model_profile p JOIN model_variant v ON v.id = p.variant_id WHERE p.model_id = m.id "
             "AND (" + _ALL + " OR (p.status = 'published' AND v.status = 'active'))), "
             "(SELECT count(*) FROM model_variant v WHERE v.model_id = m.id AND (" + _ALL + " OR (v.status = 'active' AND EXISTS "
             "(SELECT 1 FROM model_profile p WHERE p.variant_id = v.id AND p.status = 'published')))) "
             "FROM device_model m JOIN device_category c ON c.code = m.category_code JOIN device_brand b ON b.id = m.brand_id")
PROFILE_SQL = ("SELECT p.id, p.model_id, p.version, p.transport, p.content, p.content_hash, p.status, p.note, p.created_at, "
               "p.published_at, p.variant_id, v.code FROM model_profile p JOIN model_variant v ON v.id = p.variant_id")
VARIANT_SQL = "SELECT id, model_id, code, name, note, source_template, status FROM model_variant"
_VARIANT_COLS = ("id", "model_id", "code", "name", "note", "source_template", "status")
VARIANT_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_CAT_COLS = ("code", "name", "group_name", "role", "legacy_kind", "sort", "status", "locked", "model_count")
_BRAND_COLS = ("id", "code", "name", "aliases", "status", "locked", "model_count")
_MODEL_COLS = ("id", "category_code", "category_name", "brand_id", "brand_name", "model_no", "name", "rated", "status",
               "verify", "twin_template", "note", "latest_version", "profile_count", "variant_count")


def _profile(r) -> dict:
    d = dict(zip(("id", "model_id", "version", "transport", "content", "content_hash", "status", "note"), r[:8]))
    d.update(created_at=_iso(r[8]), published_at=_iso(r[9]), variant_id=r[10], variant_code=r[11],
             errors=registry.validate_profile(r[4]))
    return d


def _cat_sql() -> tuple[str, tuple]:
    """开关关时 SQL 和响应都与 P2-03b 之前一字不差；开时多带三列。"""
    return (CAT_FORMS_SQL, _CAT_COLS + _CAT_NEW) if category_forms.enabled() else (CAT_SQL, _CAT_COLS)


def _category(c, code: str) -> dict:
    sql, cols = _cat_sql()
    r = c.execute(sql + " WHERE c.code = %(code)s", {"code": code, "full": True, **_NO_OWN}).fetchone()
    if not r:
        raise ApiError(404, "category not found", "not_found")
    return dict(zip(cols, r))


def _form_kind(c, code: str | None) -> str | None:
    r = c.execute("SELECT form_kind FROM device_category WHERE code = %s", (code,)).fetchone() if code is not None else None
    return r[0] if r else None


def _forms_gate(body: CategoryBody | CategoryPatch) -> dict:
    """新三列（开关开时）：返回给了且非 null 的那几个（spec_schema 转成普通列表）。开关关时带了新字段在请求体校验时就按
    P2-03b 之前的模型报 422（category_forms.off_gate），到不了这里。"""
    v = {k: getattr(body, k) for k in sorted(body.model_fields_set & set(_CAT_NEW)) if getattr(body, k) is not None}
    if "spec_schema" in v:
        v["spec_schema"] = [f.model_dump(exclude_none=True) for f in body.spec_schema]   # 没给 type 的不写 null
    return v


def _audit_v(v: dict) -> dict:
    """开关关时审计 detail 不带 form_kind（和合并前一致；库里照旧按角色写）。"""
    return v if category_forms.enabled() else {k: x for k, x in v.items() if k != "form_kind"}


def _forms_check(role: str, form_kind: str):
    if (role == "gateway") != (form_kind == "gateway"):
        raise ApiError(400, "网关角色的类别表单族要是 gateway，其余角色不能是 gateway", "bad_request")


def _brand(c, bid: int) -> dict:
    r = c.execute(BRAND_SQL + " WHERE b.id = %(id)s", {"id": bid, "full": True, **_NO_OWN}).fetchone()
    if not r:
        raise ApiError(404, "brand not found", "not_found")
    return dict(zip(_BRAND_COLS, r))


_ACTIVE = "(m.status = 'active' AND c.status = 'active' AND b.status = 'active')"


def _model(c, mid: int, full: bool = True, sc=None) -> dict:
    """sc 给了时先按可见范围查：别家的私有型号、不存在、服务商看不见的（草稿 / 停用）都 403，看起来一样（P2-06a，同 missing_status）。"""
    if sc is not None:
        model_vis.require_model(c, sc, mid)
    r = c.execute(MODEL_SQL + " WHERE m.id = %(id)s" + ("" if full else f" AND ({model_vis.mine_sql()} OR {_ACTIVE})"),   # 和列表同一可见条件
                  {"id": mid, "full": full, **(_NO_OWN if sc is None else model_vis.args(sc))}).fetchone()
    if not r:
        raise ApiError(404, "model not found", "not_found") if sc is None or _full(sc) else ApiError(403, "没有权限使用这个型号", "out_of_scope")
    return dict(zip(_MODEL_COLS, r))


def _hide_locked(sc, items: list[dict]) -> list[dict]:
    """服务商（开关 AGENT_MODELS 开时）：自己看不到有型号在用、库里却锁着，等于说别家有；按看得见的算。"""
    if model_vis.agent_models() and not _full(sc):
        for x in items:
            x["locked"] = x["locked"] and (x["model_count"] > 0 or x.get("mine", False))   # 自己的品牌只会被自己的型号锁住，照实给
    return items


@router.get("/api/admin/models/categories", tags=[T.MODELS], response_model=CategoriesOut, summary="类别列表",
            responses=_errs(), openapi_extra=_doc(), response_model_exclude_unset=True)
def categories_list(request: Request):
    """型号库的类别码表，按排序。平台管理员看全部；服务商管理员只看已启用的。开关 CATEGORY_FORMS 开时每项多 form_kind、model_scope、spec_schema。"""
    sql, cols = _cat_sql()
    with A.pool.connection() as c:
        sc = _scope(c, request)
        rows = c.execute(sql + ("" if _full(sc) else " WHERE c.status = 'active'") + " ORDER BY c.sort, c.code",
                         {"full": _full(sc), **model_vis.args(sc)}).fetchall()
    return {"items": _hide_locked(sc, [dict(zip(cols, r)) for r in rows])}


@router.get("/api/admin/models/brands", tags=[T.MODELS], response_model=BrandsOut, summary="品牌列表",
            response_model_exclude_unset=True, responses=_errs(), openapi_extra=_doc())
def brands_list(request: Request):
    """型号库的品牌码表，带别名。平台管理员看全部；服务商管理员只看已启用的公共品牌和自己的私有品牌
    （开关 AGENT_MODELS 开时停用的也看得到；每项另带 visibility、mine、owner_name、owner_id）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        rows = c.execute(BRAND_SQL + ("" if _full(sc) else f" WHERE {model_vis.mine_brand_sql()} OR b.status = 'active' AND {model_vis.brand_sql()}") + " ORDER BY b.code",
                         {"full": _full(sc), **model_vis.args(sc)}).fetchall()
        return {"items": _hide_locked(sc, _with_owner(c, sc, "device_brand", [dict(zip(_BRAND_COLS, r)) for r in rows]))}


def twin_templates() -> list[dict]:
    """3D 图元模板清单（config/twin/templates.yaml），按文件顺序。"""
    return [{"name": k, "label": t.get("label") or k, "type": t.get("type") or ""}
            for k, t in twin_site.load_templates().items()]


def _check_twin_template(name: str | None):
    """非空时必须在模板清单里。PATCH 只对本次真正改动的值调用（库里已有的清单外旧值不改就不报错）。"""
    if name and name not in {t["name"] for t in twin_templates()}:
        raise ApiError(400, f"3D 图元模板 {name} 不在模板清单里，请从下拉中选择", "bad_request")


# 放在 /api/admin/models/{model_id} 之前注册，否则会被当成型号 id
@router.get("/api/admin/models/twin-templates", tags=[T.MODELS], response_model=TwinTemplatesOut, summary="3D 图元模板清单",
            responses=_errs(), openapi_extra=_doc(True, own=True))
def twin_templates_list(request: Request):
    """型号可关联的 3D 图元模板（config/twin/templates.yaml），按文件顺序，只给名字 / 中文名 / 类型。
    只有新建 / 编辑型号用得到，按最小权限要型号库写：平台管理员；开关 AGENT_MODELS 开时服务商管理员也能看，关时 403。"""
    with A.pool.connection() as c:
        _writer(c, request)
    return {"items": twin_templates()}


MODEL_FROM = ("device_model m JOIN device_category c ON c.code = m.category_code JOIN device_brand b ON b.id = m.brand_id")
MODEL_SORTS: listing.Sorts = {
    "default": (listing.SortKey("c.sort"), listing.SortKey("b.code", kind="str"), listing.SortKey("m.model_no", kind="str"),
                listing.SortKey("m.id")),
    "model_no": (listing.SortKey("m.model_no", kind="str"), listing.SortKey("m.id")),
    "-id": (listing.SortKey("m.id", True),),
}
MODEL_FACETS = ("category", "brand", "status")


@router.get("/api/admin/models", tags=[T.MODELS], response_model=ModelsOut, summary="型号列表", response_model_exclude_unset=True,
            responses=_errs((400, "筛选、排序或 facets 取值不对")), openapi_extra=_doc())
def models_list(request: Request, category: str | None = Query(None, description="按类别编码筛选，逗号分隔多值"),
                brand_id: str | None = Query(None, description="按品牌 id 筛选，逗号分隔多值"),
                status: str | None = Query(None, description="按状态筛选：draft / active / retired，逗号分隔多值（服务商只看得到启用的，筛 retired 时另有名下还有闲置硬件的停产型号；开关 AGENT_MODELS 开时自己的私有型号各状态都有）"),
                visibility: str | None = Query(None, description="public 公共 / private 私有（服务商只有自己的）；开关 AGENT_MODELS 关时忽略"),
                q: str | None = Query(None, description="搜索型号、名称、品牌名（不分大小写的包含匹配）"),
                sort: str | None = Query(None, description="default（类别 → 品牌 → 型号，默认）/ model_no / -id（新建在前）"),
                facets: str | None = Query(None, description="逗号分隔：category,brand,status。每个维度不应用自己的筛选"),
                params: listing.PageParams = Depends(listing.page_params)):
    """型号列表，页码分页，默认按类别 → 品牌 → 型号排序。平台管理员看全部状态；服务商管理员只看已启用（active）且类别 / 品牌都启用的型号，
    范围是公共型号加自己的私有型号（类别、品牌列表的型号数同样只数这些）。"""
    cats_f = listing.parse_multi(category, "category")
    brands_f = listing.parse_multi(brand_id, "brand_id", cast=int)
    status_f = listing.parse_multi(status, "status", allowed=("draft", "active", "retired"))
    vis_f = listing.parse_multi(visibility, "visibility", allowed=("public", "private")) if model_vis.agent_models() else None
    sname = listing.parse_sort(sort, MODEL_SORTS, "default")
    wanted = listing.parse_facets(facets, MODEL_FACETS)
    q = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = _scope(c, request)
        for b in brands_f or ():   # 按别家的私有品牌筛 → 403，同设备库筛选
            model_vis.require_brand(c, sc, b)
        full = _full(sc)
        base, args = [], {"full": full, **model_vis.args(sc)}
        if not full:
            # 明确筛停产的：名下有这个型号的闲置硬件就列出来（「从闲置硬件选」要先选到型号才能装回去）
            idle = ("OR m.status = 'retired' AND EXISTS (SELECT 1 FROM device_asset a WHERE a.model_id = m.id AND a.status = 'allocated' "
                    "AND a.agent_id = ANY(CAST(%(vis_own)s AS bigint[])))" if "retired" in (status_f or ()) else "")
            base.append(f"({model_vis.mine_sql()} OR ({_ACTIVE} AND {model_vis.model_sql()}) {idle})")
        filt: dict[str, str | None] = {}
        for dim, col, v in (("category", "m.category_code", cats_f), ("brand", "m.brand_id", brands_f), ("status", "m.status", status_f), ("visibility", "m.visibility", vis_f)):
            if v is not None:
                args[f"f_{dim}"] = v
                filt[dim] = f"{col} = ANY(%(f_{dim})s)"
        sq = listing.search_condition(("m.model_no", "m.name", "b.name"), q, args)
        if sq:
            filt["q"] = sq
        res = listing.fetch_page(c, cols="m.id", from_sql=MODEL_FROM, conds=[*base, *filt.values()], args=args,
                                 keys=MODEL_SORTS[sname], params=params, row=lambda r: r[0])
        ids = res["items"]
        rows = {}
        if ids:
            rows = {r[0]: dict(zip(_MODEL_COLS, r)) for r in c.execute(MODEL_SQL + " WHERE m.id = ANY(%(ids)s)", {"ids": ids, "full": full, "vis_own": args["vis_own"], "vis_mine": args["vis_mine"]})}
        res["items"] = _with_owner(c, sc, "device_model", [rows[i] for i in ids if i in rows])
        res["facets"] = None   # 没要也带这个键（响应不丢没给值的字段，只丢归属那三个）
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql=MODEL_FROM, base=base, filters=filt,
                                                 dims={"category": "m.category_code", "brand": "m.brand_id", "status": "m.status"},
                                                 wanted=wanted, args=args)
    return res


# ---------- 类别（写） ----------
def _cat_check(c, code: str):
    if not CAT_RE.match(code):
        raise ApiError(400, "code: 小写字母开头，字母、数字、下划线，2–40 位", "bad_request")


@router.post("/api/admin/models/categories", status_code=201, tags=[T.MODELS], response_model=CategoryOut,
             summary="新建类别", responses=_errs((400, "编码格式不对；网关角色和表单族对不上"), (409, "编码已存在"), (422, "开关关时带了表单族等新字段")),
             openapi_extra=_doc(True), response_model_exclude_unset=True)
def category_create(body: CategoryBody, request: Request):
    """新建一个设备类别。新类别不在标准 key 字典的设备类型里时，点表照样按 KEYS 校验测点。记审计 model.category_create。
    表单族按角色写（网关角色 → gateway，其余 → device），开关关着也写，免得网关类别取到列默认值 device；开关开时可以显式给。"""
    with A.pool.connection() as c:
        _scope(c, request, True)
        _cat_check(c, body.code)
        forms = _forms_gate(body)
        v = {**body.model_dump(exclude=set(_CAT_NEW)), "form_kind": category_forms.default_form_kind(body.role), **forms}
        _forms_check(v["role"], v["form_kind"])
        cols = list(v)
        try:
            with c.transaction():
                c.execute(f"INSERT INTO device_category ({', '.join(cols)}) VALUES ({', '.join(f'%({k})s' for k in cols)})",
                          {**v, **({"spec_schema": Jsonb(v["spec_schema"])} if "spec_schema" in v else {})})
                audit(c, request, "model.category_create", "device_category", None, _audit_v(v))
        except pg_errors.UniqueViolation:
            raise ApiError(409, "category code already exists", "already_exists") from None
        return _category(c, body.code)


LOCKED_CAT_FIELDS = ("code", "role", "legacy_kind", "form_kind")   # 停用 / 启用不受锁定限制


@router.patch("/api/admin/models/categories/{code}", tags=[T.MODELS], response_model=CategoryOut, summary="修改类别",
              responses=_errs((400, "编码格式不对；网关角色和表单族对不上"), (404, "类别不存在"),
                              (409, "已被型号引用，不能改编码 / 角色 / 表单族；温控器类别不能改表单族；或新编码已存在"),
                              (422, "开关关时带了表单族等新字段")),
              openapi_extra=_doc(True), response_model_exclude_unset=True)
def category_update(code: Annotated[str, Path(description="类别编码")], body: CategoryPatch, request: Request):
    """改类别。被型号引用后（locked）只能改名称、分组、排序和启停；改编码、角色、旧 kind、表单族 → 409（改编码库层触发器另有兜底；
    改表单族在写的事务里锁住类别行再查一次 locked，挡住并发新建第一个型号）。
    表单族不能改成 thermostat，温控器类别（thermostat）也不能改走、不能改编码（P2-03a 的回滚 / 撤种子按编码加表单族认种子行）；
    改角色跨了网关 / 非网关时表单族跟着按角色换。"""
    v = {k: x for k, x in body.model_dump(exclude_unset=True, exclude_none=True).items() if k not in _CAT_NEW}
    with A.pool.connection() as c:
        _scope(c, request, True)
        v.update(_forms_gate(body))
        old = _category(c, code)
        if "code" in v:
            _cat_check(c, v["code"])
            if v["code"] == code:
                v.pop("code")
        if "role" in v or "form_kind" in v or "code" in v:   # 表单族要跟角色对得上；关着时也要读（改角色时跟着换），不进响应
            fk = _form_kind(c, code)
            new_fk = v.get("form_kind") or (fk if (fk == "gateway") == (v.get("role", old["role"]) == "gateway")
                                            else category_forms.default_form_kind(v["role"]))
            # 温控器类别不能改编码：开关关着也拦（裁定，#167 第 2 轮）。form_kind = thermostat 的行只有种子
            # deploy/db/seed/room-thermostat.sql 会建，种子是打开开关前人工执行的；没执行种子的库（开关关着的正常状态）这里和以前逐字相同。
            # 执行了种子、开关还没开的那段时间，也要保证 99zu 回滚 / 撤种子能按编码加表单族认出这一行（close-163）。
            if fk == "thermostat" and (new_fk != "thermostat" or "code" in v):
                raise ApiError(409, f"类别 {code} 是温控器表单族，不能改编码、表单族或改成网关角色", "conflict")
            _forms_check(v.get("role", old["role"]), new_fk)
            v.pop("form_kind", None)
            if new_fk != fk:
                v["form_kind"] = new_fk
            old = {**old, "form_kind": fk}
        if old["locked"] and any(k in v and v[k] != old[k] for k in LOCKED_CAT_FIELDS):
            raise ApiError(409, f"类别 {code} 已被型号引用，只能改名称、分组、排序和启停", "conflict")
        if not v:
            return _category(c, code)
        sets = ", ".join(f"{k} = %({k})s" for k in v)
        try:
            with c.transaction():
                if "form_kind" in v and c.execute("SELECT locked FROM device_category WHERE code = %s FOR UPDATE", (code,)).fetchone()[0]:
                    raise ApiError(409, f"类别 {code} 已被型号引用，只能改名称、分组、排序和启停", "conflict")
                c.execute(f"UPDATE device_category SET {sets}, updated_at = now() WHERE code = %(_old)s",
                          {**v, "_old": code, **({"spec_schema": Jsonb(v["spec_schema"])} if "spec_schema" in v else {})})
                audit(c, request, "model.category_update", "device_category", None,
                      {"code": code, "before": _audit_v({k: old[k] for k in v}), "after": _audit_v(v)})
        except pg_errors.UniqueViolation:
            raise ApiError(409, "category code already exists", "already_exists") from None
        except (pg_errors.RestrictViolation, pg_errors.ForeignKeyViolation):
            raise ApiError(409, f"类别 {code} 已被型号引用，不能改编码", "conflict") from None
        return _category(c, v.get("code", code))


@router.delete("/api/admin/models/categories/{code}", tags=[T.MODELS], response_model=DeletedOut, summary="删除类别",
               responses=_errs((404, "类别不存在"), (409, "已被型号引用")), openapi_extra=_doc(True))
def category_delete(code: Annotated[str, Path(description="类别编码")], request: Request):
    """删除未被引用的类别。被型号引用过（locked）→ 409，只能停用。"""
    with A.pool.connection() as c:
        _scope(c, request, True)
        old = _category(c, code)
        if old["locked"]:
            raise ApiError(409, f"类别 {code} 已被型号引用，不能删除", "conflict")
        try:
            with c.transaction():
                c.execute("DELETE FROM device_category WHERE code = %s", (code,))
                audit(c, request, "model.category_delete", "device_category", None, {"code": code, "name": old["name"]})
        except (pg_errors.RestrictViolation, pg_errors.ForeignKeyViolation):
            raise ApiError(409, f"类别 {code} 已被型号引用，不能删除", "conflict") from None
    return {"deleted": code}


# ---------- 品牌（写） ----------
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return re.sub(r"[\s\-_.·()（）]+", "", s)


def _aliases(xs: list[str]) -> list[str]:
    out = []
    for x in xs:
        x = x.strip()
        if not x or len(x) > 40:
            raise ApiError(400, "aliases: 每个别名 1–40 字", "bad_request")
        if _norm(x) not in {_norm(y) for y in out}:
            out.append(x)
    return out


def _brand_dup(c, names: list[str], owner: int | None, except_id: int | None = None):
    """在写的事务里调：先拿锁，品牌的「查重 → 写」排队（库里只有编码的唯一约束，拦不住同名）。
    owner = 品牌归属（空 = 公共）。公共品牌之间互相查；服务商的和启用的公共品牌、自己的查，看不见的（别家的、停用的公共品牌）不查也不透露。平台建公共品牌不受私有品牌影响。
    名称 / 别名 / 编码按归一化（大小写、全半角、空格和连字符）比对，撞上已有品牌 → 409，提示是哪一个。"""
    c.execute("SELECT pg_advisory_xact_lock(hashtext('newco.device_brand'))")
    want = {_norm(n) for n in names if n}
    for bid, code, name, aliases in c.execute("SELECT id, code, name, aliases FROM device_brand "
                                              "WHERE owner_agent_id = %(o)s OR owner_agent_id IS NULL AND (status = 'active' OR %(o)s::bigint IS NULL)", {"o": owner}).fetchall():
        if bid == except_id:
            continue
        hit = want & {_norm(code), _norm(name), *(_norm(a) for a in aliases)}
        if hit:
            raise ApiError(409, f"和已有品牌「{name}」（{code}）重名：{'、'.join(sorted(hit))}", "already_exists")


def _brand_owner(c, brand_id: int) -> int | None:
    """品牌归属（空 = 公共）：查重的范围；操作日志记在它名下，别家看不到（同 _audit）。"""
    r = c.execute("SELECT owner_agent_id FROM device_brand WHERE id = %s", (brand_id,)).fetchone()
    return r[0] if r else None


@router.post("/api/admin/models/brands", status_code=201, tags=[T.MODELS], response_model=BrandOut, response_model_exclude_unset=True, summary="新建品牌",
             responses=_errs((400, "编码或别名格式不对"), (409, "编码 / 名称 / 别名和已有品牌重复")), openapi_extra=_doc(True, own=True))
def brand_create(body: BrandBody, request: Request):
    """新建品牌。名称、别名、编码按大小写 / 全半角 / 空格不敏感的方式和已有品牌的名称、别名、编码查重，撞上 → 409 并说明撞了哪个。
    开关 AGENT_MODELS 开时服务商也能建自己的私有品牌：不填 code（平台生成），只和公共品牌、自己的品牌查重。"""
    if body.code is not None and not BRAND_RE.match(body.code):
        raise ApiError(400, "code: 小写字母开头，字母、数字、连字符、下划线，2–40 位", "bad_request")
    aliases = _aliases(body.aliases)
    with A.pool.connection() as c:
        owner = _new_owner(_writer(c, request, body=body)[1])
        if (body.code is None) != bool(owner):
            raise ApiError(422, "品牌编码由平台生成，不用填" if owner else "code: 必填", "validation_failed")
        code = f"a{owner}-{secrets.token_hex(4)}" if owner else body.code   # 编码全库唯一；服务商自己取会从「已存在」看出别家有什么
        v = {"code": code, "name": body.name.strip(), "aliases": aliases}
        try:
            with c.transaction():
                _brand_dup(c, [code, v["name"], *aliases], owner)
                bid = c.execute("INSERT INTO device_brand (code, name, aliases, owner_agent_id) VALUES (%(code)s, %(name)s, %(aliases)s, %(owner)s) "
                                "RETURNING id", {**v, "owner": owner}).fetchone()[0]
                audit(c, request, "model.brand_create", "device_brand", bid, {**v, **({"owner_agent_id": owner} if owner else {})}, agent_id=owner, platform_only=owner is None)
        except pg_errors.UniqueViolation:
            raise ApiError(409, "brand code already exists", "already_exists") from None
        return _brand(c, bid)


@router.patch("/api/admin/models/brands/{brand_id}", tags=[T.MODELS], response_model=BrandOut, response_model_exclude_unset=True, summary="修改品牌",
              responses=_errs((400, "编码或别名格式不对"), (404, "品牌不存在"), (409, "已被引用不能改编码；或和已有品牌重复")),
              openapi_extra=_doc(True, own=True))
def brand_update(brand_id: Annotated[int, Path(description="品牌 id")], body: BrandPatch, request: Request):
    """改品牌名称、别名、启停；未锁定时可改编码。被型号引用后（locked）改编码 → 409。改名称 / 别名同样查重，只查改动的：原来就有的别名不拦。"""
    v = body.model_dump(exclude_unset=True, exclude_none=True)
    if "code" in v and not BRAND_RE.match(v["code"]):
        raise ApiError(400, "code: 小写字母开头，字母、数字、连字符、下划线，2–40 位", "bad_request")
    if "aliases" in v:
        v["aliases"] = _aliases(v["aliases"])
    if "name" in v:
        v["name"] = v["name"].strip()
    with A.pool.connection() as c:
        _, sc = _writer(c, request, brand_id=brand_id, body=body)
        old, owner = _brand(c, brand_id), _brand_owner(c, brand_id)
        v = {k: x for k, x in v.items() if x != old[k]}
        if "code" in v and not _full(sc):
            raise ApiError(422, "品牌编码由平台生成，不能改", "validation_failed")
        if old["locked"] and "code" in v:
            raise ApiError(409, f"品牌 {old['code']} 已被型号引用，不能改编码", "conflict")
        if not v:
            return old
        sets = ", ".join(f"{k} = %({k})s" for k in v)
        try:
            with c.transaction():
                own = getattr(request.state, "model_own_write", None)
                if own is not None:
                    model_review.check_brand_frozen(c, brand_id, lock=True)
                    if _brand_owner(c, brand_id) not in own:   # 等锁时审核通过，品牌已经转成公共的
                        raise ApiError(403, "只能改自己的私有品牌", "out_of_scope")
                _brand_dup(c, [v.get("code", ""), v.get("name", ""), *(a for a in v.get("aliases", []) if a not in old["aliases"])], owner, except_id=brand_id)
                c.execute(f"UPDATE device_brand SET {sets}, updated_at = now() WHERE id = %(_id)s", {**v, "_id": brand_id})
                audit(c, request, "model.brand_update", "device_brand", brand_id,
                      {"code": old["code"], "before": {k: old[k] for k in v}, "after": v}, agent_id=owner, platform_only=owner is None)
        except pg_errors.UniqueViolation:
            raise ApiError(409, "brand code already exists", "already_exists") from None
        except pg_errors.RestrictViolation:
            raise ApiError(409, f"品牌 {old['code']} 已被型号引用，不能改编码", "conflict") from None
        return _brand(c, brand_id)


@router.delete("/api/admin/models/brands/{brand_id}", tags=[T.MODELS], response_model=DeletedOut, summary="删除品牌",
               responses=_errs((404, "品牌不存在"), (409, "已被型号引用")), openapi_extra=_doc(True, own=True))
def brand_delete(brand_id: Annotated[int, Path(description="品牌 id")], request: Request):
    """删除未被引用的品牌。被型号引用过（locked）→ 409，只能停用。"""
    with A.pool.connection() as c:
        _writer(c, request, brand_id=brand_id)
        old, owner = _brand(c, brand_id), _brand_owner(c, brand_id)
        if old["locked"]:
            raise ApiError(409, f"品牌 {old['code']} 已被型号引用，不能删除", "conflict")
        try:
            with c.transaction():
                c.execute("DELETE FROM device_brand WHERE id = %s", (brand_id,))
                audit(c, request, "model.brand_delete", "device_brand", brand_id, {"code": old["code"], "name": old["name"]}, agent_id=owner, platform_only=owner is None)
        except (pg_errors.RestrictViolation, pg_errors.ForeignKeyViolation):
            raise ApiError(409, f"品牌 {old['code']} 已被型号引用，不能删除", "conflict") from None
    return {"deleted": old["code"]}


# ---------- 型号 ----------
def _owner(c, model_id: int) -> int | None:
    """型号的归属服务商（空 = 平台）：查重只在同归属里做。"""
    r = c.execute("SELECT owner_agent_id FROM device_model WHERE id = %s", (model_id,)).fetchone()
    return r[0] if r else None


def _same_no(c, brand_id: int, model_no: str, owner: int | None) -> str:
    r = c.execute(f"SELECT model_no FROM device_model WHERE brand_id = %s AND {registry.NORM_SQL.format('model_no')} = "
                  f"{registry.NORM_SQL.format('%s')} AND owner_agent_id IS NOT DISTINCT FROM %s", (brand_id, model_no, owner)).fetchone()
    return r[0] if r else model_no


def _rated_check(c, category_code: str, rated: dict | None):
    """诊断要算数的参数填了非数字、驱动方式不认识 → 422（和开关无关）；开关开时再按类别的表单族查必填项（电表的相数、是否外接互感器；传感器的量程）。"""
    errs = device_spec.rated_problems(rated)
    if errs:
        raise ApiError(422, "；".join(errs), "validation_failed")
    if category_forms.enabled():
        errs = category_forms.model_issues(_form_kind(c, category_code), rated)
        if errs:
            raise ApiError(422, "；".join(errs), "validation_failed")


def _refs_active(c, category_code: str | None, brand_id: int | None):
    if category_code is not None and not c.execute(
            "SELECT 1 FROM device_category WHERE code = %s AND status = 'active'", (category_code,)).fetchone():
        raise ApiError(400, f"类别 {category_code} 不存在或已停用", "bad_request")
    if brand_id is not None and not c.execute(
            "SELECT 1 FROM device_brand WHERE id = %s AND status = 'active'", (brand_id,)).fetchone():
        raise ApiError(400, f"品牌 {brand_id} 不存在或已停用", "bad_request")


@router.post("/api/admin/models", status_code=201, tags=[T.MODELS], response_model=ModelCreatedOut, summary="新建型号",
             response_model_exclude_unset=True,   # 平台建时不带 hint 键
             responses=_errs((400, "类别 / 品牌不存在或已停用；3D 图元模板不在清单里"), (409, "同品牌下型号已存在")), openapi_extra=_doc(True, own=True))
def model_create(body: ModelBody, request: Request):
    """新建型号（草稿）。类别和品牌须已启用；同一品牌下厂家型号唯一（忽略大小写、空白、- 和 _）。建好后建用法、导入点表、发布，
    发布第一版点表时型号自动启用（同一事务记审计），之后才能录入设备。"""
    v = body.model_dump()
    v["model_no"] = registry.norm_model_no(v["model_no"])
    v["twin_template"] = v["twin_template"] or None   # 空串 = 不关联
    with A.pool.connection() as c:
        P, sc = _writer(c, request, body=body)
        owner = _new_owner(sc)
        model_vis.require_brand(c, sc, body.brand_id)
        _refs_active(c, body.category_code, body.brand_id)
        _refs_allowed(c, owner, body.category_code, body.brand_id)
        _check_twin_template(v["twin_template"])
        _rated_check(c, body.category_code, v["rated"])
        try:
            with c.transaction():
                registry.brand_lock(c, body.brand_id)
                _no_spec_clash(c, body.brand_id, v["model_no"], owner)
                mid = c.execute("INSERT INTO device_model (category_code, brand_id, model_no, name, rated, verify, twin_template, "
                                "note, created_by, owner_agent_id, visibility) VALUES (%(category_code)s, %(brand_id)s, %(model_no)s, %(name)s, %(rated)s, "
                                "%(verify)s, %(twin_template)s, %(note)s, %(uid)s, %(owner)s, %(vis)s) RETURNING id",
                                {**v, "rated": Jsonb(v["rated"]), "uid": P.user["id"], "owner": owner, "vis": "private" if owner else "public"}).fetchone()[0]
                _audit(c, request, "model.create", "device_model", mid, mid, {**v, **({"owner_agent_id": owner} if owner else {})})
                registry.ensure_default_specs(c, mid)   # 开关关着也建（P2-01b），响应不变
        except pg_errors.UniqueViolation:
            raise ApiError(409, f"该品牌下已有这个型号：{_same_no(c, body.brand_id, v['model_no'], owner)}", "already_exists") from None
        out = _model(c, mid)
        if owner:   # 只提醒、不拦：公共库里已有同号的，多半直接用公共的就行。只看服务商自己也看得见的（启用的），平台的草稿不透露
            r = c.execute(f"SELECT m.model_no FROM device_model m JOIN device_category c ON c.code = m.category_code JOIN device_brand b ON b.id = m.brand_id "
                          f"LEFT JOIN model_spec s ON s.model_id = m.id AND s.suffix <> '' AND s.status = 'active' AND {registry.NORM_SQL.format('s.model_no')} = {registry.NORM_SQL.format('%(no)s')} "
                          f"WHERE m.brand_id = %(b)s AND m.visibility = 'public' AND {_ACTIVE} AND (s.id IS NOT NULL OR {registry.NORM_SQL.format('m.model_no')} = {registry.NORM_SQL.format('%(no)s')}) "
                          "ORDER BY m.id LIMIT 1", {"b": body.brand_id, "no": v["model_no"]}).fetchone()
            no = r and r[0]
            out["hint"] = f"公共型号库里已有这个型号：{no}，可以直接用公共的" if no else None
        return out


@router.get("/api/admin/models/{model_id}", tags=[T.MODELS], response_model=ModelDetailOut, summary="型号详情",
            response_model_exclude_unset=True,   # 开关关时不带 specs / lint 键（不是 null）。注意：输出模型以后加带默认值的字段，没给值也会被丢掉
            responses=_errs((404, "型号不存在（只对平台管理员；服务商对不存在、非启用、别家私有的型号都是 403）")), openapi_extra=_doc())
def model_detail(model_id: Annotated[int, Path(description="型号 id")], request: Request):
    """型号 + 点表用法（variant）+ 点表版本（新的在前），每个版本带当前内容的校验结果。服务商管理员只看启用的型号、启用的用法和已发布的版本；
    别的服务商的私有型号 403（规格列表同）。
    开关 MODEL_SPEC 开时另带 specs（规格；服务商只看启用的），关时没有这个字段。
    开关 PROFILE_LINT=1 时每个版本另带 lint（按型号类别跑《型号与点表规范》检查，只读展示）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        full = _full(sc)
        m = _model(c, model_id, full, sc)
        _with_owner(c, sc, "device_model", [m])
        full = full or model_vis.is_mine(c, sc, model_id)   # 自己的私有型号：草稿、停用的也看得到
        specs = _specs(c, model_id, full) if spec_enabled() else None
        rows = c.execute(PROFILE_SQL + " WHERE p.model_id = %s" + ("" if full else " AND p.status = 'published'") +
                         " ORDER BY p.published_at DESC NULLS FIRST, p.created_at DESC, p.id DESC", (model_id,)).fetchall()
        vrows = c.execute(VARIANT_SQL + " WHERE model_id = %s" + ("" if full else " AND status = 'active'") +
                          " ORDER BY (code <> 'default'), id", (model_id,)).fetchall()
        ai = _ai_marks(c, model_id) if profile_import.enabled() else None
    profiles = [_profile(r) for r in rows]
    if ai is not None:
        for p in profiles:
            src, at = ai.get(p["id"], ("manual", None))
            p.update(source=src, verified_at=_iso(at), ai_mark=profile_import.AI_MARK if src == "ai_import" and not at else None)
    if profile_lint.enabled():
        for p in profiles:
            p["lint"] = profile_lint.lint(p["content"], m["category_code"])
    variants = []
    for r in vrows:
        v = dict(zip(_VARIANT_COLS, r))
        v["profiles"] = sorted((p for p in profiles if p["variant_id"] == v["id"]), key=lambda p: -p["version"])
        if full or v["profiles"]:
            variants.append(v)
    seen = {v["id"] for v in variants}
    out = {"model": m, "variants": variants, "profiles": [p for p in profiles if p["variant_id"] in seen]}
    if ai is not None:
        out["ai_mark"] = profile_import.AI_MARK if any(p["ai_mark"] for p in out["profiles"]) else None
    if specs is not None:
        out["specs"] = specs
    return out


@router.patch("/api/admin/models/{model_id}", tags=[T.MODELS], response_model=ModelOut, summary="修改型号", response_model_exclude_unset=True,
              responses=_errs((400, "类别 / 品牌不存在或已停用；3D 图元模板不在清单里"), (404, "型号不存在"),
                              (409, "有已发布点表后改类别 / 品牌 / 型号；或同品牌型号重复")), openapi_extra=_doc(True, own=True))
def model_update(model_id: Annotated[int, Path(description="型号 id")], body: ModelPatch, request: Request):
    """改型号。有已发布的点表版本后，类别、品牌、厂家型号不能再改（已配置的设备钉在它上面）→ 409。记审计 model.update。"""
    v = body.model_dump(exclude_unset=True)
    if v.get("model_no") is not None:
        v["model_no"] = registry.norm_model_no(v["model_no"])
    if "twin_template" in v:
        v["twin_template"] = v["twin_template"] or None
    with A.pool.connection() as c:
        _, sc = _writer(c, request, model_id, body=body)
        old = _model(c, model_id)
        v = {k: x for k, x in v.items() if x != old[k]}
        if "twin_template" in v:   # 只校验本次改动的值：库里已有的清单外旧值原样带回来不算改
            _check_twin_template(v["twin_template"])
        ident = [k for k in ("category_code", "brand_id", "model_no") if k in v]
        if ident and None in (v[k] for k in ident):
            raise ApiError(400, f"{ident[0]} 不能为空", "bad_request")
        if ident and c.execute("SELECT 1 FROM model_profile WHERE model_id = %s AND published_at IS NOT NULL LIMIT 1",
                               (model_id,)).fetchone():   # 曾发布过就永久锁定（全部停用后也不放开）
            raise ApiError(409, "型号已有发布的点表版本，不能改类别 / 品牌 / 厂家型号", "conflict")
        model_vis.require_brand(c, sc, v.get("brand_id"))
        _refs_active(c, v.get("category_code"), v.get("brand_id"))
        _refs_allowed(c, _owner(c, model_id), v.get("category_code"), v.get("brand_id"))
        if "category_code" in v or "rated" in v:
            _rated_check(c, v.get("category_code", old["category_code"]), v.get("rated", old["rated"]))
        if not v:
            return old
        args = {**v, "_id": model_id}
        if "rated" in v:
            args["rated"] = Jsonb(v["rated"] or {})
        if v.get("note", "") is None or v.get("name", "") is None:
            raise ApiError(400, "name / note 不能为 null", "bad_request")
        sets = ", ".join(f"{k} = %({k})s" for k in v)
        try:
            with c.transaction():
                if "model_no" in v or "brand_id" in v:
                    registry.brand_lock(c, v.get("brand_id", old["brand_id"]))
                    _ident_clash(c, model_id, v.get("brand_id", old["brand_id"]), v.get("model_no", old["model_no"]), "brand_id" in v)
                c.execute(f"UPDATE device_model SET {sets}, updated_at = now() WHERE id = %(_id)s", args)
                _audit(c, request, "model.update", "device_model", model_id, model_id,
                      {"model_no": old["model_no"], "before": {k: old[k] for k in v}, "after": v})
                registry.ensure_default_specs(c, model_id)
                if "model_no" in v or "rated" in v:   # 默认规格跟随系列（P2-01b）；非默认规格不动
                    c.execute("UPDATE model_spec s SET model_no = m.model_no, rated = m.rated, updated_at = now() FROM device_model m "
                              "WHERE m.id = s.model_id AND s.model_id = %s AND s.suffix = ''", (model_id,))
        except pg_errors.UniqueViolation:
            raise ApiError(409, "该品牌下已有这个型号", "already_exists") from None
        except pg_errors.DeadlockDetected:   # 改品牌级联改规格，和并发配入撞锁时兜底（配入已先锁型号行，正常不会到这里）
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        return _model(c, model_id)


# 问题 N12：「未实测」不改 configd，读详情时推算。库里没有逐台的试读结果（configd 不存回执里的 checks），按宁少勿错的条件推：
# 某次下发（1）status = applied（回执 applied + 收到新版本数据；观察窗内回滚会改成 failed），且 ack 已过 VERIFY_AFTER_S；
# （2）这份配置的 data_source 是现场；（3）用这个版本的设备一定进了试读：同网关上一份生效的配置里没有这台设备（按设备 id），
# 或它那时用的点表内容（templates 里的整份）和现在不同——gwconfig.changed_devices 也比这些，另外比的总线、连接参数这里不看
# （只会少标）；两次生效之间夹着别的下发（superseded / failed 等，网关实际基线说不准）就不算；（4）版本是 modbus（推送型的试读是 skipped）。设备实例覆盖（byte_order、测点 scale 等）会让试读跑的是覆盖后的
# 点表，这里不区分。「已实测」只说明现场读通了，不代表倍率、字节序这些数值核对过。只写 verified_at 为空的，写过不再改。
VERIFY_AFTER_S = 3600   # 网关的观察窗 gwconfig.WATCH_S（300 秒）只算进程实际运行的时间，断电不计：墙上时间放宽到 1 小时（tests 核对）
_PROFILES = "jsonb_each(CASE WHEN jsonb_typeof({0}.content->'profiles') = 'object' THEN {0}.content->'profiles' END)"
_DEVICES = "jsonb_array_elements(CASE WHEN jsonb_typeof({0}->'devices') = 'array' THEN {0}->'devices' END)"
_VERIFY_SQL = f"""
UPDATE model_profile p SET verified_at = v.at FROM (
    SELECT (e.value->>'profile_id') AS pid, min(cp.ack_applied_at) AS at
    FROM gateway_config_push cp JOIN gateway_config gc ON gc.id = cp.config_id CROSS JOIN LATERAL {_PROFILES.format("gc")} e
    LEFT JOIN LATERAL (SELECT x.id, k.content FROM gateway_config_push x JOIN gateway_config k ON k.id = x.config_id
                       WHERE x.gateway_id = cp.gateway_id AND x.id < cp.id AND x.status = 'applied' ORDER BY x.id DESC LIMIT 1) pc ON true
    WHERE cp.status = 'applied' AND NOT EXISTS (SELECT 1 FROM gateway_config_push y WHERE y.gateway_id = cp.gateway_id
                                                AND y.id < cp.id AND y.id > coalesce(pc.id, 0))
      AND cp.ack_applied_at < now() - make_interval(secs => {VERIFY_AFTER_S})
      AND coalesce(gc.content->>'data_source', 'field') = 'field' AND e.value->>'profile_id' = ANY(%(ids)s)
      AND EXISTS (SELECT 1 FROM {_DEVICES.format("gc.content")} d WHERE d->>'template' = e.key
                  AND NOT EXISTS (SELECT 1 FROM {_DEVICES.format("pc.content")} od WHERE od->>'id' = d->>'id'
                                  AND pc.content->'templates'->(od->>'template') = gc.content->'templates'->e.key))
    GROUP BY 1) v
WHERE p.id::text = v.pid AND p.verified_at IS NULL AND p.transport = 'modbus'"""


def _ai_marks(c, model_id: int) -> dict[int, tuple]:
    """开关开时：{版本 id: (source, verified_at)}，顺带给还没实测的 AI 导入版本补 verified_at。"""
    rows = c.execute("SELECT id, source, verified_at FROM model_profile WHERE model_id = %s", (model_id,)).fetchall()
    todo = [str(i) for i, src, at in rows if src == "ai_import" and at is None]
    done = dict(c.execute(_VERIFY_SQL + " RETURNING p.id, p.verified_at", {"ids": todo}).fetchall()) if todo else {}
    return {i: (src, done.get(i, at)) for i, src, at in rows}


# ---------- 点表版本 ----------
def _get_profile(c, pid: int):
    r = c.execute(PROFILE_SQL + " WHERE p.id = %s", (pid,)).fetchone()
    if not r:
        raise ApiError(404, "profile not found", "not_found")
    return r


def _variant(c, model_id: int, vid: int, lock: bool = False) -> dict:
    r = c.execute(VARIANT_SQL + " WHERE id = %s AND model_id = %s" + (" FOR UPDATE" if lock else ""), (vid, model_id)).fetchone()
    if not r:
        raise ApiError(404, "variant not found", "not_found")
    return dict(zip(_VARIANT_COLS, r))


@router.post("/api/admin/models/{model_id}/variants", status_code=201, tags=[T.MODELS], response_model=VariantOut,
             summary="新建点表用法", responses=_errs((400, "编码格式不对"), (404, "型号不存在"), (409, "型号已停产或编码已存在")),
             openapi_extra=_doc(True, own=True))
def variant_create(model_id: Annotated[int, Path(description="型号 id")], body: VariantBody, request: Request):
    """同一硬件的另一份点表（例如采集模块接压力 / 接温度、电表全点表 / 精简点表）。建好后在它下面导入点表草稿再发布。"""
    with A.pool.connection() as c:
        _writer(c, request, model_id, body=body)   # 先鉴权：服务商传坏编码也是 403，不是 400
        if not VARIANT_RE.match(body.code):
            raise ApiError(400, "code: 小写字母开头，字母、数字、下划线，1–40 位", "bad_request")
        m = _model(c, model_id)
        if m["status"] == "retired":
            raise ApiError(409, "型号已停产，不能再加用法", "conflict")
        try:
            with c.transaction():
                vid = c.execute("INSERT INTO model_variant (model_id, code, name, note) VALUES (%s, %s, %s, %s) RETURNING id",
                                (model_id, body.code, body.name.strip(), body.note)).fetchone()[0]
                _audit(c, request, "model.variant_create", "model_variant", vid, model_id,
                      {"model_id": model_id, "model_no": m["model_no"], "code": body.code, "name": body.name})
        except pg_errors.UniqueViolation:
            raise ApiError(409, f"该型号已有用法 {body.code}", "already_exists") from None
        return _variant(c, model_id, vid)


@router.patch("/api/admin/models/{model_id}/variants/{variant_id}", tags=[T.MODELS], response_model=VariantOut,
              summary="修改点表用法", responses=_errs((404, "型号或用法不存在")), openapi_extra=_doc(True, own=True))
def variant_update(model_id: Annotated[int, Path(description="型号 id")], variant_id: Annotated[int, Path(description="用法 id")],
                   body: VariantPatch, request: Request):
    """改用法的名称、备注或启停。编码不能改（项目配置按 用法 + 版本 钉住）。停用后不能再建草稿，已发布的版本不受影响。"""
    v = body.model_dump(exclude_unset=True, exclude_none=True)
    with A.pool.connection() as c:
        _writer(c, request, model_id, body=body)
        old = _variant(c, model_id, variant_id)
        v = {k: x for k, x in v.items() if x != old[k]}
        if not v:
            return old
        sets = ", ".join(f"{k} = %({k})s" for k in v)
        with c.transaction():
            c.execute(f"UPDATE model_variant SET {sets}, updated_at = now() WHERE id = %(_id)s", {**v, "_id": variant_id})
            _audit(c, request, "model.variant_update", "model_variant", variant_id, model_id,
                  {"model_id": model_id, "code": old["code"], "before": {k: old[k] for k in v}, "after": v})
        return _variant(c, model_id, variant_id)


@router.post("/api/admin/models/{model_id}/profiles", status_code=201, tags=[T.MODELS], response_model=ProfileOut,
             summary="导入点表草稿", responses=_errs((404, "型号或用法不存在"), (409, "型号已停产 / 用法已停用"), (422, "transport 不支持")),
             openapi_extra=_doc(True, own=True))
def profile_create(model_id: Annotated[int, Path(description="型号 id")], body: ProfileBody, request: Request):
    """把一份点表（JSON，结构同 pointmap.yaml 的一个模板）存成某个用法的新草稿版本，版本号 = 该用法现有最大 + 1
    （对用法行加锁，和 import-models 互斥）。不论校验是否通过都保存（transport 不支持例外，直接 422），响应里的 errors 列出问题；发布时再校验一次，不过不让发。"""
    with A.pool.connection() as c:
        _writer(c, request, model_id, body=body)
        m = _model(c, model_id)
        if m["status"] == "retired":
            raise ApiError(409, "型号已停产，不能再加点表版本", "conflict")
        content = registry.template_content(body.content)
        tr = content.get("transport")
        if tr is not None and tr not in registry.TRANSPORTS:   # 列上有 CHECK，撞上去是 500；这里先挡成 422
            raise ApiError(422, f"transport {tr!r} 不支持（{' / '.join(registry.TRANSPORTS)}）", "validation_failed")
        with c.transaction():
            pid = insert_draft(c, request, m, body.variant_id, content, body.note)
        return _profile(_get_profile(c, pid))


def insert_draft(c, request: Request, m: dict, variant_id: int, content: dict, note: str, import_id: int | None = None) -> int:
    """在事务里存一个新草稿版本（对用法行加锁，版本号 = 现有最大 + 1），记审计 model.profile_create；返回版本 id。
    import_id 给了 = 点表 AI 导入存的（P2-30a），source 记 ai_import。"""
    var = _variant(c, m["id"], variant_id, lock=True)
    if var["status"] != "active":
        raise ApiError(409, f"用法 {var['code']} 已停用，不能再加点表版本", "conflict")
    pid, ver = c.execute(
        "INSERT INTO model_profile (model_id, variant_id, version, transport, content, note, created_by"
        + (", source, import_id" if import_id else "") + ") "
        "SELECT %(m)s, %(v)s, COALESCE(max(version), 0) + 1, %(d)s, %(c)s, %(n)s, %(u)s"
        + (", 'ai_import', %(i)s" if import_id else "") + " FROM model_profile WHERE variant_id = %(v)s RETURNING id, version",
        {"m": m["id"], "v": var["id"], "d": registry.transport_of(content), "c": Jsonb(content), "n": note,
         "u": request.state.user["id"], "i": import_id}).fetchone()
    _audit(c, request, "model.profile_create", "model_profile", pid, m["id"],
          {"model_id": m["id"], "model_no": m["model_no"], "variant": var["code"], "version": ver,
           **({"import_id": import_id} if import_id else {})})
    return pid


def _set_profile_status(pid: int, body: ConfirmBody, request: Request, to: str) -> dict:
    if body.confirm is not True:
        raise ApiError(400, "confirm: 必须为 true", "confirm_required")
    with A.pool.connection() as c:
        P, _ = _writer(c, request, profile_id=pid)
        r = _get_profile(c, pid)
        status = r[6]
        if (to, status) not in (("published", "draft"), ("retired", "published"), ("retired", "draft")):   # 草稿也能作废
            raise ApiError(409, f"点表版本当前是 {status}，不能改成 {to}", "state_changed")
        if to == "published":
            st = c.execute("SELECT m.status, v.status, m.category_code FROM device_model m JOIN model_variant v ON v.model_id = m.id "
                           "WHERE v.id = %s", (r[10],)).fetchone()
            if st and (st[0] == "retired" or st[1] == "retired"):   # 第 2 段遗留：停产型号 / 已停用用法下的旧草稿不能再发布
                raise ApiError(409, "型号已停产或该用法已停用，草稿不能发布", "state_changed")
            errs = registry.validate_profile(r[4])
            if category_forms.enabled():   # 按表单族多查的（P2-03b）：温控器 5 个标准点、带协议设备第一次发布要有规格
                fk = c.execute("SELECT c.form_kind, m.status FROM device_model m JOIN device_category c ON c.code = m.category_code "
                               "WHERE m.id = %s", (r[1],)).fetchone()
                errs += category_forms.publish_issues(c, fk[0], r[1], fk[1], r[4])
            if errs:
                raise ApiError(422, "点表校验不通过：" + "；".join(errs), "validation_failed")
            if profile_lint.enforce():   # 规划问题 N9：默认不拦；开了才按规范拦 error 级（validate 那部分上面已经拦过）
                bad = [x["msg"] for x in profile_lint.errors(profile_lint.lint(r[4], st[2] if st else None)) if x["rule"] != "validate"]
                if bad:
                    raise ApiError(422, "点表不符合《型号与点表规范》：" + "；".join(bad), "validation_failed")
        try:
            with c.transaction():
                c.execute("UPDATE model_profile SET status = %s" +
                          (", published_at = now(), published_by = %s" if to == "published" else "") + " WHERE id = %s",
                          (to, P.user["id"], pid) if to == "published" else (to, pid))
                _audit(c, request, f"model.profile_{'publish' if to == 'published' else 'retire'}", "model_profile", pid, r[1],
                      {"model_id": r[1], "variant": r[11], "version": r[2], "content_hash": r[5]})
                if to == "published":   # 草稿型号发布第一版点表即启用（同一事务、同样记审计），服务商才看得到
                    act = c.execute("UPDATE device_model SET status = 'active', updated_at = now() "
                                    "WHERE id = %s AND status = 'draft' RETURNING model_no", (r[1],)).fetchone()
                    if act:
                        _audit(c, request, "model.update", "device_model", r[1], r[1],
                              {"model_no": act[0], "before": {"status": "draft"}, "after": {"status": "active"},
                               "reason": f"发布点表 {r[11]} v{r[2]}"})
        except pg_errors.CheckViolation as e:
            raise ApiError(409, db_msg(e), "state_changed") from None
        except pg_errors.DeadlockDetected:   # 和审核通过互等
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        return _profile(_get_profile(c, pid))


@router.post("/api/admin/models/profiles/{profile_id}/publish", tags=[T.MODELS], response_model=ProfileOut,
             summary="发布点表版本", responses=_errs((400, "缺 confirm"), (404, "点表版本不存在"), (409, "不是草稿"), (422, "点表校验不通过")),
             openapi_extra=_doc(True, own=True))
def profile_publish(profile_id: Annotated[int, Path(description="点表版本 id")], body: ConfirmBody, request: Request):
    """发布草稿版本：校验测点 key 在标准字典里、单位一致、地址不重叠、默认告警引用的测点存在；不过 → 422，detail 逐条列出（含测点 key）。
    发布后内容不可改，库层触发器拒绝任何修改；要改就导入新版本。型号还是草稿的话同一事务里改成启用并记审计。
    开关 PROFILE_LINT_ENFORCE=1 时另按《型号与点表规范》拦 error 级（缺类别必填测点）→ 同样 422 validation_failed；默认关。"""
    return _set_profile_status(profile_id, body, request, "published")


@router.post("/api/admin/models/profiles/{profile_id}/retire", tags=[T.MODELS], response_model=ProfileOut,
             summary="停用点表版本", responses=_errs((400, "缺 confirm"), (404, "点表版本不存在"), (409, "已是停用状态")),
             openapi_extra=_doc(True, own=True))
def profile_retire(profile_id: Annotated[int, Path(description="点表版本 id")], body: ConfirmBody, request: Request):
    """停用一个版本：已发布的停用后新设备不能再选它，已钉住它的设备不受影响；草稿停用 = 作废（例如导入了坏点表）。"""
    return _set_profile_status(profile_id, body, request, "retired")



# ---------- 点表上传预演（规划 3.9，P1-20）：只算不存 ----------
MAX_PLAN_ROWS = 1000
MAX_PLAN_BYTES = 256 * 1024
PLAN_RATE = (30, 60.0)                    # 每个账号 60 秒内最多 30 次（进程内计数，多进程各算各的）
PLAN_RATE_DOC = ("每个账号 60 秒内最多 30 次，超了 429 rate_limited（带 Retry-After）；请求头 Content-Length 超过 256 KB 时 413 too_large"
                 "（请求体已读完才判；没带 Content-Length 的分块请求靠行数 ≤ 1000、各字段长度上限兜底）。")
_plan_calls: dict[int, deque] = {}
_plan_lock = threading.Lock()


class PlanRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: int | None = _F("文件里的行号（回报问题用；不给按顺序 1、2、3…）", default=None, ge=1, le=100000)
    fc: int | None = _F("功能码：3 保持寄存器 / 4 输入寄存器；不给按 3", default=None, ge=0, le=255)
    addr: int | None = _F("寄存器地址（十进制，0–65535）；解析不出时给 null，该行报问题", default=None, ge=-(2**31), le=2**31)
    key: str = _F("平台测点键（device_types.KEYS）；开关 CUSTOM_POINTS 开时另收 x_ 开头的自定义点", default="", max_length=60)
    name: str | None = _F("测点名称：只有 x_ 自定义点用（必填），标准测点按字典显示、忽略这一格；开关 CUSTOM_POINTS 关时不收（同多余字段 422）",
                          default=None, max_length=60)
    type: str = _F("数据类型：float32 / uint16 / int16（开关 POINT_TYPES_EXT 开时另收 uint32 / int32；其余标「暂不支持」）", default="", max_length=20)
    unit: str = _F("单位（标准测点须和字典一致；自定义点自填，无量纲留空）", default="", max_length=20)
    scale: float | None = _F("倍率；不给 = 1", default=None, allow_inf_nan=False)
    interval_s: float | None = _F("读周期（秒）；不给 = 网关缺省周期。不同读周期分到不同轮询块；小于 0.1 s 的行报问题", default=None, gt=0, le=86400)
    range: list[Annotated[float, Field(allow_inf_nan=False)]] | None = _F("量程 [下限, 上限]", default=None, min_length=2, max_length=2)
    counter: StrictBool = _F("是否累计量（电能、累计运行时间等只增不减的计数器）", default=False)
    note: str = _F("说明（名称 + 说明，进点表的 note）", default="", max_length=300)
    bit: int | None = _F("按位取值：取这个 16 位寄存器的第几位（0 = 最低位），值 0 / 1；只用于 uint16 / int16。"
                         "开关 POINT_TYPES_EXT 关时标「暂不支持」", default=None, ge=0, le=15)

    @model_validator(mode="after")
    def _name_needs_switch(self):
        if "name" in self.model_fields_set and not registry.custom_points():   # 关时同 main：带了 name（含 null）按多余字段拒
            raise PydanticCustomError("extra_forbidden", "Extra inputs are not permitted")
        return self


class PlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "byte_order": "ABCD", "manual": "某型变频器用户手册 V1.0 附录 Modbus 通讯协议",
        "points": [{"row": 4, "addr": 4097, "key": "freq_hz", "type": "uint16", "unit": "Hz", "scale": 0.01, "interval_s": 1},
                   {"row": 5, "addr": 4098, "key": "i", "type": "uint16", "unit": "A", "scale": 0.01, "interval_s": 1}]}]})
    byte_order: str | None = _F("字节序：ABCD / CDAB / BADC / DCBA（float32 用）", default=None, max_length=8)
    manual: str | None = _F("手册出处（原样进点表的 manual）", default=None, max_length=500)
    points: list[PlanRow] = _F(f"测点行（≤ {MAX_PLAN_ROWS}）", min_length=1, max_length=MAX_PLAN_ROWS)


class PlanRowOut(BaseModel):
    row: int = _F("文件行号")
    included: bool = _F("是否放进了点表（false：地址 / 功能码 / 数据类型不对、和别的行重叠、测点键重复）")
    errors: list[str] = _F("这一行的问题（included = true 也可能有，例如测点键不在字典里：能存草稿，发布前要改好）")


class PlanPollOut(BaseModel):
    fc: int = _F("功能码")
    start: int = _F("起始地址")
    count: int = _F("寄存器个数（≤ 125）")
    interval_s: float | None = _F("读周期（秒）；没有 = 网关缺省周期", default=None)


class PlanStatsOut(BaseModel):
    rows: int = _F("收到的行数")
    points: int = _F("放进点表的测点数")
    polls: int = _F("轮询块数")
    registers: int = _F("每轮共读的寄存器数")


class PlanOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "rows": [{"row": 4, "included": True, "errors": []}, {"row": 5, "included": True, "errors": []}],
        "polls": [{"fc": 3, "start": 4097, "count": 2, "interval_s": 1}],
        "content": {"byte_order": "ABCD", "manual": "某型变频器用户手册 V1.0 附录 Modbus 通讯协议",
                    "polls": [{"fc": 3, "start": 4097, "count": 2, "interval_s": 1}],
                    "points": [{"key": "freq_hz", "addr": 4097, "type": "uint16", "unit": "Hz", "scale": 0.01},
                               {"key": "i", "addr": 4098, "type": "uint16", "unit": "A", "scale": 0.01}]},
        "errors": [], "gateway_errors": [], "stats": {"rows": 2, "points": 2, "polls": 1, "registers": 2}}]})
    rows: list[PlanRowOut] = _F("逐行结果，顺序同请求")
    polls: list[PlanPollOut] = _F("自动生成的轮询块：按 (功能码, 读周期) 分组，地址首尾相接才合并，每块 ≤ 125 个寄存器")
    content: dict = _F("拼好的点表内容（可直接交给「导入点表草稿」）")
    errors: list[str] = _F("对 content 跑发布校验的结果，另含字节序不认识（空 = 发布校验能过）")
    gateway_errors: list[str] = _F("网关收配置时的结构上限（轮询块 ≤ 64、测点 ≤ 512 等，同 cfgcheck）；不空时这份点表装不到网关上，前端不让保存")
    stats: PlanStatsOut = _F("计数")


def _plan_rate(uid: int) -> None:
    n, win = PLAN_RATE
    now = time.monotonic()
    with _plan_lock:
        q = _plan_calls.setdefault(uid, deque())
        while q and now - q[0] >= win:
            q.popleft()
        if len(q) >= n:
            wait = max(1, int(win - (now - q[0])) + 1)
            raise ApiError(429, f"点表预演太频繁，{wait} 秒后再试", "rate_limited", headers={"Retry-After": str(wait)},
                           extra={"retry_after_s": wait})
        q.append(now)


@router.post("/api/admin/models/profile-plan", tags=[T.MODELS], response_model=PlanOut, summary="点表上传预演（自动轮询块）",
             responses=_errs((413, "请求体超过 256 KB"), (422, "请求体形状不对（行数超过 1000、字段超长、未知字段）"),
                             (429, "调用太频繁")),
             openapi_extra={**perm.admin(FEATURE, True), "x-rate-limit": PLAN_RATE_DOC, "x-own-models": OWN_NOTE})
def profile_plan(body: PlanBody, request: Request):
    """上传点表（Excel / CSV / JSON，前端解析成测点行）后的预览：逐行校验（测点键在标准字典里、单位一致、量程、地址范围、
    功能码只收 03 / 04、数据类型只收 float32 / uint16 / int16，其余标「暂不支持」、地址重叠、测点键重复），并按地址连续自动合并
    轮询块。只算不存、不记审计；权限同「导入点表草稿」。拿到的 content 交给 `POST /api/admin/models/{id}/profiles` 存成草稿。"""
    with A.pool.connection() as c:
        P, _ = _writer(c, request)
    try:
        size = int(request.headers.get("content-length") or 0)
    except ValueError:
        size = 0
    if size > MAX_PLAN_BYTES:
        raise ApiError(413, f"请求体 {size // 1024} KB，超过上限 {MAX_PLAN_BYTES // 1024} KB", "too_large")
    _plan_rate(P.user["id"])
    return pollplan.plan([r.model_dump() for r in body.points], body.byte_order, body.manual)


# ---------- 规格（P2-01b，开关 MODEL_SPEC，默认关；关时整组 404） ----------
SPEC_SQL = "SELECT id, model_id, suffix, model_no, rated, variant_id, status, sort FROM model_spec"
_SPEC_COLS = ("id", "model_id", "suffix", "model_no", "rated", "variant_id", "status", "sort")
_NORM_RE = re.compile(r"[\s_-]+")


def spec_enabled() -> bool:
    return os.environ.get("MODEL_SPEC", "0") == "1"


def _spec_gate():
    if not spec_enabled():
        raise ApiError(404, "规格功能未开启（MODEL_SPEC）", "feature_disabled")


def _spec_row(r) -> dict:
    d = dict(zip(_SPEC_COLS, r))
    d["is_default"] = d["suffix"] == ""
    return d


def _specs(c, model_id: int, full: bool) -> list[dict]:
    return [_spec_row(r) for r in c.execute(SPEC_SQL + " WHERE model_id = %s" + ("" if full else " AND status = 'active'") +
                                             " ORDER BY (suffix <> ''), sort, id", (model_id,))]


def _spec(c, model_id: int, spec_id: int) -> dict:
    r = c.execute(SPEC_SQL + " WHERE id = %s AND model_id = %s", (spec_id, model_id)).fetchone()
    if not r:
        raise ApiError(404, "spec not found", "not_found")
    return _spec_row(r)


def _clash(c, brand_id: int, model_no: str, owner: int | None, *, specs: bool, except_id: int | None = None) -> str | None:
    """同品牌、同归属下归一后相同的型号号：specs = True 查非默认规格（默认规格就是系列自己的型号号），False 查系列。返回撞上的那个。"""
    tbl = "model_spec" if specs else "device_model"
    r = c.execute(f"SELECT model_no FROM {tbl} WHERE brand_id = %s AND {registry.NORM_SQL.format('model_no')} = "
                  f"{registry.NORM_SQL.format('%s')}" + (" AND suffix <> ''" if specs else "") + " AND id IS DISTINCT FROM %s "
                  "AND owner_agent_id IS NOT DISTINCT FROM %s LIMIT 1", (brand_id, model_no, except_id, owner)).fetchone()
    return r[0] if r else None


def _no_spec_clash(c, brand_id: int, model_no: str, owner: int | None):
    """新建 / 改系列型号号时：不能和同品牌的非默认规格重复（开关关着时库里没有非默认规格，不会触发）。"""
    hit = registry.spec_no_taken(c, brand_id, model_no, owner)
    if hit:
        raise ApiError(409, f"该品牌下已有这个规格型号：{hit}", "already_exists")


def _ident_clash(c, model_id: int, brand_id: int, model_no: str, brand_changed: bool):
    owner = _owner(c, model_id)
    _no_spec_clash(c, brand_id, model_no, owner)
    if brand_changed:   # 本系列的非默认规格跟着换品牌（外键级联），不能和新品牌下别的系列重复
        for (no,) in c.execute("SELECT model_no FROM model_spec WHERE model_id = %s AND suffix <> ''", (model_id,)).fetchall():
            hit = _clash(c, brand_id, no, owner, specs=False, except_id=model_id) or \
                c.execute(f"SELECT model_no FROM model_spec WHERE brand_id = %s AND model_id <> %s AND suffix <> '' AND "
                          f"{registry.NORM_SQL.format('model_no')} = {registry.NORM_SQL.format('%s')} AND owner_agent_id IS NOT DISTINCT FROM %s LIMIT 1",
                          (brand_id, model_id, no, owner)).fetchone()
            if hit:
                raise ApiError(409, f"本系列的规格 {no} 和新品牌下的型号 {hit if isinstance(hit, str) else hit[0]} 重复", "already_exists")


def _spec_lock(c, m: dict):
    """拿品牌的查重锁，再核对型号还在这个品牌下：等锁时审核通过可能已经把它并入别的品牌（P2-09b），按旧品牌查重就白查了。"""
    registry.brand_lock(c, m["brand_id"])
    if c.execute("SELECT brand_id FROM device_model WHERE id = %s", (m["id"],)).fetchone()[0] != m["brand_id"]:
        raise ApiError(409, "型号刚换了品牌，请刷新后重试", "state_changed")


def _check_spec(c, m: dict, v: dict, except_id: int | None = None) -> list[tuple[int, str]]:
    """校验并就地规整 v 里出现的 suffix / model_no / variant_id，返回 [(状态码, 问题)]。"""
    errs = []
    if "suffix" in v:
        v["suffix"] = " ".join(v["suffix"].split())
        if not _NORM_RE.sub("", v["suffix"]):
            errs.append((422, f"后缀 {v['suffix']!r} 不能只有空白和 -、_"))
    if "model_no" in v:
        v["model_no"] = registry.norm_model_no(v["model_no"])
        if not 1 <= len(v["model_no"]) <= 80:
            errs.append((422, "完整型号要 1–80 个字"))
        else:
            owner = _owner(c, m["id"])
            hit = _clash(c, m["brand_id"], v["model_no"], owner, specs=False)
            if hit:
                errs.append((409, f"完整型号 {v['model_no']} 和该品牌的系列型号 {hit} 重复"))
            hit = _clash(c, m["brand_id"], v["model_no"], owner, specs=True, except_id=except_id)
            if hit:
                errs.append((409, f"该品牌下已有这个规格型号：{hit}"))
    if "rated" in v:
        errs += [(422, e) for e in device_spec.rated_problems(v["rated"])]
    if v.get("variant_id") is not None and not c.execute(
            "SELECT 1 FROM model_variant WHERE id = %s AND model_id = %s AND status = 'active'", (v["variant_id"], m["id"])).fetchone():
        errs.append((422, f"点表用法 {v['variant_id']} 不属于该系列或已停用"))
    return errs


def _raise_first(errs: list[tuple[int, str]]):
    if errs:
        code, msg = errs[0]
        raise ApiError(code, msg, "already_exists" if code == 409 else "validation_failed")


def _new_spec(c, request, m: dict, v: dict, via: str | None = None) -> int:
    sid = c.execute("INSERT INTO model_spec (model_id, suffix, model_no, rated, variant_id, sort) VALUES (%s, %s, %s, %s, %s, %s) "
                    "RETURNING id", (m["id"], v["suffix"], v["model_no"], Jsonb(v["rated"]), v["variant_id"], v["sort"])).fetchone()[0]
    _audit(c, request, "model.spec_create", "model_spec", sid, m["id"], {"model_id": m["id"], "series": m["model_no"], **v,
                                                               **({"via": via} if via else {})})
    return sid


def _spec_values(m: dict, body: SpecBody) -> dict:
    v = body.model_dump()
    v["model_no"] = v["model_no"] or m["model_no"] + " ".join(v["suffix"].split())   # 不填：系列型号号 + 后缀（如 DTSU666 + -H）
    return v


def _batch_rows(c, m: dict, items: list[SpecBody]) -> list[dict]:
    """逐行按「新建规格」校验，另查本批内后缀 / 完整型号重复；有一行不对就 422，rows 逐行列出。"""
    rows, bad, seen_sfx, seen_no = [], [], {}, {}
    for i, item in enumerate(items, 1):
        v = _spec_values(m, item)
        errs = [e for _, e in _check_spec(c, m, v)]
        for key, seen, what in ((_NORM_RE.sub("", v["suffix"]).lower(), seen_sfx, "后缀"),
                                (_NORM_RE.sub("", v["model_no"]).lower(), seen_no, "完整型号")):
            if key in seen:
                errs.append(f"{what}和第 {seen[key]} 行重复")
            seen.setdefault(key, i)
        rows.append(v)
        if errs:
            bad.append({"row": i, "errors": errs})
    if bad:
        raise ApiError(422, f"{len(bad)} 行有问题，整批未写入：" + "；".join(f"第 {b['row']} 行 {b['errors'][0]}" for b in bad[:5]),
                       "validation_failed", extra={"rows": bad})
    return rows


def _spec_model(c, request, model_id: int, body: BaseModel | None, create: bool = False) -> tuple[dict, bool]:
    _spec_gate()
    sc = _writer(c, request, model_id, body=body)[1] if body is not None else _scope(c, request)
    full = _full(sc)
    m = _model(c, model_id, full, sc)
    full = full or model_vis.is_mine(c, sc, model_id)
    if create and m["status"] == "retired":   # 停产系列不再加规格；改 / 停用已有规格照常
        raise ApiError(409, "型号已停产，不能再加规格", "conflict")
    return m, full


_SPEC_ERRS = ((404, "开关 MODEL_SPEC 没开（整组接口当作不存在），或型号 / 规格不存在"),)


@router.get("/api/admin/models/{model_id}/specs", tags=[T.MODELS], response_model=SpecsOut, summary="规格列表",
            responses=_errs(*_SPEC_ERRS), openapi_extra=_doc())
def specs_list(model_id: Annotated[int, Path(description="型号（系列）id")], request: Request):
    """系列下的规格，默认规格在前。平台管理员看全部；服务商管理员只看启用的型号下启用的规格（配设备时选）。"""
    with A.pool.connection() as c:
        m, full = _spec_model(c, request, model_id, None)
        return {"items": _specs(c, m["id"], full)}


@router.post("/api/admin/models/{model_id}/specs", status_code=201, tags=[T.MODELS], response_model=SpecOut, summary="新建规格",
             responses=_errs(*_SPEC_ERRS, (409, "型号已停产；后缀或完整型号重复（同系列后缀、同品牌规格型号、同品牌系列型号）"),
                             (422, "后缀只有分隔符、用法不属于该系列或已停用")), openapi_extra=_doc(True, own=True))
def spec_create(model_id: Annotated[int, Path(description="型号（系列）id")], body: SpecBody, request: Request):
    """在系列下加一条规格。完整型号不填 = 系列型号号 + 后缀。记审计 model.spec_create。"""
    with A.pool.connection() as c:
        m, _ = _spec_model(c, request, model_id, body, create=True)
        v = _spec_values(m, body)
        try:
            with c.transaction():
                _spec_lock(c, m)
                _raise_first(_check_spec(c, m, v))
                registry.ensure_default_specs(c, model_id)
                sid = _new_spec(c, request, m, v)
        except pg_errors.UniqueViolation:
            raise ApiError(409, "后缀或完整型号已存在", "already_exists") from None
        return _spec(c, model_id, sid)


@router.patch("/api/admin/models/{model_id}/specs/{spec_id}", tags=[T.MODELS], response_model=SpecOut, summary="修改规格",
              responses=_errs(*_SPEC_ERRS, (400, "字段给了 null"), (409, "后缀或完整型号重复"),
                              (422, "默认规格改了排序以外的字段；后缀只有分隔符；用法不属于该系列或已停用")), openapi_extra=_doc(True, own=True))
def spec_update(model_id: Annotated[int, Path(description="型号（系列）id")], spec_id: Annotated[int, Path(description="规格 id")],
                body: SpecPatch, request: Request):
    """改规格。默认规格（后缀空）跟随系列：型号号、额定参数请改系列，这里只能改排序。已配入的设备不受影响（设备的 rated 是配入时抄的）。
    只改后缀时完整型号不会跟着重拼，要改一起传 model_no。记审计 model.spec_update。"""
    _spec_gate()
    v = body.model_dump(exclude_unset=True)
    if any(x is None for k, x in v.items() if k != "variant_id"):
        raise ApiError(400, "除 variant_id 外的字段不能为 null", "bad_request")
    with A.pool.connection() as c:
        m, _ = _spec_model(c, request, model_id, body)
        old = _spec(c, model_id, spec_id)
        v = {k: x for k, x in v.items() if x != old[k]}
        if old["is_default"] and set(v) - {"sort"}:
            raise ApiError(422, "默认规格跟随系列，只能改排序；型号号、额定参数请改系列", "validation_failed")
        if not v:
            return old
        try:
            with c.transaction():
                _spec_lock(c, m)
                _raise_first(_check_spec(c, m, v, except_id=spec_id))
                v = {k: x for k, x in v.items() if x != old[k]}
                if not v:
                    return old
                args = {**v, "_id": spec_id, **({"rated": Jsonb(v["rated"])} if "rated" in v else {})}
                c.execute(f"UPDATE model_spec SET {', '.join(f'{k} = %({k})s' for k in v)}, updated_at = now() WHERE id = %(_id)s", args)
                _audit(c, request, "model.spec_update", "model_spec", spec_id, model_id,
                      {"model_id": model_id, "model_no": old["model_no"], "before": {k: old[k] for k in v}, "after": v})
        except pg_errors.UniqueViolation:
            raise ApiError(409, "后缀或完整型号已存在", "already_exists") from None
        return _spec(c, model_id, spec_id)


@router.post("/api/admin/models/{model_id}/specs/batch", status_code=201, tags=[T.MODELS], response_model=SpecsOut,
             summary="批量粘贴规格", responses=_errs(*_SPEC_ERRS, (409, "型号已停产，或并发写入撞了唯一约束"),
                                                     (422, "有行不对（detail 汇总，rows 逐行列出：行号从 1 起、问题），整批不写")),
             openapi_extra=_doc(True, own=True))
def spec_batch(model_id: Annotated[int, Path(description="型号（系列）id")], body: SpecBatchBody, request: Request):
    """粘贴一张规格表（≤ 200 行）一次建好。逐行按「新建规格」校验，另查本批内后缀 / 完整型号重复；全部通过才在一个事务里写入，
    有一行不对整批不写，422 的 rows 逐行列出问题。每行记一条审计 model.spec_create（via = batch）。返回本次建的规格。"""
    with A.pool.connection() as c:
        m, _ = _spec_model(c, request, model_id, body, create=True)
        try:
            with c.transaction():
                _spec_lock(c, m)
                rows = _batch_rows(c, m, body.items)
                registry.ensure_default_specs(c, model_id)
                ids = [_new_spec(c, request, m, v, via="batch") for v in rows]
        except pg_errors.UniqueViolation:
            raise ApiError(409, "后缀或完整型号已存在（可能被别人刚刚加了），请刷新后重试", "already_exists") from None
        got = {s["id"]: s for s in _specs(c, model_id, True)}
        return {"items": [got[i] for i in ids]}
