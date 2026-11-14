"""工具参数的 JSON Schema 校验（只实现工具定义里用到的子集：type / properties / required / additionalProperties /
enum / minimum / maximum / minLength / maxLength / pattern / items / minItems / maxItems）。

返回错误列表（中文），空列表 = 通过。错误原样回给模型，让它自己改参数重试。
"""
from __future__ import annotations

import re

_TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool,
    "integer": int, "number": (int, float), "null": type(None),
}


def _type_ok(v, t) -> bool:
    if isinstance(t, list):
        return any(_type_ok(v, x) for x in t)
    if t in ("integer", "number") and isinstance(v, bool):   # bool 是 int 的子类，排除
        return False
    if t == "integer" and isinstance(v, float):
        return v.is_integer()
    return isinstance(v, _TYPES[t])


def validate(value, schema: dict, path: str = "参数") -> list[str]:
    errs: list[str] = []
    t = schema.get("type")
    if t is not None and not _type_ok(value, t):
        return [f"{path} 类型应为 {t}，实际是 {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path} 只能取 {schema['enum']}，实际是 {value!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path} 不能小于 {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path} 不能大于 {schema['maximum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path} 长度不能小于 {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append(f"{path} 长度不能大于 {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path} 格式不对（应匹配 {schema['pattern']}），实际是 {value!r}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path} 至少 {schema['minItems']} 项")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path} 最多 {schema['maxItems']} 项")
        if "items" in schema:
            for i, x in enumerate(value):
                errs += validate(x, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for k in schema.get("required") or []:
            if k not in value:
                errs.append(f"缺少必填参数 {k}")
        if schema.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errs.append(f"未知参数 {k}（可用：{', '.join(props) or '无'}）")
        for k, sub in props.items():
            if k in value:
                errs += validate(value[k], sub, k)
    return errs
