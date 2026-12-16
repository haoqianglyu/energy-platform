"""升级器的磁盘布局、落盘原语和状态文件。

目录和几个纯文本文件（trial/ 里的、good、fallback-ok、crashes、since-switch、busy）和守卫脚本共用，属于基础布局，
不随程序版本变。state.json 只有升级器自己看，带 format：读到不认识的格式（回滚后旧升级器读新升级器写的）当作没有，
靠磁盘上的事实收尾，见 slots.Slots.recover。
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
from pathlib import Path

from .trust import write_atomic
from .verify import loads

FORMAT = 1
PREFIX, VAR = "/opt/newco-gateway", "/var/lib/newco-ota"
PHASES = ("idle", "accepted", "downloading", "installing", "baseline", "switching", "trial", "committing", "rolling_back", "control")


def fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_file(path: Path, data: str) -> None:
    """写一个新文件并落盘（不改名：只用在还没露面的目录里）。"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def read_text(path: Path) -> str:
    """去掉首尾空白的内容；没有 / 读不了 = 空。"""
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def remove_tree(path: Path) -> None:
    """删文件或目录（不跟软链接），不在就算了。"""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass


class Layout:
    def __init__(self, prefix: str | Path = PREFIX, var: str | Path = VAR):
        self.prefix, self.var = Path(prefix), Path(var)
        self.slots, self.current = self.prefix / "slots", self.prefix / "current"
        v = self.var
        self.trial, self.trial_done, self.trial_rb = v / "trial", v / "trial.done", v / "trial.rb"
        self.good, self.fallback_ok, self.emergency, self.busy = v / "good", v / "fallback-ok", v / "emergency", v / "busy"
        self.crashes, self.since_switch, self.staging = v / "crashes", v / "since-switch", v / "staging"
        self.state, self.trust = v / "state.json", v / "trust.json"

    def slot(self, name: str) -> Path:
        return self.slots / name

    def cur(self) -> str:
        """current 指着哪个槽位；不在或不是 a / b = 空。"""
        try:
            t = os.readlink(self.current)
        except OSError:
            return ""
        return t[6:] if t in ("slots/a", "slots/b") else ""

    def complete(self, name: str) -> bool:
        """和守卫的 ok() 同一个口径。"""
        return name in ("a", "b") and (self.slot(name) / ".complete").is_file() and (self.slot(name) / "bin/gateway").is_file()

    @contextlib.contextmanager
    def lock(self):
        """和守卫共用的文件锁：只在改磁盘的那几步持有，调 systemctl 之前必须放掉（重启采集服务会先跑守卫，守卫要这把锁）。"""
        with open(self.var / "lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield


def new_state() -> dict:
    """fails = {包 sha256: 失败次数}；seen = {序号（JSON 的键，是字符串）: 指令 digest}，交给 seq_state 前转成整数；last = 上一个任务的结果。"""
    return {"format": FORMAT, "phase": "idle", "watermark": 0, "seen": {}, "fails": {}, "task": None, "last": None}


def load_state(path: Path) -> dict | None:
    """读不出来、格式不认识、形状不对都返回 None，由 recover 按磁盘重建。"""
    try:
        d = loads(path.read_bytes().decode())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("format") != FORMAT or d.get("phase") not in PHASES:
        return None
    st = {**new_state(), **d}
    ok = (isinstance(st["watermark"], int) and all(isinstance(st[k], dict) for k in ("seen", "fails"))
          and all(st[k] is None or isinstance(st[k], dict) for k in ("task", "last")) and (st["phase"] == "idle" or st["task"] is not None))
    return st if ok else None


def save_state(path: Path, st: dict, fault=None) -> None:
    write_atomic(path, json.dumps(st, ensure_ascii=False, sort_keys=True).encode(), fault=fault)
