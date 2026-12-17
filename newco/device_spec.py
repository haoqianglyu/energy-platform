"""已装设备的额定值怎么跟着型号规格走（开关 MODEL_SPEC）。

device.rated 是诊断、实时页、用能分析算数用的那一份；device.spec_rated（99zzl）是上次按规格写它时规格的额定参数。
- 换了规格（更换硬件、移回时换了硬件）：replaced()，旧硬件的参数整份不留，只留现场的；
- 规格的参数后来被改了：不自动动设备，pending() 给出提示和逐项差别，人点了同步才按 synced() 写。
现场的参数（接线方式、变比、接入方式是配入表单填的；主机 / 备用是现场分工）不随型号变，以设备上的为准。"""
from __future__ import annotations

from . import category_forms

ROLE = "role"


def _site_keys() -> set[str]:
    return {ROLE, *(category_forms.FORM_RATED_KEYS if category_forms.enabled() else ())}


def replaced(rated: dict | None, spec: dict | None) -> dict:
    """换上另一个规格的硬件后的设备额定值：规格的 + 现场的。"""
    return {**(spec or {}), **{k: v for k, v in (rated or {}).items() if k in _site_keys()}}


def synced(rated: dict | None, seen: dict | None, spec: dict | None) -> dict:
    """同步后的设备额定值：规格里删掉的键去掉，规格现有的键覆盖；规格从没管过的键、现场的键留着。"""
    site = _site_keys()
    keep = {k: v for k, v in (rated or {}).items() if k in site or k not in (seen or {})}
    return {**keep, **{k: v for k, v in (spec or {}).items() if k not in site or k not in keep}}


def pending(rated: dict | None, seen: dict | None, spec: dict | None) -> list[dict]:
    """规格的参数在上次写设备之后改过、而且同步会改到设备 → 逐项 {key, old, new}（没有的为 None）；否则空。"""
    if seen is None or spec is None or seen == spec:
        return []
    cur, new = rated or {}, synced(rated, seen, spec)
    return [{"key": k, "old": cur.get(k), "new": new.get(k)} for k in sorted({*cur, *new}) if cur.get(k) != new.get(k)]
