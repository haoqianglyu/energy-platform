"""工具注册表。

- 每个工具 = 名字 + 中文描述 + 严格的参数 JSON Schema（additionalProperties: false）+ 实现函数。
- kind = "read"（只读，本期全部）或 "control"（会改变设备状态，本期一个都没有）。
- 控制类工具的预留接口：注册时必须带 SafetyGate，执行前在本地（网关）调 gate.check(tool, args)，
  不通过就拒绝，且结果里写明原因；模型永远绕不过这一步。默认 gate = DenyAll（一期只读，见大模型中转方案 §7.2）。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable

from .. import schema as jsonschema


_SECRET_ENV = re.compile(r"(KEY|TOKEN|PASSWORD|SECRET)$", re.I)
_KEY_LIKE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})")


def redact(text, limit: int = 400) -> str:
    """错误信息对外（模型 / 回答 / trace）前脱敏：替换环境变量里的密钥值和 sk- 形式的 key，并限制长度。"""
    s = str(text)
    for k, v in os.environ.items():
        if v and len(v) >= 6 and _SECRET_ENV.search(k):
            s = s.replace(v, "***")
    s = _KEY_LIKE.sub("sk-***", s)
    return s if len(s) <= limit else s[:limit] + "…"


class ToolError(Exception):
    """工具执行失败：消息会原样回给模型（不含密钥 / 内部堆栈）。"""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., object]
    kind: str = "read"            # read | control
    meta: dict = field(default_factory=dict)

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}


class SafetyGate:
    """控制类工具的本地安全检查接口（二期实现：白名单 + 网关本地硬编码限值 + 人确认）。"""

    def check(self, tool: Tool, args: dict) -> tuple[bool, str]:
        raise NotImplementedError


class DenyAll(SafetyGate):
    def check(self, tool, args):
        return False, "一期只读：不允许任何控制操作（只给建议，需人工确认后由人操作）"


class Registry:
    def __init__(self, gate: SafetyGate | None = None):
        self.tools: dict[str, Tool] = {}
        self.gate = gate or DenyAll()

    def register(self, tool: Tool) -> Tool:
        if tool.kind not in ("read", "control"):
            raise ValueError(f"unknown tool kind {tool.kind}")
        if tool.parameters.get("type") != "object" or tool.parameters.get("additionalProperties") is not False:
            raise ValueError(f"{tool.name}: 参数 schema 必须是 object 且 additionalProperties: false")
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self.tools[tool.name] = tool
        return tool

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]

    def validate(self, name: str, args) -> list[str]:
        t = self.tools.get(name)
        if t is None:
            return [f"没有名为 {name} 的工具（可用：{', '.join(self.tools)}）"]
        if not isinstance(args, dict):
            return ["参数必须是 JSON 对象"]
        return jsonschema.validate(args, t.parameters)

    def run(self, name: str, args: dict):
        """调用前必须先 validate。控制类工具先过安全检查。"""
        t = self.tools[name]
        if t.kind == "control":
            ok, why = self.gate.check(t, args)
            if not ok:
                raise ToolError(f"安全检查拒绝：{why}")
        return t.fn(**args)
