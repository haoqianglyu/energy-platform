"""P1-17 贴牌的纯逻辑：PNG 按内容校验（签名 / IHDR / 逐块 CRC / IEND 后无多余字节 / 大小 / 尺寸）、文字校验、迁移文件形状、
接口文档里的权限、审计动作是内部类。不需要数据库；库里的越权 / 解析规则见 tests/test_brand_db.py。"""
import base64
import math
import re
import struct
import unittest
from unittest import mock
import zlib
from pathlib import Path

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin, audit, authz, errors
from newco import brand as B

INIT = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init"
MIGRATION = INIT / "99zp-agent-brand.sql"


def rollback_sql() -> str:
    """迁移文件注释里「-- 回滚」那一段（每行去掉开头的「--   」）。tests/test_brand_db.py 也用它真跑一遍。"""
    lines = MIGRATION.read_text(encoding="utf-8").splitlines()
    start = next(i for i, x in enumerate(lines) if x.startswith("-- 回滚"))
    body = []
    for x in lines[start + 1:]:
        if not x.startswith("--   "):
            break
        body.append(x[5:])
    return "\n".join(body)


def chunk(ctype: bytes, body: bytes, crc: int | None = None) -> bytes:
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", zlib.crc32(ctype + body) if crc is None else crc)


def make_png(w: int = 64, h: int = 32, *, color: int = 6, depth: int = 8, extra: bytes = b"", pad: int = 0, interlace: int = 0) -> bytes:
    """最小的合法 PNG：IHDR + IDAT（全 0 像素，zlib 压缩）+ 可选的 tEXt 填充 + IEND。"""
    raw = b"\x00" * raw_len(w, h, depth, color, interlace)
    ihdr = struct.pack(">IIBBBBB", w, h, depth, color, 0, 0, interlace)
    filler = chunk(b"tEXt", b"x\x00" + b"a" * pad) if pad else b""
    plte = chunk(b"PLTE", b"\x00\x00\x00" * 2) if color == 3 else b""
    return B.PNG_SIG + chunk(b"IHDR", ihdr) + filler + plte + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"") + extra


def raw_len(w, h, depth, color, interlace):
    """独立于 newco.brand 的算法（Codex 第 2 轮必须修 2）：逐个像素数出每遍每行有几个像素，再按位数折成字节。"""
    bpp = depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    passes = [((0, 0), (8, 8)), ((4, 0), (8, 8)), ((0, 4), (4, 8)), ((2, 0), (4, 4)), ((0, 2), (2, 4)), ((1, 0), (2, 2)), ((0, 1), (1, 2))] \
        if interlace else [((0, 0), (1, 1))]
    total = 0
    for (x0, y0), (dx, dy) in passes:
        cols = len(range(x0, w, dx))
        if cols:
            total += len(range(y0, h, dy)) * (1 + math.ceil(cols * bpp / 8))
    return total


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class PngTest(unittest.TestCase):
    def test_valid(self):
        info = B.png_info(make_png(120, 40))
        self.assertEqual((info.width, info.height), (120, 40))
        self.assertEqual(len(info.sha256), 64)
        self.assertEqual(B.header_size(make_png(120, 40)[:24]), (120, 40))

    def test_raw_len_known_values(self):
        """手算的几个值钉住测试自己的算法：37×11 RGBA8 不隔行 = 11 × (1 + 148)；1×1 灰度 1 位隔行只有第 1 遍 = 1 × (1 + 1)；
        8×8 RGBA8 隔行 = 7 遍像素数 1+1+2+4+8+16+32 = 64 个、行数 1+1+1+2+2+4+4 = 15 行 → 15 + 64×4。"""
        self.assertEqual(raw_len(37, 11, 8, 6, 0), 11 * 149)
        self.assertEqual(raw_len(1, 1, 1, 0, 1), 2)
        self.assertEqual(raw_len(8, 8, 8, 6, 1), 15 + 64 * 4)
        for args in ((37, 11, 1, 0, 1), (37, 11, 16, 6, 1), (5, 3, 4, 3, 1), (200, 50, 8, 2, 0), (3, 9, 2, 0, 1)):
            self.assertEqual(B._raw_size(*args), raw_len(*args), args)

    def test_rejects_bad_filter_and_palette(self):
        """Codex 第 2 轮必须修 1：解压和长度都对，但滤波类型 > 4、索引色缺调色板 / 灰度带调色板的拒。"""
        sig, iend = B.PNG_SIG, chunk(b"IEND", b"")
        ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 0))
        for f in (5, 255):
            with self.subTest(filter=f), self.assertRaisesRegex(B.BrandInvalid, "滤波"):
                B.png_info(sig + ihdr + chunk(b"IDAT", zlib.compress((bytes([f]) + b"\x00" * 32) * 8)) + iend)
        last_bad = (b"\x00" + b"\x00" * 32) * 7 + b"\x05" + b"\x00" * 32
        with self.assertRaisesRegex(B.BrandInvalid, "滤波"):
            B.png_info(sig + ihdr + chunk(b"IDAT", zlib.compress(last_bad)) + iend)
        # 隔行扫描（Codex 第 3 轮必须修）：8×8 RGBA8 的 Adam7 七遍，逐遍把这一遍第一行的滤波字节设成 5，七种都要拒
        passes = [((0, 0), (8, 8)), ((4, 0), (8, 8)), ((0, 4), (4, 8)), ((2, 0), (4, 4)), ((0, 2), (2, 4)), ((1, 0), (2, 2)), ((0, 1), (1, 2))]
        rows = [(len(range(y0, 8, dy)), 1 + len(range(x0, 8, dx)) * 4) for (x0, y0), (dx, dy) in passes]   # 独立数出每遍的行数和行宽
        ihdr7 = chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 1))
        B.png_info(sig + ihdr7 + chunk(b"IDAT", zlib.compress(b"".join(b"\x00" * (h * n) for h, n in rows))) + iend)   # 全 0 合法
        for bad in range(7):
            with self.subTest(adam7_pass=bad + 1), self.assertRaisesRegex(B.BrandInvalid, "滤波"):
                raw = b"".join((b"\x05" + b"\x00" * (n - 1) + b"\x00" * (n * (h - 1))) if i == bad else b"\x00" * (h * n)
                               for i, (h, n) in enumerate(rows))
                B.png_info(sig + ihdr7 + chunk(b"IDAT", zlib.compress(raw)) + iend)
        good = make_png(8, 8, color=3, depth=8)
        no_plte = good.replace(chunk(b"PLTE", b"\x00\x00\x00" * 2), b"")
        with self.assertRaisesRegex(B.BrandInvalid, "调色板"):
            B.png_info(no_plte)
        grey = sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 0, 0, 0, 0)) + chunk(b"PLTE", b"\x00" * 3) \
            + chunk(b"IDAT", zlib.compress(b"\x00" * 9 * 8)) + iend
        with self.assertRaisesRegex(B.BrandInvalid, "调色板"):
            B.png_info(grey)

    def test_decodes_idat_other_formats_and_interlace(self):
        """各种颜色类型 / 位深 / 隔行扫描的合法图都能过（解压大小按 IHDR 算对了）；IHDR 声明超大尺寸的不去解压直接拒。"""
        for color, depth in ((0, 1), (0, 16), (2, 8), (3, 4), (4, 8), (6, 16)):
            for inter in (0, 1):
                with self.subTest(color=color, depth=depth, interlace=inter):
                    self.assertEqual(B.png_info(make_png(37, 11, color=color, depth=depth, interlace=inter)).width, 37)
        sig, iend = B.PNG_SIG, chunk(b"IEND", b"")
        bomb = sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 30000, 30000, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00" * 1000)) + iend
        with mock.patch.object(B.zlib, "decompressobj") as dz, self.assertRaisesRegex(B.BrandInvalid, "尺寸过大"):
            B.png_info(bomb)
        dz.assert_not_called()   # 超限的根本不去解压
        # 解压量封顶：声明 8×8 RGBA（264 字节）、实际塞 10 MB 的零，只解出 raw + 1 字节就停
        seen = []
        real = B.zlib.decompressobj

        def spy():
            d = real()
            return type("D", (), {"decompress": lambda self, b, n: seen.append(n) or d.decompress(b, n),
                                  "eof": property(lambda self: d.eof), "unused_data": property(lambda self: d.unused_data)})()
        big = sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00" * 10_000_000)) + iend
        with mock.patch.object(B.zlib, "decompressobj", spy), self.assertRaises(B.BrandInvalid):
            B.png_info(big)
        self.assertEqual(seen, [8 * 33 + 1])

    def test_rejects_non_png_by_content(self):
        """不信扩展名 / 类型：SVG、GIF、JPEG、HTML 伪装的都按文件头拒。"""
        for data in (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", b"GIF89a....",
                     b"\xff\xd8\xff\xe0JFIF", b"<html>", b""):
            with self.subTest(data=data[:10]), self.assertRaisesRegex(B.BrandInvalid, "不是 PNG"):
                B.png_info(data)

    def test_rejects_malformed(self):
        good = make_png()
        sig, ihdr = B.PNG_SIG, chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 0))
        idat, iend = chunk(b"IDAT", zlib.compress(b"\x00" * 33 * 8)), chunk(b"IEND", b"")
        cases = {
            "trailing": good + b"<script>",                                       # IEND 后面拼了东西（多格式混合文件）
            "no_iend": good[:-12],
            "truncated": good[:-5],
            "bad_crc": sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 0), crc=1) + idat + iend,
            "first_not_ihdr": sig + idat + ihdr + iend,
            "two_ihdr": sig + ihdr + ihdr + idat + iend,
            "no_idat": sig + ihdr + iend,
            "zero_width": sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 0, 8, 8, 6, 0, 0, 0)) + idat + iend,
            "bad_depth": sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 3, 6, 0, 0, 0)) + idat + iend,
            "bad_color": sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 5, 0, 0, 0)) + idat + iend,
            "huge_len": sig + struct.pack(">I", 0xFFFFFFF0) + b"IHDR" + b"\x00" * 20,
            "sig_only": sig,
            # Codex 第 1 轮必须修：结构和 CRC 都对，但图像数据解不开 / 解出来大小和 IHDR 对不上
            "idat_not_zlib": sig + ihdr + chunk(b"IDAT", b"not zlib") + iend,
            "idat_short": sig + ihdr + chunk(b"IDAT", zlib.compress(b"\x00" * 33 * 7)) + iend,
            "idat_long": sig + ihdr + chunk(b"IDAT", zlib.compress(b"\x00" * 33 * 9)) + iend,
            "idat_truncated_stream": sig + ihdr + chunk(b"IDAT", zlib.compress(b"\x00" * 33 * 8)[:-4]) + iend,
            "idat_trailing": sig + ihdr + chunk(b"IDAT", zlib.compress(b"\x00" * 33 * 8) + b"xx") + iend,
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(B.BrandInvalid):
                B.png_info(data)

    def test_limits(self):
        ok = [("logo_light", make_png(1600, 800)), ("logo_dark", make_png(32, 16)), ("icon", make_png(32, 32)), ("icon", make_png(1024, 1024))]
        for kind, data in ok:
            with self.subTest(kind=kind, ok=True):
                got, info = B.check_image(kind, b64(data))
                self.assertEqual(got, data)
        bad = [("logo_light", make_png(1601, 100), "尺寸"), ("logo_light", make_png(31, 100), "尺寸"),
               ("logo_dark", make_png(100, 801), "尺寸"), ("icon", make_png(64, 32), "正方形"),
               ("icon", make_png(1025, 1025), "尺寸"), ("icon", make_png(16, 16), "尺寸")]
        for kind, data, msg in bad:
            with self.subTest(kind=kind, size=(B.png_info(data).width, B.png_info(data).height)), self.assertRaisesRegex(B.BrandInvalid, msg):
                B.check_image(kind, b64(data))

    def test_size_and_encoding(self):
        big = make_png(64, 32, pad=B.MAX_BYTES)          # 结构合法，但超过 256 KB
        self.assertGreater(len(big), B.MAX_BYTES)
        with self.assertRaisesRegex(B.BrandInvalid, "256 KB"):
            B.check_image("logo_light", b64(big))
        edge = make_png(64, 32)
        edge = make_png(64, 32, pad=B.MAX_BYTES - len(edge) - 14)   # 正好 256 KB 收
        self.assertEqual(len(edge), B.MAX_BYTES)
        B.check_image("logo_light", b64(edge))
        for s in ("data:image/png;base64," + b64(make_png()), "not base64!!", b64(make_png())[:-3]):
            with self.subTest(s=s[:20]), self.assertRaises(B.BrandInvalid):
                B.check_image("logo_light", s)


class TextTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(B.clean_text("brand_name", "  无锡某节能 "), "无锡某节能")
        self.assertIsNone(B.clean_text("tagline", "   "))
        self.assertIsNone(B.clean_text("tagline", None))
        self.assertEqual(B.clean_text("brand_name", "字" * 20), "字" * 20)
        self.assertEqual(B.clean_text("support_phone", "+86 0510-8888 0000"), "+86 0510-8888 0000")
        self.assertEqual(B.clean_text("support_email", "a.b@example.com"), "a.b@example.com")

    def test_reject(self):
        bad = [("brand_name", "字" * 21, "最多 20"), ("tagline", "x" * 41, "最多 40"), ("brand_name", "a\nb", "控制字符"),
               ("support_phone", "010-1234 转 5", "只能填"), ("support_phone", "1" * 21, "最多 20"),
               ("support_email", "no-at", "邮箱"), ("support_email", "a@b", "邮箱"), ("support_email", "a@@b.com", "邮箱"),
               ("support_hours", "x" * 41, "最多 40"), ("support_name", "\x07", "控制字符"),
               ("brand_name", "甲\u202e方", "方向控制符"), ("tagline", "a\u2028b", "换行"), ("brand_name", "a\x85b", "控制字符")]
        for field, v, msg in bad:
            with self.subTest(field=field, v=v[:10]), self.assertRaisesRegex(B.BrandInvalid, msg):
                B.clean_text(field, v)

    def test_logo_url_versioned(self):
        self.assertIsNone(B.logo_url(3, "icon", None))
        self.assertEqual(B.logo_url(3, "icon", "ab" * 32), "/api/brand/logo/3/icon?v=" + "ab" * 8)


class WiringTest(unittest.TestCase):
    def test_caps_and_error_code(self):
        self.assertEqual(authz.ADMIN_CAPS["brand"], {"platform_admin": "rw", "agent_admin": "rw"})
        self.assertEqual(errors.CODES["brand_invalid"][0], 422)

    def test_audit_actions_labelled_and_internal(self):
        for a in ("brand.update", "brand.enable", "brand.disable", "brand.image_set", "brand.image_delete"):
            self.assertIn(a, audit.ACTION_LABELS)
            self.assertFalse(any(a.startswith(p) for p in api_admin.CUSTOMER_AUDIT_PREFIXES), a)   # 不进客户可见的操作日志
        self.assertIn("brand.", api_admin.AUDIT_CATEGORIES["agent"])

    def test_endpoint_permissions_documented(self):
        spec = api.app.openapi()
        admin = {("/api/admin/agents/{agent_id}/brand", "get"): False, ("/api/admin/agents/{agent_id}/brand", "patch"): True,
                 ("/api/admin/agents/{agent_id}/brand/images/{kind}", "put"): True,
                 ("/api/admin/agents/{agent_id}/brand/images/{kind}", "delete"): True}
        for (p, m), write in admin.items():
            perm = spec["paths"][p][m]["x-permission"]
            self.assertEqual((perm["feature"], perm["write"], perm["roles"]), ("brand", write, ["platform_admin", "agent_admin"]), (p, m))
        self.assertEqual(spec["paths"]["/api/brand"]["get"]["x-permission"]["kind"], "login")
        logo = spec["paths"]["/api/brand/logo/{agent_id}/{kind}"]["get"]
        self.assertIn("image/png", logo["responses"]["200"]["content"])
        put = spec["paths"]["/api/admin/agents/{agent_id}/brand/images/{kind}"]["put"]
        self.assertIn(B.LIMITS_TEXT.split("；")[0], put["description"])          # 限值写进了接口文档
        self.assertIn("宽 32–1600、高 16–800", put["description"])
        self.assertIn("边长 32–1024", put["description"])

    def test_migration_shape(self):
        """99zp：建表幂等、lock_timeout、newco_api 不给 DELETE、不给 subdomain 写；反向 SQL 删表、删台账行；compose 挂载；init 目录没有回滚文件；
        文件名排在最后（migrate.sh 会把排在被执行文件后面的全部重跑）。"""
        sql = MIGRATION.read_text(encoding="utf-8")
        body = sql[sql.index("\nBEGIN;"):]
        self.assertIn("CREATE TABLE IF NOT EXISTS agent_brand", body)
        self.assertIn("SET LOCAL lock_timeout", body)
        self.assertNotRegex(body, r"GRANT[^;]*DELETE[^;]*agent_brand")
        grants = " ".join(re.findall(r"GRANT INSERT[^;]*;", body))
        self.assertNotIn("subdomain", grants)
        self.assertNotIn("newco_agent", body)
        rb = rollback_sql().splitlines()
        self.assertEqual(rb[0], "BEGIN;")
        self.assertIn("DROP TABLE IF EXISTS agent_brand;", rb)
        self.assertEqual(rb[-2:], ["DELETE FROM schema_migrations WHERE filename = '99zp-agent-brand.sql';", "COMMIT;"])
        compose = (INIT.parent.parent.parent / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("./deploy/db/init/99zp-agent-brand.sql:/docker-entrypoint-initdb.d/99zp-agent-brand.sql:ro", compose)
        self.assertEqual(list(INIT.glob("*rollback*")), [])
        names = sorted(p.name for p in INIT.glob("[4-9]*.sql"))
        self.assertEqual(names[names.index(MIGRATION.name) - 1], "99zn-twin-layout.sql")   # 合并时排在最后（99zn 之后）；以后的新迁移排在它后面


if __name__ == "__main__":
    unittest.main()
