"""型号提交公共库：提交、撤回、提交记录（P2-09a），平台审核（P2-09b）；规划 phase2-model-ai.md。开关 MODEL_REVIEW（默认关，另要 AGENT_MODELS 开），关时 404。
检查和取证的规则在 model_review.py。

POST /api/admin/models/{id}/submissions            提交自己的私有型号；检查或实测没过存成 need_fix，过了存成 pending
POST /api/admin/model-submissions/{sid}/withdraw   撤回待审核的
GET  /api/admin/model-submissions[?model_id=&status=&page=]   提交记录：服务商看自己的，平台看全部
GET  /api/admin/model-submissions/{sid}            审核详情（只给平台）
POST /api/admin/model-submissions/{sid}/approve    通过：型号原地转公共，归平台维护
POST /api/admin/model-submissions/{sid}/reject     驳回，必填意见
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from . import api as A
from . import authz, listing, model_review, model_vis, registry
from .api_admin_models import FEATURE, OWN, RATE, ConfirmBody, _audit, _brand_dup, _errs, _F, _full, _iso, _storable, _writer
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

router = APIRouter()
GAP_S = 30   # 同一型号两次提交至少隔这么久：取证要查 24 小时的数据
EVIDENCE_LOCK = 7209   # pg_try_advisory_lock(7209, 0)：取证排他（命名空间同 model_review.LOCK 7208）
Status = Literal["need_fix", "pending", "approved", "rejected", "withdrawn"]
_OFF = (404, "开关 MODEL_REVIEW 没开（整组接口当作不存在）")
NOTE = "开关 MODEL_REVIEW、AGENT_MODELS（都默认关）都开时可用；服务商管理员只限自己的私有型号，公共的、别家的、不存在的都是 403。"


_EX = {"id": 3, "model_id": 41, "model_no": "XN-3300", "agent_id": 7, "agent_name": "示例服务商", "status": "need_fix", "submitted_at": "2026-12-15T10:00:00+08:00", "reviewed_at": None,
       "review_comment": "", "problems": ["点表 default v2：测点 freq_hz 没写量程 range: [下限, 上限]"], "lint_report": [], "evidence": None}


class SubmissionOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    id: int = _F("提交单 id")
    model_id: int = _F("型号 id")
    model_no: str = _F("厂家型号")
    agent_id: int = _F("提交的服务商 id")
    agent_name: str = _F("提交的服务商")
    status: Status = _F("need_fix 没过，按 problems 改好再提交 / pending 待审核 / approved 通过 / rejected 驳回 / withdrawn 已撤回")
    submitted_at: str = _F("提交时间")
    reviewed_at: str | None = _F("审核时间")
    review_comment: str = _F("审核意见")
    problems: list[str] = _F("没过的原因，一条一句；过了的为空")
    lint_report: list[dict[str, Any]] = _F("每个已发布点表版本的规范检查：profile_id、variant、version、items（同型号详情的 lint，量程、出处没写的算 error）")
    evidence: dict[str, Any] | None = _F("实测证据：thresholds 门槛、from / to 时间段、profiles 每个版本的设备和测点（verified 够门槛、incomplete 时间到了没查完、ratio 有效率、bad_ratio 不好的数据占比、min / max、"
                                         "in_range 是否都在量程内）；规范没过时不取，为 null")


class SubmissionsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX], "page": 1, "page_size": 20, "total": 1}]})
    items: list[SubmissionOut] = _F("新的在前")
    page: int = _F("页码")
    page_size: int = _F("每页条数")
    total: int = _F("总数")


def _gate() -> None:
    if not model_review.enabled():
        raise ApiError(404, "提交公共库未开启（MODEL_REVIEW）", "feature_disabled")


_SQL = ("SELECT s.id, s.model_id, m.model_no, s.status, s.submitted_at, s.reviewed_at, s.review_comment, s.lint_report, s.evidence, s.agent_id, a.name "
        "FROM model_submission s JOIN device_model m ON m.id = s.model_id JOIN agent a ON a.id = s.agent_id")


def _out(r) -> dict:
    d = dict(zip(("id", "model_id", "model_no", "status", "submitted_at", "reviewed_at", "review_comment", "lint_report", "evidence", "agent_id", "agent_name"), r))
    return {**d, "submitted_at": _iso(r[4]), "reviewed_at": _iso(r[5]),
            "problems": model_review.lint_problems(r[7]) + ((r[8] or {}).get("problems") or []) if r[3] == "need_fix" else []}


@router.post("/api/admin/models/{model_id}/submissions", status_code=201, tags=[T.MODELS], response_model=SubmissionOut, summary="提交型号到公共库",
             responses=_errs((400, "缺 confirm"), _OFF, (409, "已有待审核的提交；型号没启用或没有已发布的点表；取证期间型号被改了"),
                             (429, f"同一型号 {GAP_S} 秒内提交过，或正在给别的型号取证"), (503, "实测数据没查完")),
             openapi_extra={**perm.admin(OWN, True), "x-rate-limit": f"同一型号 {GAP_S} 秒一次。", "x-own-models": NOTE})
def submission_create(model_id: Annotated[int, Path(description="型号 id")], body: ConfirmBody, request: Request):
    """服务商把自己的私有型号提交给平台审核，通过后整个型号（规格、用法、已发布的点表）公开给所有服务商，由平台维护。confirm 必须为 true。
    先按《型号与点表规范》查每个已发布版本，再从自己项目里取最近 24 小时的实测数据；没过的存成 need_fix、problems 写明原因，改好后重新提交；
    过了的存成 pending，待审核期间不能改这个型号，要改先撤回。记审计 model.submit。"""
    _gate()
    with A.pool.connection() as c:
        P, _ = _writer(c, request, model_id, submitting=True)
        if body.confirm is not True:
            raise ApiError(400, "confirm: 必须为 true", "confirm_required")
        snap, ps = model_review.load(c, model_id)   # 下面的判断都用这里的值，建单前再比一次快照
        m = snap["model"]
        if not m:   # 只有平台账号会走到这里
            raise ApiError(404, "model not found", "not_found")
        owner, category, no = m["owner_agent_id"], m["category_code"], m["model_no"]
        if m["visibility"] != "private" or not model_vis.is_mine(c, P.require_admin_scope(OWN, True), model_id):
            raise ApiError(403, "只有型号所属的服务商能提交", "out_of_scope")
        if c.execute("SELECT 1 FROM model_submission WHERE model_id = %s AND status = 'pending'", (model_id,)).fetchone():
            raise ApiError(409, "这个型号已经在待审核了", "already_exists")
        if c.execute("SELECT 1 FROM model_submission WHERE model_id = %s AND submitted_at > now() - make_interval(secs => %s)", (model_id, GAP_S)).fetchone():
            raise ApiError(429, f"刚提交过，{GAP_S} 秒后再试", "rate_limited", headers={"Retry-After": str(GAP_S)}, extra={"retry_after_s": GAP_S})
        if m["status"] != "active" or not ps:
            raise ApiError(409, "型号启用、至少有一份已发布的点表后才能提交", "conflict")
        report, ev = model_review.lint(ps, category), None
        bad = model_review.lint_problems(report)
        if not bad:
            # 取证要查一天的数据，最长 20 秒、一直占着一条数据库连接（接口一共 4 条）：全平台同时只跑一个
            if not c.execute("SELECT pg_try_advisory_lock(%s, 0)", (EVIDENCE_LOCK,)).fetchone()[0]:
                raise ApiError(429, "正在给别的型号取实测数据，半分钟后再试", "rate_limited", headers={"Retry-After": str(GAP_S)}, extra={"retry_after_s": GAP_S})
            try:
                ev = model_review.evidence(c, owner, category, ps, datetime.now(UTC))
            finally:
                c.execute("SELECT pg_advisory_unlock(%s, 0)", (EVIDENCE_LOCK,))
        st = "need_fix" if bad or ev["problems"] else "pending"
        try:
            with c.transaction():
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (model_review.LOCK, model_id))   # 等服务商正在进行的修改提交完，再比对快照
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (model_review.BRAND_LOCK, m["brand_id"]))
                if model_review.snapshot(c, model_id) != snap:
                    raise ApiError(409, "检查期间型号被改了，请重新提交", "state_changed")
                sid = c.execute("INSERT INTO model_submission (model_id, agent_id, submitted_by, status, snapshot, lint_report, evidence) "
                                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                                (model_id, owner, P.user["id"], st, Jsonb(snap), Jsonb(report), Jsonb(ev) if ev else None)).fetchone()[0]
                _audit(c, request, "model.submit", "model_submission", sid, model_id, {"model_id": model_id, "model_no": no, "status": st})
        except pg_errors.UniqueViolation:
            raise ApiError(409, "这个型号已经在待审核了", "already_exists") from None
        except pg_errors.DeadlockDetected:
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        return _out(c.execute(_SQL + " WHERE s.id = %s", (sid,)).fetchone())


@router.post("/api/admin/model-submissions/{submission_id}/withdraw", tags=[T.MODELS], response_model=SubmissionOut, summary="撤回提交",
             responses=_errs((400, "缺 confirm"), _OFF, (409, "不是待审核状态")),
             openapi_extra={**perm.admin(OWN, True), "x-rate-limit": RATE, "x-own-models": NOTE})
def submission_withdraw(submission_id: Annotated[int, Path(description="提交单 id")], body: ConfirmBody, request: Request):
    """撤回待审核的提交，之后可以继续改型号、再提交。只有型号所属的服务商能撤。记审计 model.submit_withdraw。"""
    _gate()
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope(OWN, True)
        r = c.execute("SELECT model_id FROM model_submission WHERE id = %s", (submission_id,)).fetchone()
        if not r or not model_vis.is_mine(c, sc, r[0]):
            raise ApiError(403, "只能撤回自己的提交", "out_of_scope")
        if body.confirm is not True:
            raise ApiError(400, "confirm: 必须为 true", "confirm_required")
        try:
            with c.transaction():
                if not c.execute("UPDATE model_submission SET status = 'withdrawn' WHERE id = %s AND status = 'pending' RETURNING id", (submission_id,)).fetchone():
                    raise ApiError(409, "这张提交单不是待审核状态", "state_changed")
                _audit(c, request, "model.submit_withdraw", "model_submission", submission_id, r[0], {"model_id": r[0]})
        except pg_errors.DeadlockDetected:
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        return _out(c.execute(_SQL + " WHERE s.id = %s", (submission_id,)).fetchone())


@router.get("/api/admin/model-submissions", tags=[T.MODELS], response_model=SubmissionsOut, summary="提交记录",
            responses=_errs(_OFF), openapi_extra={**perm.admin(FEATURE), "x-rate-limit": RATE})
def submissions_list(request: Request, model_id: int | None = Query(None, description="只看这个型号的"),
                     status: Status | None = Query(None, description="只看这个状态的"),
                     params: listing.PageParams = Depends(listing.page_params)):
    """服务商看自己名下的提交，平台看全部，新的在前。"""
    _gate()
    with A.pool.connection() as c:
        own = model_vis.owners(authz.principal(c, request).require_admin_scope(FEATURE))
        cond = (" WHERE (%(own)s::bigint[] IS NULL OR s.agent_id = ANY(%(own)s::bigint[])) AND (%(m)s::bigint IS NULL OR s.model_id = %(m)s::bigint)"
                " AND (%(st)s::text IS NULL OR s.status = %(st)s::text)")
        args = {"own": own, "m": model_id, "st": status, "n": params.page_size, "o": params.offset}
        total = c.execute("SELECT count(*) FROM model_submission s" + cond, args).fetchone()[0]
        rows = c.execute(_SQL + cond + " ORDER BY s.id DESC LIMIT %(n)s OFFSET %(o)s", args).fetchall()
        return {"items": [_out(r) for r in rows], "page": params.page, "page_size": params.page_size, "total": total}


# ---------- 平台审核（P2-09b） ----------
class SimilarModelOut(BaseModel):
    id: int = _F("型号 id")
    model_no: str = _F("厂家型号")
    name: str = _F("名称")
    status: str = _F("draft / active / retired")
    brand_id: int = _F("品牌 id")
    brand_name: str = _F("品牌")
    same_no: bool = _F("true = 系列或规格的型号号和这个型号相同；在同一个公共品牌下就通过不了")


class ProfileNoteOut(BaseModel):
    profile_id: int = _F("点表版本 id")
    variant: str = _F("用法编码")
    version: int = _F("版本号")
    note: str = _F("备注")


class SubmissionDetailOut(SubmissionOut):
    snapshot: dict[str, Any] = _F("提交时的内容：model、brand、specs、variants、profiles（点表版本 id 和内容哈希）")
    changed: list[str] = _F("提交后被改过的部分（型号、品牌、规格、用法、已发布的点表），不为空就通过不了；只在待审核时算，其余状态为空")
    brand_private: bool = _F("型号现在挂在服务商的私有品牌下：通过时要选品牌转公共还是并入公共品牌")
    similar: list[SimilarModelOut] = _F("公共库里型号号相同的，和同品牌下型号号相近的，最多 20 个；同品牌默认按型号现在的品牌，给了参数 brand_id 按那个品牌")
    profile_notes: list[ProfileNoteOut] = _F("已发布点表版本里写了备注的。备注通过后也公开，审核时看看有没有客户名、项目名")


class SubmissionApproveBody(ConfirmBody):
    brand: Literal["publish", "merge"] | None = _F("私有品牌怎么处理：publish 品牌也转公共 / merge 并入 brand_id；型号已在公共品牌下的不填", default=None)
    brand_id: int | None = _F("merge 时并入的公共品牌 id", default=None, ge=1, le=2**31 - 1)
    comment: str = _F("审核意见，可空，服务商看得到", default="", max_length=1000)


class SubmissionRejectBody(ConfirmBody):
    comment: str = _F("驳回原因，必填，服务商看得到", max_length=1000)


_REVIEW = {**perm.admin(FEATURE, True), "x-rate-limit": RATE}
_GONE = (404, "提交单不存在；或开关 MODEL_REVIEW 没开")
_Sid = Annotated[int, Path(description="提交单 id")]


def _reviewer(c, request: Request, body: ConfirmBody | None = None) -> authz.Principal:
    P = authz.principal(c, request)
    if not _full(P.require_admin_scope(FEATURE, True)):
        raise ApiError(403, "只有平台能审核", "forbidden")
    if body is not None:
        _storable(body)
        if body.confirm is not True:
            raise ApiError(400, "confirm: 必须为 true", "confirm_required")
    return P


def _submission(c, sid: int):
    r = c.execute(_SQL + " WHERE s.id = %s", (sid,)).fetchone()
    if not r:
        raise ApiError(404, "submission not found", "not_found")
    return r


def _close(c, P, sid: int, status: str, comment: str) -> None:
    """先改提交单：和撤回、另一位审核人互斥，后到的 409。"""
    if not c.execute("UPDATE model_submission SET status = %s, reviewed_by = %s, reviewed_at = now(), review_comment = %s WHERE id = %s AND status = 'pending' RETURNING id",
                     (status, P.user["id"], comment.strip(), sid)).fetchone():
        raise ApiError(409, "这张提交单不是待审核状态", "state_changed")


@router.get("/api/admin/model-submissions/{submission_id}", tags=[T.MODELS], response_model=SubmissionDetailOut, summary="审核详情",
            responses=_errs(_GONE), openapi_extra=_REVIEW)
def submission_detail(submission_id: _Sid, request: Request, brand_id: int | None = Query(None, ge=1, le=2**31 - 1, description="打算并入的公共品牌：similar 按它找相近的")):
    """只给平台：提交时的内容、规范检查、实测证据，提交后有没有被改过，公共库里有没有同号、相近的型号。点表内容看型号详情。"""
    _gate()
    with A.pool.connection() as c:
        _reviewer(c, request)
        r = _submission(c, submission_id)
        snap = c.execute("SELECT snapshot FROM model_submission WHERE id = %s", (submission_id,)).fetchone()[0]
        bid, private = c.execute("SELECT b.id, b.owner_agent_id IS NOT NULL FROM device_model m JOIN device_brand b ON b.id = m.brand_id WHERE m.id = %s", (r[1],)).fetchone()
        return {**_out(r), "snapshot": snap, "changed": model_review.changed(snap, model_review.snapshot(c, r[1])) if r[3] == "pending" else [],
                "brand_private": private, "similar": model_review.similar(c, r[1], brand_id or bid),
                "profile_notes": [dict(zip(("profile_id", "variant", "version", "note"), x)) for x in c.execute(
                    "SELECT p.id, v.code, p.version, p.note FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
                    "WHERE p.model_id = %s AND p.status = 'published' AND p.note <> '' ORDER BY v.id, p.version DESC", (r[1],))]}


@router.post("/api/admin/model-submissions/{submission_id}/approve", tags=[T.MODELS], response_model=SubmissionOut, summary="通过提交",
             responses=_errs((400, "缺 confirm"), _GONE, (409, "不是待审核状态；提交后型号被改过；公共库同品牌已有同号型号或规格；和已有公共品牌重名；品牌或类别已停用"),
                             (422, "私有品牌没说怎么处理，或并入的品牌不对")), openapi_extra=_REVIEW)
def submission_approve(submission_id: _Sid, body: SubmissionApproveBody, request: Request):
    """整个型号（规格、用法、已发布的点表）原地转成公共的，归平台维护，原服务商不能再改；在用的设备不受影响。没有撤销。
    挂在私有品牌下的要选：brand = publish 品牌也转公共（其余挂在它下面的私有型号仍是私有的），merge 并入已有的公共品牌 brand_id。
    同号的不做合并，409 写明撞了谁。记审计 model.approve，记在提交的服务商名下。"""
    _gate()
    with A.pool.connection() as c:
        P = _reviewer(c, request, body)
        r = _submission(c, submission_id)
        mid, agent = r[1], r[9]
        if (body.brand == "merge") != (body.brand_id is not None):
            raise ApiError(422, "brand_id: 只在 brand = merge 时填，也必须填", "validation_failed")
        try:
            with c.transaction():
                _close(c, P, submission_id, "approved", body.comment)
                old = c.execute("SELECT brand_id FROM device_model WHERE id = %s", (mid,)).fetchone()[0]
                for b in sorted({old, body.brand_id or old}):   # 锁的顺序同改型号：品牌查重锁 → 型号行 → 7208 → 7210
                    registry.brand_lock(c, b)
                c.execute("SELECT 1 FROM device_model WHERE id = %s FOR UPDATE", (mid,))
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (model_review.LOCK, mid))
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (model_review.BRAND_LOCK, old))
                brand = _approve_brand(c, mid, old, body)
                snap = c.execute("SELECT snapshot FROM model_submission WHERE id = %s", (submission_id,)).fetchone()[0]
                diff = model_review.changed(snap, model_review.snapshot(c, mid))
                if diff:
                    raise ApiError(409, f"提交后{'、'.join(diff)}被改过，和检查时的不一样，请驳回后让服务商重新提交", "state_changed")
                hit = next((x for x in model_review.similar(c, mid, brand) if x["same_no"] and x["brand_id"] == brand), None)
                if hit:
                    raise ApiError(409, f"公共库里「{hit['brand_name']}」已有同号的型号或规格：{hit['model_no']}", "already_exists")
                if body.brand == "publish":
                    c.execute("UPDATE device_brand SET owner_agent_id = NULL, updated_at = now() WHERE id = %s", (brand,))
                # 先转公共再换品牌：一句里一起改，规格会先带着旧归属换到新品牌下，可能撞上这家自己的私有规格
                c.execute("UPDATE device_model SET visibility = 'public', owner_agent_id = NULL, updated_at = now() WHERE id = %s", (mid,))
                if brand != old:
                    c.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (brand, mid))
                audit(c, request, "model.approve", "model_submission", submission_id,
                      {"model_id": mid, "model_no": r[2], "brand": body.brand, "brand_id": brand, "brand_id_before": old, "comment": body.comment.strip()}, agent_id=agent)
        except pg_errors.UniqueViolation:
            raise ApiError(409, "公共库同品牌下已有同号的型号或规格", "already_exists") from None
        except pg_errors.DeadlockDetected:
            raise ApiError(409, "型号正被其他操作使用，请稍后重试", "state_changed") from None
        return _out(_submission(c, submission_id))


def _approve_brand(c, mid: int, old: int, body: SubmissionApproveBody) -> int:
    """通过后型号挂在哪个品牌下；不合适就报错。只查不改：改要等快照比对过。"""
    code, name, aliases, owner = c.execute("SELECT code, name, aliases, owner_agent_id FROM device_brand WHERE id = %s", (old,)).fetchone()
    if owner is None and body.brand:
        raise ApiError(422, "型号已经在公共品牌下，不用选品牌怎么处理", "validation_failed")
    if owner is not None and not body.brand:
        raise ApiError(422, "型号挂在服务商的私有品牌下，请选品牌转公共或并入已有的公共品牌", "validation_failed")
    if body.brand == "publish":
        _brand_dup(c, [code, name, *aliases], None, except_id=old)
    new = body.brand_id or old
    r = c.execute("SELECT owner_agent_id, status FROM device_brand WHERE id = %s FOR SHARE", (new,)).fetchone()
    if body.brand == "merge" and (not r or r[0] is not None):
        raise ApiError(422, "brand_id: 要选一个公共品牌", "validation_failed")
    cat = c.execute("SELECT g.status FROM device_category g JOIN device_model m ON m.category_code = g.code WHERE m.id = %s FOR SHARE OF g", (mid,)).fetchone()[0]
    if r[1] != "active" or cat != "active":
        raise ApiError(409, "品牌或类别已停用，通过了别人也看不到，请先启用", "conflict")
    return new


@router.post("/api/admin/model-submissions/{submission_id}/reject", tags=[T.MODELS], response_model=SubmissionOut, summary="驳回提交",
             responses=_errs((400, "缺 confirm"), _GONE, (409, "不是待审核状态"), (422, "没写原因")), openapi_extra=_REVIEW)
def submission_reject(submission_id: _Sid, body: SubmissionRejectBody, request: Request):
    """驳回，原因必填；型号不动，服务商改好后可以重新提交。记审计 model.reject，记在提交的服务商名下。"""
    _gate()
    with A.pool.connection() as c:
        P = _reviewer(c, request, body)
        r = _submission(c, submission_id)
        if not body.comment.strip():
            raise ApiError(422, "comment: 请写驳回原因", "validation_failed")
        with c.transaction():
            _close(c, P, submission_id, "rejected", body.comment)
            audit(c, request, "model.reject", "model_submission", submission_id, {"model_id": r[1], "model_no": r[2], "comment": body.comment.strip()}, agent_id=r[9])
        return _out(_submission(c, submission_id))
