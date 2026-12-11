"""设备别名的归一和校验（P2-11a；表见 deploy/db/init/99zq-device-alias.sql）。纯函数，不连库：接口（api_admin_alias.py）和
以后的找设备（P2-11b）共用。

归一规则和库里的 device_alias_norm() 逐字相同（tests/test_device_alias_db.py 拿同一批样例对拍）：
全角转半角（U+FF01–U+FF5E 减 0xFEE0，全角空格 U+3000 → 半角空格）→ 只把 ASCII A–Z 转小写 → 去首尾半角空格。
不用 str.lower()：它会改非 ASCII 字母（希腊、西里尔等），库里的 lower() 又跟排序规则走，两边对不上。
"""
from __future__ import annotations

import os
import unicodedata

MAX_LEN = 40          # 同库里 CHECK (char_length(alias) BETWEEN 1 AND 40)
MAX_MANUAL = 20       # 每台设备最多 20 个手工别名（learned 不算在内）
MAX_LEARNED = 20      # 每台设备最多学 20 个（P2-12b：满了就不再学，不报错）

_MAP = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}
_MAP[0x3000] = 0x20
for _c in range(ord("A"), ord("Z") + 1):
    _MAP[_c] = _c + 32
for _c in range(0xFF21, 0xFF3B):          # 全角 Ａ–Ｚ 直接到 a–z（库里先转半角再转小写，结果一样）
    _MAP[_c] = _c - 0xFEE0 + 32
_TABLE = str.maketrans(_MAP)


def enabled() -> bool:
    """AI 问询总开关 AI_CHAT（第二期 AI 线：别名、找设备、问答共用），默认关。"""
    return os.environ.get("AI_CHAT", "0") == "1"


def norm(s: str) -> str:
    """归一后的别名（查重、匹配用）。"""
    return s.translate(_TABLE).strip(" ")


def clean(s: str) -> str:
    """接口收到的别名 → 要存的原文：去首尾空白（含全角空格）；不合格抛 ValueError（中文说明）。"""
    s = s.strip()
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in s):
        raise ValueError("别名不能含控制字符、换行或不可见的格式字符")
    if not norm(s):
        raise ValueError("别名不能为空")
    if len(s) > MAX_LEN:
        raise ValueError(f"别名最多 {MAX_LEN} 个字")
    return s
