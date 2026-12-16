"""网关信任哪几把发布公钥、最低允许装哪个版本。

初始公钥在 /etc/newco-gateway/ota-keys.json（install.sh 装，格式同清单的 keys 段；release 为空 = 谁都不信）。
轮换后的公钥和最低允许版本在 /var/lib/newco-ota/trust.json，只在**确认**一个版本时更新，两样都只往前走；
试运行失败不会动它。trust.json 坏了就什么都不装（不退回初始信任，否则弄坏一个文件就能绕过最低允许版本），
现场用 install.sh --reset-ota-trust 恢复。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .verify import VERSION_RE, Rejected, check_keys, loads, vtuple

FORMAT = 1
NO_FLOOR = "0.0.0"
MAX_BLOCKED = 8


@dataclass(frozen=True)
class Trust:
    keys: tuple[str, ...]        # 现在信任的发布公钥
    keys_seq: int
    floor: str                   # 最低允许版本
    rotated: bool = False        # keys 来自清单（不是 /etc 里的初始信任）

    def after_commit(self, rel: dict) -> Trust:
        """确认了 rel 这个版本之后的信任：最低允许版本取大；清单的 keys.seq 更大才整组换公钥。重复做结果不变。"""
        floor = max(self.floor, rel["rollback_floor"], key=vtuple)
        k = rel["keys"]
        if k["seq"] > self.keys_seq:
            return Trust(tuple(k["release"]), k["seq"], floor, True)
        return Trust(self.keys, self.keys_seq, floor, self.rotated)


def _initial(path: Path) -> tuple[tuple[str, ...], int]:
    try:
        k = loads(path.read_text())
    except FileNotFoundError:
        return (), 0
    except (OSError, ValueError) as e:
        raise Rejected("trust_broken", f"{path} 读不了：{type(e).__name__}") from None
    if isinstance(k, dict) and set(k) == {"seq", "release"} and k["release"] == []:
        return (), 0
    if not check_keys(k):
        raise Rejected("trust_broken", f"{path} 内容不对")
    return tuple(k["release"]), k["seq"]


def load(initial: str | Path, path: str | Path) -> Trust:
    path = Path(path)
    try:
        d = loads(path.read_text())
    except FileNotFoundError:
        return Trust(*_initial(Path(initial)), NO_FLOOR)
    except (OSError, ValueError) as e:
        raise Rejected("trust_broken", f"{path} 读不了：{type(e).__name__}") from None
    if not (isinstance(d, dict) and set(d) == {"format", "floor", "keys"} and d["format"] == FORMAT
            and isinstance(d["floor"], str) and VERSION_RE.fullmatch(d["floor"]) and (d["keys"] is None or check_keys(d["keys"]))):
        raise Rejected("trust_broken", f"{path} 内容不对")
    if d["keys"] is None:        # 没轮换过：公钥仍以 /etc 的为准
        return Trust(*_initial(Path(initial)), d["floor"])
    return Trust(tuple(d["keys"]["release"]), d["keys"]["seq"], d["floor"], True)


def save(path: str | Path, t: Trust, fault=None) -> None:
    keys = {"seq": t.keys_seq, "release": list(t.keys)} if t.rotated else None
    write_atomic(path, json.dumps({"format": FORMAT, "floor": t.floor, "keys": keys}, sort_keys=True).encode(), fault=fault)


def write_atomic(path: str | Path, data: bytes, mode: int = 0o644, fault=None) -> None:
    """临时文件 → fsync → rename → fsync 目录：断电后要么是旧内容，要么是新内容。fault(步骤名) 给测试模拟断电。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
    if fault:
        fault(f"before_rename:{path.name}")
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record_failure(fails: dict[str, int], sha256: str) -> dict[str, int]:
    """包失败一次（回滚、自检不过）：计数加一。只留最近失败的 MAX_BLOCKED 个。确认成功后由调用方清空。"""
    out = {k: v for k, v in fails.items() if k != sha256}
    out[sha256] = fails.get(sha256, 0) + 1
    return dict(list(out.items())[-MAX_BLOCKED:])
