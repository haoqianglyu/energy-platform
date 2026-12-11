"""问答任务通道的公共约定（P2-12a，规划 phase2-model-ai.md 2.4 节、问题 N2）：api（newco/api_ai.py 建任务 / 取结果）和
agent 容器（newco/agent/chat.py 领任务）都从这里取数，两边口径一致。

- 超时只有一个起点：建任务时刻（agent_chat.created_at，库里的 now()）。queued 超过 QUEUE_TIMEOUT_S 没被领走 → failed（queue_timeout）；
  建任务起超过 TOTAL_TIMEOUT_S 仍是 queued / running → failed（timeout）。领到任务时 agent 的预算 = TOTAL − 已排队，
  不足 MIN_BUDGET_S 直接 failed、不调模型。
- 费用和频率：每站每天（站本地日期）问答估算费用合计 ≥ DAILY_CAP_CNY 元就不再建任务（单独记在 agent_chat，不和巡检共用）；
  每人每 RATE_WINDOW_S 秒最多 RATE_PER_MIN 问。
- 步骤进度：每条是程序按固定模板生成的中文短句（STEP_TEXTS），不直接用模型输出，不填用户原话、别站编码、内部 id、原始错误文本。
  P2-12b 接真实问答时，带空位的模板（本站设备名称和位号、本站区域名、设备类型中文名、日期范围）也登记在这里。
"""
from __future__ import annotations

import os

QUEUE_TIMEOUT_S = 60
TOTAL_TIMEOUT_S = 240
MIN_BUDGET_S = 10
DAILY_CAP_CNY = 5.0
RATE_PER_MIN = 6
RATE_WINDOW_S = 60
CHANNEL = "agent_chat"          # NOTIFY / LISTEN 频道名，payload = 任务 id

STATUSES = ("queued", "running", "done", "need_pick", "failed", "refused")
OPEN = ("queued", "running")

# 步骤进度的固定句（键 → 文字）。P2-12a 的假应答按顺序走一遍；出错只写 error 这类固定句。
STEP_TEXTS = {
    "understand": "正在识别问题",
    "find": "正在找设备",
    "query": "正在查数据",
    "summarize": "正在汇总",
    "answer": "正在生成回答",
    "error": "查数据出错，已跳过",
}

# failed 的原因码 → 给人看的固定说明（库里不存原始错误文本）
FAIL_TEXTS = {
    "queue_timeout": "排队超时，没有开始回答，请稍后再问",
    "timeout": "回答超时，请换个问法或稍后再问",
    "internal": "问答出错了，请稍后再问",
}


def enabled() -> bool:
    """AI 问询总开关 AI_CHAT（同 newco/devalias.enabled；agent 容器不必加载 api 的模块）。"""
    return os.environ.get("AI_CHAT", "0") == "1"


def step_text(key: str) -> str:
    """固定模板 → 状态文字；不认识的键直接报错（逼着新句子先登记）。"""
    return STEP_TEXTS[key]
