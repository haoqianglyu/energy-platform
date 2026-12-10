"""把一份孪生图文件（旧格式 version 1 或 schema 2；也认改动层）导入数据库并发布成某站的新版本（组态孪生图 PR-9a）。

走的就是管理平台「导入 JSON → 发布」两个接口的处理函数（newco.api_admin_twin.twin_import / twin_publish）：同一套权限
（--as 账号要对这个站有 twin_layout 写权限，演示账号不行）、同一套校验（格式、站码 / 租户、别站引用、编译 error → 不导）、
同一套审计（twin_layout.import + twin_layout.publish，操作人 = --as 账号，IP 记 cli）。不绕过 twin_store / 校验直接写表。

    python -m newco.twin_import 文件.json --station st-543724ea --as <平台管理员登录名> --dry-run   # 只校验，列问题
    python -m newco.twin_import 文件.json --station st-543724ea --as <平台管理员登录名>             # 导入并发布

- 幂等：当前发布的就是这份内容（同格式、JSON 相同）时什么都不做（不新建版本、不记审计），退出码 0。
- 站上已有别人的未发布草稿时不导（导入会替换草稿），要覆盖加 --replace-draft。
- 退出码：0 已发布 / 无变化 / 校验通过（--dry-run）；1 校验不通过（列出问题）；2 用法、文件、账号、权限、草稿、连库等其他问题。
- 发布后清的是本进程的布局缓存；正在运行的 api 进程按 30 秒缓存，最迟 30 秒后看板显示新版本。
连库参数同 api（DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD；在 api 容器里直接用容器的环境变量）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import psycopg


def _request(user: dict, sid: int):
    """管理接口处理函数要的那几样（登录用户、路径参数、来源 IP）。"""
    return SimpleNamespace(state=SimpleNamespace(user=user), path_params={"station_id": sid}, headers={},
                           client=SimpleNamespace(host="cli"))


def _show(issues: list[dict], out) -> None:
    for i in issues:
        where = f" {i['path']}" if i.get("path") else ""
        dev = f"（{i['device']}）" if i.get("device") else ""
        print(f"  [{i['level']}] {i['code']}{where}：{i['msg']}{dev}", file=out)


def run(path: str, station: str, login: str, *, note: str = "", dry_run: bool = False, replace_draft: bool = False,
        out=sys.stdout) -> int:
    from . import api as A
    from . import api_admin_twin as T
    from .errors import ApiError

    try:
        content = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"读不了文件：{e}", file=out)
        return 2
    if not isinstance(content, dict):
        print("文件不是 JSON 对象", file=out)
        return 2
    try:   # 连库失败（打开连接池、取连接超时 PoolTimeout 都是 psycopg.Error）：退出码 2，不和「校验不通过」混（#140 Codex 必须修 2）
        if A.pool.closed:
            A.pool.open()
        with A.pool.connection() as c:
            u = c.execute("SELECT id, login, display_name, tenant_id FROM users WHERE login = %s AND status = 'active'", (login,)).fetchone()
            s = c.execute("SELECT id FROM station WHERE " + ("id = %s" if station.isdigit() else "code = %s"),
                          (int(station) if station.isdigit() else station,)).fetchone()
    except psycopg.Error as e:
        print(f"连不上数据库：{type(e).__name__}: {e}", file=out)
        return 2
    if u is None or s is None:
        print("账号不存在或已停用" if u is None else f"项目 {station} 不存在", file=out)
        return 2
    req = _request({"id": u[0], "login": u[1], "display_name": u[2], "tenant_id": u[3]}, s[0])
    try:
        with A.pool.connection() as c:
            st, _ = T._station(c, req, True)   # 权限：同管理接口（没有写权限 403，看不到这个站 404）
            mode = T._shape(content, None, st)
            row = T._row(c, st)
            pub, pub_mode = T._published_content(c, st, row["published_id"])
            seq = T._version(c, st, vid=row["published_id"])[1] if row["published_id"] else None
        print(f"项目 {st['code']}（{st['name']}，id {st['id']}）；文件格式 {mode}；当前发布：{f'第 {seq} 版' if seq else '没有'}", file=out)
        same = json.dumps(pub, sort_keys=True) == json.dumps(content, sort_keys=True)   # 不用 ==：Python 里 True == 1、1 == 1.0
        # --dry-run 不走这个短路：照样按当前站点校验（发布后设备移了站，原文件已经不能发布，#140 Codex 必须修 1）
        if pub is not None and pub_mode == mode and same and not dry_run:
            print(f"无变化：当前发布的第 {seq} 版就是这份内容，不新建版本", file=out)
            return 0
        if row["draft"] is not None and not replace_draft:
            print(f"站上有未发布的草稿（{row['by'] or '?'}，{row['at']}）：导入会替换它。确认要覆盖时加 --replace-draft", file=out)
            if not dry_run:
                return 2
        chk = T.twin_import(st["id"], T.ImportBody(draft_rev=row["draft_rev"], content=content, check_only=True), req)
        print(f"校验通过：提醒 {chk['counts']['warn']} 条、提示 {chk['counts']['info']} 条", file=out)
        _show(chk["issues"], out)
        if dry_run:
            print("--dry-run：只校验，没有写入" + (f"（当前发布的第 {seq} 版就是这份内容，正式导入时不会新建版本）"
                                               if pub is not None and pub_mode == mode and same else ""), file=out)
            return 0
        saved = T.twin_import(st["id"], T.ImportBody(draft_rev=row["draft_rev"], content=content), req)
        v = T.twin_publish(st["id"], T.PublishBody(draft_rev=saved["draft_rev"], note=(note or f"从文件导入：{Path(path).name}")[:200]), req)
    except ApiError as e:
        if e.status_code == 422 and isinstance(e.detail, list):
            print(f"校验不通过（{e.code}），没有写入：", file=out)
            _show(e.detail, out)
            return 1
        print(f"{e.status_code} {e.code}：{e.detail}", file=out)
        return 2
    except (ValueError, psycopg.Error) as e:   # 连库失败、请求体不合法（pydantic ValidationError 是 ValueError）：不和「校验不通过」混
        print(f"出错，没有写入或只写了一半（看上面的输出和库里的草稿）：{type(e).__name__}: {e}", file=out)
        return 2
    print(f"已发布：第 {v['seq']} 版（版本 id {v['id']}，{v['mode']}），备注「{v['note']}」；审计 twin_layout.import + twin_layout.publish", file=out)
    print("运行中的 api 按 30 秒缓存布局，最迟 30 秒后看板显示新版本", file=out)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m newco.twin_import", description="把孪生图文件导入数据库并发布（同管理平台导入 → 发布）")
    ap.add_argument("file", help="孪生图 JSON 文件（旧格式 version 1、schema 2 或改动层）")
    ap.add_argument("--station", required=True, help="站码或站 id")
    ap.add_argument("--as", dest="login", required=True, help="以哪个账号操作（要有该站 twin_layout 写权限；审计记它）")
    ap.add_argument("--note", default="", help="版本备注（≤ 200 字；缺省「从文件导入：文件名」）")
    ap.add_argument("--dry-run", action="store_true", help="只校验、列问题，不写入")
    ap.add_argument("--replace-draft", action="store_true", help="站上已有未发布草稿时仍导入（替换草稿）")
    a = ap.parse_args(argv)
    try:
        return run(a.file, a.station, a.login, note=a.note, dry_run=a.dry_run, replace_draft=a.replace_draft)
    except Exception as e:  # noqa: BLE001  兜底：没接住的异常也是 2（Python 默认的 1 = 本命令的「校验不通过」，#140 Opus 细节 2）
        print(f"出错，退出：{type(e).__name__}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
