"""只读 Modbus 驱动。

一期物理只读：功能码白名单 **写死在这里**，只放行 FC3（读保持寄存器）/ FC4（读输入寄存器），
其他功能码在发出前就拒绝并记日志。配置文件无法放开（方案 3.1、0-4）。
本类不暴露底层 client，上层拿不到写接口。

一次 read = 一次请求（pymodbus 自身 retries 固定 0）。重试由总线线程按时间预算做（collector.BusWorker），
这里只负责把失败分成两类（ModbusReadError.retryable）：
- 可重试：超时 / 无回应（pymodbus 把 CRC 错的坏帧丢掉，表现也是无回应）、回帧从站地址 / 功能码 / 长度对不上；
- 不可重试：从站回了 Modbus 异常码（设备明确拒绝，再发一遍还是一样）、连不上串口 / 主机。
串口（link = serial）超时不关口：FTDI 口关了重开实测要 1.6 s（2026-12-04 gw01 rs485-b），关一次整条总线丢好几拍；
只在连接级错误（ConnectionException，口拔了 / 读写报 OSError）时关，下次 read 重连。TCP 照旧：任何错误都关，下次重连。
"""
from __future__ import annotations

import logging
from contextlib import contextmanager

from pymodbus import FramerType
from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusException, ModbusIOException

log = logging.getLogger("modbus_ro")

ALLOWED_FC = frozenset({3, 4})


class ForbiddenFunctionCode(Exception):
    pass


class ModbusReadError(Exception):
    """retryable = True：传输层失败（超时 / 无回应 / 坏帧 / 回帧对不上），同一请求再发一次可能成功。"""

    def __init__(self, msg: str, *, retryable: bool = False):
        super().__init__(msg)
        self.retryable = retryable


class _ReadOnly:
    """FC3 / FC4 只读。白名单检查在发送入口（read 的第一行），被拒绝时连接都不会建立、不会有报文发出。"""

    def __init__(self, client, *, keep_open_on_timeout: bool = False):
        self.__client = client
        self.__keep_open = keep_open_on_timeout

    @contextmanager
    def _timeout(self, timeout_s: float | None):
        """本次请求的应答超时临时改成 timeout_s（总线时间预算剩得不多时调用方会给更短的值），读完恢复。
        pymodbus 同步客户端（串口 / TCP）等应答都按 comm_params.timeout_connect 计时。"""
        cp = getattr(self.__client, "comm_params", None)
        if timeout_s is None or cp is None:
            yield
            return
        old = cp.timeout_connect
        cp.timeout_connect = min(float(old), float(timeout_s)) if old else float(timeout_s)
        try:
            yield
        finally:
            cp.timeout_connect = old

    def read(self, fc: int, unit_id: int, start: int, count: int, timeout_s: float | None = None) -> list[int]:
        if type(fc) is not int or fc not in ALLOWED_FC:   # 3.0 / True 之类不放行
            log.error("REJECTED function code %s (unit=%s start=%#x) — only FC3/FC4 allowed", fc, unit_id, start)
            raise ForbiddenFunctionCode(fc)
        c = self.__client
        try:
            if not c.connected and not c.connect():
                raise ModbusReadError("connect failed")
            with self._timeout(timeout_s):
                if fc == 3:
                    rr = c.read_holding_registers(start, count=count, device_id=unit_id)
                else:
                    rr = c.read_input_registers(start, count=count, device_id=unit_id)
        except ConnectionException as e:   # 口 / 连接坏了：关掉，下次 read 重连；重发没用
            c.close()
            raise ModbusReadError(str(e)) from e
        except ModbusIOException as e:     # 超时 / 无回应 / 坏帧 / 回帧从站地址不符
            if not self.__keep_open:
                c.close()
            raise ModbusReadError(str(e), retryable=True) from e
        except ModbusException as e:
            c.close()
            raise ModbusReadError(str(e)) from e
        if rr.isError():   # 从站回了异常码：设备明确拒绝，不重试
            raise ModbusReadError(f"exception response {rr}")
        # 核对从站地址、功能码和长度（方案 3.1）；对不上多半是串了别的帧（迟到的旧应答 / 干扰），可重试
        if rr.dev_id != unit_id or rr.function_code != fc or len(rr.registers) != count:
            raise ModbusReadError(f"mismatched response dev={rr.dev_id} fc={rr.function_code} n={len(rr.registers)}",
                                  retryable=True)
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
        super().__init__(client, keep_open_on_timeout=link == "serial")
