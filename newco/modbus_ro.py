"""只读 Modbus 驱动。

一期物理只读：功能码白名单 **写死在这里**，只放行 FC3（读保持寄存器）/ FC4（读输入寄存器），
其他功能码在发出前就拒绝并记日志。配置文件无法放开（方案 3.1、0-4）。
本类不暴露底层 client，上层拿不到写接口。
"""
from __future__ import annotations

import logging

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

log = logging.getLogger("modbus_ro")

ALLOWED_FC = frozenset({3, 4})


class ForbiddenFunctionCode(Exception):
    pass


class ModbusReadError(Exception):
    pass


class ReadOnlyModbusTcp:
    def __init__(self, host: str, port: int, timeout_s: float = 0.3):
        self.__client = ModbusTcpClient(host, port=port, timeout=timeout_s, retries=0)

    def read(self, fc: int, unit_id: int, start: int, count: int) -> list[int]:
        if fc not in ALLOWED_FC:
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
