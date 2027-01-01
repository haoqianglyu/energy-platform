"""云端 AI 巡检调度（compose 服务 agent：python -m newco.agent serve）。

- 每 patrol_every_hours 小时（默认 1 = 每小时 HH:05；从当地 0 点起对齐，3 → 00:05、03:05 … 21:05）对 insight.sites 里的每个站巡检一次；每天 {daily_at}（默认 07:00）出前一日日报。
- 先占位再跑：开始时插 status=running（调度产出按时段唯一，agent_insight_sched_uniq → 两个进程不会重复跑、不重复花钱），
  结束后更新成 ok / failed / stale_data / skipped。已有记录（含失败）就不再跑 → 失败不重试，不会重试风暴；
  进程重启后只补当前这一个时段（当前小时的巡检、昨天的日报），不补更早的；遗留 running 超过 10 分钟标 failed。
- 单次整体超时 insight.run_timeout_s（默认 180 s）：运行器的 deadline 提前 10 s，工具 / 模型请求都按剩余时间收紧、
  模型客户端不重试（max_retries=0）；守护线程到 180 s 整点判超时、通知运行器取消，迟到的结果丢弃。
- AI_CHAT=1 时另起问答领取线程（newco/agent/chat.py，表 agent_chat），和巡检分线程、互不阻塞；关着时不起。
- PROFILE_AI_IMPORT=1 时另起点表导入领取线程（newco/agent/importq.py，表 profile_import），文件在子进程里解析，再交给模型整理（P2-29a）；关着时不起。
- 计量：每次运行记 tokens 和估算费用（超时 / 输出不合格 / 崩溃也记已花的）；每站当日已花费 ≥ daily_cap_cny（默认 10 元）→ 跳过并记 skipped。
"""
from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import date as date_cls, datetime, timedelta
from zoneinfo import ZoneInfo

from .insight import InsightRunner, RunOutcome, cost_cny
from .tools import timeutil as tu

log = logging.getLogger("agent.service")


def patrol_slot(now: datetime, minute: int, every_h: int = 1) -> datetime:
    """now 所在的（最近一个已到的）巡检时刻：从当地 0 点起每 every_h 小时的 HH:minute（3 h → 00:05、03:05 … 21:05）。"""
    every_h = max(1, int(every_h))
    t = now.replace(hour=now.hour - now.hour % every_h, minute=minute, second=0, microsecond=0)
    return t if t <= now else t - timedelta(hours=every_h)


def next_patrol(now: datetime, minute: int, every_h: int = 1) -> datetime:
    return patrol_slot(now, minute, every_h) + timedelta(hours=max(1, int(every_h)))


def daily_time(day: date_cls, hhmm: str, tz) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


class Service:
    def __init__(self, cfg, runner_factory, store, now=tu.now, sleep=None):
        """runner_factory(站码) → InsightRunner（每次新建：线程池、HTTP 会话不跨任务共享，超时遗留的线程不影响下一次）。"""
        self.cfg, self.ic = cfg, cfg.insight
        self.make_runner, self.store, self.now = runner_factory, store, now
        self.stop = threading.Event()
        self.sleep = sleep or (lambda s: self.stop.wait(s))
        self.grace_s = 10.0                  # 运行器的 deadline 比整体超时提前这么久，守护线程在整体超时整点判超时
        self.attempted: set[tuple] = set()   # 本进程已尝试过的 (kind, site, 时段)：写库失败时也不会每分钟重跑

    # ------------------------------------------------------------------ 一次任务
    def run_job(self, site: str, kind: str, trigger: str, period_start: datetime, period_end: datetime,
                fn_name: str, *args) -> tuple[int | None, RunOutcome]:
        """先占位（status=running，调度时段唯一）再跑，结束后更新。抢不到占位（该时段已有记录）→ 不跑。"""
        iid = self.store.claim(site, kind, trigger, period_start, period_end)
        if iid is None:
            log.info("%s %s %s 时段 %s 已有记录，跳过", site, kind, trigger, period_start.isoformat(timespec="minutes"))
            return None, RunOutcome("skipped", {"site": site, "kind": kind, "status": "skipped", "summary": "该时段已有记录",
                                                "findings": [], "basis": [], "tokens": 0, "cost_cny_est": 0})
        out = None
        finished = threading.Event()
        try:
            spent = self.store.spent_today(site)
            if spent >= self.ic.daily_cap_cny:
                out = RunOutcome("skipped", {"site": site, "kind": kind, "time": self.now().isoformat(timespec="seconds"),
                                             "summary": f"今日 AI 费用估算已达软上限（{spent:.2f} / {self.ic.daily_cap_cny:g} 元），本次跳过",
                                             "findings": [], "basis": [], "spent_today_cny": round(spent, 4),
                                             "tokens": 0, "cost_cny_est": 0, "status": "skipped"})
                log.warning("%s %s skipped: budget %.2f >= %.2f", site, kind, spent, self.ic.daily_cap_cny)
            else:
                out = self._execute(site, kind, fn_name, *args, iid=iid, finished=finished)
        except Exception as e:  # noqa: BLE001  预算查询等出错：占位行也要收尾
            log.exception("%s %s failed before run", site, kind)
            out = self._failed(site, kind, f"内部错误：{type(e).__name__}: {e}", "内部错误", {}, None, 0.0)
        finally:
            if out is None:
                out = self._failed(site, kind, "内部错误：未产出结果", "内部错误", {}, None, 0.0)
            try:
                self._finish_retry(iid, out)
            finally:
                finished.set()
        log.info("%s %s %s → %s (id %s, %s tokens, ¥%s, %.1f s)", site, kind, trigger, out.status, iid,
                 out.payload.get("tokens"), out.payload.get("cost_cny_est"), out.duration_s)
        return iid, out

    def _finish_retry(self, iid: int, out: RunOutcome, attempts: int = 3) -> None:
        """写结果（已付费的结果不能因为库短暂抖动丢掉）：同一行重试几次，不重跑模型。仍失败 → 留 running，10 分钟后标 failed。"""
        for i in range(attempts):
            try:
                self.store.finish(iid, out)
                return
            except Exception:  # noqa: BLE001
                log.exception("id %s finish failed (attempt %d/%d)", iid, i + 1, attempts)
                if i + 1 < attempts:
                    self.sleep(2.0 * (i + 1))
        raise RuntimeError(f"id {iid} 结果写库失败")

    def _late_usage(self, iid, runner, finished: threading.Event) -> None:
        """超时后迟到返回的模型请求也花了钱：等失败记录写完，再把运行器账本里的 token / 费用补记上（只增不减，状态仍是 failed）。"""
        if iid is None or runner is None or not hasattr(self.store, "add_usage"):
            return
        finished.wait(60)
        u = dict(getattr(runner, "usage", None) or {})
        if not u.get("prompt_tokens") and not u.get("completion_tokens"):
            return
        try:
            tokens = int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)
            self.store.add_usage(iid, tokens, cost_cny(u, self.ic), u)
        except Exception:  # noqa: BLE001
            log.exception("id %s late usage update failed", iid)

    def _failed(self, site, kind, reason, error_kind, usage, model, duration_s) -> RunOutcome:
        """失败结果：已发生的 token / 费用照记（usage 来自运行器的实时账本）。"""
        u = {"prompt_tokens": int(usage.get("prompt_tokens") or 0), "completion_tokens": int(usage.get("completion_tokens") or 0),
             "model_calls": int(usage.get("model_calls") or 0)}
        return RunOutcome("failed", {"site": site, "kind": kind, "time": self.now().isoformat(timespec="seconds"),
                                     "summary": f"{'巡检' if kind == 'patrol' else '日报'}未完成（{reason}）",
                                     "findings": [], "basis": [], "status": "failed", "error_kind": error_kind,
                                     "tokens": u["prompt_tokens"] + u["completion_tokens"], "usage": u, "model": model,
                                     "cost_cny_est": cost_cny(u, self.ic), "duration_s": duration_s},
                          usage=u, error=reason[:300], duration_s=duration_s)

    def _execute(self, site: str, kind: str, fn_name: str, *args, iid: int | None = None,
                 finished: threading.Event | None = None) -> RunOutcome:
        """在线程里跑运行器；整体 run_timeout_s 到点就判超时（运行器自己的 deadline 提前 grace_s 收尾），
        超时后通知运行器取消（不再发新的模型 / 工具请求），迟到的结果丢弃。"""
        box: dict = {}
        limit = self.ic.run_timeout_s
        inner = max(limit / 2, limit - self.grace_s)

        def work():
            runner = None
            try:
                runner = self.make_runner(site)
                box["runner"] = runner
                box["out"] = getattr(runner, fn_name)(*args, deadline_s=inner)
            except Exception as e:  # noqa: BLE001
                log.exception("%s %s crashed", site, kind)
                box["err"] = e
            finally:
                if runner is not None and hasattr(runner, "close"):
                    try:
                        runner.close()
                    except Exception:  # noqa: BLE001
                        pass
                if box.get("abandoned"):
                    self._late_usage(iid, runner, finished or threading.Event())

        t0 = time.monotonic()
        th = threading.Thread(target=work, name=f"agent-{kind}-{site}", daemon=True)
        th.start()
        th.join(limit)
        if not th.is_alive() and "out" in box:
            return box["out"]
        runner = box.get("runner")
        usage = dict(getattr(runner, "usage", None) or {})
        model = getattr(getattr(runner, "model", None), "name", None)
        if th.is_alive():
            box["abandoned"] = True
            if runner is not None and hasattr(runner, "cancel"):
                try:
                    runner.cancel()
                except Exception:  # noqa: BLE001
                    pass
            return self._failed(site, kind, f"超时（> {limit:.0f} s）", "超时", usage, model, round(time.monotonic() - t0, 1))
        err = box.get("err")
        return self._failed(site, kind, f"内部错误：{type(err).__name__}: {err}", "内部错误", usage, model,
                            round(time.monotonic() - t0, 1))

    def patrol(self, site: str, trigger: str = "schedule", slot: datetime | None = None):
        now = self.now()
        slot = slot or now
        return self.run_job(site, "patrol", trigger, slot - timedelta(hours=self.every_h), slot, "patrol", site, now)

    @property
    def every_h(self) -> int:
        return max(1, int(getattr(self.ic, "patrol_every_hours", 1) or 1))

    def daily(self, site: str, day: date_cls, trigger: str = "schedule"):
        _, _, tz = self.store.station(site)
        z = ZoneInfo(tz)
        d0 = datetime(day.year, day.month, day.day, tzinfo=z)
        return self.run_job(site, "daily_report", trigger, d0, d0 + timedelta(days=1), "daily_report", site, day)

    # ------------------------------------------------------------------ 调度
    def licensed_sites(self, now: datetime) -> list[str]:
        """insight.sites 去掉年费许可已停（suspended / archive_due）的站；只在 LICENSE_ENFORCE=1 时生效。
        未开通（not_activated，跟进阶段还没签合同）不是欠费停用，不跳过，和其他非停用状态一样照常巡检（跟进阶段的站一般也还没配进巡检）。
        每站每小时记一条日志；读许可失败时不拦（宁可多跑，不因查询故障停掉巡检）。"""
        from .. import license
        sites = self._product_sites(now)
        if not license.enforce():
            return sites
        out = []
        for site in sites:
            try:
                st = self.store.license_state(site)
            except Exception as e:   # noqa: BLE001
                key = ("license-err", site, now.replace(minute=0, second=0, microsecond=0))
                if key not in self.attempted:   # 每站每小时一条（叠加了库里没有的站时每分钟都会走到这里）
                    self.attempted.add(key)
                    log.warning("%s 读年费许可失败，照常巡检：%s", site, e)
                st = "active"
            if st in license.BLOCKED:
                key = ("license", site, now.replace(minute=0, second=0, microsecond=0))
                if key not in self.attempted:
                    self.attempted.add(key)
                    log.warning("%s 年费许可 %s，跳过 AI 巡检和日报（LICENSE_ENFORCE=1）", site, st)
                continue
            out.append(site)
        return out

    def _product_sites(self, now: datetime) -> list[str]:
        """insight.sites 去掉没开通设备运维（ops）的站：诊断报告（AI 巡检和日报）属于设备运维（newco/products.py 的 PAGE_PRODUCT["report"]），
        没开通的项目看不到报告，巡检只花钱。只在 PRODUCT_ENFORCE=1 时生效（和接口拦截同一个开关，开关关时行为不变）。
        没有许可行（products = None）按两个都开，不跳过；读失败时不拦（宁可多跑）。每站每小时记一条日志。"""
        from .. import products
        if not products.enforce():
            return list(self.ic.sites)
        out = []
        hour = now.replace(minute=0, second=0, microsecond=0)
        for site in self.ic.sites:
            try:
                ok = products.allowed(self.store.products(site), "report")
            except LookupError:   # 库里没有这个站（config-local 叠加了不存在的站）：放过，由后面的 _site_ok 统一记日志、跳过
                ok = True
            except Exception as e:   # noqa: BLE001
                if ("product-err", site, hour) not in self.attempted:
                    self.attempted.add(("product-err", site, hour))
                    log.warning("%s 读开通模块失败，照常巡检：%s", site, e)
                ok = True
            if not ok:
                if ("product", site, hour) not in self.attempted:
                    self.attempted.add(("product", site, hour))
                    log.warning("%s 没开通设备运维模块，跳过 AI 巡检和日报（PRODUCT_ENFORCE=1）", site)
                continue
            out.append(site)
        return out

    def due_jobs(self, now: datetime) -> list[tuple]:
        """当前该跑而还没有记录的任务：(kind, site, 时段键)。只看当前时段，不补更早的。年费许可已停的站、没开通设备运维的站（开关开时）跳过。"""
        jobs = []
        sites = self.licensed_sites(now)
        slot = patrol_slot(now, self.ic.patrol_minute, self.every_h)
        if now - slot < timedelta(hours=self.every_h, minutes=-5):   # 已经快到下一个时段就不补了
            for site in sites:
                if self._site_ok(site, now, lambda: not self.store.exists(site, "patrol", slot - timedelta(hours=self.every_h))):
                    jobs.append(("patrol", site, slot))
        today = now.date()
        if now >= daily_time(today, self.ic.daily_at, now.tzinfo):
            y = today - timedelta(days=1)

            def daily_due(site):
                _, _, tz = self.store.station(site)
                return not self.store.exists(site, "daily_report", datetime(y.year, y.month, y.day, tzinfo=ZoneInfo(tz)))
            for site in sites:
                if self._site_ok(site, now, lambda: daily_due(site)):
                    jobs.append(("daily", site, y))
        return jobs

    def _site_ok(self, site: str, now: datetime, check) -> bool:
        """一个站查不到（如 config-local 叠加了不存在的站）/ 查询出错：只跳过这个站，不拖垮整轮调度。
        每站每小时记一次日志，带堆栈（编程错误也查得到）；同一小时内其余的不再记。"""
        try:
            return bool(check())
        except Exception as e:   # noqa: BLE001
            key = ("lookup", site, now.replace(minute=0, second=0, microsecond=0))
            if key not in self.attempted:
                self.attempted.add(key)
                log.warning("%s 本轮跳过（查站 / 查记录失败）：%s", site, e, exc_info=True)
            return False

    def next_wake(self, now: datetime) -> datetime:
        n1 = next_patrol(now, self.ic.patrol_minute, self.every_h)
        d = daily_time(now.date(), self.ic.daily_at, now.tzinfo)
        n2 = d if d > now else daily_time(now.date() + timedelta(days=1), self.ic.daily_at, now.tzinfo)
        return min(n1, n2)

    def tick(self) -> int:
        n = 0
        try:
            if (k := self.store.reap_stale()):
                log.warning("遗留 running %d 条（超过 10 分钟）→ failed", k)
        except Exception:  # noqa: BLE001
            log.exception("reap_stale failed")
        for kind, site, key in self.due_jobs(self.now()):
            if self.stop.is_set():
                break
            if (kind, site, key) in self.attempted:
                continue
            self.attempted.add((kind, site, key))
            try:
                if kind == "patrol":
                    self.patrol(site, "schedule", key)
                else:
                    self.daily(site, key, "schedule")
            except Exception:  # noqa: BLE001  一个站 / 一次任务出错不影响调度
                log.exception("%s %s failed to run/record", kind, site)
            n += 1
        return n

    def serve(self):
        now = self.now()
        log.info("agent 调度启动：站点 %s，每 %d 小时（0 点起）的 :%02d 巡检，下次 %s；每天 %s 日报，单次超时 %.0f s，每站日上限 %.1f 元",
                 self.ic.sites, self.every_h, self.ic.patrol_minute,
                 next_patrol(now, self.ic.patrol_minute, self.every_h).isoformat(timespec="minutes"),
                 self.ic.daily_at, self.ic.run_timeout_s, self.ic.daily_cap_cny)
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001  库连不上等：等下一轮
                log.exception("tick failed")
            now = self.now()
            wait = max(1.0, min(60.0, (self.next_wake(now) - now).total_seconds() + 1))
            self.sleep(wait)
        log.info("agent 调度退出")


def insight_model(cfg):
    """巡检 / 日报用的模型客户端：结构化输出那一轮要的 token 多一些（insight.max_tokens）。"""
    from dataclasses import replace

    from .llm import OpenAICompatModel
    # max_retries=0：SDK 重试会让一次请求的耗时翻倍、突破整体超时；巡检失败就记 failed，下个时段再来
    return OpenAICompatModel(replace(cfg.model, max_tokens=cfg.insight.max_tokens, max_retries=0))


def insight_runner(cfg, api, station_id: int, site: str, model, store=None) -> InsightRunner:
    """一次巡检 / 日报的运行器：工具的请求一律锁在 station_id 这个站（和占位、落库用的是同一个 id）。
    不能拿站码去请求：平台把纯数字当站 id、告警接口把 all 当「全部可见站」，这样的站码会读到别的站。"""
    from .chat import SiteLock
    from .tools import build_registry
    r = InsightRunner(cfg, build_registry(cfg, SiteLock(api, station_id, site, None)), model, store=store)
    r.api = api          # close() 时关掉 HTTP 会话
    return r


def build_service(cfg) -> Service:
    from .llm import ModelError
    from .store import Store
    from .tools.platform_api import PlatformAPI

    store = Store(cfg.insight)

    def factory(site: str):
        try:
            model = insight_model(cfg)
        except ModelError as e:   # 缺 key：照样跑（预取 + 判数据过期），到模型这步记 failed
            log.error("%s", e)
            model = None
        return insight_runner(cfg, PlatformAPI(cfg.platform), store.station(site)[0], site, model, store)

    return Service(cfg, factory, store)


def main_serve(cfg) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    svc = build_service(cfg)
    signal.signal(signal.SIGTERM, lambda *_: svc.stop.set())
    signal.signal(signal.SIGINT, lambda *_: svc.stop.set())
    from . import chat
    th = chat.start(svc.store.conninfo, svc.stop, cfg=cfg)   # AI_CHAT=1：问答领取线程，和巡检分线程
    if th is not None:
        log.info("问答领取线程已启动（AI_CHAT=1）")
    from . import importq
    if importq.start(svc.store.conninfo, svc.stop, cfg=cfg) is not None:   # PROFILE_AI_IMPORT=1：点表导入领取线程，和巡检、问答分线程
        log.info("点表导入领取线程已启动（PROFILE_AI_IMPORT=1）")
    from . import twinq
    if twinq.start(svc.store.conninfo, svc.stop, cfg=cfg) is not None:   # TWIN_AI_SUGGEST=1：孪生图建议领取线程
        log.info("孪生图建议领取线程已启动（TWIN_AI_SUGGEST=1）")
    svc.serve()
    if th is not None:
        th.join(3)   # 让手上的一问收尾（compose stop_grace_period 5 s）；没收完的由超时规则置 failed
    return 0
