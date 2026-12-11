"""agent 容器领任务的通用代码（P2-12a，规划 phase2-model-ai.md 问题 N2）：api 往任务表插一行（queued）并 NOTIFY，
agent 的一个线程 LISTEN 加 1 秒轮询兜底，FOR UPDATE SKIP LOCKED 领走（running），处理函数逐步写进度、最后写结果。
问答（newco/agent/chat.py，表 agent_chat）先用；以后点表 AI 导入另起一个线程、另一张表，同样用这个类。

任务表要有这些列：id、status（queued / running / …… / failed）、created_at、started_at、finished_at、steps（jsonb 数组）、
fail_reason、tokens、cost_cny_est。

- 超时只有一个起点：created_at（库里的 now()，不用本机时钟）。queued 超过 queue_timeout_s 没被领走 → failed（queue_timeout）；
  建任务起超过 total_timeout_s 仍没结束 → failed（timeout）。清理由领取线程做（reap，每轮一次）。
- 领到任务时预算 = total_timeout_s − 已排队时长（库里算），不足 min_budget_s 直接 failed、不交给处理函数。
- 写结果一律 `UPDATE … WHERE id = … AND status = 'running'`：已被清理置成 failed 的，更新 0 行，这次结果丢弃，
  只把已花的 tokens 和费用补记上（只增不减）。
- 一个 TaskQueue 一条长连接（LISTEN 也在它上面），只在本线程用；连接断了下一轮重连。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

log = logging.getLogger("agent.taskq")


@dataclass(frozen=True)
class QueueSpec:
    table: str                       # 任务表
    channel: str                     # NOTIFY 频道
    cols: tuple[str, ...]            # 领到任务时带给处理函数的列
    result_cols: frozenset[str]      # finish() 可以写的结果列（status / finished_at / fail_reason 之外）
    queue_timeout_s: float
    total_timeout_s: float
    min_budget_s: float
    json_cols: frozenset[str] = frozenset()   # 其中 jsonb 列（写入时包成 Jsonb）


@dataclass
class Task:
    id: int
    budget_s: float                  # 本次运行预算（秒）
    deadline: float                  # time.monotonic() 的截止时刻
    row: dict

    def left_s(self) -> float:
        return self.deadline - time.monotonic()


class TaskQueue:
    def __init__(self, spec: QueueSpec, connect: Callable):
        """connect() → 新的 psycopg 连接（autocommit=True）。"""
        from psycopg import sql
        self.spec, self._connect, self._sql = spec, connect, sql
        self.t = sql.Identifier(spec.table)
        self.conn = None

    # ------------------------------------------------------------------ 连接
    def _c(self):
        if self.conn is None or self.conn.closed:
            self.conn = self._connect()
            self.conn.execute(self._sql.SQL("LISTEN {}").format(self._sql.Identifier(self.spec.channel)))
        return self.conn

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None

    def _exec(self, q, args=()):
        return self._c().execute(q, args)

    # ------------------------------------------------------------------ 清理 / 领取
    def reap(self) -> int:
        """排队超时、总时长超时的置 failed。返回改了几行。"""
        q = self._sql.SQL(
            "UPDATE {t} SET status = 'failed', finished_at = now(), "
            "  fail_reason = CASE WHEN status = 'queued' AND created_at >= now() - make_interval(secs => %(total)s) "
            "                     THEN 'queue_timeout' ELSE 'timeout' END "
            "WHERE status IN ('queued', 'running') AND (created_at < now() - make_interval(secs => %(total)s) "
            "  OR (status = 'queued' AND created_at < now() - make_interval(secs => %(queue)s)))").format(t=self.t)
        return self._exec(q, {"total": self.spec.total_timeout_s, "queue": self.spec.queue_timeout_s}).rowcount or 0

    def claim(self) -> Task | None:
        """领一个最早的 queued（别的领取者正锁着的跳过）→ running。排队已超时 / 预算不足的就地置 failed，接着领下一个。"""
        sp = self.spec
        sel = self._sql.SQL(
            "SELECT id, extract(epoch FROM now() - created_at)::float8, {cols} FROM {t} WHERE status = 'queued' "
            "ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED").format(
            t=self.t, cols=self._sql.SQL(", ").join(map(self._sql.Identifier, sp.cols)))
        c = self._c()
        while True:
            with c.transaction():
                r = c.execute(sel).fetchone()
                if r is None:
                    return None
                tid, waited = r[0], float(r[1])
                budget = sp.total_timeout_s - waited
                # 按问答现在的数字（排队 60 / 总 240 / 最少 10 秒）预算不会不足 10 秒；这一支留给排队上限更长的任务表
                if waited > sp.queue_timeout_s or budget < sp.min_budget_s:
                    c.execute(self._sql.SQL("UPDATE {t} SET status = 'failed', finished_at = now(), fail_reason = %s "
                                            "WHERE id = %s").format(t=self.t),
                              ("queue_timeout" if waited > sp.queue_timeout_s else "timeout", tid))
                    log.warning("%s %s 排队 %.1f s，不再处理", sp.table, tid, waited)
                    continue
                c.execute(self._sql.SQL("UPDATE {t} SET status = 'running', started_at = now() WHERE id = %s").format(t=self.t),
                          (tid,))
            return Task(tid, budget, time.monotonic() + budget, dict(zip(sp.cols, r[2:])))

    # ------------------------------------------------------------------ 写进度 / 结果（都只写 running 的行）
    def add_step(self, tid: int, text: str) -> bool:
        """追加一条步骤进度 {at, text}。行已不是 running（被清理）→ False，处理函数应就此停下。
        text 只能来自 newco/agent_chat.py 的固定模板（现在靠调用方守；P2-12b 接模型时改成传模板键和空位、由那里拼句）。"""
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        q = self._sql.SQL("UPDATE {t} SET steps = steps || jsonb_build_array(jsonb_build_object('at', %s::text, 'text', %s::text)) "
                          "WHERE id = %s AND status = 'running'").format(t=self.t)
        return bool(self._exec(q, (at, text, tid)).rowcount)

    def finish(self, tid: int, status: str, **fields) -> bool:
        """写最终结果。0 行（已被清理置成 failed）→ 丢弃结果，只补记 tokens / cost_cny_est，返回 False。"""
        from psycopg.types.json import Jsonb
        bad = set(fields) - self.spec.result_cols
        if bad:
            raise ValueError(f"{self.spec.table} 不能写这些列：{sorted(bad)}")
        sets = [self._sql.SQL("status = %s"), self._sql.SQL("finished_at = now()")]
        args: list = [status]
        for k, v in fields.items():
            col = self._sql.Identifier(k)   # 用量只增不减：已补记过的（以后逐步记账）不会被收尾时的 0 盖掉
            sets.append(self._sql.SQL("{c} = GREATEST({c}, %s)" if k in ("tokens", "cost_cny_est") else "{c} = %s").format(c=col))
            args.append(Jsonb(v) if k in self.spec.json_cols and v is not None else v)
        q = self._sql.SQL("UPDATE {t} SET {sets} WHERE id = %s AND status = 'running'").format(
            t=self.t, sets=self._sql.SQL(", ").join(sets))
        if self._exec(q, (*args, tid)).rowcount:
            return True
        if fields.get("tokens") or fields.get("cost_cny_est"):
            self.add_usage(tid, int(fields.get("tokens") or 0), float(fields.get("cost_cny_est") or 0))
        log.warning("%s %s 已不是 running（超时被清理），结果丢弃", self.spec.table, tid)
        return False

    def fail(self, tid: int, reason: str, tokens: int = 0, cost: float = 0.0) -> bool:
        return self.finish(tid, "failed", fail_reason=reason, tokens=tokens, cost_cny_est=cost)

    def add_usage(self, tid: int, tokens: int, cost: float) -> None:
        """迟到的结果也花了钱：tokens / 费用只增不减，不改状态。"""
        q = self._sql.SQL("UPDATE {t} SET tokens = GREATEST(tokens, %s), cost_cny_est = GREATEST(cost_cny_est, %s) "
                          "WHERE id = %s").format(t=self.t)
        self._exec(q, (tokens, cost, tid))

    def fetchone(self, q: str, args=()):
        """处理函数在同一条连接上查一行（例如问答读站名和当日费用）。"""
        return self._exec(q, args).fetchone()

    # ------------------------------------------------------------------ 线程主循环
    def run_one(self, handle: Callable, task: Task) -> None:
        """交给处理函数；它抛异常或没写结果就返回 → failed（internal），不把异常文本写进库。"""
        try:
            handle(self, task)
        except Exception:  # noqa: BLE001
            log.exception("%s %s 处理出错", self.spec.table, task.id)
        try:   # 只在仍是 running 时生效（处理函数已写结果的不动）
            q = self._sql.SQL("UPDATE {t} SET status = 'failed', finished_at = now(), fail_reason = 'internal' "
                              "WHERE id = %s AND status = 'running'").format(t=self.t)
            if self._exec(q, (task.id,)).rowcount:
                log.warning("%s %s 处理函数没写结果 → failed", self.spec.table, task.id)
        except Exception:  # noqa: BLE001
            log.exception("%s %s 收尾失败", self.spec.table, task.id)

    def serve(self, handle: Callable, stop: threading.Event, poll_s: float = 1.0, retry_s: float = 5.0) -> None:
        """LISTEN 到通知或每 poll_s 秒醒一次：先清理超时，再把能领的都领完。库连不上 → 等 retry_s 秒重连。"""
        log.info("%s 领取线程启动（频道 %s，排队上限 %g s，总时长 %g s）", self.spec.table, self.spec.channel,
                 self.spec.queue_timeout_s, self.spec.total_timeout_s)
        while not stop.is_set():
            try:
                if (n := self.reap()):
                    log.warning("%s 超时 %d 条 → failed", self.spec.table, n)
                while not stop.is_set() and (task := self.claim()) is not None:
                    self.run_one(handle, task)
                for _ in self._c().notifies(timeout=poll_s, stop_after=1):
                    pass
            except Exception:  # noqa: BLE001  库断了等：关掉连接，过一会重连
                log.exception("%s 领取线程出错，%g 秒后重连", self.spec.table, retry_s)
                self.close()
                stop.wait(retry_s)
        self.close()
        log.info("%s 领取线程退出", self.spec.table)
