"""协议驱动注册表（方案 v3 修订 §3.1）。

collector 主循环不按协议分支：每条总线按 `driver` 名从 DRIVERS 里取一个类。

- 轮询型 PollDriver：`read(dev, poll) -> list[Reading]`，通信失败抛 DriverError（调用方记 BAD_COMM）。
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
import os
import threading
import urllib.request
from collections import deque
from datetime import datetime
from typing import Callable, NamedTuple

from .modbus_ro import ModbusReadError, ReadOnlyModbusRtu, ReadOnlyModbusTcp
from .pointmap import BAD_COMM, GOOD, Device, Poll, decode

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
    pass


class PollDriver:
    kind = "poll"

    def __init__(self, bus: dict):
        self.bus = bus

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def read(self, dev: Device, poll: Poll) -> list[Reading]:
        raise NotImplementedError


class PushDriver:
    kind = "push"

    def __init__(self, bus: dict, devices: list[Device]):
        self.bus, self.devices = bus, devices

    def open(self, on_readings: Callable[[list[Reading]], None]) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


# ---------------------------------------------------------------- Modbus
class _Modbus(PollDriver):
    def read(self, dev: Device, poll: Poll) -> list[Reading]:
        try:
            regs = self.client.read(poll.fc, dev.unit_id, poll.start, poll.count)
        except ModbusReadError as e:
            raise DriverError(str(e)) from e
        out = []
        t = dev.template
        for p in poll.points:
            off = p.addr - poll.start
            v, q = decode(t, p, regs[off:off + (2 if p.type == "float32" else 1)])
            out.append(Reading(dev.id, p.key, None if v is None else round(v, 6), q, p.unit))
        return out

    def close(self) -> None:
        self.client.close()


class ModbusTcpDriver(_Modbus):
    def __init__(self, bus: dict):
        super().__init__(bus)
        self.client = ReadOnlyModbusTcp(bus["host"], int(bus["port"]), float(bus.get("timeout_s", 0.3)))


class ModbusRtuDriver(_Modbus):
    """bus: link = serial（port=/dev/rs485-a, baudrate, parity, stopbits, bytesize）或 tcp（host, port：RTU over TCP）。"""

    def __init__(self, bus: dict):
        super().__init__(bus)
        link = bus.get("link", "serial")
        if link == "serial" and not bus.get("port"):
            raise ValueError("modbus_rtu serial bus needs port")
        self.client = ReadOnlyModbusRtu(
            link=link, port=bus.get("port"), host=bus.get("host"), baudrate=int(bus.get("baudrate", 9600)),
            bytesize=int(bus.get("bytesize", 8)), parity=str(bus.get("parity", "N")), stopbits=int(bus.get("stopbits", 1)),
            timeout_s=float(bus.get("timeout_s", 0.3)))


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

    def read(self, dev: Device, poll: Poll) -> list[Reading]:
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


def uplink_readings(msg: dict, dev: Device) -> tuple[list[Reading], int | None]:
    """UG65 上行 JSON → 读数。信封按 ChirpStack v3 / 星纵内置 NS 常见格式（devEUI、fCnt、fPort、rxInfo[].time/rssi/loRaSNR、
    data base64、object 解码后字段），待抓真实上行核对。时间用 UG65 接收时间（rxInfo[0].time，缺省 time / timestamp）。"""
    rx = msg.get("rxInfo") or [{}]
    best = max(rx, key=lambda r: r.get("rssi", -999)) if rx else {}
    ts = rx[0].get("time") or msg.get("time") or msg.get("timestamp")
    ts_ns = parse_iso_ns(ts) if isinstance(ts, str) else None
    obj = dict(msg.get("object") or {})
    if not obj and msg.get("data") and dev.template.params.get("decoder") == "milesight_em300":
        obj = decode_em300_tlv(base64.b64decode(msg["data"]))
    obj["_rssi"] = best.get("rssi")
    obj["_snr"] = best.get("loRaSNR", best.get("snr"))
    out = []
    for p in dev.template.points.values():
        v = obj.get(p.field or p.key)
        if v is None:
            continue
        out.append(Reading(dev.id, p.key, round(float(v) * p.scale, 4), GOOD, p.unit, ts_ns, "ns"))
    return out, ts_ns


class LoraUg65Driver(PushDriver):
    """订阅 UG65 推到 MQTT 的上行（真机：树莓派本地 mosquitto，独立 listener + UG65 专用账号；模拟：云端 broker 上的
    模拟器账号）。QoS1 + 持久会话。收到即转成读数交给 collector 核心（入队、分配 seq）；本驱动不碰 seq。"""

    def __init__(self, bus: dict, devices: list[Device]):
        super().__init__(bus, devices)
        self.by_eui = {}
        for d in devices:
            eui = str(d.params.get("dev_eui", "")).lower()
            if not eui:
                raise ValueError(f"lora device {d.id} needs dev_eui")
            self.by_eui[eui] = d
        self.topic = bus.get("topic", "lora/+/uplink")
        self.filter = FcntFilter()
        self.stats = {"rx": 0, "dup": 0, "unknown": 0, "rejoin": 0, "bad": 0, "lost": 0}
        self.cli = None
        self.lock = threading.Lock()

    def handle(self, payload: bytes) -> list[Reading] | None:
        try:
            msg = json.loads(payload)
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
        try:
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
