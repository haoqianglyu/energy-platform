"""看板问答的领取线程（P2-12a，规划 phase2-model-ai.md 2.4 节）：serve 在 AI_CHAT=1 时另起一个线程领 agent_chat 的任务，
和巡检分线程、互不阻塞。领取 / 超时 / 条件写回都在 newco/agent/taskq.py。

本 PR 只接**假应答**（不调模型、不读平台数据）：按固定句逐步写 steps，最后 done、回答是一段固定说明，用来验证整条通道。
真实问答（找设备、锁站读数据、反问、数据来源）是 P2-12b，换掉 fake_answer 即可。
"""
from __future__ import annotations

import logging
import threading
import time

from .. import agent_chat as AC
from .taskq import QueueSpec, Task, TaskQueue

log = logging.getLogger("agent.chat")

SPEC = QueueSpec(
    table="agent_chat", channel=AC.CHANNEL,
    cols=("station_id", "user_id", "question", "session_id", "picked_device_id"),
    result_cols=frozenset({"answer", "candidates", "tools", "sources", "tokens", "cost_cny_est", "fail_reason"}),
    json_cols=frozenset({"candidates", "tools", "sources"}),
    queue_timeout_s=AC.QUEUE_TIMEOUT_S, total_timeout_s=AC.TOTAL_TIMEOUT_S, min_budget_s=AC.MIN_BUDGET_S)

FAKE_STEPS = ("understand", "find", "query", "summarize", "answer")
FAKE_ANSWER = "问答功能还在建设中：这是任务通道的测试回答，没有调用大模型，也没有读取数据。"


def fake_answer(q: TaskQueue, task: Task, sleep=time.sleep, step_delay_s: float = 0.5) -> None:
    """假应答：逐步写固定的步骤进度，最后 done。行被清理（不再是 running）就停；预算用完记 timeout。"""
    for key in FAKE_STEPS:
        if task.left_s() <= 0:
            q.fail(task.id, "timeout")
            return
        if not q.add_step(task.id, AC.step_text(key)):
            return
        sleep(step_delay_s)
    q.finish(task.id, "done", answer=FAKE_ANSWER, sources=[], tokens=0, cost_cny_est=0)


def start(conninfo: str, stop: threading.Event, handle=fake_answer) -> threading.Thread | None:
    """AI_CHAT=1 时起问答领取线程（守护线程，stop 置位后退出）；关着时不起，返回 None。"""
    if not AC.enabled():
        return None
    import psycopg
    q = TaskQueue(SPEC, lambda: psycopg.connect(conninfo, autocommit=True))
    th = threading.Thread(target=q.serve, args=(handle, stop), name="agent-chat", daemon=True)
    th.start()
    return th
