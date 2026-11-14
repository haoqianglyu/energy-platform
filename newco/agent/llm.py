"""模型客户端。循环只依赖 ChatModel.complete() 这个最小接口，测试里换成假模型。

OpenAICompatModel：OpenAI 兼容 Chat Completions（百炼 compatible-mode / 平台中转 /v1 / 其他兼容厂商）。
换模型或改走平台中转只改 config/agent.yaml 的 model.base_url / model / api_key_env。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .tools.base import redact


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str          # 模型给的原始 JSON 字符串（循环负责解析 / 校验）


@dataclass
class ModelReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict = field(default_factory=dict)   # prompt_tokens / completion_tokens / total_tokens


class ModelError(Exception):
    """模型调用失败（网络 / 鉴权 / 限流 / 超时），循环据此结束并如实告诉用户。"""


class ChatModel:
    name = "base"

    def complete(self, messages: list[dict], tools: list[dict] | None, *, timeout_s: float,
                 tool_choice: str | None = None) -> ModelReply:
        raise NotImplementedError


class OpenAICompatModel(ChatModel):
    def __init__(self, cfg):
        from openai import OpenAI   # 延迟导入：单元测试 / 只用工具时不需要装 openai

        key = os.environ.get(cfg.api_key_env)
        if not key:
            raise ModelError(f"环境变量 {cfg.api_key_env} 未设置（模型 API key）")
        self.cfg = cfg
        self.name = cfg.model
        self.client = OpenAI(api_key=key, base_url=cfg.base_url, max_retries=cfg.max_retries, timeout=cfg.timeout_s)

    def complete(self, messages, tools, *, timeout_s, tool_choice=None) -> ModelReply:
        import openai

        kw = {"model": self.cfg.model, "messages": messages, "temperature": self.cfg.temperature,
              "max_tokens": self.cfg.max_tokens, "timeout": max(1.0, min(timeout_s, self.cfg.timeout_s))}
        if tools:
            kw["tools"] = tools
            kw["parallel_tool_calls"] = self.cfg.parallel_tool_calls
            if tool_choice:
                kw["tool_choice"] = tool_choice
        if self.cfg.extra_body:
            kw["extra_body"] = dict(self.cfg.extra_body)
        try:
            r = self.client.chat.completions.create(**kw)
        except openai.APITimeoutError as e:
            raise ModelError(redact(f"模型请求超时：{e}")) from e
        except openai.APIStatusError as e:   # 4xx / 5xx：带上状态码和厂商错误信息（不含 key）
            raise ModelError(redact(f"模型接口返回 {e.status_code}：{getattr(e, 'message', e)}")) from e
        except openai.APIError as e:
            raise ModelError(redact(f"模型请求失败：{e}")) from e
        if not r.choices:
            raise ModelError("模型返回空 choices")
        ch = r.choices[0]
        msg = ch.message
        calls = [ToolCall(id=tc.id or f"call_{i}", name=tc.function.name, arguments=tc.function.arguments or "")
                 for i, tc in enumerate(msg.tool_calls or []) if getattr(tc, "function", None)]
        u = r.usage
        usage = {"prompt_tokens": u.prompt_tokens, "completion_tokens": u.completion_tokens,
                 "total_tokens": u.total_tokens} if u else {}
        return ModelReply(content=msg.content, tool_calls=calls, finish_reason=ch.finish_reason, usage=usage)
