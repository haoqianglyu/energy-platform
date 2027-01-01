"""协议驱动注册表（方案 v3 修订 §3.1）。

collector 主循环不按协议分支：每条总线按 `driver` 名从 DRIVERS 里取一个类。

- 轮询型 PollDriver：`read(dev, poll, timeout_s=None) -> list[Reading]`，通信失败抛 DriverError（调用方记 BAD_COMM）；
  DriverError.retryable 表示同一请求再发一次可能成功（超时 / 无回应 / 坏帧）。重试次数 `retries`（总线配置，缺省 0）、
  重发前静默 `retry_gap_s`、一次请求至少要的时间 `min_attempt_s(poll)` 由驱动给，什么时候重发、还有没有时间由总线线程定
  （collector.BusWorker，按本拍时间预算）。timeout_s = 本次请求最多等多久（预算剩得少时比总线 timeout_s 短）。
  modbus_tcp / modbus_rtu（只读，白名单在 modbus_ro 的发送入口）、miot_plug（小米插座，只读开关状态）。
- 推送型 PushDriver：`open(on_readings)` / `close()`；lorawan_ug65：订阅 UG65 内置网络服务器推到 MQTT 的上行，
  按 (DevEUI, fCnt) 去重、fCnt 回退（重新入网）后重置；每条上行自成一组读数，带 UG65 接收时间。
- 单个总线配置错（缺字段、驱动不存在、库没装）→ 该总线测点报 BAD_CONFIG，其余总线照常（不再整个进程退出）。

Reading 字段：d 设备 code、k 测点 key、v 值、q 质量码、u 单位、ts_ns（None = 用本拍采样时刻）、time_source。
"""
from __future__ import annotations

import base64
import json
import logging
import math
import os
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime
from typing import Callable, NamedTuple

from . import cfgcheck
from .modbus_ro import ModbusReadError, ReadOnlyModbusRtu, ReadOnlyModbusTcp
from .pointmap import BAD_COMM, GOOD, REG_COUNT, Device, Poll, decode

log = logging.getLogger("drivers")


class Reading(NamedTuple):
    d: str
    k: str
    v: float | None
    q: str
    u: str
    ts_ns: int | None = None
    time_source: str = "gateway"     # gateway（网关采样时刻）/ ns（LoRa 网络服务器接收时间）/ device


class DriverError(Exception):
    def __init__(self, msg: str = "", *, retryable: bool = False):
        super().__init__(msg)
        self.retryable = retryable


MAX_RETRIES = 5              # 总线配置 retries 上限（cfgcheck 同一上限）
RETRY_GAP_MIN_S = 0.02       # 重发前至少静默这么久：≥ RTU 帧间 3.5 字符，且盖过 FTDI 16 ms 延迟定时器里可能还没送上来的残帧
REPLY_MARGIN_S = 0.05        # 估一次请求要多久时，在报文线上时间之外给从站处理 / USB 转发留的余量


def bus_retries(bus: dict) -> int:
    """总线配置 retries：缺省 0（不重试，和以前一样）；0–MAX_RETRIES 的整数，其他值算配置错。"""
    n = bus.get("retries", 0)
    if type(n) is not int or not 0 <= n <= MAX_RETRIES:
        raise ValueError(f"bus {bus.get('id')}: retries must be an integer 0–{MAX_RETRIES}, got {n!r}")
    return n


class PollDriver:
    kind = "poll"
    retries = 0
    retry_gap_s = 0.0

    def __init__(self, bus: dict):
        self.bus = bus

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def min_attempt_s(self, poll: Poll | None) -> float:
        """一次请求至少要留多少时间才值得发（本拍剩余预算比它少就不发 / 不重发）。0 = 不按预算跳过。"""
        return 0.0

    def read(self, dev: Device, poll: Poll, timeout_s: float | None = None) -> list[Reading]:
        raise NotImplementedError


class PushDriver:
    kind = "push"

    def __init__(self, bus: dict, devices: list[Device]):
        self.bus, self.devices = bus, devices
        self.msgs = 0                        # 收到并认出设备的上行条数、最近一条的单调时刻（健康文件用）
        self.last_msg: float | None = None

    def connected(self) -> bool:
        return False

    def open(self, on_readings: Callable[[list[Reading]], None]) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


# ---------------------------------------------------------------- Modbus
class _Modbus(PollDriver):
    char_s = 0.0             # 线上一个字符的时间（RTU：(起始 + 数据 + 校验 + 停止位) / 波特率）；Modbus TCP 不算

    def _setup_retry(self, bus: dict) -> None:
        self.timeout_s = float(bus.get("timeout_s", 0.3))
        self.retries = bus_retries(bus)
        self.retry_gap_s = max(RETRY_GAP_MIN_S, 3.5 * self.char_s)

    def min_attempt_s(self, poll: Poll | None) -> float:
        # 请求 8 字节 + 应答 5 + 2×寄存器数 字节的线上时间 + 余量；不会超过总线 timeout_s（那是一次请求最多等的时间）
        n = 8 + 5 + 2 * (poll.count if poll else 1)
        return min(self.timeout_s, n * self.char_s + REPLY_MARGIN_S)

    def read(self, dev: Device, poll: Poll, timeout_s: float | None = None) -> list[Reading]:
        try:
            regs = self.client.read(poll.fc, dev.unit_id, poll.start, poll.count, timeout_s=timeout_s)
        except ModbusReadError as e:
            raise DriverError(str(e), retryable=e.retryable) from e
        out = []
        t = dev.template
        for p in poll.points:
            off = p.addr - poll.start
            v, q = decode(t, p, regs[off:off + REG_COUNT[p.type]])
            out.append(Reading(dev.id, p.key, None if v is None else round(v, 6), q, p.unit))
        return out

    def close(self) -> None:
        self.client.close()


class ModbusTcpDriver(_Modbus):
    def __init__(self, bus: dict):
        super().__init__(bus)
        self._setup_retry(bus)
        self.client = ReadOnlyModbusTcp(bus["host"], int(bus["port"]), self.timeout_s)


class ModbusRtuDriver(_Modbus):
    """bus: link = serial（port=/dev/rs485-a, baudrate, parity, stopbits, bytesize）或 tcp（host, port：RTU over TCP）。"""

    def __init__(self, bus: dict):
        super().__init__(bus)
        link = bus.get("link", "serial")
        if link == "serial" and not bus.get("port"):
            raise ValueError("modbus_rtu serial bus needs port")
        baud, bytesize = int(bus.get("baudrate", 9600)), int(bus.get("bytesize", 8))
        parity, stopbits = str(bus.get("parity", "N")), int(bus.get("stopbits", 1))
        self.char_s = (1 + bytesize + (parity != "N") + stopbits) / baud   # RTU over TCP 也按串口参数估（后面多半接着串口服务器）
        self._setup_retry(bus)
        self.client = ReadOnlyModbusRtu(
            link=link, port=bus.get("port"), host=bus.get("host"), baudrate=baud,
            bytesize=bytesize, parity=parity, stopbits=stopbits, timeout_s=self.timeout_s, quiet_s=self.retry_gap_s)


# ---------------------------------------------------------------- 小米插座（只读）
class MiotPlugDriver(PollDriver):
    """小米智能插座 4：只读开关状态（power_on = 1 / 0）。一期平台不控制插座。

    link = sim：从模拟器的 HTTP 接口读（GET http://host:port/miot/{did} → {"switch_on": true}）；
    link = miio：局域网 MIoT get_properties（siid / piid 见模板，待核对），需要 python-miio 和设备 token（环境变量）。
    """

    def __init__(self, bus: dict):
        super().__init__(bus)
        self.link = bus.get("link", "sim")
        if self.link == "miio":
            try:
                import miio  # noqa: F401  到货后再装（requirements 里没有，避免现在引入依赖）
            except ImportError as e:
                raise ValueError("miot_plug link=miio needs python-miio (pip install python-miio)") from e
        elif self.link != "sim":
            raise ValueError(f"unknown miot link {self.link!r}")
        self.timeout = float(bus.get("timeout_s", 1.0))

    def _props(self, dev: Device) -> dict:
        if self.link == "sim":
            url = f"http://{self.bus['host']}:{int(self.bus['port'])}/miot/{dev.id}"
            try:
                with urllib.request.urlopen(url, timeout=self.timeout) as r:
                    return json.loads(r.read())
            except (OSError, ValueError) as e:
                raise DriverError(f"miot sim: {e}") from e
        from miio import MiotDevice  # type: ignore
        token = os.environ.get(dev.params.get("token_env", "PLUG_TOKEN"), "")
        try:
            md = MiotDevice(ip=dev.params["host"], token=token, timeout=self.timeout)
            res = md.get_properties([{"did": "switch_on", "siid": int(dev.params.get("siid", 2)),
                                      "piid": int(dev.params.get("piid", 1))}])
        except Exception as e:  # noqa: BLE001
            raise DriverError(f"miio: {e}") from e
        return {r["did"]: r.get("value") for r in res if r.get("code", 0) == 0}

    def read(self, dev: Device, poll: Poll, timeout_s: float | None = None) -> list[Reading]:
        props = self._props(dev)
        out = []
        for p in dev.template.points.values():
            v = props.get(p.field or p.key)
            out.append(Reading(dev.id, p.key, None if v is None else float(bool(v)) if isinstance(v, bool) else float(v),
                               GOOD if v is not None else BAD_COMM, p.unit))
        return out


# ---------------------------------------------------------------- LoRaWAN（星纵 UG65）
def decode_em300_tlv(raw: bytes) -> dict:
    """星纵 EM300-TH 上行 TLV（fPort 85）：01 75 电量 % ；03 67 温度 int16 LE ×0.1 ℃；04 68 湿度 uint8 ×0.5 %。
    按公开解码器格式实现，待用真实上行核对。未知通道停止解析。"""
    out, i = {}, 0
    while i + 2 <= len(raw):
        ch, ty = raw[i], raw[i + 1]
        i += 2
        if (ch, ty) == (0x01, 0x75) and i + 1 <= len(raw):
            out["battery"] = raw[i]
            i += 1
        elif (ch, ty) == (0x03, 0x67) and i + 2 <= len(raw):
            out["temperature"] = int.from_bytes(raw[i:i + 2], "little", signed=True) / 10
            i += 2
        elif (ch, ty) == (0x04, 0x68) and i + 1 <= len(raw):
            out["humidity"] = raw[i] / 2
            i += 1
        else:
            break
    return out


def _uc100_value(raw: bytes, i: int, dt: int, sign: bool):
    """UC100 Modbus 通道值（小端）→ (值, 下一位置)；不认识的类型 / 长度不够返回 (None, -1)。"""
    import struct
    if dt in (0, 1) and i + 1 <= len(raw):
        return raw[i], i + 1
    if dt in (2, 3) and i + 2 <= len(raw):
        return int.from_bytes(raw[i:i + 2], "little", signed=sign), i + 2
    if dt in (4, 6) and i + 4 <= len(raw):
        return int.from_bytes(raw[i:i + 4], "little", signed=sign), i + 4
    if dt in (5, 7) and i + 4 <= len(raw):
        return round(struct.unpack("<f", raw[i:i + 4])[0], 6), i + 4
    if dt in (8, 9, 10, 11) and i + 4 <= len(raw):
        return int.from_bytes(raw[i:i + 2], "little", signed=sign), i + 4
    return None, -1


def decode_uc100_tlv(raw: bytes) -> dict:
    """星纵 UC100 上行里的 Modbus 通道 → modbus_chn_N（N 从 1 起）。按 Milesight-IoT/SensorDecoders 两版官方解码器：
    - uc100-v2-decoder.js（11-22 实验台真机用这种）：0xF9 0x73 + value_1（低 6 位 chn_id，高 2 位告警）+ value_2
      （bit7 有符号、bit5–6 寄存器偏移、低 5 位数据类型）+ 值；偏移 ≠ 0 时字段名 modbus_chn_N_reg_M
    - uc100-decoder.js（旧固件）：0xFF 0x19 + chn_id + data_size + data_def（bit7 有符号、低 7 位类型）+ 值
    类型：0/1 开关 1B；2/3 16 位 2B；4/6 32 位 4B；5/7 float 4B；8–11 16 位占 4B。0xFF 0x15 = 该通道读失败。
    版本、序列号等固定长度通道跳过；不认识的通道停止解析。"""
    fixed = {(0xFF, 0x01): 1, (0xFF, 0x09): 2, (0xFF, 0x0A): 2, (0xFF, 0xFF): 2, (0xFF, 0x16): 8, (0xFF, 0x0F): 1,
             (0xFF, 0xFE): 1, (0xFF, 0x0B): 1}
    out, i = {}, 0
    while i + 2 <= len(raw):
        ch, ty = raw[i], raw[i + 1]
        i += 2
        if (ch, ty) == (0xF9, 0x73) and i + 2 <= len(raw):
            v1, v2 = raw[i], raw[i + 1]
            n, off = (v1 & 0x3F) + 1, (v2 >> 5) & 0x03
            val, i = _uc100_value(raw, i + 2, v2 & 0x1F, bool(v2 & 0x80))
            if i < 0:
                break
            out[f"modbus_chn_{n}" if off == 0 else f"modbus_chn_{n}_reg_{off + 1}"] = val
        elif (ch, ty) == (0xFF, 0x19) and i + 3 <= len(raw):
            n, ddef = raw[i] + 1, raw[i + 2]
            val, i = _uc100_value(raw, i + 3, ddef & 0x7F, bool(ddef & 0x80))
            if i < 0:
                break
            out[f"modbus_chn_{n}"] = val
        elif (ch, ty) == (0xFF, 0x15) and i + 1 <= len(raw):
            out[f"modbus_chn_{raw[i] + 1}_alarm"] = "read_error"
            i += 1
        elif (ch, ty) in fixed:
            i += fixed[(ch, ty)]
        else:
            break
    return out


DECODERS = {"milesight_em300": decode_em300_tlv, "milesight_uc100": decode_uc100_tlv}


def encode_em300_tlv(battery: int, temp_c: float, rh_pct: float) -> bytes:
    """模拟器用：和 decode_em300_tlv 互逆。"""
    return (bytes([0x01, 0x75, max(0, min(100, int(battery)))]) +
            bytes([0x03, 0x67]) + int(round(temp_c * 10)).to_bytes(2, "little", signed=True) +
            bytes([0x04, 0x68, max(0, min(255, int(round(rh_pct * 2))))]))


def parse_iso_ns(s: str) -> int:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return int(dt.timestamp() * 1e9)


class FcntFilter:
    """(DevEUI, fCnt) 去重。同一 DevEUI 记最近 window 个 fCnt：重复的丢掉；比最大值小 window 以上视为
    重新入网（fCnt 归零），清空重新开始。返回 (接受?, 原因)。"""

    def __init__(self, window: int = 64):
        self.window = window
        self.seen: dict[str, deque] = {}
        self.max: dict[str, int] = {}

    def accept(self, dev_eui: str, fcnt: int) -> tuple[bool, str]:
        q = self.seen.setdefault(dev_eui, deque(maxlen=self.window))
        mx = self.max.get(dev_eui)
        if mx is not None and fcnt < mx - self.window:
            q.clear()
            self.max[dev_eui] = fcnt
            q.append(fcnt)
            return True, "rejoin"
        if fcnt in q:
            return False, "dup"
        q.append(fcnt)
        self.max[dev_eui] = fcnt if mx is None else max(mx, fcnt)
        gap = "" if mx is None or fcnt <= mx + 1 else f"gap {fcnt - mx - 1}"
        return True, gap


def uplink_object(msg: dict, dev: Device) -> tuple[dict, int | None]:
    """UG65 上行 JSON → 解好的字段和时间。信封按 ChirpStack v3 / 星纵内置 NS 常见格式（devEUI、fCnt、fPort、rxInfo[].time/rssi/loRaSNR、
    data base64、object 解码后字段），待抓真实上行核对。时间用 UG65 接收时间（rxInfo[0].time，缺省 time / timestamp）。"""
    rx = msg.get("rxInfo") or [{}]
    best = max(rx, key=lambda r: r.get("rssi", -999)) if rx else {}
    ts = rx[0].get("time") or msg.get("time") or msg.get("timestamp")
    ts_ns = parse_iso_ns(ts) if isinstance(ts, str) else None
    obj = dict(msg.get("object") or {})
    dec = DECODERS.get(dev.template.params.get("decoder"))
    if not obj and msg.get("data") and dec:
        obj = dec(base64.b64decode(msg["data"]))
    obj["_rssi"] = best.get("rssi")
    obj["_snr"] = best.get("loRaSNR", best.get("snr"))
    return obj, ts_ns


def uplink_readings(msg: dict, dev: Device) -> tuple[list[Reading], int | None]:
    """UG65 上行 JSON → 一台设备的读数。"""
    obj, ts_ns = uplink_object(msg, dev)
    out = []
    for p in dev.template.points.values():
        v = obj.get(p.field or p.key)
        if v is None:
            continue
        out.append(Reading(dev.id, p.key, round(float(v) * p.scale, 4), GOOD, p.unit, ts_ns,
                           "ns" if ts_ns is not None else "gateway"))   # 没有 UG65 时间（实测 UC100 rxInfo 不带 time）→ 网关收到时刻
    return out, ts_ns


def split_readings(obj: dict, dev: Device, ts_ns: int | None) -> list[Reading]:
    """一个 UC100 接几块表：从已经解好的这一帧里取 dev 那 10 个通道（点表写相对通道 1–10，加上它的 channel_start）。
    缺通道、读失败、不是有限数的只跳过这一个点，不影响同一帧里的别的点和别的表。"""
    out = []
    for p in dev.template.points.values():
        field = p.field or p.key
        if m := cfgcheck.UC100_FIELD.fullmatch(field):
            field = f"modbus_chn_{int(dev.params['channel_start']) + int(m[1]) - 1}{m[2] or ''}"
        v = obj.get(field)
        if v is None or isinstance(v, bool):
            continue
        try:
            v = float(v) * p.scale
        except (ValueError, TypeError, OverflowError):
            continue
        if math.isfinite(v):
            out.append(Reading(dev.id, p.key, round(v, 4), GOOD, p.unit, ts_ns, "ns" if ts_ns is not None else "gateway"))
    return out


class LoraUg65Driver(PushDriver):
    """订阅 UG65 推到 MQTT 的上行（真机：树莓派本地 mosquitto，独立 listener + UG65 专用账号；模拟：云端 broker 上的
    模拟器账号）。QoS1 + 持久会话。收到即转成读数交给 collector 核心（入队、分配 seq）；本驱动不碰 seq。"""

    def __init__(self, bus: dict, devices: list[Device]):
        super().__init__(bus, devices)
        self.by_eui, self.split = {}, {}   # split：DevEUI → 共用这个 UC100 的几块表；没有分表时是空的
        for d in devices:
            eui = str(d.params.get("dev_eui", "")).lower()
            if not eui:
                raise ValueError(f"lora device {d.id} needs dev_eui")
            self.by_eui[eui] = d
            if d.template.params.get("uc100_split") is True:
                self.split.setdefault(eui, []).append(d)
        for eui, ms in self.split.items():   # 平台下发的包收包时已经查过；这里挡手写的本机 YAML，不让几块表串数
            starts = sorted(d.params.get("channel_start") if type(d.params.get("channel_start")) is int else 0 for d in ms)
            if starts[0] < 1 or starts[-1] > cfgcheck.UC100_MAX_START or any(not cfgcheck.uc100_share(a, b) for a, b in zip(starts, starts[1:])) \
                    or any(str(d.params.get("dev_eui", "")).lower() == eui and d not in ms for d in devices):
                raise ValueError(f"UC100 {eui}：几块表的通道起点（channel_start）没填、越界或重叠")
            if bad := [f"{d.id}:{p.key}" for d in ms for p in d.template.points.values() if not cfgcheck.uc100_field_ok(p.field or p.key)]:
                raise ValueError(f"UC100 {eui}：分表点表的 field 只能写相对通道 modbus_chn_1 到 modbus_chn_{cfgcheck.UC100_WIDTH}：{'、'.join(bad[:5])}")
        self.topic = bus.get("topic", "lora/+/uplink")
        self.filter = FcntFilter()
        self.stats = {"rx": 0, "dup": 0, "unknown": 0, "rejoin": 0, "bad": 0, "lost": 0}
        self.cli = None
        self.lock = threading.Lock()

    def handle(self, payload: bytes) -> list[Reading] | None:
        try:
            msg = json.loads(payload)
            if isinstance(msg, dict) and "devEUI" not in msg:
                # UG65 给设备配了 Payload Codec 时只推解码后的对象（11-22 实测 UC100：{"modbus_chn_1":316,"modbus_chn_2":231}），
                # 没有 devEUI 认不出是哪台设备：安全忽略，记 debug，不算坏帧（UG65 上编解码器应设为 None，推原始 JSON）
                self.stats["no_eui"] = self.stats.get("no_eui", 0) + 1
                log.debug("lora: uplink without devEUI ignored: %.200s", payload)
                return None
            eui = str(msg["devEUI"]).lower()
            fcnt = int(msg["fCnt"])
        except (ValueError, KeyError, TypeError):
            self.stats["bad"] += 1
            return None
        dev = self.by_eui.get(eui)
        if dev is None:
            self.stats["unknown"] += 1
            return None
        with self.lock:
            ok, why = self.filter.accept(eui, fcnt)
        if not ok:
            self.stats["dup"] += 1
            return None
        if why == "rejoin":
            self.stats["rejoin"] += 1
            log.warning("lora %s fCnt reset to %d (rejoin)", dev.id, fcnt)
        elif why.startswith("gap"):
            self.stats["lost"] += int(why.split()[1])
        self.stats["rx"] += 1
        self.msgs, self.last_msg = self.msgs + 1, time.monotonic()
        try:
            if meters := self.split.get(eui):   # 整帧只解一次，按通道分给各表
                obj, ts_ns = uplink_object(msg, dev)
                readings = [r for m in meters for r in split_readings(obj, m, ts_ns)]
            else:
                readings, _ = uplink_readings(msg, dev)
        except (ValueError, TypeError) as e:
            self.stats["bad"] += 1
            log.warning("lora %s bad uplink: %s", dev.id, e)
            return None
        return readings

    def open(self, on_readings):
        import paho.mqtt.client as mqtt
        b = self.bus
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=b.get("client_id", "collector-lora"),
                          clean_session=False, protocol=mqtt.MQTTv311)
        if b.get("username"):
            cli.username_pw_set(b["username"], os.environ.get(b.get("password_env", "MQTT_PASSWORD"), ""))

        def on_connect(c, userdata, flags, rc, props):
            log.info("lora broker connected rc=%s, subscribe %s", rc, self.topic)
            c.subscribe(self.topic, qos=1)

        def on_message(c, userdata, m):
            r = self.handle(m.payload)
            if r:
                on_readings(r)

        cli.on_connect, cli.on_message = on_connect, on_message
        cli.reconnect_delay_set(1, 30)
        cli.connect_async(b.get("host", "localhost"), int(b.get("port", 1883)), 30)
        cli.loop_start()
        self.cli = cli

    def connected(self) -> bool:
        return self.cli is not None and self.cli.is_connected()

    def close(self):
        if self.cli:
            self.cli.disconnect()
            self.cli.loop_stop()


DRIVERS: dict[str, type] = {
    "modbus_tcp": ModbusTcpDriver,
    "modbus_rtu": ModbusRtuDriver,
    "miot_plug": MiotPlugDriver,
    "lorawan_ug65": LoraUg65Driver,
}
