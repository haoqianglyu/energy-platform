"""点表 AI 导入的领取线程（P2-28b，规划 phase2-model-ai.md 2.3 节）：serve 在 PROFILE_AI_IMPORT=1 时另起这个线程领
profile_import 的任务，和巡检、问答各一个线程（分钟级的导入不挡问答）。领取沿用 taskq.TaskQueue（LISTEN 加 1 秒轮询兜底、
FOR UPDATE SKIP LOCKED），换掉和 agent_chat 不同的几处（排队状态 uploaded、原因列 error、费用列 cost_cny）。文件在子进程里
解析（newco/profile_extract.py）。和 api 的约定见 newco/profile_import.py 模块说明：领任务时 running 和 started_at 一起写；
停下时 tokens / cost_cny / duration_s 按 id 无条件写（已取消也写），status 和结果列只在仍是 running 时写。
抽取成功后状态**仍是 running**（extracted 有值、result 为空）：状态里没有「抽完待整理」这一档，抽取和 AI 整理（P2-29a）是
同一次处理的两段，整理完才到 need_review。本 PR 不调模型，tokens / cost_cny 记 0；卡住的任务（agent 中途重启）还没有清理，
以后加时 cost_cny 按单次上限记。
"""
from __future__ import annotations

import logging
import threading
import time

from .. import profile_extract as PE
from .. import profile_import as PI
from .taskq import QueueSpec, Task, TaskQueue

log = logging.getLogger("agent.importq")

SPEC = QueueSpec(table="profile_import", channel=PI.CHANNEL, cols=("mime",), result_cols=frozenset(),
                 queue_timeout_s=0, total_timeout_s=0, min_budget_s=0)   # 超时清理不用（见模块说明）
INTERNAL = "处理中断（内部错误），请重新上传"
CLAIM_SQL = ("SELECT id, mime FROM profile_import WHERE status = 'uploaded' ORDER BY created_at, id LIMIT 1 "
             "FOR UPDATE SKIP LOCKED")


class ImportQueue(TaskQueue):
    def reap(self) -> int:
        return 0

    def claim(self) -> Task | None:
        c = self._c()
        with c.transaction():
            r = c.execute(CLAIM_SQL).fetchone()
            if r is None:
                return None
            c.execute("UPDATE profile_import SET status = 'running', started_at = now() WHERE id = %s", (r[0],))
        t0 = time.monotonic()
        return Task(r[0], PE.TIMEOUT_S, t0 + PE.TIMEOUT_S, {"mime": r[1], "t0": t0})   # t0：领到的时刻，算 duration_s

    def stop_task(self, task: Task, status: str = "running", tokens: int = 0, cost: float = 0.0, **result) -> bool:
        """停下时写回：用量按 id 无条件写（已取消也写），status / 结果列只在仍是 running 时写。返回结果写上没有。"""
        from psycopg.types.json import Jsonb
        dur = round(time.monotonic() - task.row["t0"], 3)
        sets, args = ["status = %s"], [status]
        for k in ("extracted", "error"):
            if k in result:
                sets.append(f"{k} = %s")
                args.append(Jsonb(result[k]) if k == "extracted" else result[k])
        if status != "running":
            sets.append("finished_at = now()")
        c = self._c()
        with c.transaction():
            c.execute("UPDATE profile_import SET tokens = GREATEST(tokens, %s), cost_cny = GREATEST(cost_cny, %s), duration_s = %s "
                      "WHERE id = %s", (tokens, cost, dur, task.id))
            n = c.execute(f"UPDATE profile_import SET {', '.join(sets)} WHERE id = %s AND status = 'running'",
                          (*args, task.id)).rowcount
        if not n:
            log.info("profile_import %s 已不是 running（被取消），结果丢弃，只记用量", task.id)
        return bool(n)

    def run_one(self, handle, task: Task) -> None:
        try:
            handle(self, task)
        except Exception:  # noqa: BLE001  原始异常不进库
            log.exception("profile_import %s 处理出错", task.id)
            try:
                self.stop_task(task, "failed", error=INTERNAL)
            except Exception:  # noqa: BLE001
                log.exception("profile_import %s 收尾失败", task.id)


def handle(q: ImportQueue, task: Task, extract=PE.extract) -> None:
    """取原始文件 → 子进程抽取 → 写 extracted（状态留 running，等 P2-29a 整理）；不能用的文件 → failed 带原因。"""
    r = q.fetchone("SELECT content FROM profile_import_file WHERE import_id = %s", (task.id,))
    if r is None:
        q.stop_task(task, "failed", error="原始文件不见了，请重新上传")
        return
    extracted, err = extract(bytes(r[0]), task.row["mime"])
    if err:
        q.stop_task(task, "failed", error=err)
    else:
        q.stop_task(task, extracted=extracted)
        log.info("profile_import %s 抽取完成：%d 块", task.id, len(extracted["blocks"]))


def start(conninfo: str, stop: threading.Event, handle_fn=handle) -> threading.Thread | None:
    """PROFILE_AI_IMPORT=1 时起导入领取线程（守护线程，stop 置位后退出）；关着时不起，返回 None。"""
    if not PI.enabled():
        return None
    import psycopg
    q = ImportQueue(SPEC, lambda: psycopg.connect(conninfo, autocommit=True))
    th = threading.Thread(target=q.serve, args=(handle_fn, stop), name="agent-import", daemon=True)
    th.start()
    return th
