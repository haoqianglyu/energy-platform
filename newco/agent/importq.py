"""点表 AI 导入的领取线程（P2-28b，规划 phase2-model-ai.md 2.3 节）：serve 在 PROFILE_AI_IMPORT=1 时另起这个线程领
profile_import 的任务，和巡检、问答各一个线程（分钟级的导入不挡问答）。领取沿用 taskq.TaskQueue（LISTEN 加 1 秒轮询兜底、
FOR UPDATE SKIP LOCKED），换掉和 agent_chat 不同的几处（排队状态 uploaded、原因列 error、费用列 cost_cny）。文件在子进程里
解析（newco/profile_extract.py）。和 api 的约定见 newco/profile_import.py 模块说明：领任务时 running 和 started_at 一起写；
停下时 tokens / cost_cny / duration_s 按 id 无条件写（已取消也写），status 和结果列只在仍是 running 时写。
抽取和 AI 整理（P2-29a，newco/agent/profile_organize.py）是同一次处理的两段：抽完接着整理，整理完 need_review（result 有值），
抽取或整理失败 failed 带原因（抽出的 extracted 照写，方便排查）。整理中每次调用后把累计 tokens / cost_cny 写进任务（按 id，同时
看出任务是否已被取消，取消了就不再花钱）。卡住的任务（agent 中途重启）还没有清理，以后加时 cost_cny 按单次上限记。
"""
from __future__ import annotations

import logging
import threading
import time

from .. import profile_extract as PE
from .. import profile_import as PI
from . import profile_organize as PO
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
        for k in ("extracted", "result", "error"):
            if k in result:
                sets.append(f"{k} = %s")
                args.append(result[k] if k == "error" else Jsonb(result[k]))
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
                self.stop_task(task, "failed", *task.row.get("usage", (0, 0.0)), error=INTERNAL)   # 记账没写进去也要带上已花的
            except Exception:  # noqa: BLE001
                log.exception("profile_import %s 收尾失败", task.id)


NO_MODEL = "模型没有配置好（缺密钥），请联系平台"
USAGE_SQL = ("UPDATE profile_import SET tokens = GREATEST(tokens, %s), cost_cny = GREATEST(cost_cny, %s) WHERE id = %s "
             "RETURNING status")


class Handler:
    """导入线程的处理函数：取原始文件 → 子进程抽取 → AI 整理 → need_review 带 result；不能用的文件、整理失败 → failed 带原因。
    模型客户端整个线程共用，第一次用到时才建（cfg 缺省读 config/agent.yaml）；测试传假模型。"""

    def __init__(self, cfg=None, model=None, extract=PE.extract):
        self.cfg, self._model, self.extract = cfg, model, extract

    def config(self):
        if self.cfg is None:
            from .config import load
            self.cfg = load()
        return self.cfg

    def model(self):
        if self._model is None:
            from dataclasses import replace

            from .llm import OpenAICompatModel
            self._model = OpenAICompatModel(replace(self.config().model, max_tokens=PO.MAX_OUT_TOKENS,
                                                    timeout_s=PO.CALL_TIMEOUT_S, max_retries=0))   # 重试会让单次费用和时长翻倍
        return self._model

    def __call__(self, q: ImportQueue, task: Task) -> None:
        from .llm import ModelError
        r = q.fetchone("SELECT f.content, i.scope FROM profile_import_file f JOIN profile_import i ON i.id = f.import_id "
                       "WHERE f.import_id = %s", (task.id,))
        if r is None:
            q.stop_task(task, "failed", error="原始文件不见了，请重新上传")
            return
        extracted, err = self.extract(bytes(r[0]), task.row["mime"])
        if err:
            q.stop_task(task, "failed", error=err)
            return
        log.info("profile_import %s 抽取完成：%d 块", task.id, len(extracted["blocks"]))
        try:
            model = self.model()
        except ModelError as e:
            log.error("%s", e)
            q.stop_task(task, "failed", extracted=extracted, error=NO_MODEL)
            return

        def on_call(tokens: int, cost: float) -> bool:
            task.row["usage"] = (tokens, cost)   # 先记在内存里：下面这次写库失败时，异常收尾用它
            row = q.fetchone(USAGE_SQL, (tokens, cost, task.id))
            return row is not None and row[0] == "running"

        out = PO.organize(extracted, r[1], model, self.config().insight, PI.caps()["run_cap_cny"], on_call)
        task.row["usage"] = (out.tokens, out.cost)   # 含最后一次调用失败时的最坏估算；下面写库失败时异常收尾用它
        if out.error:
            q.stop_task(task, "failed", out.tokens, out.cost, extracted=extracted, error=out.error)
        else:
            q.stop_task(task, "need_review", out.tokens, out.cost, extracted=extracted, result=out.result)
            log.info("profile_import %s 整理完成：%d 行，%d tokens，%.4f 元", task.id, len(out.result["rows"]), out.tokens, out.cost)


def start(conninfo: str, stop: threading.Event, handle_fn=None, cfg=None) -> threading.Thread | None:
    """PROFILE_AI_IMPORT=1 时起导入领取线程（守护线程，stop 置位后退出）；关着时不起，返回 None。handle_fn 缺省 = Handler(cfg)。"""
    if not PI.enabled():
        return None
    handle_fn = handle_fn or Handler(cfg)
    import psycopg
    q = ImportQueue(SPEC, lambda: psycopg.connect(conninfo, autocommit=True))
    th = threading.Thread(target=q.serve, args=(handle_fn, stop), name="agent-import", daemon=True)
    th.start()
    return th
