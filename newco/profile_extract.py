"""点表 AI 导入的文件抽取（P2-28b，规划 phase2-model-ai.md 2.3 节、问题 N7）：把原始文件变成带位置的文字块，写进
profile_import.extracted。只在 agent 容器里、而且只在子进程里解析（解析库漏洞多：崩了、卡了、吃内存都只记这一个任务失败，
不连累巡检和问答）。agent 线程调 extract()；子进程跑本模块的 main()（python -m newco.profile_extract <mime> <内存 MB>，
文件字节从 stdin 进，结果 JSON 从 stdout 出）。openpyxl / pypdf / python-docx 只在子进程里导入。

文字块（extracted.blocks，每块一个 text 加位置，行列页号都从 1 起）：
  xlsx：sheet、row、col；csv：row、col；docx：正文段落 para，表格单元格 table、row、col（合并格只出一次）；pdf：page、line。
失败原因是给人看的固定说明（不放原始异常文本）。
"""
from __future__ import annotations

import csv
import io
import json
import logging
import subprocess
import sys
from pathlib import Path

from . import profile_import as PI

log = logging.getLogger("agent.profile_extract")

TIMEOUT_S = 60
MEM_MB = 384            # 子进程地址空间上限（只在 Linux 上生效；agent 容器 mem_limit 512m）
MAX_PDF_PAGES = 200     # 整本手册请只截点表那几页
MAX_BLOCKS = 100_000
MAX_CHARS = 2_000_000
ROOT = Path(__file__).resolve().parents[1]
KIND = {mime: ext[1:] for ext, mime in PI.TYPES.items()}   # MIME → xlsx / csv / docx / pdf
CRASHED = "文件解析程序异常退出（文件可能已损坏或过于复杂），请另存一份再传"
NO_TEXT = "文件里没有抽到文字（扫描件或图片暂不支持），请传文字版"


class Reject(Exception):
    """文件不能用，消息直接给人看。"""


class _Blocks(list):
    chars = 0

    def add(self, text, **pos) -> None:
        text = str(text).strip()
        if not text:
            return
        self.chars += len(text)
        if len(self) >= MAX_BLOCKS or self.chars > MAX_CHARS:
            raise Reject("文件里的文字太多，请只留点表那部分再传")
        self.append({**pos, "text": text})


def _xlsx(data: bytes, out: _Blocks) -> dict:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            for r, row in enumerate(ws.iter_rows(min_row=1, min_col=1, values_only=True), 1):
                for c, v in enumerate(row, 1):
                    if v is not None:
                        out.add(v, sheet=ws.title, row=r, col=c)
        return {"sheets": wb.sheetnames}
    finally:
        wb.close()


def _csv(data: bytes, out: _Blocks) -> dict:
    for enc in ("utf-8-sig", "gb18030"):   # 和上传时（profile_import.check_file）认的编码一致
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Reject("CSV 的编码认不出（只认 UTF-8 和 GBK），请另存为 UTF-8 再传")
    for r, row in enumerate(csv.reader(io.StringIO(text, newline="")), 1):
        for c, v in enumerate(row, 1):
            out.add(v, row=r, col=c)
    return {"encoding": "utf-8" if enc == "utf-8-sig" else "gbk"}


def _docx(data: bytes, out: _Blocks) -> dict:
    import docx
    from docx.table import Table
    doc = docx.Document(io.BytesIO(data))
    para = table = 0
    for item in doc.iter_inner_content():   # 正文段落和表格按文中顺序
        if isinstance(item, Table):
            table += 1
            for r, row in enumerate(item.rows, 1):
                seen = set()
                for c, cell in enumerate(row.cells, 1):
                    if id(cell._tc) not in seen:   # 横向合并的格 python-docx 会重复给出
                        seen.add(id(cell._tc))
                        out.add(cell.text, table=table, row=r, col=c)
        else:
            para += 1
            out.add(item.text, para=para)
    return {"paragraphs": para, "tables": table}


def _pdf(data: bytes, out: _Blocks) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise Reject("PDF 设了密码或加密，请去掉密码另存一份再传")
    n = len(reader.pages)
    if n > MAX_PDF_PAGES:
        raise Reject(f"PDF 有 {n} 页，超过 {MAX_PDF_PAGES} 页上限，请只截点表那几页再传")
    for p, page in enumerate(reader.pages, 1):
        for i, line in enumerate((page.extract_text() or "").splitlines(), 1):
            out.add(line, page=p, line=i)
    return {"pages": n}


PARSERS = {"xlsx": _xlsx, "csv": _csv, "docx": _docx, "pdf": _pdf}


def parse(data: bytes, mime: str) -> dict:
    """在子进程里跑。返回 extracted；文件不能用抛 Reject。"""
    kind = KIND.get(mime)
    if kind is None:
        raise Reject("不支持这种文件类型")
    out = _Blocks()
    try:
        meta = PARSERS[kind](data, out)
    except (Reject, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001  解析库各种异常：统一成固定说明
        raise Reject(f"{kind} 文件打不开（可能已损坏或不是标准格式），请另存一份再传") from e
    if not out:
        raise Reject(NO_TEXT)
    return {"format": kind, **meta, "blocks": list(out)}


def _limit_memory(mb: int) -> None:
    if sys.platform.startswith("linux"):   # macOS 不支持收紧 RLIMIT_AS（本机开发时不限）
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (mb << 20, mb << 20))


def main(argv: list[str]) -> int:
    mime, mb = argv[0], int(argv[1])
    _limit_memory(mb)
    data = sys.stdin.buffer.read()
    try:
        res = {"extracted": parse(data, mime)}
    except Reject as e:
        res = {"error": str(e)}
    except MemoryError:
        res = {"error": "文件太复杂，解析时超出内存上限，请只留点表那部分再传"}
    sys.stdout.write(json.dumps(res, ensure_ascii=False, default=str))
    return 0


def extract(data: bytes, mime: str, timeout_s: float = TIMEOUT_S, mem_mb: int = MEM_MB,
            cmd: list[str] | None = None) -> tuple[dict | None, str | None]:
    """起子进程解析，返回 (extracted, None) 或 (None, 给人看的原因)。超时杀掉子进程；崩了、输出不对都只算这个文件失败。
    cmd 只给测试换成会崩 / 会卡的命令。"""
    cmd = cmd or [sys.executable, "-m", "newco.profile_extract", mime, str(mem_mb)]
    try:
        p = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout_s, cwd=ROOT)
    except subprocess.TimeoutExpired:
        return None, f"文件解析超时（超过 {timeout_s:g} 秒），请只留点表那部分再传"
    try:
        res = json.loads(p.stdout)
    except ValueError:
        res = None
    if p.returncode != 0 or not isinstance(res, dict) or not (res.get("extracted") or res.get("error")):
        log.warning("解析子进程异常退出（返回码 %s）：%s", p.returncode, p.stderr[-500:].decode("utf-8", "replace"))
        return None, CRASHED
    return res.get("extracted"), res.get("error")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
