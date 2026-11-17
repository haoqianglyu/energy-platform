"""只读 Modbus 驱动。

一期物理只读：功能码白名单 **写死在这里**，只放行 FC3（读保持寄存器）/ FC4（读输入寄存器），
其他功能码在发出前就拒绝并记日志。配置文件无法放开（方案 3.1、0-4）。
本类不暴露底层 client，上层拿不到写接口。
"""
from __future__ import annotations

import logging

from pymodbus import FramerType
from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ModbusException

log = logging.getLogger("modbus_ro")

ALLOWED_FC = frozenset({3, 4})


class ForbiddenFunctionCode(Exception):
    pass


class ModbusReadError(Exception):
    pass


class _ReadOnly:
    """FC3 / FC4 只读。白名单检查在发送入口（read 的第一行），被拒绝时连接都不会建立、不会有报文发出。"""

    def __init__(self, client):
        self.__client = client

    def read(self, fc: int, unit_id: int, start: int, count: int) -> list[int]:
        if type(fc) is not int or fc not in ALLOWED_FC:   # 3.0 / True 之类不放行
            log.error("REJECTED function code %s (unit=%s start=%#x) — only FC3/FC4 allowed", fc, unit_id, start)
            raise ForbiddenFunctionCode(fc)
        c = self.__client
        try:
            if not c.connected and not c.connect():
                raise ModbusReadError("connect failed")
            if fc == 3:
                rr = c.read_holding_registers(start, count=count, device_id=unit_id)
            else:
                rr = c.read_input_registers(start, count=count, device_id=unit_id)
        except ModbusException as e:
            c.close()
            raise ModbusReadError(str(e)) from e
        if rr.isError():
            raise ModbusReadError(f"exception response {rr}")
        # 核对从站地址、功能码和长度（方案 3.1）
        if rr.dev_id != unit_id or rr.function_code != fc or len(rr.registers) != count:
            raise ModbusReadError(f"mismatched response dev={rr.dev_id} fc={rr.function_code} n={len(rr.registers)}")
        return list(rr.registers)

    def close(self) -> None:
        self.__client.close()


class ReadOnlyModbusTcp(_ReadOnly):
    """Modbus TCP（MBAP 帧）。模拟站和以后的 TCP 网关 / 串口服务器用。"""

    def __init__(self, host: str, port: int, timeout_s: float = 0.3):
        super().__init__(ModbusTcpClient(host, port=port, timeout=timeout_s, retries=0))


class ReadOnlyModbusRtu(_ReadOnly):
    """Modbus RTU（带 CRC 的 RTU 帧）。

    link = serial：真串口（树莓派 /dev/rs485-a，USB 转 485），或 socat 造的伪串口对接模拟器；
    link = tcp：RTU 帧走 TCP（「RTU over TCP」，模拟器 / 透传型串口服务器），报文和串口上的逐字节相同。
    一条总线同一时刻只发一个请求 —— 由调用方保证（collector 每条总线一个线程）。
    """

    def __init__(self, *, link: str = "serial", port: str | int | None = None, host: str | None = None,
                 baudrate: int = 9600, bytesize: int = 8, parity: str = "N", stopbits: int = 1, timeout_s: float = 0.3):
        if link == "serial":
            client = ModbusSerialClient(str(port), framer=FramerType.RTU, baudrate=baudrate, bytesize=bytesize,
                                        parity=parity, stopbits=stopbits, timeout=timeout_s, retries=0)
        elif link == "tcp":
            client = ModbusTcpClient(host, port=int(port), framer=FramerType.RTU, timeout=timeout_s, retries=0)
        else:
            raise ValueError(f"unknown RTU link {link!r} (serial / tcp)")
        super().__init__(client)
