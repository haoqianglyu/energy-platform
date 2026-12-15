"""服务商把公共型号复制成自己的私有型号（P2-09b，规划 phase2-model-ai.md）。开关同 api_admin_review：MODEL_REVIEW、AGENT_MODELS 都开，关时 404。

POST /api/admin/models/{id}/copy   型号和点表都建成草稿，自己改好再发布
"""
from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Path, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from . import api as A
from . import model_review, registry
from .api_admin_models import _NORM_RE, OWN, RATE, ModelOut, _audit, _check_spec, _errs, _F, _full, _model, _new_owner, _new_spec, _no_spec_clash, _raise_first, _refs_allowed, _same_no, _writer, insert_draft, spec_enabled
from .api_admin_review import NOTE, _gate
from .apidoc import T, perm
from .errors import ApiError

router = APIRouter()


class ModelCopyBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"model_no": "XN-3300 改"}]})
    model_no: str | None = _F("新型号的厂家型号；不填 = 和公共型号相同。改了的话，以原型号开头的规格型号跟着换开头", default=None, min_length=1, max_length=80)


def _respec(spec_no: str, old: str, new: str) -> str:
    """规格的完整型号以系列型号开头的，换成新系列的开头，后面照抄。开头按查重的口径比（忽略大小写、空白、-、_）；不是这样开头的原样返回。"""
    m = re.match(r"[\s_-]*" + r"[\s_-]*".join(re.escape(ch) for ch in _NORM_RE.sub("", old)), spec_no, re.I)
    return new + spec_no[m.end():] if m else spec_no


@router.post("/api/admin/models/{model_id}/copy", status_code=201, tags=[T.MODELS], response_model=ModelOut, response_model_exclude_unset=True, summary="复制为我的型号",
             responses=_errs((404, "开关 MODEL_REVIEW 没开"), (409, "自己名下同品牌已有同号的型号或规格；或这不是公共型号；账号管着多家服务商"), (422, "型号号不对")),
             openapi_extra={**perm.admin(OWN, True), "x-rate-limit": RATE, "x-own-models": NOTE.split("；")[0] + "；源型号要是看得见的公共型号，不可见的、不存在的都是 403；平台账号 403。"})
def model_copy(model_id: Annotated[int, Path(description="公共型号 id")], body: ModelCopyBody, request: Request):
    """把公共型号复制成自己的私有型号：额定参数、启用的规格（开关 MODEL_SPEC 开时）、自己看得见的用法，加每个用法最新的已发布点表。出来的型号和点表都是草稿，改好后自己发布。
    公共型号不变，已经在用它的设备也不变。记审计 model.create，copied_from 是源型号 id。"""
    _gate()
    with A.pool.connection() as c:
        P, sc = _writer(c, request, body=body)
        if _full(sc):
            raise ApiError(403, "复制是给服务商用的，平台直接改公共型号", "forbidden")
        owner = _new_owner(sc)
        src = _model(c, model_id, False, sc)
        if c.execute("SELECT visibility FROM device_model WHERE id = %s", (model_id,)).fetchone()[0] != "public":
            raise ApiError(409, "这已经是你自己的型号，不用复制", "conflict")
        no = registry.norm_model_no(src["model_no"] if body.model_no is None else body.model_no)
        if not no:
            raise ApiError(422, "model_no: 不能只有空白", "validation_failed")
        try:
            with c.transaction():
                registry.brand_lock(c, src["brand_id"])
                # 拿独占锁等平台正在进行的修改提交完，再重看一遍：等锁时停用了的不能抄，抄到一半也不会变
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (model_review.LOCK, model_id))
                was, src = src, _model(c, model_id, False, sc)
                if (src["brand_id"], src["model_no"]) != (was["brand_id"], was["model_no"]):   # 锁的是旧品牌、默认用的是旧型号号
                    raise ApiError(409, "这个公共型号刚被改过，请刷新后重试", "state_changed")
                _refs_allowed(c, owner, src["category_code"], src["brand_id"])
                _no_spec_clash(c, src["brand_id"], no, owner)
                v = {"category_code": src["category_code"], "brand_id": src["brand_id"], "model_no": no, "name": src["name"], "rated": src["rated"],
                     "twin_template": src["twin_template"], "note": f"复制自公共型号 {src['model_no']}。{src['note']}"[:500]}
                mid = c.execute("INSERT INTO device_model (category_code, brand_id, model_no, name, rated, twin_template, note, created_by, owner_agent_id, visibility) VALUES "
                                "(%(category_code)s, %(brand_id)s, %(model_no)s, %(name)s, %(rated)s, %(twin_template)s, %(note)s, %(uid)s, %(owner)s, 'private') RETURNING id",
                                {**v, "rated": Jsonb(v["rated"]), "uid": P.user["id"], "owner": owner}).fetchone()[0]
                _audit(c, request, "model.create", "device_model", mid, mid, {**v, "owner_agent_id": owner, "copied_from": model_id})
                registry.ensure_default_specs(c, mid)
                new, variants = {"id": mid, "model_no": no, "brand_id": src["brand_id"]}, {}
                for vid, code, name, note in c.execute("SELECT id, code, name, note FROM model_variant WHERE model_id = %s AND status = 'active' AND EXISTS "
                                                           "(SELECT 1 FROM model_profile p WHERE p.variant_id = model_variant.id AND p.status = 'published') ORDER BY id",   # 没发布过点表的服务商看不见
                                                           (model_id,)).fetchall():
                    variants[vid] = c.execute("INSERT INTO model_variant (model_id, code, name, note) VALUES (%s, %s, %s, %s) RETURNING id", (mid, code, name, note)).fetchone()[0]
                    content, ver, source = c.execute("SELECT content, version, source FROM model_profile WHERE variant_id = %s AND status = 'published' ORDER BY version DESC LIMIT 1",
                                                     (vid,)).fetchone()
                    pid = insert_draft(c, request, new, variants[vid], content, f"复制自公共型号 {src['model_no']} {code} v{ver}")
                    if source != "manual":   # AI 整理的照样标「未实测」
                        c.execute("UPDATE model_profile SET source = %s WHERE id = %s", (source, pid))
                for suffix, sno, rated, vid, sort in c.execute("SELECT suffix, model_no, rated, variant_id, sort FROM model_spec WHERE model_id = %s AND suffix <> '' "
                                                               "AND status = 'active' ORDER BY sort, id", (model_id,)).fetchall() if spec_enabled() else ():
                    s = {"suffix": suffix, "model_no": _respec(sno, src["model_no"], no), "rated": rated,
                         "variant_id": variants.get(vid), "sort": sort}
                    _raise_first(_check_spec(c, new, s))
                    _new_spec(c, request, new, s)
        except pg_errors.DeadlockDetected:
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        except pg_errors.UniqueViolation:
            raise ApiError(409, f"你在该品牌下已有这个型号：{_same_no(c, src['brand_id'], no, owner)}", "already_exists") from None
        return _model(c, mid)
