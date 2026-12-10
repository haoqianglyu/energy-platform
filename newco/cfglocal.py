"""主机本地配置叠加：compose 把主机 ./config-local（不进 git、deploy.sh 的 rsync 不删）只读挂到 api 和 agent 的
/app/config-local，环境变量 NEWCO_CONFIG_LOCAL 指向它。没设 / 目录里没有文件 = 行为与上线前相同。

只补不盖（仓库 config/ 里有的永远以仓库为准，主机上一份旧文件盖不掉仓库后来的改动）：
- twin/<租户>/<站码>.json：仓库 config/twin 里没有这个站的布局时才用（newco/twin.py load_layout），校验同仓库文件。
  过渡手段（组态孪生图计划 §7）：新站请在管理平台发布，已有的文件用 python -m newco.twin_import 导入数据库（数据库版本优先）。
- ai-sites.yaml：在 config/agent.yaml insight.sites 之外「额外开启」AI 巡检 / 日报的站。api 的界面开关
  （newco/api_ai.py）和 agent 的巡检选站（newco/agent/config.py）读的是同一份，界面开 = 巡检实际跑。
  缺省条目会排定时巡检：agent 用平台只读账号 ai-agent 读数据，要先给 ai-agent 授权该站，否则每小时会记一条
  「巡检失败：站点总览查不到」并显示在页面上；没授权（含跨租户、目前无法授权）的站请标 patrol: false。
      sites:
        - {tenant: t-xxx, site: st-xxx}                 # 页面显示 + 定时巡检（缺省；ai-agent 须已授权该站）
        - {tenant: t-yyy, site: st-yyy, patrol: false}  # 只开页面、不排定时巡检（agent 不选它）
  哪些站开界面、哪些排定时巡检由 ai_plan() 一处算出，api 和 agent 都用它：仓库 insight.sites 优先；agent 按站码区分站，
  同一站码只能有一个租户排定时巡检，后来的同码条目（排巡检的）整条忽略并记日志。
  agent 清理进程中断遗留的 running 记录按租户清（有排巡检的站的租户），同租户里只开页面的站的遗留记录也会被清，
  和上线前对默认租户的做法一样。
  patrol 只认 true / false；写成别的类型（"no"、0…）整条忽略并记日志（不猜意图）。
坏文件 / 坏条目：记日志后忽略，不让服务起不来；同一件事的日志每小时最多一条（warn_limited）。
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

import yaml

ENV = "NEWCO_CONFIG_LOCAL"
AI_SITES = "ai-sites.yaml"
_SAFE = re.compile(r"[A-Za-z0-9_-]{1,64}")   # 同 twin._SAFE：租户 / 站码只许这些字符，挡住 ..、/、空串
log = logging.getLogger("cfglocal")
_cache: dict[str, tuple] = {}
_warned: dict[tuple, float] = {}
WARN_EVERY_S = 3600


def warn_limited(key: tuple, msg: str, *args) -> None:
    """同一 key 每小时最多记一条 WARNING（api 每个请求都会读叠加文件，不能每次都记）。"""
    now = time.monotonic()
    if key not in _warned or now - _warned[key] >= WARN_EVERY_S:
        _warned[key] = now
        log.warning(msg, *args)


def root() -> Path | None:
    d = os.environ.get(ENV, "").strip()
    return Path(d) if d else None


def _inside(r: Path, *parts: str) -> Path | None:
    """r/parts…；每段先过字符白名单，解析符号链接后仍须在 r 里面，否则 None。"""
    if not all(_SAFE.fullmatch(p or "") for p in parts[:-1]):
        return None
    f = r.joinpath(*parts)
    try:
        if not f.resolve().is_relative_to(r.resolve()):
            warn_limited(("outside", str(f)), "config-local: %s 指到目录外，忽略", f)
            return None
    except (OSError, RuntimeError) as e:     # RuntimeError：循环符号链接（Python 3.12 的 resolve 会抛）
        warn_limited(("bad-path", str(f)), "config-local: %s 解析不了（%s），忽略", f, e)
        return None
    return f


def twin_file(tenant: str | None, code: str) -> Path | None:
    """主机上的孪生布局文件；没开 / 参数不合法 / 文件不在 → None。"""
    r = root()
    if r is None or not tenant or not _SAFE.fullmatch(code or ""):
        return None
    f = _inside(r, "twin", tenant, f"{code}.json")
    return f if f is not None and f.is_file() else None


def ai_sites() -> list[tuple[str, str, bool]]:
    """额外开启 AI 巡检 / 日报的 (租户, 站码, 是否排定时巡检)。按文件修改时间缓存，坏文件 / 坏条目只在文件变了以后记一次日志。"""
    r = root()
    f = _inside(r, AI_SITES) if r is not None else None
    if f is None:
        return []
    try:
        st = f.stat()
    except OSError:
        return []      # 没有这个文件 = 没有额外开启的站
    key = (st.st_mtime_ns, st.st_size)
    if (hit := _cache.get(str(f))) and hit[0] == key:
        return hit[1]
    out: list[tuple[str, str, bool]] = []
    try:
        raw = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        items = (raw.get("sites") or []) if isinstance(raw, dict) else None
        if not isinstance(items, list):
            raise ValueError("sites 必须是列表")
        for it in items:
            t, s, pt = (it.get("tenant"), it.get("site"), it.get("patrol", True)) if isinstance(it, dict) else (None, None, None)
            if isinstance(t, str) and isinstance(s, str) and _SAFE.fullmatch(t) and _SAFE.fullmatch(s) and isinstance(pt, bool):
                if not any((t, s) == x[:2] for x in out):   # 重复条目取第一条
                    out.append((t, s, pt))
            else:
                log.warning("config-local/%s: 条目 %r 不合法（要 {tenant, site[, patrol: true|false]}），忽略", AI_SITES, it)
    except (OSError, ValueError, AttributeError, yaml.YAMLError) as e:
        log.warning("config-local/%s 读不了，整份忽略：%s", AI_SITES, e)
        out = []
    _cache[str(f)] = (key, out)
    return out


def ai_plan(base_tenant: str, base_sites) -> dict[tuple[str, str], bool]:
    """(租户, 站码) → 是否排定时巡检；不在里面 = 不开「诊断报告」界面。api 的界面开关（newco/api_ai.py）和
    agent 的巡检选站（newco/agent/config.py）都按它，两边不会不一致。
    - 仓库 config/agent.yaml insight.sites（租户 = insight.tenant）全部排巡检，叠加文件改不了它们（只补不盖）；
    - 叠加条目按顺序补：(租户, 站码) 已有的跳过；排巡检的条目，若这个站码已由别的租户排了巡检（agent 按站码区分站），
      整条忽略并记日志；只开页面的条目不受站码限制。"""
    plan: dict[tuple[str, str], bool] = {(base_tenant, c): True for c in base_sites or []}
    patrolled = {c: base_tenant for c in base_sites or []}
    for t, c, patrol in ai_sites():
        if (t, c) in plan:
            continue
        if patrol and c in patrolled:
            warn_limited(("dup-code", t, c), "config-local/%s: %s/%s 的站码已由租户 %s 排定时巡检（agent 按站码区分站），忽略",
                         AI_SITES, t, c, patrolled[c])
            continue
        plan[(t, c)] = patrol
        if patrol:
            patrolled[c] = t
    return plan
