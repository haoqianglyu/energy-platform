"""工具集合：build_registry() 组装全部只读工具。"""
from __future__ import annotations

from .base import DenyAll, Registry, SafetyGate, Tool, ToolError  # noqa: F401
from .platform_api import PlatformAPI
from . import compressor, data


def build_registry(cfg, api: PlatformAPI | None = None, gate: SafetyGate | None = None) -> Registry:
    api = api or PlatformAPI(cfg.platform)
    reg = Registry(gate or DenyAll())
    for t in data.build(api, cfg.sites) + compressor.build(api, cfg.sites):
        reg.register(t)
    return reg
