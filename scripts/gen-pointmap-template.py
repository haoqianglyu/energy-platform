"""生成点表标准模板 web/public/templates/pointmap-template.xlsx（规划 3.9，P1-20），
和开关 POINT_TYPES_EXT 开时前端给的那份 pointmap-template-ext.xlsx（P2-27b：多一列「位」、多 uint32 / int32 和按位取值的示例行）。

    python scripts/gen-pointmap-template.py [--check]

只用标准库手写最小 xlsx（不引入新依赖）；zip 不压缩、时间戳固定，同样的输入每次生成的字节完全一样，
tests/test_pointmap_template.py 用 --check 的同一段逻辑核对仓库里的文件是最新的。
第 1 个工作表是要填的点表（前端「新建草稿 → 上传文件」只读这一个），第 2 个是填写说明和标准测点键清单
（来自 newco/device_types.KEYS，字典改了要重新生成）。示例行是通用示例，不对应任何真实设备。
"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from newco.device_types import KEYS  # noqa: E402

OUT = ROOT / "web" / "public" / "templates" / "pointmap-template.xlsx"
OUT_EXT = ROOT / "web" / "public" / "templates" / "pointmap-template-ext.xlsx"
HEADER = ["序号", "功能码", "地址", "名称", "平台测点键", "单位", "倍率", "数据类型", "读周期（秒）", "量程下限", "量程上限",
          "是否累计量", "说明"]
EXAMPLES = [
    [1, "03", "0x0000", "运行频率", "freq_hz", "Hz", 0.01, "uint16", 1, 0, 50, "否", "示例行，按手册改"],
    [2, "", "0x0001", "输出电流", "i", "A", 0.01, "uint16", 1, None, None, "否", "功能码不填按 03"],
    [3, "03", "0x0002", "输出功率", "p_total", "kW", 1, "float32", 1, None, None, "否", "float32 占 2 个寄存器（0x0002–0x0003）"],
    [4, "04", "16", "累计耗电量", "energy_imp_kwh", "kWh", 1, "float32", 60, None, None, "是", "地址也可以写十进制（16 = 0x0010）"],
]
NOTES = [
    ["列", "怎么填"],
    ["序号", "随意，只用来对照"],
    ["功能码", "03（保持寄存器）或 04（输入寄存器）；不填按 03"],
    ["地址", "十六进制写 0x1001 或 1001H，十进制直接写数字；按手册的寄存器地址（从 0 开始，不要加 40001 偏移）"],
    ["名称 / 说明", "合在一起存进测点备注"],
    ["平台测点键", "必须是下面清单里的键；单位要和清单一致"],
    ["倍率", "工程值 = 寄存器值 × 倍率；不填按 1"],
    ["数据类型", "float32 / uint16 / int16。32 位整数、按位的状态字暂不支持（预览里会标出来）"],
    ["读周期（秒）", "不填按网关周期（缺省 1 秒）；累计量建议 60；读周期不同的测点分到不同的轮询块"],
    ["量程下限 / 上限", "两个都填或都不填"],
    ["是否累计量", "是 / 否（电能、累计运行时间这类只增不减的计数器填「是」）"],
    ["表头区", "第 2 行填字节序（ABCD / CDAB / BADC / DCBA，float32 用）和手册出处（手册名称、版本、章节）"],
    ["轮询块", "不用填：平台按地址是否连续自动合并，每块不超过 125 个寄存器"],
    [],
    ["标准测点键", "单位", "说明"],
    *[[k, u, d] for k, (u, d) in KEYS.items()],
]
SHEET1 = [
    ["点表标准模板"],
    ["字节序", "ABCD", None, "手册出处", "（填手册名称、版本、章节）"],
    [],
    HEADER,
    *EXAMPLES,
]
# 开关开时的模板：「数据类型」后面插一列「位」，其余列不动（前端按表头名取列，两份模板都认）
BIT_COL = HEADER.index("数据类型") + 1
HEADER_EXT = HEADER[:BIT_COL] + ["位（0–15，只用于 uint16 / int16）"] + HEADER[BIT_COL:]
EXAMPLES_EXT = [r[:BIT_COL] + [None] + r[BIT_COL:] for r in EXAMPLES] + [
    [5, "03", "0x0020", "累计运行小时", "run_hours", "h", 1, "uint32", None, 60, None, None, "是", "uint32 占 2 个寄存器（0x0020–0x0021），字序同表头区的字节序"],
    [6, "03", "0x0022", "总无功功率", "q_total", "kvar", 0.001, "int32", None, 1, None, None, "否", "int32 有符号，占 2 个寄存器"],
    [7, "03", "0x0024", "运行", "run", None, None, "uint16", 0, 1, None, None, "否", "状态字第 0 位（最低位），取出 0 / 1，不能带倍率"],
    [8, "03", "0x0024", "故障", "fault", None, None, "uint16", 3, 1, None, None, "否", "同一个寄存器的第 3 位：地址相同，单独写一行"],
]
NOTES_EXT = [
    *NOTES[:7],
    ["数据类型", "float32 / uint16 / int16 / uint32 / int32。uint32 / int32 各占 2 个寄存器，字序同表头区的字节序"],
    ["位", "按位取值：从 16 位状态字里取一位，填 0–15（0 = 最低位），取出 0 / 1。只用于 uint16 / int16，不能带倍率；"
           "同一个寄存器的几位各写一行、地址相同（读周期也要相同）。不按位取值就空着"],
    *NOTES[8:11],
    ["表头区", "第 2 行填字节序（ABCD / CDAB / BADC / DCBA，float32 / uint32 / int32 用）和手册出处（手册名称、版本、章节）"],
    *NOTES[12:],
]
SHEET1_EXT = [*SHEET1[:3], HEADER_EXT, *EXAMPLES_EXT]
STAMP = (1980, 1, 1, 0, 0, 0)


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _sheet(rows: list[list], strings: dict[str, int], widths: list[int], bold_rows: set[int]) -> str:
    out = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, v in enumerate(row):
            if v is None or v == "":
                continue
            ref = f"{_col(c)}{r}"
            st = ' s="1"' if r in bold_rows else ""
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"{st}><v>{v}</v></c>')
            else:
                idx = strings.setdefault(str(v), len(strings))
                cells.append(f'<c r="{ref}" t="s"{st}><v>{idx}</v></c>')
        out.append(f'<row r="{r}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<cols>{cols}</cols><sheetData>{"".join(out)}</sheetData></worksheet>')


def build(ext: bool = False) -> bytes:
    strings: dict[str, int] = {}
    if ext:
        s1 = _sheet(SHEET1_EXT, strings, [6, 8, 10, 14, 16, 8, 8, 10, 10, 12, 10, 10, 10, 44], {1, 4})
        s2 = _sheet(NOTES_EXT, strings, [18, 60, 30], {1, 1 + NOTES_EXT.index(["标准测点键", "单位", "说明"])})
    else:
        s1 = _sheet(SHEET1, strings, [6, 8, 10, 14, 16, 8, 8, 10, 12, 10, 10, 10, 36], {1, 4})
        s2 = _sheet(NOTES, strings, [18, 60, 30], {1, 15})
    sst = "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in strings)
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            '<sheet name="点表" sheetId="1" r:id="rId1"/><sheet name="填写说明" sheetId="2" r:id="rId2"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>'),
        "xl/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '</styleSheet>'),
        "xl/worksheets/sheet1.xml": s1,
        "xl/worksheets/sheet2.xml": s2,
        "xl/sharedStrings.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" '
            f'uniqueCount="{len(strings)}">{sst}</sst>'),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:   # 不压缩：不同 zlib 版本压出来的字节可能不同
        for name, text in parts.items():
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            z.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


def main(argv: list[str]) -> int:
    outs = [(OUT, build()), (OUT_EXT, build(ext=True))]
    if "--check" in argv:
        stale = [o for o, data in outs if not o.exists() or o.read_bytes() != data]
        for o in stale:
            print(f"{o.relative_to(ROOT)} 不是最新的：跑 python scripts/gen-pointmap-template.py 重新生成")
        if stale:
            return 1
        print("OK: 点表模板是最新的")
        return 0
    for o, data in outs:
        o.write_bytes(data)
        print(f"wrote {o.relative_to(ROOT)}（{len(data)} 字节）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
