"""点表 AI 导入的公共约定（P2-28a，规划 4.11；表见 deploy/db/init/99zv-profile-import.sql）。api（api_admin_import.py）和以后的
agent 导入线程（P2-28b 起）共用。纯函数，不连库。文件按扩展名定类型、再看文件头核对（不信 Content-Type）；api 只读 zip 目录
（不解压、不解析内容），真正的解析在 agent 容器的子进程里做。费用（config/agent.yaml 的 profile_import 段）：每次 run_cap_cny 元
（agent 守，P2-29a）；每天全平台合计 daily_cap_cny 元、daily_max_uploads 次（api 建任务时查，没结束的任务按单次上限预占）。

给 P2-28b 起 agent 的约定（费用上限靠它成立）：领任务时 status = 'running' 和 started_at 一起写；停下时（做完、失败、或发现已被
取消）tokens / cost_cny / duration_s 按 id 无条件写（不带 status 条件，任务已 cancelled 也写），只有 status 和结果列按状态条件写。
处理中被取消的任务（cancelled、started_at 有值、duration_s 为空）照旧按单次上限预占，直到 agent 写下 duration_s；agent 没写就
一直预占到当天结束（按创建日合计）。这样「上传 → 取消」反复来也绕不过每天的上限。
以后如果加「超时把卡住的任务标 failed」的清理：清理方没有实际费用，cost_cny 按单次上限 run_cap_cny 记，否则会少记一单。
"""
from __future__ import annotations

import io
import os
import zipfile

MAX_BYTES = 8 * 1024 * 1024
CHANNEL = "profile_import"        # NOTIFY 频道名，payload = 任务 id（P2-28b 的 agent 线程 LISTEN）
STATUSES = ("uploaded", "running", "need_review", "saved", "failed", "cancelled")
AI_MARK = "AI 整理，未实测"    # 型号和点表版本带出的标记；第一次在真网关上试读通过后摘掉（verified_at）
CANCELLABLE = ("uploaded", "running", "need_review")    # 存成草稿、失败、已取消的不能再取消
# 按单次上限预占的行：没结束的，和处理中被取消、agent 还没记下实际费用的（见模块说明）
HELD_SQL = ("(status IN ('uploaded', 'running') OR (status = 'cancelled' AND started_at IS NOT NULL AND duration_s IS NULL))")
MAX_ZIP_ENTRIES = 5000   # 真实 xlsx / docx 几十到几百个条目；读目录前先数，免得十几万个空条目把 api 内存撑爆
TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}
MACRO_EXTS = (".xlsm", ".xltm", ".xlsb", ".xlam", ".docm", ".dotm", ".xls", ".doc")
_OOXML_MAIN = {".xlsx": "xl/workbook.xml", ".docx": "word/document.xml"}
_DEFAULT_CAPS = {"run_cap_cny": 2.0, "daily_cap_cny": 10.0, "daily_max_uploads": 50}


def enabled() -> bool:
    return os.environ.get("PROFILE_AI_IMPORT", "0") == "1"


def cards() -> bool:
    """核对时少点几下（整表字节序卡、自定义点提示合成一条、量程不逐格确认），见 api_admin_import.review_state。"""
    return os.environ.get("PROFILE_IMPORT_CARDS", "0") == "1"


def caps() -> dict:
    """{run_cap_cny, daily_cap_cny, daily_max_uploads}：config/agent.yaml 的 profile_import 段，缺了用拍板的数（2 元 / 10 元 / 50 次）。"""
    from .diag_task import load_yaml
    try:
        cfg = (load_yaml("agent.yaml") or {}).get("profile_import") or {}
    except OSError:
        cfg = {}
    return {k: float(cfg.get(k, v)) for k, v in _DEFAULT_CAPS.items()}


def clean_filename(name: str) -> str:
    """去掉路径和首尾空白；1–200 字、不含控制字符，否则 ValueError（说明可直接给人看）。"""
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or len(name) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError("文件名要 1–200 个字，不能含控制字符")
    return name


def check_file(filename: str, data: bytes) -> str:
    """按扩展名和文件头核对，返回规范的 MIME；不收的抛 ValueError（说明可直接给人看）。"""
    ext = os.path.splitext(filename)[1].lower()
    if ext in MACRO_EXTS:
        raise ValueError(f"不收 {ext} 文件（带宏或旧版 Office 格式），请另存为 xlsx / docx 再传")
    if ext not in TYPES:
        raise ValueError("只收 xlsx、csv、docx、pdf 文件")
    if not data:
        raise ValueError("文件是空的")
    if len(data) > MAX_BYTES:
        raise ValueError(f"文件超过 {MAX_BYTES // 1024 // 1024} MB")
    if ext == ".pdf":
        if b"%PDF-" not in data[:1024]:
            raise ValueError("文件内容不是 PDF")
    elif ext == ".csv":
        if data.startswith((b"PK\x03\x04", b"%PDF-", b"\xd0\xcf\x11\xe0")) or b"\x00" in data:
            raise ValueError("文件内容不是 CSV 文本")
        for enc in ("utf-8-sig", "gb18030"):
            try:
                data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("CSV 文件的编码认不出（只认 UTF-8 和 GBK）")
    else:
        if not data.startswith(b"PK\x03\x04"):
            raise ValueError(f"文件内容不是 {ext[1:]}（加密或旧版 Office 文件不收）")
        # 先数中央目录条目的签名（ZipFile 只认带这个签名的条目，数出来只会多不会少），再读目录
        if data.count(b"PK\x01\x02") > MAX_ZIP_ENTRIES:
            raise ValueError(f"文件里的条目超过 {MAX_ZIP_ENTRIES} 个，不像正常的 {ext[1:]}")
        try:
            infos = zipfile.ZipFile(io.BytesIO(data)).infolist()   # 只读目录，不解压
        except (zipfile.BadZipFile, ValueError, OSError):
            raise ValueError(f"文件内容不是 {ext[1:]}（压缩包损坏）") from None
        if any(i.flag_bits & 0x1 for i in infos):
            raise ValueError("文件加密了，不收；请去掉密码再传")
        names = [i.filename for i in infos]
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise ValueError("文件里带宏，不收；请另存为不带宏的 xlsx / docx 再传")
        if "[Content_Types].xml" not in names or _OOXML_MAIN[ext] not in names:
            raise ValueError(f"文件内容不是 {ext[1:]}")
    return TYPES[ext]
