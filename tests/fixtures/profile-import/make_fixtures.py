"""生成 P2-28b 文件抽取的夹具（points.* 和三个坏文件）；改了重跑 python tests/fixtures/profile-import/make_fixtures.py 再提交。"""
import io
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROWS = [("测点", "地址", "类型", "倍率"), ("A 相电压", 40001, "uint16", 0.1), ("有功功率", 40003, "int32", 1)]


def text_pdf(pages: list[list[str]], password: str | None = None) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    font = w._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                           NameObject("/BaseFont"): NameObject("/Helvetica")}))
    for lines in pages:
        p = w.add_blank_page(300, 200)
        if lines:
            s = DecodedStreamObject()
            s.set_data(("BT /F1 10 Tf 14 TL 20 170 Td " + " ".join(f"({t}) Tj T*" for t in lines) + " ET").encode("latin-1"))
            p[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            p[NameObject("/Contents")] = w._add_object(s)
    if password:
        w.encrypt(password, algorithm="AES-128")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def main():
    import docx
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "点表"
    for r in ROWS:
        ws.append(r)
    wb.save(HERE / "points.xlsx")
    # 最后一行是给 web/scripts/check-dist 用的 ASCII 标记：GBK 内容按 UTF-8 读是乱码，取不到标记，check-dist 的测试会失败
    csv_rows = ROWS + [["p2-28b-gbk-csv-fixture"]]
    (HERE / "points.csv").write_bytes("\n".join(",".join(map(str, r)) for r in csv_rows).encode("gbk") + b"\n")
    d = docx.Document()
    d.add_paragraph("Modbus 点表说明")
    t = d.add_table(rows=len(ROWS), cols=4)
    for i, r in enumerate(ROWS):
        for j, v in enumerate(r):
            t.cell(i, j).text = str(v)
    t.cell(0, 2).merge(t.cell(0, 3))   # 合并格：抽出来只出一次
    d.add_paragraph("字序：高字在前")
    d.save(HERE / "points.docx")
    (HERE / "points.pdf").write_bytes(text_pdf([["Modbus register map"], ["40001 Voltage Ua uint16 0.1", "40003 Power P int32 1"]]))
    (HERE / "too-many-pages.pdf").write_bytes(text_pdf([[]] * 201))
    (HERE / "encrypted.pdf").write_bytes(text_pdf([["secret"]], password="x"))
    # 坏文件：zip 目录完整（上传时的检查放行），workbook.xml 不是 XML
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "not xml")
    (HERE / "bad.xlsx").write_bytes(buf.getvalue())


if __name__ == "__main__":
    main()
