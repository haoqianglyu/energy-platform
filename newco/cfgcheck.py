"""配置包结构校验（纯函数）：网关 gwconfig 收包时和云端拼包 / 提交版本 / 下发时用同一套规则。
只依赖 pointmap（不依赖 paho / pymodbus / drivers），云端可直接用。"""
from __future__ import annotations

import math
import os
import re

from . import pointmap

PUBKEY_LINE_RE = re.compile(r"kid=([0-9a-f]{16})\s+public=([A-Za-z0-9+/]+=*)")


def parse_public_key(data: bytes | str) -> str:
    """平台配置签名公钥文本 → base64（32 字节 Ed25519 原始公钥）。认三种写法：
    `kid=<16 位十六进制> public=<base64>`（configd genkey / pubkey 的输出，校验 kid = sha256(公钥)[:16]）、纯 base64 一行、PEM。
    格式不对抛 ValueError。网关 gwconfig.load_public_key 和云端开通包共用。"""
    import base64
    import hashlib
    if isinstance(data, str):
        data = data.encode()
    data = data.strip()
    kid = None
    if data.startswith(b"-----BEGIN"):
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key
        raw = load_pem_public_key(data).public_bytes(Encoding.Raw, PublicFormat.Raw)
    else:
        text = data.decode("ascii")
        if text.startswith("kid="):
            m = PUBKEY_LINE_RE.fullmatch(text)
            if not m:
                raise ValueError("平台公钥格式不对（要 kid=<16 位十六进制> public=<base64>）")
            kid, text = m.groups()
        raw = base64.b64decode(text, validate=True)
    if len(raw) != 32:
        raise ValueError("平台公钥长度不对（要 Ed25519 32 字节）")
    if kid is not None and kid != hashlib.sha256(raw).hexdigest()[:16]:
        raise ValueError("平台公钥的 kid 和公钥不符（文件被改过或拼错）")
    return base64.b64encode(raw).decode()

# 驱动名单（与 newco.drivers.DRIVERS 的键一致，测试里核对）
TRANSPORT_DRIVERS = {"modbus": ("modbus_rtu", "modbus_tcp"), "lorawan": ("lorawan_ug65",), "miot": ("miot_plug",)}
DRIVER_LINKS = {"modbus_rtu": (None, "serial", "tcp"), "modbus_tcp": (None, "tcp"), "miot_plug": (None, "sim", "miio"),
                "lorawan_ug65": (None,)}
INT_MAX = 2**31 - 1
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
FREE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
SECRET_RE = re.compile(r"(password|passwd|secret|token|apikey|api_key|private_key|privkey|credential|credentials)$")   # 配置包里不放密钥，只放 *_env 引用名
DEV_PATH_RE = re.compile(r"^/dev/[A-Za-z0-9._/-]{1,64}$")
VERSION_RE = re.compile(r"^\d{1,4}(\.\d{1,4}){0,3}$")


# ---------------------------------------------------------------- 结构校验
def _int(lo, hi):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _num(lo, hi):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _str(n=200, rx=None):
    return lambda v: isinstance(v, str) and len(v) <= n and (rx is None or bool(rx.fullmatch(v)))


def _enum(*xs):
    return lambda v: isinstance(v, str) and v in xs


def _pair(v):
    return isinstance(v, list) and len(v) == 2 and all(_num(-1e12, 1e12)(x) for x in v) and v[0] < v[1]


def _bo(v):
    if v is None:
        return True
    if isinstance(v, str):
        return v.upper() in pointmap.BYTE_ORDERS
    return (isinstance(v, dict) and set(v) <= {"word", "byte"} and all(x in ("big", "little") for x in v.values()))


def _scalar(v):
    return v is None or isinstance(v, bool) or _num(-1e15, 1e15)(v) or _str(500)(v)


def _free_val(v):
    return _scalar(v) or (isinstance(v, list) and len(v) <= 64 and all(_scalar(x) for x in v))


def _bool(v):
    return isinstance(v, bool)


def _port(v):
    return _int(1, 65535)(v) or (_str(64, DEV_PATH_RE)(v) and ".." not in v)


def _obj(errs, path, d, known: dict, required=(), free=False) -> bool:
    if not isinstance(d, dict):
        errs.append(f"{path} 必须是对象")
        return False
    for k in required:
        if k not in d:
            errs.append(f"{path} 缺 {k}")
    for k, v in d.items():
        chk = known.get(k)
        if chk is not None:
            if not chk(v):
                errs.append(f"{path}.{k} 取值不合规")
        elif free and isinstance(k, str) and FREE_KEY_RE.fullmatch(k) and not SECRET_RE.search(k):
            if not _free_val(v):
                errs.append(f"{path}.{k} 只能是标量或扁平标量列表")
        else:
            errs.append(f"{path} 有未知字段 {str(k)[:40]!r}")
    return True


def _bounded(v, depth=0, budget=None) -> bool:
    budget = budget if budget is not None else [5000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 6:
        return False
    if isinstance(v, dict):
        return all(isinstance(k, str) and FREE_KEY_RE.fullmatch(k) and not SECRET_RE.search(k) and _bounded(x, depth + 1, budget)
                   for k, x in v.items())
    if isinstance(v, list):
        return all(_bounded(x, depth + 1, budget) for x in v)
    return _scalar(v)


TOP = {"schema": lambda v: v == 1, "gateway": lambda v: True, "data_source": _enum("field", "simulated"),
       "simulator": lambda v: isinstance(v, dict) and _bounded(v),   # 只给模拟器用，网关不解释；限深度 / 节点数（暂定，按 Fable）
       "buses": lambda v: isinstance(v, list) and len(v) <= 16, "templates": lambda v: isinstance(v, dict) and len(v) <= 256,
       "profiles": lambda v: isinstance(v, dict) and len(v) <= 256, "devices": lambda v: isinstance(v, list) and len(v) <= 200,
       "min_gateway_version": _str(20, VERSION_RE)}
GATEWAY = {"id": _str(64, ID_RE), "tenant": _str(64, ID_RE), "site": _str(64, ID_RE),
           "poll_interval_s": _num(0.1, 3600), "ns_time_synced": _bool}
BUS = {"id": _str(64, ID_RE), "driver": _enum(*DRIVER_LINKS), "transport": _enum("tcp", "rtu"),
       "link": _enum("serial", "tcp", "sim", "miio"), "host": _str(253), "port": _port,
       "baudrate": _int(300, 921600), "bytesize": _int(5, 8), "parity": _enum("N", "E", "O"),
       "stopbits": _int(1, 2), "timeout_s": _num(0.05, 30), "username": _str(64), "password_env": _str(64, ENV_RE),
       "client_id": _str(64), "topic": _str(200),
       "retries": _int(0, 5)}   # 与 drivers.MAX_RETRIES 一致（测试核对）；只有 Modbus 总线认
# 一个 UC100 接几块电表（点表 params.uc100_split = true）：几台设备填同一个 DevEUI，每台从 channel_start 起占 10 个通道，
# 点表只写相对通道 1–10。没带这个标志的点表一律按原来的规则走，这里不多查一个字
UC100_CAP, UC100_MIN_GATEWAY = "uc100.split.v1", "0.4.1"
UC100_WIDTH, UC100_MAX_START = 10, 23   # UC100 共 32 个通道
UC100_FIELD = re.compile(r"modbus_chn_([1-9]|10)(_reg_[2-4])?")
DEVICE = {"id": _str(64, ID_RE), "bus": _str(64, ID_RE), "template": _str(128), "unit_id": _int(0, 247),
          "dev_eui": _str(16, re.compile(r"^[0-9A-Fa-f]{16}$")), "host": _str(253), "port": _int(1, 65535),
          "token_env": _str(64, ENV_RE), "byte_order": _bo, "channel_start": _int(1, UC100_MAX_START),
          # 云端 siteconf 平铺进设备的展示 / 接线参数（白名单，暂定，按 Fable / Codex 第 1 轮）
          "name": _str(200), "rssi0": _num(-200, 50), "siid": _int(0, 1000), "piid": _int(0, 1000), "note": _str(500)}
ALARM = {"code": _str(64), "key": _str(64), "type": _str(32), "op": _str(8), "threshold": _num(-1e12, 1e12),
         "bounds": _pair, "level": _str(32), "name": _str(200), "duration_s": _num(0, 86400 * 7), "enabled": _bool,
         "hysteresis": _num(0, 1e12), "unit": _str(32), "note": _str(500)}
# 一份点表的网关结构上限。发布校验（registry.validate_profile）也按这两个数拦，改这里两边一起变
MAX_POLLS, MAX_POINTS = 64, 512
TEMPLATE = {"points": lambda v: isinstance(v, list) and 1 <= len(v) <= MAX_POINTS,
            "polls": lambda v: isinstance(v, list) and len(v) <= MAX_POLLS,
            "transport": _enum("modbus", "lorawan", "miot"), "byte_order": _bo, "interval_s": _num(0.1, 86400),
            "manual": _str(500), "decoder": _str(64, FREE_KEY_RE), "verify": _bool, "report_interval_s": _num(1, 86400),
            "alarms": lambda v: isinstance(v, list) and len(v) <= 64, "params": lambda v: isinstance(v, dict) and len(v) <= 64,
            **{k: _str(200) for k in ("brand", "model", "type", "category", "variant", "variant_name", "model_name")}}
POLL = {"fc": lambda v: type(v) is int and v in (3, 4), "start": _int(0, 65535), "count": _int(1, 125),
        "interval_s": _num(0.1, 86400)}
POINT = {"key": _str(64, re.compile(r"^[A-Za-z0-9_.-]{1,64}$")), "addr": _int(-1, 65535), "type": _enum(*pointmap.REG_COUNT),
         "unit": _str(32), "scale": _num(-1e9, 1e9), "convert": lambda v: True, "counter": _bool,
         "expected_interval_s": _num(0.1, 86400), "field": _str(64), "note": _str(500), "range": _pair,
         "bit": _int(0, 15)}   # 0.3.0 起（P2-27a）：只能用在 16 位类型上，见 check_config
CONVERT = {"kind": _enum("ma_linear"), "raw_div": _num(1e-9, 1e9), "in": _pair, "out": _pair,
           "bad_open_ma": _num(-1e6, 1e6), "bad_over_ma": _num(-1e6, 1e6)}
PROFILE = {"profile_id": _int(1, INT_MAX), "model_id": lambda v: v is None or _int(1, INT_MAX)(v),
           "version": lambda v: v is None or _int(0, INT_MAX)(v) or _str(40)(v)}




def _uc100_errs(c: dict) -> list[str]:
    """包里有 UC100 分表时才查：点表、通道起点、同一 DevEUI 的通道重叠（不分总线：两条总线能连同一个 UG65，一帧会被收两遍）。"""
    errs, seen = [], {}
    for d in c["devices"]:
        t = c["templates"][d["template"]]
        errs += [f"设备 {d['id']}：{e}" for e in uc100_device_errs(d, t) + (uc100_template_errs(t) if uc100_split(t) else [])]
        if t.get("transport") == "lorawan":
            for oid, other in seen.setdefault(str(d.get("dev_eui", "")).lower(), []):
                if (d.get("channel_start") is not None or other is not None) and not uc100_share(d.get("channel_start"), other):
                    errs.append(f"设备 {oid}、{d['id']} 在同一个 UC100 上占的通道重叠（每块表占 {UC100_WIDTH} 个）")
            seen[str(d.get("dev_eui", "")).lower()].append((d["id"], d.get("channel_start")))
    return errs


def _bus_errs(b: dict) -> list[str]:
    """驱动专属字段：只有 modbus_rtu 串口能用设备路径做 port；link 必须是该驱动认识的。"""
    drv, out = b.get("driver"), []
    if b.get("link") not in DRIVER_LINKS.get(drv, (None,)):
        out.append(f"总线 {b.get('id')}：驱动 {drv} 不支持 link={b.get('link')!r}")
    serial = drv == "modbus_rtu" and b.get("link", "serial") == "serial"
    if serial and not isinstance(b.get("port"), str):
        out.append(f"总线 {b.get('id')}：串口总线要写 port 设备路径")
    if not serial and "port" in b and not isinstance(b["port"], int):
        out.append(f"总线 {b.get('id')}：port 必须是端口号")
    if not serial and drv != "lorawan_ug65" and not b.get("host") and b.get("link") != "miio":
        out.append(f"总线 {b.get('id')}：缺 host")
    if "retries" in b and pointmap.bus_driver(b) not in TRANSPORT_DRIVERS["modbus"]:   # 旧写法 transport: tcp / rtu 也算 Modbus
        out.append(f"总线 {b.get('id')}：retries 只对 Modbus 总线有效")
    return out


def uc100_split(content) -> bool:
    p = content.get("params") if isinstance(content, dict) else None
    return isinstance(p, dict) and p.get("uc100_split") is True


def uc100_field_ok(field) -> bool:
    """分表点表能写的字段：相对通道，和整个 UC100 共用的信号强度。"""
    return field in ("_rssi", "_snr") or bool(UC100_FIELD.fullmatch(str(field)))


def uc100_template_errs(t: dict) -> list[str]:
    """分表点表自己的问题（发布校验和网关收包共用）。"""
    if t.get("transport") != "lorawan" or t.get("decoder") != "milesight_uc100":
        return ["UC100 分表点表要写 transport: lorawan、decoder: milesight_uc100"]
    bad = [p.get("key") for p in t["points"] if not uc100_field_ok(p.get("field") or p.get("key"))]
    return [f"UC100 分表点表的 field 只能是相对通道 modbus_chn_1 到 modbus_chn_{UC100_WIDTH}：{'、'.join(map(str, bad[:5]))}"] if bad else []


def uc100_device_errs(conn: dict, t) -> list[str]:
    """一台设备的通道起点和它的点表对不对得上。"""
    start = conn.get("channel_start")
    if not uc100_split(t):
        return ["通道起点（channel_start）只给 UC100 分表点表用"] if start is not None else []
    return [] if _int(1, UC100_MAX_START)(start) else [f"UC100 分表要填通道起点（channel_start），1–{UC100_MAX_START} 的整数"]


def uc100_share(a, b) -> bool:
    """同一个 DevEUI 上的两台设备能不能并存：a、b = 各自的通道起点（None = 不是分表，独占整个 UC100）。"""
    return a is not None and b is not None and abs(a - b) >= UC100_WIDTH


def check_config(c: dict, identity: dict) -> list[str]:
    """配置包结构校验。identity = {id, tenant, site}（本机 config.yaml 的身份锚点）。返回问题清单（空 = 通过）。"""
    errs: list[str] = []
    if not _obj(errs, "config", c, TOP, required=("schema", "gateway", "buses", "templates", "devices")):
        return errs
    if errs:
        return errs
    if _obj(errs, "gateway", c["gateway"], GATEWAY, required=("id", "tenant", "site")):
        for k in ("id", "tenant", "site"):
            if c["gateway"].get(k) != identity.get(k):
                errs.append(f"gateway.{k} 与本机不一致")
    bus_ids = set()
    for i, b in enumerate(c["buses"]):
        if _obj(errs, f"buses[{i}]", b, BUS, required=("id", "driver")):
            if b.get("id") in bus_ids:
                errs.append(f"总线 {b.get('id')} 重复")
            bus_ids.add(b.get("id"))
            if not errs:
                errs += _bus_errs(b)
    drivers = {b.get("id"): b.get("driver") for b in c["buses"] if isinstance(b, dict)} if not errs else {}
    if not errs:   # 串口独占打开：两条逻辑总线不能指向同一物理串口（第 3 轮审查）
        ports: dict = {}
        for b in c["buses"]:
            if b["driver"] == "modbus_rtu" and b.get("link", "serial") == "serial":
                ep = endpoint(b)
                if ep in ports:
                    errs.append(f"总线 {ports[ep]}、{b['id']} 指向同一串口")
                ports[ep] = b["id"]
    for name, t in c["templates"].items():
        p = f"templates[{str(name)[:40]}]"
        if not _obj(errs, p, t, TEMPLATE, required=("points",)) or errs:
            continue
        if t.get("params") is not None:
            _obj(errs, f"{p}.params", t["params"], {}, free=True)   # 点表实例参数默认值：扁平标量，键名受限、不能像密钥
            shadow = sorted(str(k) for k in t["params"] if k in TEMPLATE)
            if shadow:   # params 拍平进 Template.params，不能借它盖掉 decoder / report_interval_s 这类模板已知键（Fable 第 2 轮）
                errs.append(f"{p}.params 不能含模板已知键 {shadow}")
        for j, al in enumerate(t.get("alarms") or []):
            _obj(errs, f"{p}.alarms[{j}]", al, ALARM)
        for j, pl in enumerate(t.get("polls") or []):
            _obj(errs, f"{p}.polls[{j}]", pl, POLL, required=("fc", "start", "count"))
        for j, pt in enumerate(t.get("points") or []):
            if _obj(errs, f"{p}.points[{j}]", pt, POINT, required=("key",)) and pt.get("convert") is not None:
                _obj(errs, f"{p}.points[{j}].convert", pt["convert"], CONVERT, required=("kind", "raw_div", "in", "out"))
            if isinstance(pt, dict) and "bit" in pt and pt.get("type", "float32") not in pointmap.BIT_TYPES:
                errs.append(f"{p}.points[{j}].bit 只能用在 {' / '.join(pointmap.BIT_TYPES)} 上")
    if errs:
        return errs[:50]
    for k, v in (c.get("profiles") or {}).items():
        _obj(errs, f"profiles[{str(k)[:40]}]", v, PROFILE, required=("profile_id",))
    dev_ids = set()
    for i, d in enumerate(c["devices"]):
        if _obj(errs, f"devices[{i}]", d, DEVICE, required=("id", "bus", "template")) and not errs:
            if d.get("bus") not in bus_ids:
                errs.append(f"设备 {d.get('id')} 的总线 {d.get('bus')} 不存在")
            if d.get("template") not in c["templates"]:
                errs.append(f"设备 {d.get('id')} 的点表 {d.get('template')} 不存在")
            elif drivers.get(d.get("bus")) not in TRANSPORT_DRIVERS.get(c["templates"][d["template"]].get("transport", "modbus"), ()):
                errs.append(f"设备 {d.get('id')}：点表协议不能挂到 {drivers.get(d.get('bus'))} 总线")
            if d.get("id") in dev_ids:
                errs.append(f"设备 {d.get('id')} 重复")
            dev_ids.add(d.get("id"))
    if not errs and any(uc100_split(t) or "channel_start" in d for d in c["devices"] for t in (c["templates"][d["template"]],)):
        errs += _uc100_errs(c)
    return errs[:50]


def endpoint(bus: dict) -> str:
    """物理端点：串口按设备路径，其余按 host:port。试读按它取锁，总线改名 / 换口也锁得住同一条物理总线。"""
    if bus.get("driver") == "modbus_rtu" and bus.get("link", "serial") == "serial":
        # udev 别名 /dev/rs485-a 和 /dev/ttyUSB0 归一。只在网关本机有效：云端预检没有网关的 /dev，realpath 原样返回，
        # 别名和真名指向同一口在云端查不出来，由网关收包校验兜底
        return f"serial:{os.path.realpath(str(bus.get('port')))}"
    return f"net:{bus.get('host')}:{bus.get('port')}"
