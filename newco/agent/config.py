"""agent 配置：config/agent.yaml（可用环境变量 NEWCO_AGENT_CONFIG 指到别的文件）。密钥只从环境变量读。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "agent.yaml"


@dataclass
class ModelCfg:
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    model: str = "qwen-plus"
    api_key_env: str = "DASHSCOPE_API_KEY"
    temperature: float = 0.2
    max_tokens: int = 1500
    timeout_s: float = 60
    max_retries: int = 1
    parallel_tool_calls: bool = True
    extra_body: dict = field(default_factory=dict)


@dataclass
class PlatformCfg:
    base_url: str = "https://iot.cosyhome.com.cn"
    user_env: str = "NEWCO_API_USER"
    password_env: str = "NEWCO_API_PASSWORD"
    timeout_s: float = 30
    default_site: str = "st-lab-01"


@dataclass
class LoopCfg:
    max_turns: int = 8
    tool_timeout_s: float = 40
    total_timeout_s: float = 240
    max_tool_result_chars: int = 6000
    max_context_chars: int = 40000
    keep_recent_tool_results: int = 4
    first_turn_tool_choice: str | None = None    # "required" = 每问第 1 轮必须调工具


@dataclass
class AgentCfg:
    model: ModelCfg
    platform: PlatformCfg
    loop: LoopCfg
    sites: dict


def _build(cls, raw: dict | None):
    raw = dict(raw or {})
    known = {f for f in cls.__dataclass_fields__}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"{cls.__name__}: 未知配置项 {sorted(unknown)}")
    return cls(**raw)


def load(path: str | os.PathLike | None = None) -> AgentCfg:
    p = Path(path or os.environ.get("NEWCO_AGENT_CONFIG") or DEFAULT_PATH)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return AgentCfg(model=_build(ModelCfg, raw.get("model")), platform=_build(PlatformCfg, raw.get("platform")),
                    loop=_build(LoopCfg, raw.get("loop")), sites=raw.get("sites") or {})
