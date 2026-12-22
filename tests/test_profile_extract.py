"""P2-28b 文件抽取（不连库）：每种格式抽出带位置的文字块；坏文件、超页数、加密 PDF、认不出编码的 CSV 落成给人看的原因；
子进程超时、崩溃只算这个文件失败；开关关时不起导入线程。夹具由 tests/fixtures/profile-import/make_fixtures.py 生成。
评审第 1 轮：NUL 等控制字符去掉、docx 内层表格、xlsx 远处带格式的空格、子进程不带密钥、内存上限走 main、几处变异补用例。"""
import importlib.util
import io
import json
import os
import sys
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from newco import profile_extract as PE
from newco import profile_import as PI

FIX = Path(__file__).resolve().parent / "fixtures/profile-import"


_spec = importlib.util.spec_from_file_location("make_fixtures", FIX / "make_fixtures.py")
MF = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MF)
XLSX = PI.TYPES[".xlsx"]


def xlsx(build) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    build(wb.active)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run(name: str, data: bytes | None = None):
    data = data if data is not None else (FIX / name).read_bytes()
    return PE.extract(data, PI.check_file(name, data))   # 先过上传时的检查：夹具都是 api 会收下的文件


class ExtractTest(unittest.TestCase):
    def test_xlsx_broken_style(self):
        """样式下标越界的文件照样读得出数。"""
        import re
        import zipfile
        src, out = xlsx(lambda ws: ws.append(["功率", 37.5])), io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(src)) as a, zipfile.ZipFile(out, "w") as b:
            for n in a.namelist():
                d = a.read(n)
                b.writestr(n, re.sub(rb'<c r="B1"', b'<c r="B1" s="999"', d) if n.endswith("sheet1.xml") else d)
        self.assertEqual([x["text"] for x in PE.parse(out.getvalue(), XLSX)["blocks"]], ["功率", "37.5"])

    def test_xlsx(self):
        got, err = run("points.xlsx")
        self.assertIsNone(err)
        self.assertEqual((got["format"], got["sheets"]), ("xlsx", ["点表"]))
        self.assertIn({"sheet": "点表", "row": 2, "col": 2, "text": "40001"}, got["blocks"])
        self.assertIn({"sheet": "点表", "row": 3, "col": 1, "text": "有功功率"}, got["blocks"])
        self.assertEqual(len(got["blocks"]), 12)

    def test_csv_gbk_and_utf8(self):
        got, err = run("points.csv")
        self.assertEqual((err, got["encoding"]), (None, "gbk"))
        self.assertIn({"row": 2, "col": 1, "text": "A 相电压"}, got["blocks"])
        utf8 = (FIX / "points.csv").read_bytes().decode("gbk").encode("utf-8-sig")
        got2, _ = run("points.csv", utf8)
        self.assertEqual((got2["encoding"], got2["blocks"]), ("utf-8", got["blocks"]))

    def test_csv_bad_encoding(self):
        self.assertEqual(PE.extract(b"\xff\xfe\xfa,1\n", "text/csv"), (None, "CSV 的编码认不出（只认 UTF-8 和 GBK），请另存为 UTF-8 再传"))

    def test_docx_paragraphs_and_tables_in_order(self):
        got, err = run("points.docx")
        self.assertIsNone(err)
        b = got["blocks"]
        self.assertEqual(b[0], {"para": 1, "text": "Modbus 点表说明"})
        self.assertEqual(b[-1], {"para": 2, "text": "字序：高字在前"})
        self.assertIn({"table": 1, "row": 3, "col": 2, "text": "40003"}, b)
        self.assertEqual([x["col"] for x in b if x.get("row") == 1], [1, 2, 3])   # 合并格只出一次

    def test_pdf(self):
        got, err = run("points.pdf")
        self.assertIsNone(err)
        self.assertEqual(got["pages"], 2)
        self.assertEqual(got["blocks"], [{"page": 1, "line": 1, "text": "Modbus register map"},
                                         {"page": 2, "line": 1, "text": "40001 Voltage Ua uint16 0.1"},
                                         {"page": 2, "line": 2, "text": "40003 Power P int32 1"}])

    def test_rejects_with_reason(self):
        for name, want in (("bad.xlsx", "xlsx 文件打不开（可能已损坏或不是标准格式），请另存一份再传"),
                           ("too-many-pages.pdf", "PDF 有 201 页，超过 200 页上限，请只截点表那几页再传"),
                           ("encrypted.pdf", "PDF 加密（含只限权限的），暂不支持")):
            with self.subTest(name):
                self.assertEqual(run(name), (None, want))
        self.assertEqual(PE.extract(b",,\n", "text/csv"), (None, PE.NO_TEXT))   # 没有文字（扫描件同理）

    def test_owner_password_only_pdf_rejected(self):   # 打开不要密码、只限权限的也拒（不绕过「禁止复制」）
        from pypdf import PdfReader, PdfWriter
        w = PdfWriter(clone_from=PdfReader(FIX / "points.pdf"))
        w.encrypt(user_password="", owner_password="owner", algorithm="AES-128")
        buf = io.BytesIO()
        w.write(buf)
        self.assertEqual(run("a.pdf", buf.getvalue()), (None, PE.ENCRYPTED))

    def test_text_cap(self):
        csv = (FIX / "points.csv").read_bytes()
        for cap in ("MAX_BLOCKS", "MAX_CHARS"):   # 在本进程里直接调 parse（子进程里打不了补丁）
            with self.subTest(cap), mock.patch.object(PE, cap, 10), self.assertRaisesRegex(PE.Reject, "文字太多"):
                PE.parse(csv, "text/csv")

    def test_strips_chars_pg_cannot_store(self):   # 缺 ToUnicode 的字体 pypdf 会抽出 NUL，jsonb 存不下
        got, err = run("a.pdf", MF.text_pdf([["40001\0Ua\x01 uint16"]]))
        self.assertIsNone(err)
        self.assertEqual(got["blocks"], [{"page": 1, "line": 1, "text": "40001Ua uint16"}])
        b = PE._Blocks()
        b.add("A\x00\ud800B\x7f\tC")
        self.assertEqual(b, [{"text": "AB\tC"}])

    def test_docx_nested_table(self):
        import docx
        d = docx.Document()
        outer = d.add_table(rows=1, cols=2)
        outer.cell(0, 0).text = "外层"
        inner = outer.cell(0, 0).add_table(2, 2)
        inner.cell(1, 0).text = "40001"
        inner.cell(1, 1).add_table(1, 1).cell(0, 0).text = "uint16"
        outer.cell(0, 1).text = "右"
        buf = io.BytesIO()
        d.save(buf)
        got, err = run("a.docx", buf.getvalue())
        self.assertIsNone(err)
        self.assertEqual(got["blocks"], [{"table": 1, "row": 1, "col": 1, "text": "外层"},
                                         {"table": "1.1", "row": 2, "col": 1, "text": "40001"},
                                         {"table": "1.1.1", "row": 1, "col": 1, "text": "uint16"},
                                         {"table": 1, "row": 1, "col": 2, "text": "右"}])

    def test_xlsx_far_formatted_cell_is_fast(self):   # Ctrl+End 跑到最远处：没值只有格式，dimension 到 XFD1048576
        def build(ws):
            from openpyxl.styles import Font
            ws.append(["测点", "地址"])
            ws.cell(7, 5, 40001)
            ws["XFD1048576"].font = Font(bold=True)
        t0 = time.monotonic()
        got, err = PE.extract(xlsx(build), XLSX, timeout_s=20)
        self.assertIsNone(err)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(got["blocks"][-1], {"sheet": "Sheet", "row": 7, "col": 5, "text": "40001"})

    def test_xlsx_reads_cached_value_not_formula(self):   # data_only：只读缓存值
        data = xlsx(lambda ws: ws.__setitem__("A1", "=1+1"))
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as dst:
            for i in src.infolist():
                b = src.read(i)
                dst.writestr(i, b.replace(b"<f>1+1</f><v></v>", b"<f>1+1</f><v>2</v>") if "sheet1" in i.filename else b)
        self.assertIn(b"<v>2</v>", zipfile.ZipFile(buf).read("xl/worksheets/sheet1.xml"))
        got, err = PE.extract(buf.getvalue(), XLSX)
        self.assertEqual((err, got["blocks"]), (None, [{"sheet": "Sheet", "row": 1, "col": 1, "text": "2"}]))

    def test_child_env_has_no_secrets(self):
        secrets = {"DASHSCOPE_API_KEY": "k", "DB_PASSWORD": "p", "NEWCO_API_PASSWORD": "p", "NEWCO_CHAT_API_PASSWORD": "p"}
        code = "import json, os; print(json.dumps({'error': json.dumps(dict(os.environ))}))"
        with mock.patch.dict(os.environ, secrets):
            _, err = PE.extract(b"x", "text/csv", cmd=[sys.executable, "-c", code])
        env = json.loads(err)
        self.assertFalse(set(secrets) & set(env))
        self.assertEqual({k: env[k] for k in ("LANG", "LC_ALL", "PYTHONIOENCODING")}, {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                                                                                     "PYTHONIOENCODING": "utf-8"})
        self.assertLessEqual(set(env) - {"__CF_USER_TEXT_ENCODING"}, set(PE.child_env()))   # macOS 自己会补这一个

    def test_timeout_kills_child(self):
        got = PE.extract(b"x", "text/csv", timeout_s=1, cmd=[sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(got, (None, "文件解析超时（超过 1 秒），请只留点表那部分再传"))

    def test_crash_only_fails_this_file(self):
        for code in ("import os; os.abort()", "import sys; sys.exit(3)", "print('not json')",
                     "import sys; print('{\"error\": \"x\"}'); sys.exit(3)"):   # 输出合法但返回码不是 0
            with self.subTest(code), self.assertLogs("agent.profile_extract", "WARNING"):
                self.assertEqual(PE.extract(b"x", "text/csv", cmd=[sys.executable, "-c", code]), (None, PE.CRASHED))
        self.assertIsNone(run("points.csv")[1])   # 本进程照常，下一份照常抽

    @unittest.skipUnless(sys.platform.startswith("linux"), "RLIMIT_AS 只在 Linux 上收紧（macOS 不支持，本机开发时不限）")
    def test_memory_limit(self):   # 走真实的 main：mem_mb 一路传到 setrlimit
        # 上限压到 1 MB（比解释器起来后已占的地址空间还小）：之后任何新的内存映射都失败，导入 openpyxl 必然出错。
        # 40 MB 在 CI 的 Linux 上不够小，openpyxl 照样能导入（CI 第一次跑时发现），所以不用一个「看起来够小」的数
        got, err = PE.extract((FIX / "points.xlsx").read_bytes(), XLSX, mem_mb=1)
        self.assertIsNone(got)
        self.assertIn(err, (PE.OOM, PE.CRASHED))
        self.assertIsNone(PE.extract((FIX / "points.xlsx").read_bytes(), XLSX)[1])   # 默认上限照常抽

    def test_flag_off_no_thread(self):
        from newco.agent import importq
        before = {t.name for t in threading.enumerate()}
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}), mock.patch("psycopg.connect") as conn:
            self.assertIsNone(importq.start("dbname=x", threading.Event()))
        conn.assert_not_called()
        self.assertNotIn("agent-import", {t.name for t in threading.enumerate()} - before)


if __name__ == "__main__":
    unittest.main()
