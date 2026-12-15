"""《型号与点表规范》（docs/model-profile-spec.md）的自动检查（规划 P2-08a，原始规划 4.4）。

    lint(content, category) -> [{rule, level, where, msg}]

level：error = 不合规范（PROFILE_LINT_ENFORCE=1 时发布拦；提交公共库（P2-09a）、AI 导入 P2-28 也拦）；warn = 提醒，只给人看
（提交公共库时 range_missing、manual_missing 也算错误，在 model_review 里升，这里的级别不变）。
规则：
- validate      发布校验 registry.validate_profile 的每一条问题，一律 error（不改那段校验，发布原有判定不变）
- required_key  类别的必填测点（device_types.REQUIRED_KEYS）缺了，error；只要求当前字典 keys() 里有的 key
                （开关关着时 GATED_KEYS 的 key 发布校验本来就报「不在标准 key 字典」，再要求它就两头都是错）
- range_missing 标准字典 keys() 里的模拟量测点没写量程（range），warn（量程写了但形状不对属于 validate）；带 convert.out 的（如 4–20 mA 换算）算已写
- manual_missing / manual_version  没写手册出处（manual），或出处里看不出版本，warn
纯函数、不连库、不抛异常（型号详情对每个版本都调）。
"""
from __future__ import annotations

import os
import re

from . import registry
from .device_types import NO_RANGE_KEYS, REQUIRED_KEYS, keys

LEVELS = ("error", "warn")
# 「版本」的样子：V1.0 / v2 / Rev.3 / 版本 / 第 2 版 / 2024 年份，宽一点，只是提醒。不认裸的 x.y（DDSU666.004 是型号不是版本）
_VERSION_RE = re.compile(r"(?i)((?<![a-z])v\s*\d|(?<![a-z])rev\.?\s*\d|版本|第\s*\S{1,4}\s*版|(?<!\d)(19|20)\d{2}(?!\d))")


def enabled() -> bool:
    """型号详情带 lint 字段（默认关；关时响应和合并前逐字相同）。"""
    return os.environ.get("PROFILE_LINT", "0") == "1"


def enforce() -> bool:
    """发布时额外拦 error 级（默认关；关时发布行为和合并前相同）。"""
    return os.environ.get("PROFILE_LINT_ENFORCE", "0") == "1"


def _item(rule: str, level: str, where: str, msg: str) -> dict:
    return {"rule": rule, "level": level, "where": where, "msg": msg}


def _convert_out(p: dict) -> bool:
    """换算（convert）里写了输出量程 out: [下限, 上限]，等于写了物理量程。"""
    out = p.get("convert").get("out") if isinstance(p.get("convert"), dict) else None
    return isinstance(out, list) and len(out) == 2 and all(type(x) in (int, float) for x in out) and out[0] < out[1]


def lint(content, category: str | None) -> list[dict]:
    out = [_item("validate", "error", "content", m) for m in registry.validate_profile(content)]
    if not isinstance(content, dict):
        return out
    pts = content.get("points") if isinstance(content.get("points"), list) else []
    have = {p.get("key") for p in pts if isinstance(p, dict) and isinstance(p.get("key"), str)}
    ks = keys()
    for k in REQUIRED_KEYS.get(category or "", ()):
        if k in ks and k not in have:
            out.append(_item("required_key", "error", "points",
                             f"类别 {category} 必须有标准测点 {k}（{ks[k][1] or k}）"))
    for i, p in enumerate(pts):
        if not isinstance(p, dict):
            continue
        k = p.get("key")
        if isinstance(k, str) and k in ks and k not in NO_RANGE_KEYS and p.get("range") is None and not _convert_out(p):
            out.append(_item("range_missing", "warn", f"points[{i}]", f"测点 {k} 没写量程 range: [下限, 上限]"))
    manual = content.get("manual")
    if not isinstance(manual, str) or not manual.strip():
        out.append(_item("manual_missing", "warn", "manual", "没写出处：manual 填手册名称和版本"))
    elif not _VERSION_RE.search(manual):
        out.append(_item("manual_version", "warn", "manual", f"出处 {manual.strip()!r} 看不出手册版本"))
    return out


def errors(items: list[dict]) -> list[dict]:
    return [x for x in items if x["level"] == "error"]


def lint_templates(templates: dict[str, dict]) -> dict[str, list[dict]]:
    """pointmap.yaml 的每个模板按它的型号类别（模板头 category，缺省 type）过一遍；快照 tests/fixtures/profile_lint_pointmap.json。"""
    return {name: lint(registry.template_content(td), td.get("category") or td.get("type"))
            for name, td in templates.items()}


if __name__ == "__main__":   # python -m newco.profile_lint > tests/fixtures/profile_lint_pointmap.json（规则变了重生成快照）
    import json
    print(json.dumps(lint_templates(registry.load_templates()), ensure_ascii=False, indent=1))
