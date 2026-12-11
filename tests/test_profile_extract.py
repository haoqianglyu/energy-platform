"""P2-28b 文件抽取（不连库）：每种格式抽出带位置的文字块；坏文件、超页数、加密 PDF、认不出编码的 CSV 落成给人看的原因；
子进程超时、崩溃只算这个文件失败；开关关时不起导入线程。夹具由 tests/fixtures/profile-import/make_fixtures.py 生成。"""
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from newco import profile_extract as PE
from newco import profile_import as PI

FIX = Path(__file__).resolve().parent / "fixtures/profile-import"


def run(name: str, data: bytes | None = None):
    data = data if data is not None else (FIX / name).read_bytes()
    return PE.extract(data, PI.check_file(name, data))   # 先过上传时的检查：夹具都是 api 会收下的文件


class ExtractTest(unittest.TestCase):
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
                           ("encrypted.pdf", "PDF 设了密码或加密，请去掉密码另存一份再传")):
            with self.subTest(name):
                self.assertEqual(run(name), (None, want))
        self.assertEqual(PE.extract(b",,\n", "text/csv"), (None, PE.NO_TEXT))   # 没有文字（扫描件同理）

    def test_text_cap(self):
        with mock.patch.object(PE, "MAX_BLOCKS", 3):   # 在本进程里直接调 parse（子进程里打不了补丁）
            with self.assertRaisesRegex(PE.Reject, "文字太多"):
                PE.parse((FIX / "points.csv").read_bytes(), "text/csv")

    def test_timeout_kills_child(self):
        got = PE.extract(b"x", "text/csv", timeout_s=1, cmd=[sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(got, (None, "文件解析超时（超过 1 秒），请只留点表那部分再传"))

    def test_crash_only_fails_this_file(self):
        for code in ("import os; os.abort()", "import sys; sys.exit(3)", "print('not json')"):
            with self.subTest(code), self.assertLogs("agent.profile_extract", "WARNING"):
                self.assertEqual(PE.extract(b"x", "text/csv", cmd=[sys.executable, "-c", code]), (None, PE.CRASHED))
        self.assertIsNone(run("points.csv")[1])   # 本进程照常，下一份照常抽

    @unittest.skipUnless(sys.platform.startswith("linux"), "RLIMIT_AS 只在 Linux 上收紧（macOS 不支持，本机开发时不限）")
    def test_memory_limit(self):
        code = "from newco import profile_extract as P; P._limit_memory(64); b = bytearray(256 << 20)"
        self.assertEqual(PE.extract(b"x", "text/csv", cmd=[sys.executable, "-c", code]), (None, PE.CRASHED))

    def test_flag_off_no_thread(self):
        from newco.agent import importq
        before = {t.name for t in threading.enumerate()}
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}), mock.patch("psycopg.connect") as conn:
            self.assertIsNone(importq.start("dbname=x", threading.Event()))
        conn.assert_not_called()
        self.assertNotIn("agent-import", {t.name for t in threading.enumerate()} - before)


if __name__ == "__main__":
    unittest.main()
