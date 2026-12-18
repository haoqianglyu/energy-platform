"""已装设备的额定值怎么跟着型号规格走（开关 MODEL_SPEC）。

device.rated 是诊断、实时页、用能分析算数用的那一份；device.spec_rated（99zzl）是上次按规格写它时规格的额定参数。
- 换了规格（更换硬件、移回时换了硬件）：replaced()，旧硬件的参数整份不留，只留现场的；
- 规格的参数后来被改了：不自动动设备，pending() 给出提示和逐项差别，人点了同步才按 synced() 写。
现场的参数（接线方式、变比、接入方式是配入表单填的；主机 / 备用是现场分工）不随型号变：
设备上有就以设备的为准、不提示；设备上没有、规格填了的，和配入时一样取规格的（同步也要人看过点了才写）。"""
from __future__ import annotations

from . import category_forms

SITE_KEYS = frozenset({"role", *category_forms.FORM_RATED_KEYS})   # 和开关 CATEGORY_FORMS 现在开没开无关：以前填的也不能丢


DRIVES = {"fixed": "定频", "vsd": "变频", "start_stop": "启停式"}   # 驱动方式 rated.drive：诊断、实时页按它分定频 / 变频
NUM_NAMES = {"rated_kw": "额定功率", "fad_m3min": "额定排气量", "tank_l": "储气罐容积"}


def rated_problems(rated: dict | None) -> list[str]:
    """存型号 / 规格的额定参数时拦下诊断用不了的值：要算数的填了非数字、驱动方式不认识。"""
    errs = [f"{NUM_NAMES[k]}（{k}）要填数字" for k in bad_numbers(rated)]
    d = (rated or {}).get("drive")
    if d is not None and not (isinstance(d, str) and d in DRIVES):
        errs.append(f"驱动方式（drive）只能是 {' / '.join(f'{k}（{v}）' for k, v in DRIVES.items())}")
    return errs


def bad_numbers(spec: dict | None) -> list[str]:
    """规格里填了、但诊断没法当数算的额定参数键（写到设备上整站的实时页和诊断都会报错，写之前拦下）。"""
    return [k for k in ("rated_kw", "fad_m3min", "tank_l") if k in (spec or {})
            and (isinstance(spec[k], bool) or not isinstance(spec[k], (int, float)))]


def replaced(rated: dict | None, spec: dict | None) -> dict:
    """换上另一个规格的硬件后的设备额定值：规格的 + 现场的。"""
    return {**(spec or {}), **{k: v for k, v in (rated or {}).items() if k in SITE_KEYS}}


def synced(rated: dict | None, seen: dict | None, spec: dict | None) -> dict:
    """同步后的设备额定值：规格里删掉的键去掉，规格现有的键覆盖；规格从没管过的键、现场的键留着。"""
    keep = {k: v for k, v in (rated or {}).items() if k in SITE_KEYS or k not in (seen or {})}
    return {**keep, **{k: v for k, v in (spec or {}).items() if k not in SITE_KEYS or k not in keep}}


def pending(rated: dict | None, seen: dict | None, spec: dict | None) -> list[dict]:
    """规格的参数在上次写设备之后改过、而且同步会改到设备 → 逐项 {key, old, new}（没有的为 None）；否则空。"""
    if seen is None or spec is None or seen == spec:
        return []
    cur, new = rated or {}, synced(rated, seen, spec)
    return [{"key": k, "old": cur.get(k), "new": new.get(k)} for k in sorted({*cur, *new}) if cur.get(k) != new.get(k)]
