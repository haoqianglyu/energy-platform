"""对时状态（树莓派没有 RTC 电池：开机时间来自 fake-hwclock，NTP 同步前墙钟可能差几小时到几天）。

Linux：adjtimex(2) 只读查询（modes = 0），返回 TIME_ERROR(5) 或 status 带 STA_UNSYNC 即「未同步」。
systemd-timesyncd / chrony 同步成功后内核会清掉 STA_UNSYNC（timedatectl 的 NTPSynchronized 也是读这个）。
非 Linux（开发机）或 mode = assume_synced：一律当已同步。
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys

log = logging.getLogger("timesync")

TIME_ERROR = 5
STA_UNSYNC = 0x0040


class _Timex(ctypes.Structure):
    # struct timex 前两个字段：unsigned int modes; long offset; ... status 在第 7 个位置（见 <sys/timex.h>）。
    # 只用 modes / status，其余字段留足空间（内核结构 208 字节左右）。
    _fields_ = [("modes", ctypes.c_uint), ("offset", ctypes.c_long), ("freq", ctypes.c_long),
                ("maxerror", ctypes.c_long), ("esterror", ctypes.c_long), ("status", ctypes.c_int),
                ("_rest", ctypes.c_byte * 512)]


class TimeSync:
    def __init__(self, mode: str = "auto"):
        """mode: auto（Linux 查内核，否则当已同步）/ assume_synced / assume_unsynced（测试用）。"""
        self.mode = mode
        self._adjtimex = None
        if mode == "auto" and sys.platform.startswith("linux"):
            try:
                libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
                self._adjtimex = libc.adjtimex
                self._adjtimex.argtypes = [ctypes.POINTER(_Timex)]
                self._adjtimex.restype = ctypes.c_int
            except (OSError, AttributeError) as e:
                log.warning("adjtimex unavailable (%s): assuming synced", e)

    def synced(self) -> bool:
        if self.mode == "assume_synced":
            return True
        if self.mode == "assume_unsynced":
            return False
        if self._adjtimex is None:
            return True
        tx = _Timex()
        rc = self._adjtimex(ctypes.byref(tx))
        if rc < 0:
            return True   # 查询失败不阻塞上报（日志里会看到 time_quality）
        return rc != TIME_ERROR and not (tx.status & STA_UNSYNC)
