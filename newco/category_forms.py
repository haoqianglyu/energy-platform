"""P2-03b 按表单族校验（规划 phase2-model-ai.md 2.2「P2-03b」，原规划 4.2 条目 4）。开关 CATEGORY_FORMS（默认 0，读法同 ENERGY_CONFIG）。

类别的 form_kind（99zu）决定用哪一套表单，也决定新建型号、发布点表、配入设备时多校验什么：
- meter 电表：型号额定参数要相数 rated.phase（1P / 3P）和是否外接互感器 rated.ext_ct（true / false）；
  配入要接线方式 form.wiring（和相数对得上），外接互感器的型号还要互感器变比 form.ct_ratio（明确不外接的不收）。
- device 带协议的设备：型号第一次发布点表（草稿 → 启用）时要至少一条启用的规格（model_spec，99zr）；配入可选区域。
- thermostat 房间温控器：点表要有 device_types.THERMOSTAT_KEYS 这 5 个点（每次发布都查）；配入要选房间（form.area_id）。
- sensor 传感器：型号要量程 rated.range = [下限, 上限]；配入要接入方式 form.access（存进 device.rated.access）和「测的是哪台设备或区域」
  （form.measures_device_id / form.area_id 至少一个）。直连 485、LoRa 直连接网关（选总线和地址，LoRa 的地址是 DevEUI）；
  接在采集模块通道上、挂在 LoRa 节点下的不接网关（通道在模块 / 节点的测点上指过来）。
- gateway 网关类：配入不收 form 里的任何字段。
开关关：以上都不做，接口收到新字段 → 422，响应里不带新列（调用方负责）。
"""
from __future__ import annotations

from typing import Any

from . import device_types
from .errors import ApiError

FLAG = "CATEGORY_FORMS"
API_FORM_KINDS = ("meter", "device", "sensor", "gateway")   # 接口能写的表单族：thermostat 只由种子写（P2-03a 回滚靠它认种子行）
PHASES = ("1P", "3P")
WIRING = {"1P": ("1P2W",), "3P": ("3P3W", "3P4W")}
ACCESS = ("rs485", "ai_channel", "lora_direct", "lora_node")
ACCESS_PENDING: tuple[str, ...] = ()   # 待接入线的接入方式（先拒）；两种 LoRa 12/18 放开（强哥：开了分表单后页面加不了 LoRa 传感器）
VIA_GATEWAY = ("rs485", "lora_direct")   # 直接接网关：要选网关和总线；其余（ai_channel、lora_node）不接网关
FORM_FIELDS = {"meter": ("wiring", "ct_ratio", "area_id"), "device": ("area_id",), "thermostat": ("area_id",),
               "sensor": ("access", "measures_device_id", "area_id"), "gateway": ()}
FORM_RATED_KEYS = ("wiring", "ct_ratio", "access")   # 配入时表单写进 device.rated 的键（现场装法，原位更换换型号时保留）


def enabled() -> bool:
    return device_types.enabled(FLAG)


def default_form_kind(role: str) -> str:
    """接口新建类别没给表单族时按角色取：网关角色 → gateway，其余 → device（同 99zu 对界面新建类别的回填）。"""
    return "gateway" if role == "gateway" else "device"


def off_gate(old_model, data, handler):
    """请求体模型的 wrap 校验器：开关关、请求体带了 P2-03b 新加的字段（显式 null 也算）时，按 P2-03b 之前的模型（extra="forbid"）
    校验整个请求体，让 pydantic 自己报「未知字段」，422 的响应和合并前逐字相同（含同一请求里别的字段错误、顺序）。"""
    if not enabled() and isinstance(data, dict) and set(data) - set(old_model.model_fields):
        old_model.model_validate(data)
    return handler(data)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def model_issues(form_kind: str | None, rated: dict | None) -> list[str]:
    """新建 / 改型号时额定参数的必填项。"""
    r = rated or {}
    errs = []
    if form_kind == "meter":
        if r.get("phase") not in PHASES:
            errs.append("电表型号要填相数 rated.phase（1P / 3P）")
        if not isinstance(r.get("ext_ct"), bool):
            errs.append("电表型号要填是否外接互感器 rated.ext_ct（true / false）")
    elif form_kind == "sensor":
        rng = r.get("range")
        if not (isinstance(rng, list) and len(rng) == 2 and all(_num(x) for x in rng) and rng[0] < rng[1]):
            errs.append("传感器型号要填量程 rated.range = [下限, 上限]（下限小于上限）")
    return errs


def publish_issues(c, form_kind: str | None, model_id: int, model_status: str, content: dict | None) -> list[str]:
    """发布点表时按表单族多查的：温控器的 5 个标准点；带协议设备的型号第一次发布（草稿 → 启用）时要有启用的规格。"""
    errs = []
    if form_kind == "thermostat":
        have = {p.get("key") for p in (content or {}).get("points", []) if isinstance(p, dict)}
        miss = [k for k in device_types.THERMOSTAT_KEYS if k not in have]
        if miss:
            errs.append(f"温控器点表缺标准点 {', '.join(miss)}")
    elif form_kind == "device" and model_status == "draft":
        if not c.execute("SELECT 1 FROM model_spec WHERE model_id = %s AND status = 'active' LIMIT 1", (model_id,)).fetchone():
            errs.append("带协议设备的型号要至少一条启用的规格才能启用")
    return errs


def check_access_bus(acc: str | None, bus_driver: str | None) -> None:
    """传感器接入方式和总线驱动要对得上（配入和改总线都查）：LoRa 直连只能选 LoRaWAN 总线，直连 485 不能选 LoRaWAN 总线。"""
    if bus_driver is not None and acc in VIA_GATEWAY and (acc == "lora_direct") != bus_driver.startswith("lorawan"):
        _bad(f"{'LoRa 直连要选 LoRaWAN 总线' if acc == 'lora_direct' else '直连 485 不能选 LoRaWAN 总线'}（所选总线驱动 {bus_driver}）")


def _bad(msg: str):
    raise ApiError(422, msg, "config_invalid")


def assign_values(c, form_kind: str, form: dict[str, Any], rated: dict | None, station_id: int, gateway_id: str | None,
                  bus_driver: str | None = None) -> dict:
    """配入时按表单族校验 form（调用方已在事务里、已拿站锁）。返回要写到新设备上的列：area_id、measures_device_id、rated（接线方式、变比）。"""
    given = {k for k, v in form.items() if v is not None}
    extra = sorted(given - set(FORM_FIELDS.get(form_kind, ())))
    if extra:
        _bad(f"表单族 {form_kind} 的设备不收 {', '.join(extra)}")
    out: dict[str, Any] = {}
    if form_kind == "meter":
        phase, ext_ct = (rated or {}).get("phase"), (rated or {}).get("ext_ct")
        if form.get("wiring") is None:
            _bad("电表要填接线方式 wiring")
        if phase in WIRING and form["wiring"] not in WIRING[phase]:
            _bad(f"型号是 {phase} 表，接线方式只能是 {' / '.join(WIRING[phase])}")
        if ext_ct is True and form.get("ct_ratio") is None:
            _bad("外接互感器的电表要填互感器变比 ct_ratio")
        if ext_ct is False and form.get("ct_ratio") is not None:   # 没填 ext_ct 的老型号 / 占位型号：变比可填可不填
            _bad("型号不外接互感器，不收 ct_ratio")
        out["rated"] = {k: form[k] for k in ("wiring", "ct_ratio") if form.get(k) is not None}
    elif form_kind == "thermostat" and form.get("area_id") is None:
        _bad("温控器要选房间 area_id")
    elif form_kind == "sensor":
        acc = form.get("access")
        if acc is None:
            _bad("传感器要选接入方式 access")
        if acc in ACCESS_PENDING:
            _bad(f"接入方式 {acc} 待接入线，暂不能选")
        if acc in VIA_GATEWAY and gateway_id is None:
            _bad(f"{'直连 485' if acc == 'rs485' else 'LoRa 直连'}的传感器要选网关和总线")
        check_access_bus(acc, bus_driver)
        if acc in ACCESS and acc not in VIA_GATEWAY and gateway_id is not None:
            _bad(f"{'接在采集模块通道上' if acc == 'ai_channel' else '挂在 LoRa 节点下'}的传感器不直接接网关；"
                 f"通道在{'采集模块' if acc == 'ai_channel' else 'LoRa 节点'}的测点上指过来（测点计量对象）")
        if form.get("measures_device_id") is None and form.get("area_id") is None:
            _bad("传感器要选测的是哪台设备（measures_device_id）或哪个区域（area_id）")
        out["rated"] = {"access": acc}   # 接入方式存进 device.rated（不进配置包），编辑时回显
    if form.get("area_id") is not None:
        from .api_admin_energy_write import AREA_LOCK   # 晚导入：energy_write 导入了 devcfg
        c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (AREA_LOCK, station_id))   # 和删区域排队
        if not c.execute("SELECT 1 FROM station_area WHERE id = %s AND station_id = %s", (form["area_id"], station_id)).fetchone():
            _bad(f"区域 #{form['area_id']} 不存在或不属于本项目")
        out["area_id"] = form["area_id"]
    if form.get("measures_device_id") is not None:
        out["measures_device_id"] = same_station_device(c, form["measures_device_id"], station_id)
    return out


def same_station_device(c, did: int, station_id: int, self_id: int | None = None) -> int:
    """计量对象：本项目在用的设备，不能是自己；锁住（FOR SHARE）挡并发移出。"""
    r = c.execute("SELECT id FROM device WHERE id = %s AND station_id = %s AND status = 'active' FOR SHARE", (did, station_id)).fetchone()
    if not r or did == self_id:
        _bad(f"计量对象 #{did} 不存在、不属于本项目、已移出或是自己")
    return did
