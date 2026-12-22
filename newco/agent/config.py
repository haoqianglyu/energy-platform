"""agent 配置：config/agent.yaml（可用环境变量 NEWCO_AGENT_CONFIG 指到别的文件）。密钥只从环境变量读。"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import cfglocal

log = logging.getLogger("agent.config")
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
    base_url_env: str = "NEWCO_PLATFORM_URL"    # 设了就覆盖 base_url（云端 agent 容器：http://api:8000，内网直连不走公网）

    def url(self) -> str:
        return os.environ.get(self.base_url_env) or self.base_url


@dataclass
class LoopCfg:
    max_turns: int = 8
    tool_timeout_s: float = 40
    total_timeout_s: float = 240
    max_tool_result_chars: int = 6000
    max_context_chars: int = 40000
    keep_recent_tool_results: int = 4
    require_tool: bool = True         # False = 不查数据也可以作答（问答带了附件时：答案可能就在附件里）
    first_turn_tool_choice: str | None = None    # "required" = 每问第 1 轮必须调工具


@dataclass
class InsightCfg:
    """云端 AI 巡检 + 日报（newco/agent/insight.py、service.py）。"""
    sites: list = field(default_factory=lambda: ["st-lab-01"])   # 启用的站（一期只有实验台；模拟站先不启用）
    tenant: str = "t-demo"            # 站点所属租户（站 code 只在租户内唯一，写结果按 tenant + code 定位）
    patrol_every_hours: int = 1       # 每几小时巡检一次（从当地 0 点起对齐；1 = 每小时 HH:05；3 → 00:05、03:05 … 21:05）
    patrol_minute: int = 5            # 巡检在整点后第几分钟
    daily_at: str = "07:00"           # 每天这个时刻出前一日日报（站本地时间）
    run_timeout_s: float = 180        # 单次巡检 / 日报整体超时
    max_tokens: int = 2000            # 结构化输出那一轮的 max_tokens
    extra_tool_rounds: int = 1        # 预取之外，允许模型再补查几轮工具
    stale_after_s: float = 300        # 网关超过这么久没上报 → stale_data（不调模型）
    price_input_cny_per_m: float = 0.8     # qwen-plus 输入 元 / 百万 token（估算，以账单为准）
    price_output_cny_per_m: float = 2.0    # 输出
    daily_cap_cny: float = 10.0       # 每站每日软上限：当天已花费 ≥ 上限 → 跳过并记录 skipped
    db_user_env: str = "DB_USER"
    db_password_env: str = "DB_PASSWORD"
    site_tenants: dict = field(default_factory=dict)   # 不在 tenant 租户的站 → 所属租户（只由 config-local/ai-sites.yaml 叠加填）


@dataclass
class ScopeCfg:
    """AI 问询的范围闸（newco/agent/scope.py，开关 AI_CHAT_SCOPE）：判类用的小模型；base_url 和密钥沿用 model 段。"""
    model: str = "qwen-flash"
    max_tokens: int = 80
    timeout_s: float = 8
    price_input_cny_per_m: float = 0.15
    price_output_cny_per_m: float = 1.5
    followup_window_min: int = 30     # 同一会话里多久以内的上一问算追问
    followup_max_chars: int = 15      # 有上一问时，这么短的问题直接放行


@dataclass
class FilesCfg:
    """问 AI 的附件（newco/agent/chat_files.py，开关 AI_CHAT_FILES）：看图用的模型；base_url 和密钥沿用 model 段。"""
    vision_model: str = "qwen3.8-flash"
    max_tokens: int = 1000
    timeout_s: float = 60
    price_input_cny_per_m: float = 0.8
    price_output_cny_per_m: float = 2.7


@dataclass
class AgentCfg:
    model: ModelCfg
    platform: PlatformCfg
    loop: LoopCfg
    sites: dict
    insight: InsightCfg = field(default_factory=InsightCfg)
    chat_scope: ScopeCfg = field(default_factory=ScopeCfg)
    chat_files: FilesCfg = field(default_factory=FilesCfg)


def _build(cls, raw: dict | None):
    raw = dict(raw or {})
    known = {f for f in cls.__dataclass_fields__}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"{cls.__name__}: 未知配置项 {sorted(unknown)}")
    return cls(**raw)


def overlay_sites(ic: InsightCfg) -> InsightCfg:
    """叠加主机 config-local/ai-sites.yaml 额外开启的站：按 cfglocal.ai_plan（与 api 界面开关同一处算）只加不减；
    标了 patrol: false 的只开界面，不排定时巡检；同站码已由别的租户排巡检的条目由 ai_plan 忽略。"""
    for (tenant, code), patrol in cfglocal.ai_plan(ic.tenant, ic.sites).items():
        if not patrol or code in ic.sites:
            continue
        ic.sites = [*ic.sites, code]
        if tenant != ic.tenant:
            ic.site_tenants = {**ic.site_tenants, code: tenant}
    return ic


def load(path: str | os.PathLike | None = None) -> AgentCfg:
    p = Path(path or os.environ.get("NEWCO_AGENT_CONFIG") or DEFAULT_PATH)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return AgentCfg(model=_build(ModelCfg, raw.get("model")), platform=_build(PlatformCfg, raw.get("platform")),
                    loop=_build(LoopCfg, raw.get("loop")), sites=raw.get("sites") or {},
                    insight=overlay_sites(_build(InsightCfg, raw.get("insight"))),
                    chat_scope=_build(ScopeCfg, raw.get("chat_scope")), chat_files=_build(FilesCfg, raw.get("chat_files")))
