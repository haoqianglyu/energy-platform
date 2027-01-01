"""网关端接收云端配置（设备与告警管理计划 §4.4，二期第 12 段）。只在 config.yaml 的 config_source: cloud 时启用。

处理顺序：验签（kid + Ed25519）→ 目标网关 / 序号 → 结构校验（未知字段一律拒）→ 版本 → 试读 → 原子落盘 → 切换（进程退出，
systemd 拉起）→ 回执。任何一步失败都保持旧配置并回执原因。

  - 序号：state.json 的 watermark = 见过的最大合法 seq（签名通过、目标是本机）。seq < 水位 → rejected(stale)；
    seq = 已处理过的序号：内容相同 → 重发当时的结果（不回 rejected），内容不同 → rejected(seq_conflict)。（暂定，按 Fable）
  - 落盘：{seq}.json 写临时文件 + fsync + rename；state.json 先记 switching，再原子替换 current 软链接，最后补全状态。
    断电在任一步：current 要么仍指旧版、要么已指新版，启动时按软链接收尾。
  - 自动回滚：切换前用旧进程最近 5 分钟的 GOOD 比例做基线；新进程观察窗（单调时钟累计、落盘）内 GOOD 比例 < 基线一半
    → current 指回上一版、回执 rolled_back、退出重启。窗口内重启 ≥ 3 次也回滚。基线样本少或基线 < 0.2 不做比例判定。
  - 试读：变更涉及的设备逐台按新配置读一次（每个 poll），不应答或有 range 的测点不 GOOD / 越量程 → rejected。
    推送型（LoRa）只做静态检查，回执里标 skipped。试读期间持有该总线的锁，不和正在跑的轮询抢串口。（暂定，按 Fable）
  - 写功能码：结构校验里 poll.fc 只能是 3 / 4；即便绕过，modbus_ro 的发送入口仍只放行 3 / 4。
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import math
import os
import queue
import re
import threading
import time
from collections import deque
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path

from . import pointmap
from .drivers import DRIVERS, DriverError, PushDriver
from .cfgcheck import (  # noqa: F401  结构校验抽成纯函数模块，云端共用；这里转出口保持旧引用
    UC100_CAP, check_config, endpoint, TRANSPORT_DRIVERS, DRIVER_LINKS, INT_MAX, ID_RE, FREE_KEY_RE, ENV_RE, SECRET_RE, DEV_PATH_RE, VERSION_RE,
)

log = logging.getLogger("gwconfig")

CAPS = ("config.v1", UC100_CAP)
MAX_MESSAGE = 256 * 1024
WATCH_S, WATCH_MIN_S, WATCH_MIN_N, BASELINE_MIN, CRASH_MAX = 300, 60, 50, 0.2, 3
STALL_S = 180         # 观察窗内超过这么久一条轮询读数都没有 = 采集全停，判回滚（按 Fable：最长轮询 60 s 的 3 倍）
TRIAL_TOTAL_S = 300   # 一次试读的总时长上限（按 Fable：60 台离线从站 × 约 3 s 超时重试仍有余量）
PAYLOAD_KEYS = frozenset({"gateway", "seq", "cfg_version", "sha256", "min_gateway_version", "issued_at", "config"})
VER_RE = re.compile(r"^[0-9a-f]{12}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class Rejected(ValueError):
    def __init__(self, reason: str, msg: str):
        super().__init__(msg)
        self.reason = reason


def canonical(obj) -> str:   # 与 newco.configd.canonical 相同（sha256 口径）
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _seq(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= INT_MAX else None


def _no_dup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"重复键 {k!r}")
        d[k] = v
    return d


def _loads(s):
    def bad_const(c):
        raise ValueError(f"非法常量 {c}")
    return json.loads(s, object_pairs_hook=_no_dup, parse_constant=bad_const)


def parse_version(s) -> tuple[int, ...]:
    if not isinstance(s, str) or not VERSION_RE.fullmatch(s):
        raise Rejected("version", f"版本号格式不对：{str(s)[:40]!r}")
    return tuple(int(x) for x in s.split("."))


def version_ok(need: str, have: str) -> bool:
    a, b = parse_version(need), parse_version(have)
    n = max(len(a), len(b))
    return b + (0,) * (n - len(b)) >= a + (0,) * (n - len(a))


def load_public_key(path: str | Path) -> str:
    """平台公钥文件：configd genkey / pubkey 的输出 `kid=… public=…`（校验 kid）、纯 base64 一行或 PEM。返回 base64。"""
    from .cfgcheck import parse_public_key
    return parse_public_key(Path(path).read_bytes())


def verify_envelope(message: str | bytes, public_b64: str, gateway: str) -> dict:
    """照抄 newco.configd.verify_envelope（信封字段 → kid → 验签 → 目标网关 → sha256），另加 payload 严格结构；
    序号比较移到 Applier（同序号同内容要回当前状态）。不通过抛 Rejected。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if len(message) > MAX_MESSAGE:
        raise Rejected("too_large", "配置包超过 256 KB")
    try:
        env = _loads(message)
    except (ValueError, RecursionError):
        raise Rejected("bad_envelope", "不是合法 JSON") from None
    if not isinstance(env, dict) or set(env) != {"kid", "payload", "sig"} or not all(isinstance(env[k], str) for k in env):
        raise Rejected("bad_envelope", "信封字段不对")
    pub = base64.b64decode(public_b64)
    if env["kid"] != hashlib.sha256(pub).hexdigest()[:16]:
        raise Rejected("bad_kid", "kid 与本机公钥不符")
    try:
        sig = base64.b64decode(env["sig"], validate=True)
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, env["payload"].encode())
    except (InvalidSignature, ValueError):
        raise Rejected("bad_signature", "签名不对") from None
    try:
        p = _loads(env["payload"])
    except (ValueError, RecursionError):
        raise Rejected("bad_payload", "payload 不是合法 JSON") from None
    if not isinstance(p, dict) or set(p) != PAYLOAD_KEYS:
        raise Rejected("bad_payload", "payload 字段不对")
    if p["gateway"] != gateway:
        raise Rejected("wrong_gateway", "目标网关不是本机")
    if not _seq(p["seq"]):
        raise Rejected("bad_payload", "seq 不合规")
    if not (isinstance(p["cfg_version"], str) and VER_RE.fullmatch(p["cfg_version"])
            and isinstance(p["sha256"], str) and SHA_RE.fullmatch(p["sha256"])
            and isinstance(p["issued_at"], str) and len(p["issued_at"]) <= 40 and isinstance(p["config"], dict)):
        raise Rejected("bad_payload", "payload 字段类型不对")
    parse_version(p["min_gateway_version"])
    if hashlib.sha256(canonical(p["config"]).encode()).hexdigest() != p["sha256"]:
        raise Rejected("bad_sha256", "sha256 与内容不符")
    return p


def build(config: dict, cfg_version: str, identity: dict, version: str) -> pointmap.Site:
    try:
        errs = check_config(config, identity)
    except Exception as e:   # noqa: BLE001  形状怪异（不可哈希的 id 等）一律算结构错误
        errs = [f"结构错误：{type(e).__name__}"]
    if errs:
        raise Rejected("schema", "；".join(errs)[:1000])
    if "min_gateway_version" in config and not version_ok(config["min_gateway_version"], version):
        raise Rejected("version", f"网关程序 {version} 低于要求 {config['min_gateway_version']}")
    try:
        return pointmap.site_from_pack(config, cfg_version)
    except Exception as e:   # noqa: BLE001
        raise Rejected("schema", f"配置包加载失败：{type(e).__name__}: {str(e)[:200]}") from None


# ---------------------------------------------------------------- 试读
def _sig(site, d, raw: dict) -> str:
    return json.dumps({"dev": asdict(d), "bus": site.buses.get(d.bus), "tpl": raw.get(d.template.name)}, sort_keys=True, default=str)


def changed_devices(old, new, old_raw: dict | None = None, new_raw: dict | None = None) -> list:
    """新增，或自身 / 所用点表（含 range 等原始字段）/ 所在总线有变的设备。"""
    if old is None:
        return list(new.devices)
    od = {d.id: _sig(old, d, old_raw or {}) for d in old.devices}
    return [d for d in new.devices if od.get(d.id) != _sig(new, d, new_raw or {})]




def trial_read(site, raw_templates: dict, devices: list, bus_lock=None, factory=None, now=time.monotonic,
               total_s: float = TRIAL_TOTAL_S) -> tuple[list[str], list[dict]]:
    errs, checks = [], []
    deadline = now() + total_s
    ranges = {name: {p["key"]: p["range"] for p in t.get("points", []) if p.get("range")} for name, t in raw_templates.items()}
    by_bus: dict[str, list] = {}
    for d in devices:
        by_bus.setdefault(d.bus, []).append(d)
    for bid, devs in by_bus.items():
        bus = site.buses[bid]
        cls = DRIVERS.get(bus.get("driver") or "")
        if cls is None:
            errs.append(f"总线 {bid} 驱动未知")
            continue
        if issubclass(cls, PushDriver):   # 推送型无法主动读：只构造驱动做静态检查（不连接）
            try:
                cls(bus, devs)
            except Exception as e:   # noqa: BLE001
                errs.append(f"总线 {bid} 配置不可用：{str(e)[:100]}")
                continue
            checks += [{"device": d.id, "trial": "skipped"} for d in devs]
            continue
        with ExitStack() as stack:
            if bus_lock:   # 等锁也算进总时长：在跑总线卡在长超时上时不能无限等
                try:
                    stack.enter_context(bus_lock(endpoint(bus), max(0.0, deadline - now())))
                except TimeoutError:
                    errs.append(f"试读总时长超过 {int(total_s)} 秒：等总线 {bid} 的锁超时")
                    return errs, checks
            try:
                drv = (factory or (lambda c, b: c(b)))(cls, bus)
                drv.open()
            except Exception as e:   # noqa: BLE001
                errs.append(f"总线 {bid} 打不开：{str(e)[:100]}")
                continue
            try:
                for d in devs:
                    if now() > deadline:   # 总时长封顶：多总线 × 多从站各自超时叠加，不能让配置线程卡太久
                        errs.append(f"试读总时长超过 {int(total_s)} 秒，设备 {d.id} 起未读")
                        return errs, checks
                    ok, seen = True, set()
                    rng = ranges.get(d.template.name, {})
                    for pl in (d.template.polls or [None]):
                        if now() > deadline:   # 每个 poll 前都查：单台从站多 poll × 各自超时也会叠加（Codex 第 1 轮）
                            errs.append(f"试读总时长超过 {int(total_s)} 秒，设备 {d.id} 未读完")
                            return errs, checks
                        try:
                            rs = drv.read(d, pl)
                        except DriverError as e:
                            errs.append(f"设备 {d.id} 不应答：{str(e)[:100]}")
                            ok = False
                            break
                        except Exception as e:   # noqa: BLE001  点表 / 总线不匹配之类
                            errs.append(f"设备 {d.id} 试读出错：{type(e).__name__}: {str(e)[:100]}")
                            ok = False
                            break
                        if now() > deadline:   # 读完再查：截止前开始、截止后才返回的最后一个 poll 也算超时（Codex 第 2 轮）
                            errs.append(f"试读总时长超过 {int(total_s)} 秒，设备 {d.id} 未读完")
                            return errs, checks
                        if rs and all(r.q == pointmap.BAD_COMM for r in rs):
                            errs.append(f"设备 {d.id} 不应答")
                            ok = False
                            break
                        for r in rs:
                            seen.add(r.k)
                            if r.k in rng:
                                lo, hi = rng[r.k]
                                if r.q != pointmap.GOOD or r.v is None or not lo <= r.v <= hi:
                                    errs.append(f"设备 {d.id} 测点 {r.k} 读数 {r.v} / {r.q} 不在量程 [{lo}, {hi}]")
                                    ok = False
                    if ok:
                        missing = sorted(set(rng) - seen)
                        if missing:   # 关键测点必须真的被读到（不在任何 poll 里 = 永久漏采）
                            errs.append(f"设备 {d.id} 关键测点 {', '.join(missing)} 没有被读到")
                            ok = False
                    checks.append({"device": d.id, "trial": "ok" if ok else "failed"})
            finally:
                try:
                    drv.close()
                except Exception:   # noqa: BLE001
                    pass
    return errs, checks


# ---------------------------------------------------------------- 落盘
def _fsync_dir(d: Path) -> None:
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Store:
    """/var/lib/newco-gateway/config：{seq}.json（信封原文）、current → {seq}.json、state.json。fault(step) 供测试模拟断电。"""

    def __init__(self, d: str | Path, fault=None):
        self.dir = Path(d)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.current = self.dir / "current"
        self.state_path = self.dir / "state.json"
        self.fault = fault or (lambda step: None)

    def _write(self, path: Path, data: bytes) -> None:
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        self.fault(f"before_rename:{path.name}")
        os.replace(tmp, path)
        _fsync_dir(self.dir)

    def load_state(self) -> dict:
        st = {"watermark": 0, "current_seq": 0, "prev_seq": 0, "outcomes": {}, "pending_ack": None, "watch": None,
              "switching": None, "rolling_back": None}
        try:
            st.update(json.loads(self.state_path.read_text()))
        except (OSError, ValueError):
            pass
        return st

    def save_state(self, st: dict) -> None:
        outs, keep = st["outcomes"], {str(st.get("current_seq")), str(st.get("prev_seq"))}
        for k in [k for k in sorted(outs, key=int) if k not in keep][:-20]:
            del outs[k]
        self._write(self.state_path, json.dumps(st, ensure_ascii=False, sort_keys=True).encode())

    def discard_tmp(self, seq: int) -> None:
        """清掉写失败留下的 {seq}.json.tmp / state.json.tmp（磁盘满时不留半截文件占空间）。"""
        for name in (f"{seq}.json.tmp", "state.json.tmp"):
            try:
                (self.dir / name).unlink(missing_ok=True)
            except OSError:
                log.warning("清理 %s 失败", name)

    def write_seq(self, seq: int, text: str) -> None:
        self._write(self.dir / f"{seq}.json", text.encode())

    def link(self, seq: int) -> None:
        tmp = self.dir / "current.tmp"
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        os.symlink(f"{seq}.json", tmp)
        self.fault("before_link")
        os.replace(tmp, self.current)
        _fsync_dir(self.dir)

    def linked_seq(self) -> int:
        try:
            return int(os.readlink(self.current).removesuffix(".json"))
        except (OSError, ValueError):
            return 0

    def read(self, seq: int) -> bytes:
        return (self.dir / f"{seq}.json").read_bytes()

    def prune(self, keep: set) -> None:
        for p in self.dir.glob("*.json"):
            if p.stem.isdigit() and int(p.stem) not in keep:
                p.unlink(missing_ok=True)


# ---------------------------------------------------------------- GOOD 比例
class GoodWatch:
    """只算轮询型读数（ts_ns 为 None）；推送型上报周期可能比窗口长，不计入。"""

    def __init__(self, window_s: float = WATCH_S, now=time.monotonic):
        self.window_s, self.now = window_s, now
        self.buckets: deque = deque()
        self.good = self.total = 0   # 本进程累计（观察窗用）
        self.started = now()
        self.last = None             # 最近一次轮询读数的时间（采集全停检测）
        self.lock = threading.Lock()

    def record(self, readings) -> None:
        g = n = 0
        for r in readings:
            if getattr(r, "ts_ns", None) is None:
                n += 1
                g += r.q == pointmap.GOOD
        if not n:
            return
        t = self.now()
        with self.lock:
            self.last = t
            self.good += g
            self.total += n
            if self.buckets and t - self.buckets[-1][0] < 10:
                b = self.buckets[-1]
                self.buckets[-1] = (b[0], b[1] + g, b[2] + n)
            else:
                self.buckets.append((t, g, n))
            while self.buckets and t - self.buckets[0][0] > self.window_s:
                self.buckets.popleft()

    def recent(self) -> tuple[float | None, int]:
        with self.lock:
            g, n = sum(b[1] for b in self.buckets), sum(b[2] for b in self.buckets)
        return (g / n if n else None), n

    def idle_s(self) -> float:
        """距最近一次轮询读数（本进程一条都没有则距启动）多少秒。"""
        with self.lock:
            return self.now() - (self.last if self.last is not None else self.started)

    def cumulative(self) -> tuple[float | None, int]:
        with self.lock:
            return (self.good / self.total if self.total else None), self.total


VIRTUAL_NIC = re.compile(r"^(lo|docker|veth|br-|virbr|tun|tap|wg|zt|tailscale|dummy|bond|vxlan|cni|flannel)")


def _nic_mac(root: Path = Path("/sys/class/net")) -> str | None:
    """eth0 优先，否则按名字排序的第一块非虚拟网卡（有 device 链接 = 真硬件）；全 0 / 本地管理（随机）MAC 不算。"""
    try:
        names = sorted(p.name for p in root.iterdir())
    except OSError:
        return None
    order = (["eth0"] if "eth0" in names else []) + [n for n in names if n != "eth0" and not VIRTUAL_NIC.match(n)]
    for n in order:
        if n != "eth0" and not (root / n / "device").exists():
            continue
        try:
            mac = (root / n / "address").read_text().strip().lower()
        except OSError:
            continue
        if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) and mac != "00:00:00:00:00:00" and not int(mac[:2], 16) & 2:
            return mac.replace(":", "")
    return None


def hw_serial(cpuinfo: Path = Path("/proc/cpuinfo"), net: Path = Path("/sys/class/net"),
              machine_id: Path = Path("/etc/machine-id")) -> str:
    """硬件序列号，克隆镜像不撞号：CPU 序列号（rpi:）> 网卡 MAC（mac:，eth0 或第一块非虚拟网卡）
    > /etc/machine-id 前 16 位（mid:，克隆镜像没清 machine-id 时会重复，平台按撞号告警）> unknown。"""
    try:
        for line in cpuinfo.read_text().splitlines():
            if line.lower().startswith("serial"):
                s = line.split(":", 1)[1].strip().lower()
                if s and set(s) != {"0"} and re.fullmatch(r"^[0-9a-f]{1,32}$", s):
                    return f"rpi:{s}"
    except OSError:
        pass
    mac = _nic_mac(net)
    if mac:
        return f"mac:{mac}"
    try:
        mid = machine_id.read_text().strip()[:16]
        if re.fullmatch(r"^[0-9a-f]{16}$", mid) and set(mid) != {"0"}:
            return f"mid:{mid}"
    except OSError:
        pass
    return "unknown"


# ---------------------------------------------------------------- 处理
def stall_limit(site) -> float | None:
    """新配置的「采集全停」阈值。没有轮询设备（纯 LoRa / devices: []）→ None，不判；
    否则 max(STALL_S, 3 × 新配置最长实际轮询周期)，低频轮询不会被误判（Codex / Fable 第 1 轮必修）。
    实际周期按 collector.due_polls 的口径：网关拍长 poll_interval_s 的整数倍、至少一拍（Fable 第 2 轮必修）。
    阈值 ≥ WATCH_S 时观察窗先关，等于不判停顿——方向安全（宁可不回滚，不误回滚）。"""
    if site is None:
        return None
    base = float((site.gateway or {}).get("poll_interval_s", 1) or 1)
    ivs = []
    for d in site.devices:
        cls = DRIVERS.get((site.buses.get(d.bus) or {}).get("driver") or "")
        if cls is None or issubclass(cls, PushDriver):
            continue
        for pl in (d.template.polls or [None]):
            iv = float(pl.interval_s) if pl else float(d.template.interval_s or base)
            ivs.append(max(1, round(iv / base)) * base)
    return max(STALL_S, 3 * max(ivs)) if ivs else None


class Applier:
    """单线程使用（配置线程）。handle() 返回 (要发的回执列表, 是否需要重启切换)。"""

    def __init__(self, gateway: str, identity: dict, public_b64: str, store: Store, version: str, site=None, watch=None,
                 bus_lock=None, factory=None, now=time.monotonic):
        self.gw, self.identity, self.pub, self.store, self.version = gateway, identity, public_b64, store, version
        self.site, self.watch, self.bus_lock, self.factory, self.now = site, watch, bus_lock, factory, now
        self.state = store.load_state()
        self._last_tick = now()
        self._last_save = 0.0

    def ack(self, p_seq, ver, status, reason="", checks=None) -> dict:
        return {"gateway": self.gw, "seq": p_seq, "cfg_version": ver, "status": status, "reason": reason[:500],
                "checks": checks or []}

    # --- 启动收尾 ---
    def recover(self) -> None:
        st, sw = self.state, self.state.get("switching")
        if sw:
            if self.store.linked_seq() == sw["seq"]:
                self._finish_switch(sw)
            else:   # 断电在换软链接之前：current 仍是旧版
                st["outcomes"][str(sw["seq"])] = {"sha256": sw["sha256"], "status": "rejected"}
                st["pending_ack"] = self.ack(sw["seq"], sw["cfg_version"], "rejected", "切换中断（断电 / 崩溃），保持旧配置")
                st["switching"] = None
                self.store.save_state(st)
        rb = st.get("rolling_back")
        if rb:   # 回滚中途断电：补完软链接和状态
            if self.store.linked_seq() != rb["prev"]:
                self.store.link(rb["prev"])
            self._finish_rollback(rb)
        if st.get("watch"):
            st["watch"]["restarts"] = st["watch"].get("restarts", 0) + 1
            self.store.save_state(st)

    def _finish_switch(self, sw: dict) -> None:
        st = self.state
        st.update(current_seq=sw["seq"], prev_seq=sw["prev"], switching=None,
                  watch={"seq": sw["seq"], "baseline": sw.get("baseline"), "elapsed_s": 0.0, "restarts": -1}
                  if sw["prev"] else None)
        st["outcomes"][str(sw["seq"])] = {"sha256": sw["sha256"], "status": "applied"}
        st["pending_ack"] = self.ack(sw["seq"], sw["cfg_version"], "applied", "", sw.get("checks"))
        self.store.prune({sw["seq"], sw["prev"]})
        self.store.save_state(st)

    def load_current(self):
        """按 current 软链接加载并重新验签。失败返回 None（调用方不采集，等云端配置）。"""
        seq = self.store.linked_seq()
        if not seq:
            return None
        try:
            p = verify_envelope(self.store.read(seq), self.pub, self.gw)
            site = build(p["config"], p["cfg_version"], self.identity, self.version)
        except (Rejected, OSError) as e:
            log.error("current 配置 seq=%s 加载失败：%s", seq, e)
            return None
        self.site, self.raw = site, p
        return site

    # --- 收到配置 ---
    def handle(self, message: bytes) -> tuple[list[dict], bool]:
        try:
            p = verify_envelope(message, self.pub, self.gw)
        except Rejected as e:   # 未验签的 seq 不可信：回执不带 seq，云端只记日志、不据此改任务
            log.warning("配置包拒收（%s）：%s", e.reason, e)
            return [self.ack(None, None, "rejected", f"{e.reason}: {e}")], False
        st, seq, ver = self.state, p["seq"], p["cfg_version"]
        seen = st["outcomes"].get(str(seq))
        if seen is not None:
            if seen["sha256"] == p["sha256"]:   # 重复包：回当时的结果，不重做（第 11 段约定）
                return [self.ack(seq, ver, seen["status"], seen.get("reason", ""))], False
            return [self.ack(seq, ver, "rejected", "seq_conflict: 同一序号内容不同")], False
        if seq <= st["watermark"]:
            return [self.ack(seq, ver, "rejected", f"stale: 序号不大于当前（{st['watermark']}）")], False

        def reject(reason: str, checks=None):
            st["watermark"] = seq
            st["outcomes"][str(seq)] = {"sha256": p["sha256"], "status": "rejected", "reason": reason[:500]}
            for i in range(2):   # 同盘写满：先清掉半截 .tmp 腾空间再重试一次；仍失败也照发 rejected（Codex 第 2 轮）
                try:
                    self.store.save_state(st)
                    break
                except Exception:   # noqa: BLE001
                    log.exception("配置 seq=%s 拒收状态落盘失败（第 %d 次）", seq, i + 1)
                    self.store.discard_tmp(seq)
            self.store.discard_tmp(seq)
            log.warning("配置 seq=%s 拒收：%s", seq, reason)
            return [self.ack(seq, ver, "rejected", reason, checks)], False

        if not version_ok(p["min_gateway_version"], self.version):
            return reject(f"version: 网关程序 {self.version} 低于要求 {p['min_gateway_version']}")
        try:
            site = build(p["config"], ver, self.identity, self.version)
        except Rejected as e:
            return reject(f"{e.reason}: {e}")
        acks = [self.ack(seq, ver, "received")]
        new_raw = p["config"]["templates"]
        old_raw = (getattr(self, "raw", None) or {}).get("config", {}).get("templates", {})
        try:
            errs, checks = trial_read(site, new_raw, changed_devices(self.site, site, old_raw, new_raw), self.bus_lock, self.factory)
        except Exception as e:   # noqa: BLE001
            errs, checks = [f"试读出错：{type(e).__name__}"], []
        if errs:
            r, _ = reject("trial: " + "；".join(errs)[:480], checks)
            return acks + r, False
        base, n = self.watch.recent() if self.watch else (None, 0)
        sw = {"seq": seq, "prev": st["current_seq"], "sha256": p["sha256"], "cfg_version": ver, "checks": checks,
              "baseline": base if base is not None and n >= WATCH_MIN_N and base >= BASELINE_MIN else None}
        try:
            self.store.write_seq(seq, message.decode() if isinstance(message, bytes) else message)
        except Exception as e:   # noqa: BLE001  还没动 state / 软链接：旧配置原样，直接拒收，不重启
            log.exception("配置 seq=%s 写盘失败", seq)
            r, _ = reject(f"store: 写 {seq}.json 失败（{type(e).__name__}）")
            return acks + r, False
        try:
            st["watermark"], st["switching"] = seq, sw
            self.store.save_state(st)
            self.store.link(seq)
            self._finish_switch(sw)
        except Exception:   # noqa: BLE001  切换开始后出错：不在本进程里猜状态，重启由 recover() 按磁盘收尾
            log.exception("配置 seq=%s 落盘 / 切换出错，重启收尾", seq)
            return acks, True
        log.info("配置 seq=%s cfg=%s 已落盘，退出由 systemd 拉起切换", seq, ver)
        return acks, True

    # --- 观察窗 ---
    def tick(self) -> tuple[list[dict], bool]:
        st, w = self.state, self.state.get("watch")
        now = self.now()
        dt, self._last_tick = now - self._last_tick, now
        if not w:
            return [], False
        if w.get("restarts", 0) >= CRASH_MAX:
            return self.rollback(f"观察窗内重启 {w['restarts']} 次")
        w["elapsed_s"] = w.get("elapsed_s", 0.0) + max(0.0, dt)
        if w.get("baseline") is not None and self.watch and w["elapsed_s"] >= WATCH_MIN_S:
            r, n = self.watch.cumulative()
            if r is not None and n >= WATCH_MIN_N and r < w["baseline"] / 2:
                return self.rollback(f"GOOD 比例 {r:.2f} 低于切换前 {w['baseline']:.2f} 的一半")
        stall = stall_limit(self.site)
        if (w.get("baseline") is not None and self.watch and stall is not None and w["elapsed_s"] >= WATCH_MIN_S
                and self.watch.idle_s() >= stall):
            return self.rollback(f"观察窗内采集全停（{int(self.watch.idle_s())} 秒没有轮询读数）")
        if w["elapsed_s"] >= WATCH_S:
            st["watch"] = None
            self.store.save_state(st)
        elif now - self._last_save >= 10:
            self._last_save = now
            self.store.save_state(st)
        return [], False

    def rollback(self, reason: str) -> tuple[list[dict], bool]:
        """先落回滚意图，再换软链接，再补状态；任一步断电，recover() 按意图收尾。"""
        st = self.state
        rb = {"seq": st["current_seq"], "prev": st["prev_seq"], "reason": reason[:500],
              "cfg_version": (getattr(self, "raw", None) or {}).get("cfg_version")}
        try:
            st["rolling_back"] = rb
            self.store.save_state(st)
            self.store.link(rb["prev"])
            self._finish_rollback(rb)
        except Exception:   # noqa: BLE001
            log.exception("回滚出错，重启收尾")
            return [], True
        log.error("配置 seq=%s 自动回滚到 seq=%s：%s", rb["seq"], rb["prev"], reason)
        return [st["pending_ack"]], True

    def _finish_rollback(self, rb: dict) -> None:
        st = self.state
        k = str(rb["seq"])
        st["outcomes"][k] = {**st["outcomes"].get(k, {"sha256": ""}), "status": "rolled_back", "reason": rb["reason"]}
        st.update(current_seq=rb["prev"], prev_seq=0, watch=None, rolling_back=None)   # 回滚后的那一版不开观察窗，不连环回滚
        st["pending_ack"] = self.ack(rb["seq"], rb.get("cfg_version"), "rolled_back", rb["reason"])
        self.store.save_state(st)

    def ack_sent(self) -> None:
        self.state["pending_ack"] = None
        self.store.save_state(self.state)


def peek(cfg: dict, version: str):
    """只读加载 current（newco-gw check 用）：不 recover、不写 state.json，不和运行中的服务抢状态文件。"""
    c = cfg["cloud"]
    d = Path(c["dir"])
    try:
        seq = int(os.readlink(d / "current").removesuffix(".json"))
        p = verify_envelope((d / f"{seq}.json").read_bytes(), load_public_key(c["public_key_file"]), cfg["gateway_id"])
        return build(p["config"], p["cfg_version"], {"id": cfg["gateway_id"], "tenant": cfg["tenant"], "site": cfg["site"]}, version)
    except (Rejected, OSError, ValueError):
        return None


class Runtime:
    """网关进程里的云端配置：启动加载 current、配置线程（收包 / 观察窗 / 补发回执）。"""
    hold = staticmethod(lambda: False)   # 为真时收到的配置包先留在队列里（正在试运行新版本程序），gateway 换成真的

    def __init__(self, cfg: dict, version: str, factory=None):
        c = cfg["cloud"]
        self.identity = {"id": cfg["gateway_id"], "tenant": cfg["tenant"], "site": cfg["site"]}
        self.watch = GoodWatch()
        self.hw_serial = hw_serial()
        self.ap = Applier(cfg["gateway_id"], self.identity, load_public_key(c["public_key_file"]), Store(c["dir"]), version,
                          watch=self.watch, factory=factory)
        self.ap.recover()
        self.site = self.ap.load_current()
        w = self.ap.state.get("watch")
        if self.ap.state.get("prev_seq") and ((w and w.get("restarts", 0) >= CRASH_MAX) or self.site is None):
            # 启动阶段就判崩溃循环：新配置让进程在配置线程起来前就崩，也能回滚
            self.ap.rollback(f"观察窗内重启 {w['restarts']} 次" if w and self.site is not None else "当前配置加载失败")
            self.site = self.ap.load_current()
        self.inbox: queue.Queue = queue.Queue(4)
        self.bus_lock = None
        self.handling = False

    @property
    def busy(self) -> bool:
        """配置观察窗还开着、切换 / 回滚没收尾，或正在处理配置包：这时不适合升级程序。"""
        st = self.ap.state
        return bool(self.handling or not self.inbox.empty() or st.get("watch") or st.get("switching") or st.get("rolling_back"))

    @property
    def current_seq(self) -> int:
        return self.ap.state["current_seq"] if self.site is not None else 0

    def status_extra(self) -> dict:
        return {"cfg_seq": self.current_seq, "caps": list(CAPS), "hw_serial": self.hw_serial}

    def submit(self, payload: bytes) -> None:
        if not payload:
            return   # 保留消息被清空
        while True:
            try:
                return self.inbox.put_nowait(payload)
            except queue.Full:       # 丢最旧的：试运行新程序期间包都留着，每次重连旧的保留消息又来一遍，不能把后到的新包挤掉
                log.warning("配置包积压，丢掉最旧的一份")
                with contextlib.suppress(queue.Empty):
                    self.inbox.get_nowait()

    def loop(self, stop, connected, publish_ack, restart) -> None:
        ap = self.ap
        ap.bus_lock = self.bus_lock
        while not stop.is_set():
            try:
                if ap.state.get("pending_ack") and connected.is_set() and publish_ack(ap.state["pending_ack"]):
                    ap.ack_sent()
                acks, need = ap.tick()
                if need:   # 已回滚：磁盘回到旧版，本进程内存仍是坏版本 → 不再处理新包，立即重启
                    for a in acks:
                        if a is not ap.state.get("pending_ack"):
                            publish_ack(a)
                    restart()
                    return
                if ap.state.get("pending_ack"):   # 未确认的回执（如重启前的 rolled_back）先发出去，新包留在队列里等
                    stop.wait(1)
                    continue
                if self.hold():
                    stop.wait(1)
                    continue
                try:
                    msg = self.inbox.get(timeout=1)
                    self.handling = True
                    a2, n2 = ap.handle(msg)
                    acks, need = acks + a2, need or n2
                except queue.Empty:
                    pass
                finally:
                    self.handling = False
                for a in acks:
                    if a is not ap.state.get("pending_ack"):
                        publish_ack(a)
                if need:
                    restart()
                    return
            except Exception:   # noqa: BLE001  配置线程不能死
                log.exception("config loop failed")
                stop.wait(1)
