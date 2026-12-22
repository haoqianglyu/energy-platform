"""问答任务通道的公共约定（P2-12a，规划 phase2-model-ai.md 2.4 节、问题 N2）：api（newco/api_ai.py 建任务 / 取结果）和
agent 容器（newco/agent/chat.py 领任务）都从这里取数，两边口径一致。

- 超时只有一个起点：建任务时刻（agent_chat.created_at，库里的 now()）。queued 超过 QUEUE_TIMEOUT_S 没被领走 → failed（queue_timeout）；
  建任务起超过 TOTAL_TIMEOUT_S 仍是 queued / running → failed（timeout）。领到任务时 agent 的预算 = TOTAL − 已排队，
  不足 MIN_BUDGET_S 直接 failed、不调模型。
- 费用和频率：每站每天（站本地日期）问答估算费用合计 ≥ DAILY_CAP_CNY 元就不再建任务（单独记在 agent_chat，不和巡检共用）；
  每人每 RATE_WINDOW_S 秒最多 RATE_PER_MIN 问。
- 步骤进度：每条是程序按固定模板生成的中文短句（STEP_TEXTS），不直接用模型输出，不填用户原话、别站编码、内部 id、原始错误文本。
  带空位的模板登记在 STEP_TEMPLATES，空位只许填本站设备的「名称（位号）」（取自本轮 find_device 的结果，P2-12b）。
"""
from __future__ import annotations

import os

QUEUE_TIMEOUT_S = 60
TOTAL_TIMEOUT_S = 240
MIN_BUDGET_S = 10
DAILY_CAP_CNY = 5.0
RATE_PER_MIN = 6
RATE_WINDOW_S = 60
USER_DAILY = 200                 # 每人每天（北京时间，跨站合计，点选重问也算）；只在 AI_CHAT_SCOPE 开着时限
USAGE_MAX_TOKENS = 500           # 平台使用题一次回答的上限
CHANNEL = "agent_chat"          # NOTIFY / LISTEN 频道名，payload = 任务 id

STATUSES = ("queued", "running", "done", "need_pick", "failed", "refused")
OPEN = ("queued", "running")

# 步骤进度的固定句（键 → 文字）。P2-12a 的假应答按顺序走一遍。
STEP_TEXTS = {
    "understand": "正在识别问题",
    "files": "正在看附件",
    "find": "正在找设备",
    "query": "正在查数据",
    "summarize": "正在汇总",
    "answer": "正在生成回答",
}   # 工具出错不写步骤（12/12 线上：模型先猜了个不存在的测点，用户看到「查数据出错」；这类内部失败只给模型看）
STEP_TEMPLATES = {"query_dev": "正在查「{}」的数据"}   # 空位 = 本站设备「名称（位号）」，多台用顿号连

# 不出模型回答时给人看的固定句（P2-12b）
PICK_TEXT = "找到几台可能的设备，请点选你问的是哪一台"
PICK_NEAR_TEXT = "本站没有完全对得上的设备，下面是相近的，请点选你问的是哪一台"   # 编号或类型一台都没对上
NOT_FOUND_TEXT = "本站没有找到你说的设备，请换个说法（例如设备名称或位号）再问"
NO_DATA_TEXT = "这次没有查到可用的数据，不给数字结论；请换个说法或稍后再问"
REFUSED_TEXT = f"本站今天的 AI 问答费用已到上限（{DAILY_CAP_CNY:g} 元），明天再问"
# 范围闸（AI_CHAT_SCOPE，newco/agent/scope.py）
SCOPE_TEXT = "我只能回答本站设备、用能、告警和平台使用相关的问题"
USAGE_UNSURE_TEXT = "这个功能我不确定，请看使用手册或联系平台客服"
MIXED_TAIL = "其余内容和本站无关，这里不回答"
USER_DAILY_TEXT = f"你今天的提问次数已到上限（{USER_DAILY} 次），明天再问"
HELLO_TEXT = ("你好，我可以回答本站设备、用能、告警、报告和平台使用相关的问题，"
              "例如「1 号空压机昨天用了多少电」「怎么导出日报」。")

# 这一行是被范围闸拦下的（agent_chat.tools 第 0 条是归类，见 newco/agent/scope.py）；refused 里剩下的是费用到上限
BLOCKED_SQL = "(agent_chat.status = 'refused' AND tools->0->>'name' = 'scope' AND tools->0->'args'->>'v' = 'out') IS TRUE"
MIXED_SQL = "(tools->0->>'name' = 'scope' AND tools->0->'args'->>'v' = 'mixed') IS TRUE"
OUT_CATS = {"write": "写作翻译", "code": "编程", "chat": "闲聊", "general": "其他", "inject": "改规则"}

# failed 的原因码 → 给人看的固定说明（库里不存原始错误文本）
FAIL_TEXTS = {
    "queue_timeout": "排队超时，没有开始回答，请稍后再问",
    "timeout": "回答超时，请换个问法或稍后再问",
    "internal": "问答出错了，请稍后再问",
}


def enabled() -> bool:
    """AI 问询总开关 AI_CHAT（同 newco/devalias.enabled；agent 容器不必加载 api 的模块）。"""
    return os.environ.get("AI_CHAT", "0") == "1"


def scope_enabled() -> bool:
    """只答平台相关问题的开关 AI_CHAT_SCOPE（默认关；关着时问答和以前一样）。"""
    return os.environ.get("AI_CHAT_SCOPE", "0") == "1"


def step_text(key: str, device: str | None = None) -> str:
    """固定模板 → 状态文字；不认识的键直接报错（逼着新句子先登记）。device 只给带空位的模板。"""
    return STEP_TEMPLATES[key].format(device) if device is not None else STEP_TEXTS[key]
