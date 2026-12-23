"""孪生图 AI 建议的领取线程（规划 G4）：serve 在 TWIN_AI_SUGGEST=1 时另起一个线程领 twin_suggest 的任务，和巡检、问答、点表导入分开。
一个任务只调一次模型；回答核对后（newco/twin_suggest.clean）写回，不合格式的记 failed（model）。做法同 newco/agent/chat.py。"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace

from .. import twin_suggest as TS
from .taskq import QueueSpec, Task, TaskQueue

log = logging.getLogger("agent.twinq")
MAX_TOKENS = 4000

SPEC = QueueSpec(table="twin_suggest", channel=TS.CHANNEL, cols=("station_id", "input"),
                 result_cols=frozenset({"result", "tokens", "cost_cny_est", "fail_reason"}), json_cols=frozenset({"result"}),
                 queue_timeout_s=TS.QUEUE_TIMEOUT_S, total_timeout_s=TS.TOTAL_TIMEOUT_S, min_budget_s=TS.MIN_BUDGET_S)


class SuggestQueue(TaskQueue):
    def reap(self) -> int:
        """顺手清掉 7 天前发给模型的内容（只留结果和用量）。"""
        self._exec("UPDATE twin_suggest SET input = NULL WHERE input IS NOT NULL AND finished_at < now() - make_interval(days => %s)", (TS.KEEP_INPUT_DAYS,))
        return super().reap()


def model_cfg(m):
    """不重试（重试会让一次卡住的请求占着领取线程翻倍的时间，突破总时长）；设备多的站回答长，字数放宽。"""
    return replace(m, max_retries=0, max_tokens=max(m.max_tokens, MAX_TOKENS))


class Handler:
    def __init__(self, cfg, model=None):
        self.cfg, self.model = cfg, model

    def _model(self):
        if self.model is None:
            from .llm import OpenAICompatModel
            self.model = OpenAICompatModel(model_cfg(self.cfg.model))
        return self.model

    def __call__(self, q: TaskQueue, task: Task) -> None:
        from .insight import cost_cny
        from .llm import ModelError
        box = task.row["input"] or {}
        inp, back = box.get("input"), box.get("back")
        if not isinstance(inp, dict) or not isinstance(back, dict):
            q.fail(task.id, "internal")
            return
        try:
            r = self._model().complete(TS.messages(inp), None, timeout_s=max(1.0, task.left_s() - 2))
        except ModelError as e:
            log.warning("twin_suggest %s 模型调用失败：%s", task.id, type(e).__name__)
            q.fail(task.id, "model")
            return
        tokens, cost = int(r.usage.get("total_tokens") or 0), cost_cny(r.usage, self.cfg.insight)
        raw = TS.parse(r.content)
        if raw is None:
            q.fail(task.id, "model", tokens, cost)
            return
        q.finish(task.id, "done", result=TS.clean(raw, inp, back), tokens=tokens, cost_cny_est=cost)


def start(conninfo: str, stop: threading.Event, handle_fn=None, cfg=None) -> threading.Thread | None:
    """TWIN_AI_SUGGEST=1 时起领取线程（守护线程，stop 置位后退出）；关着时不起，返回 None。"""
    if not TS.enabled():
        return None
    import psycopg
    q = SuggestQueue(SPEC, lambda: psycopg.connect(conninfo, autocommit=True))
    th = threading.Thread(target=q.serve, args=(handle_fn or Handler(cfg), stop), name="agent-twin", daemon=True)
    th.start()
    return th
