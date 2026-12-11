"""P2-27a 点表数据类型：uint32 / int32（2 个寄存器，字序跟模板）、16 位类型按位取值（bit 0–15）。

- 编解码往返、四种字节序、位取值；
- 平台开关 POINT_TYPES_EXT（默认关）：关时发布校验和上传预演对新类型报「暂不支持」；
- siteconf.build_pack 只在包里有新类型时写 min_gateway_version；不含新类型的包与改动前逐字节相同（哈希钉住）；
- 老网关（0.2.1）兜底：版本不够整包拒收；就算没写版本，改前的结构白名单也整包拒收，旧配置原样保留。
"""
import contextlib
import hashlib
import json
import os
import struct
import unittest
from pathlib import Path
from unittest import mock

import yaml

from newco import api  # noqa: F401  先加载 api（api_admin 由它挂载）
from newco import api_admin, cfgcheck, configd, drivers, gateway, gwconfig, pointmap, pollplan, registry, siteconf
from tests.test_gwconfig import IDENT, Base, factory, pack

ROOT = Path(__file__).resolve().parent.parent
SITES = sorted((ROOT / "config").glob("site-*.yaml"))


def _jsonb(v):
    return json.loads(json.dumps(v, default=str))


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeConn:
    """按 import_site 写库的口径，把一份站点 YAML 摆成 build_pack 的三条查询结果（不连库）。"""

    def __init__(self, path: Path):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        tds = registry.load_templates(path.parent / doc["pointmap"])
        g = doc["gateway"]
        self.gw = (g["id"], g["tenant"], g["site"], _jsonb({k: doc[k] for k in siteconf.SITE_KEYS if k in doc}))
        buses = [(b["id"], pointmap.bus_driver(b), _jsonb({k: v for k, v in b.items() if k not in ("id", "driver")}))
                 for b in doc["buses"]]
        self.buses = sorted(buses)
        drv = {b[0]: b[1] for b in buses}
        pids = {name: i + 1 for i, name in enumerate(sorted(tds))}
        devs = []
        for d in doc["devices"]:
            conn, params, ov = siteconf.split_device(d, drv[d["bus"]])
            devs.append((d["id"], d["bus"], drv[d["bus"]], _jsonb(conn), _jsonb(params), _jsonb(ov), pids[d["template"]],
                         _jsonb(registry.template_content(tds[d["template"]])), "published", d["template"], pids[d["template"]], 1))
        self.devs = sorted(devs, key=lambda x: x[0])

    def execute(self, sql, args=None):
        if "FROM gateway g" in sql:
            return _Rows([self.gw])
        if "FROM gateway_bus WHERE" in sql:
            return _Rows(self.buses)
        if "FROM device d" in sql:
            return _Rows(self.devs)
        raise AssertionError(sql)


def pack_bytes(path: Path) -> bytes:
    c = FakeConn(path)
    pack, errs = siteconf.build_pack(c, c.gw[0])
    assert errs == [], errs
    return json.dumps(pack, ensure_ascii=False, default=str).encode()


# 改动前（origin/main 9455de7）对现有夹具站点算出的配置包字节的 sha256，键是 (站点 YAML, 输入摘要)。
# 输入摘要 = sha256(站点 YAML 字节 + pointmap.yaml 字节)[:16]：夹具本身以后改了，这条哈希就不再适用（见 test_fixture_packs_byte_identical）
PACK_SHA_BEFORE = {
    "site-chiller.yaml": ("3f37ebbb06304977", "c9e7cb63c965a32fbbabab4e9e250eeadf2f0455a8b3d11f562c5b23127e5a61"),
    "site-lab.yaml": ("5fa2f411cb310d78", "07743bd5565bfb43597437d43a32b04e1db5ad1031490cda5314a4a1cc66e878"),
    "site-sim-02.yaml": ("2387e178073313fa", "e60e42cde219c685ba6ce32971cdf2a34280254f4eb50f2122c169e5bdcacd20"),
    "site-sim.yaml": ("518e1aae6946a5a6", "4a35f9c47b38e666163ba3077d56e9ade15fa535300718428a7c2ac25b311d83"),
}


def input_digest(f: Path) -> str:
    return hashlib.sha256(f.read_bytes() + (f.parent / "pointmap.yaml").read_bytes()).hexdigest()[:16]


def env(on: bool):
    return mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1" if on else "0"})


def tpl(order="ABCD") -> pointmap.Template:
    w, b = pointmap.parse_byte_order(order)
    return pointmap.Template(name="t", word_order=w, byte_order=b, polls=[])


def pt(typ, bit=None, scale=1.0, addr=0) -> pointmap.Point:
    return pointmap.Point(key="k", addr=addr, type=typ, unit="", scale=scale, bit=bit)


class CodecTest(unittest.TestCase):
    # 0x11223344 的字节记 A=11 B=22 C=33 D=44，四种字节序下两个寄存器的样子（同 float32 的口径）
    REGS = {"ABCD": [0x1122, 0x3344], "CDAB": [0x3344, 0x1122], "BADC": [0x2211, 0x4433], "DCBA": [0x4433, 0x2211]}

    def test_uint32_four_byte_orders(self):
        for order, regs in self.REGS.items():
            t = tpl(order)
            self.assertEqual(pointmap.decode(t, pt("uint32"), regs), (0x11223344, "GOOD"), order)
            self.assertEqual(pointmap.encode(t, pt("uint32"), 0x11223344), regs, order)
            # 和 float32 同一套字序 / 字节序：同样 4 个字节按 float32 解出来就是 0x11223344 的位模式
            f = pointmap.decode(t, pt("float32"), regs)[0]
            self.assertEqual(struct.pack(">f", f), bytes.fromhex("11223344"), order)

    def test_int32_sign_and_roundtrip(self):
        for order in self.REGS:
            t = tpl(order)
            for v in (-1, -2, -0x80000000, 0x7FFFFFFF, 0, 123456789, -987654321):
                regs = pointmap.encode(t, pt("int32"), v)
                self.assertEqual(len(regs), 2)
                self.assertEqual(pointmap.decode(t, pt("int32"), regs), (v, "GOOD"), (order, v))
        self.assertEqual(pointmap.encode(tpl(), pt("int32"), -2), [0xFFFF, 0xFFFE])
        self.assertEqual(pointmap.decode(tpl(), pt("uint32"), [0xFFFF, 0xFFFE])[0], 0xFFFFFFFE)

    def test_scale_and_clamp(self):
        t = tpl("CDAB")
        p = pt("uint32", scale=0.01)
        self.assertAlmostEqual(pointmap.decode(t, p, pointmap.encode(t, p, 123456.78))[0], 123456.78, places=6)
        self.assertEqual(pointmap.encode(t, pt("uint32"), -5), [0, 0])
        self.assertEqual(pointmap.encode(t, pt("uint32"), 2**40), [0xFFFF, 0xFFFF])
        self.assertEqual(pointmap.decode(t, pt("int32"), pointmap.encode(t, pt("int32"), 2**40))[0], 0x7FFFFFFF)

    def test_bit(self):
        reg = [0b1000_0000_0000_0101]
        for typ in ("uint16", "int16"):
            got = [pointmap.decode(tpl(), pt(typ, bit=b), reg) for b in (0, 1, 2, 15)]
            self.assertEqual(got, [(1.0, "GOOD"), (0.0, "GOOD"), (1.0, "GOOD"), (1.0, "GOOD")], typ)
        img = [0b0100]
        pointmap.write_regs(img, tpl(), pt("uint16", bit=0), 1)     # 只动自己那一位
        pointmap.write_regs(img, tpl(), pt("uint16", bit=2), 0)
        pointmap.write_regs(img, tpl(), pt("uint16", bit=15), True)
        self.assertEqual(img, [0b1000_0000_0000_0001])
        self.assertEqual(pointmap.encode(tpl(), pt("uint16", bit=3), 1), [8])
        # 没有 bit 的 16 位测点照旧
        self.assertEqual(pointmap.decode(tpl(), pt("int16"), [0xFFFE]), (-2.0, "GOOD"))

    def test_load_and_driver_slice(self):
        """模板加载：uint32 占 2 个寄存器才算在块里；驱动按 REG_COUNT 切片（之前写死 float32 才取 2 个）。"""
        doc = {"templates": {"t": {"byte_order": "CDAB", "polls": [{"fc": 3, "start": 0, "count": 4}],
                                   "points": [{"key": "e", "addr": 0, "type": "uint32"},
                                              {"key": "s0", "addr": 2, "type": "uint16", "bit": 0},
                                              {"key": "s1", "addr": 2, "type": "uint16", "bit": 1},
                                              {"key": "n", "addr": 3, "type": "int16"}]}}}
        t = pointmap._load_templates(doc)["t"]
        self.assertEqual(len(t.polls[0].points), 4)
        with self.assertRaises(ValueError):   # 跨出块尾的 uint32 不算在块里 → 加载就报没覆盖
            pointmap._load_templates({"templates": {"t": {"polls": [{"fc": 3, "start": 0, "count": 1}],
                                                          "points": [{"key": "e", "addr": 0, "type": "uint32"}]}}})

        class Cli:
            def read(self, fc, unit, start, count, timeout_s=None):
                return [0x5678, 0x1234, 0b10, 0xFFFF][start:start + count]
        d = object.__new__(drivers._Modbus)
        d.client = Cli()
        dev = pointmap.Device(id="d", bus="b", unit_id=1, template=t)
        got = {r.k: (r.v, r.q) for r in drivers._Modbus.read(d, dev, t.polls[0])}
        self.assertEqual(got, {"e": (0x12345678, "GOOD"), "s0": (0.0, "GOOD"), "s1": (1.0, "GOOD"), "n": (-1.0, "GOOD")})


class LocalYamlCompatTest(unittest.TestCase):
    """本地 YAML（gateway.build_site → load_site → _load_templates、模拟器）里的 bit：改前被忽略、按完整 16 位解码。
    升级后网关进程 POINT_TYPES_EXT 不是 1 时必须逐值不变；云端配置包（min_gateway_version + 结构校验保护）照新逻辑按位解码。"""

    DOC = {"templates": {"t": {"polls": [{"fc": 3, "start": 0, "count": 2}],
                               "points": [{"key": "run", "addr": 0, "type": "uint16", "bit": 0},
                                          {"key": "neg", "addr": 1, "type": "int16", "bit": 15}]}}}

    def dec(self, local, regs=(2, 0x8001)):
        t = pointmap._load_templates(self.DOC, local=local)["t"]
        return [pointmap.decode(t, t.points[k], list(regs[i:i + 1])) for i, k in enumerate(("run", "neg"))]

    def test_codex_repro(self):
        """Codex 复现：uint16 带 bit:0、寄存器值 2 —— 关时 2.0（同改前），开时 0.0。int16 带 bit:15 同理。"""
        with env(False), self.assertLogs("newco.pointmap", "WARNING") as cm:
            self.assertEqual(self.dec(True), [(2.0, "GOOD"), (-32767.0, "GOOD")])
        self.assertIn("run, neg", cm.output[0])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("POINT_TYPES_EXT", None)   # 不设 = 关
            self.assertEqual(self.dec(True)[0], (2.0, "GOOD"))
        with env(True):
            self.assertEqual(self.dec(True), [(0.0, "GOOD"), (1.0, "GOOD")])

    def test_non_string_key_does_not_crash(self):
        """Codex 第 2 轮：未加引号的数字 key（YAML 里 key: 123）带 bit 时，警告日志不能让加载失败（改前能加载）。"""
        doc = {"templates": {"t": {"polls": [{"fc": 3, "start": 0, "count": 1}],
                                   "points": [{"key": 123, "addr": 0, "type": "uint16", "bit": 0}]}}}
        with env(False), self.assertLogs("newco.pointmap", "WARNING") as cm:
            t = pointmap._load_templates(doc, local=True)["t"]
        self.assertIn("123", cm.output[0])
        self.assertEqual(pointmap.decode(t, t.points[123], [2]), (2.0, "GOOD"))

    def test_cloud_path_ignores_switch(self):
        """云端配置包 / 平台校验（local 缺省 False）不看网关环境变量，按位解码。"""
        for on in (False, True):
            with env(on):
                self.assertEqual(self.dec(False), [(0.0, "GOOD"), (1.0, "GOOD")])
                site = pointmap.site_from_pack({"gateway": {}, "buses": [], "devices": [{"id": "d", "bus": "b", "template": "t"}],
                                                "templates": self.DOC["templates"]}, "v")
                self.assertEqual(site.devices[0].template.points["run"].bit, 0)

    def test_load_site_and_simulators(self):
        """同类位置：load_site（网关 build_site、collector、各模拟器、backfill 都走它）和 sim_demo.load。
        关时 bit 被丢掉，模拟器 write_regs 按完整 16 位编码，和改前一致。"""
        import tempfile

        from newco import sim_demo
        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            (dp / "pm.yaml").write_text(yaml.safe_dump(self.DOC), encoding="utf-8")
            (dp / "site.yaml").write_text(yaml.safe_dump({
                "pointmap": "pm.yaml", "gateway": {"id": "g", "site": "s"},
                "buses": [{"id": "b", "transport": "tcp"}], "devices": [{"id": "dv", "bus": "b", "template": "t"}]}),
                encoding="utf-8")
            for on, want in ((False, None), (True, 0)):
                with env(on), contextlib.ExitStack() as st:
                    if not on:
                        st.enter_context(self.assertLogs("newco.pointmap", "WARNING"))
                    t = pointmap.load_site(dp / "site.yaml").devices[0].template
                    self.assertEqual(t.points["run"].bit, want)
                    _, tpls = sim_demo.load(str(dp / "site.yaml"))
                    self.assertEqual(tpls["dv"].points["run"].bit, want)
                    img = [0, 0]
                    pointmap.write_regs(img, t, t.points["run"], 2)
                    self.assertEqual(img[0], 1 if on else 2)   # 开：只置第 0 位；关：整值 2（同改前）


def content(*points, order="ABCD"):
    return {"byte_order": order, "polls": [{"fc": 3, "start": 0, "count": 8}], "points": list(points)}


U32 = {"key": "energy_imp_kwh", "addr": 0, "type": "uint32", "unit": "kWh"}
I32 = {"key": "p_total", "addr": 2, "type": "int32", "unit": "kW"}
RUN = {"key": "run", "addr": 4, "type": "uint16", "unit": "", "bit": 0}
FAULT = {"key": "fault", "addr": 4, "type": "uint16", "unit": "", "bit": 3}


class SwitchTest(unittest.TestCase):
    """平台侧第一层：开关关时发布校验、上传预演对新类型报「暂不支持」。"""

    def test_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("POINT_TYPES_EXT", None)
            self.assertFalse(registry.point_types_ext())

    def test_validate_profile_off(self):
        with env(False):
            errs = registry.validate_profile(content(U32, I32, RUN, FAULT))
        self.assertIn("测点 energy_imp_kwh 的数据类型 uint32 暂不支持", errs)
        self.assertIn("测点 p_total 的数据类型 int32 暂不支持", errs)
        self.assertIn("测点 run 的按位取值（bit）暂不支持", errs)
        self.assertIn("测点 fault 的按位取值（bit）暂不支持", errs)

    def test_validate_profile_on(self):
        with env(True):
            self.assertEqual(registry.validate_profile(content(U32, I32, RUN, FAULT)), [])
            bad = registry.validate_profile(content(dict(U32, bit=1), RUN, dict(FAULT, bit=0), I32))
            self.assertTrue(any("只能用在 uint16 / int16" in e for e in bad), bad)
            self.assertTrue(any("run 与 fault 地址重叠" in e for e in bad), bad)        # 同一寄存器同一位
            for b in (16, -1, True, "1"):
                self.assertTrue(any("bit 必须是 0–15" in e for e in registry.validate_profile(content(dict(RUN, bit=b)))), b)
            bad = registry.validate_profile(content(dict(RUN, scale=0.1), {"key": "u", "addr": 4, "type": "uint16", "unit": "V"}))
            self.assertTrue(any("不能再带倍率" in e for e in bad), bad)
            self.assertTrue(any("地址重叠" in e for e in bad), bad)                      # 整个寄存器和取位的测点撞了

    def test_repo_pointmap_still_valid_when_off(self):
        """关时现有点表（config/pointmap.yaml 全部模板）发布校验照旧全过。"""
        with env(False):
            for name, td in registry.load_templates().items():
                self.assertEqual(registry.validate_profile(registry.template_content(td)), [], name)

    def test_bits_need_same_poll(self):
        with env(True):
            c = content(RUN, FAULT)
            c["polls"].append({"fc": 4, "start": 4, "count": 1})
            self.assertTrue(any("被几个 polls 重复覆盖" in e for e in registry.validate_profile(c)))
            for other in ({"fc": 4}, {"interval_s": 5}):   # 同一寄存器的位分到不同功能码 / 读周期 → 算重叠
                r = pollplan.plan([self.ROWS[1], dict(self.ROWS[2], **other)])
                self.assertEqual([x["included"] for x in r["rows"]], [True, False], other)
        ov = siteconf.check_overrides({"points": {"run": {"scale": 2}}}, content(RUN))
        self.assertEqual(ov, ["测点 run 按位取值，不能覆盖倍率"])

    def test_old_types_unchanged(self):
        c = content({"key": "u", "addr": 0, "type": "float32", "unit": "V"}, {"key": "x", "addr": 2, "type": "uint32", "unit": ""})
        c["points"][1]["type"] = "uint64"
        with env(False):
            off = registry.validate_profile(c)
        with env(True):
            self.assertEqual(registry.validate_profile(c), off)
        self.assertTrue(any("KeyError: 'uint64'" in e for e in off), off)

    ROWS = [{"row": 2, "addr": 0, "key": "energy_imp_kwh", "type": "uint32", "unit": "kWh"},
            {"row": 3, "addr": 4, "key": "run", "type": "uint16", "unit": "", "bit": 0},
            {"row": 4, "addr": 4, "key": "fault", "type": "uint16", "unit": "", "bit": 3},
            {"row": 5, "addr": 5, "key": "u", "type": "float32", "unit": "V"}]

    def test_plan_off(self):
        with env(False):
            r = pollplan.plan(self.ROWS)
        self.assertEqual([x["included"] for x in r["rows"]], [False, False, False, True])
        self.assertEqual(r["rows"][0]["errors"][0], "数据类型 'uint32' 暂不支持（现在只支持 float32 / uint16 / int16）")   # 与改动前同一句
        self.assertIn("按位取值（bit）暂不支持", r["rows"][1]["errors"])
        self.assertNotIn("bit", json.dumps(r["content"]))

    def test_plan_on(self):
        with env(True):
            r = pollplan.plan(self.ROWS + [{"row": 6, "addr": 4, "key": "x", "type": "uint16", "unit": "", "bit": 0}])
        self.assertEqual([x["included"] for x in r["rows"]], [True, True, True, True, False])
        self.assertTrue(any("和第 3 行重叠" in e for e in r["rows"][4]["errors"]), r["rows"][4])
        self.assertEqual(r["polls"], [{"fc": 3, "start": 0, "count": 2}, {"fc": 3, "start": 4, "count": 3}])
        self.assertEqual([p.get("bit") for p in r["content"]["points"]], [None, 0, 3, None])
        self.assertEqual(r["gateway_errors"], [])
        self.assertEqual(r["errors"], [])
        pointmap._load_templates({"templates": {"t": r["content"]}})   # 网关能加载

    def test_admin_me_features(self):
        class P:
            def admin_me(self):
                return {"caps": {}}

        @contextlib.contextmanager
        def conn():
            yield None
        with mock.patch.object(api_admin.A.pool, "connection", conn), mock.patch.object(api_admin.authz, "principal", lambda c, r: P()):
            with env(False):
                off = api_admin.admin_me(None)
            with env(True):
                on = api_admin.admin_me(None)
        self.assertEqual(set(off["features"]), {"project_device_config", "energy_config", "ai_chat", "model_spec", "project_stage_flow"})   # 关时一字不差（ai_chat 来自 #151、model_spec 来自 #159，关时也有键）
        self.assertIs(on["features"]["point_types_ext"], True)
        self.assertEqual({k: v for k, v in on["features"].items() if k != "point_types_ext"}, off["features"])


class CfgcheckTest(unittest.TestCase):
    def _errs(self, *points):
        c = pack(templates={"meter": {"transport": "modbus", "byte_order": "CDAB", "points": list(points),
                                      "polls": [{"fc": 3, "start": 0, "count": 8}]}})
        return cfgcheck.check_config(c, IDENT)

    def test_whitelist(self):
        self.assertEqual(self._errs(U32, I32, RUN, FAULT), [])
        self.assertTrue(self._errs(dict(U32, bit=0)))         # bit 只能用在 16 位类型
        self.assertTrue(self._errs(dict(RUN, bit=16)))
        self.assertTrue(self._errs(dict(RUN, bit=True)))
        self.assertTrue(self._errs(dict(U32, type="uint64")))


def ext_conn(f: Path, extra_point: dict) -> FakeConn:
    c = FakeConn(f)
    d = list(c.devs[0])
    d[7] = dict(d[7], points=d[7]["points"] + [extra_point])
    c.devs[0] = tuple(d)
    return c


class BuildPackTest(unittest.TestCase):
    """第二层：build_pack 只在包里有新类型时写 min_gateway_version；没有时与改动前逐字节相同。"""

    def test_fixture_packs_byte_identical(self):
        checked = 0
        for f in SITES:
            want = PACK_SHA_BEFORE.get(f.name)
            if want is None or want[0] != input_digest(f):
                continue   # 夹具改过：改前哈希不再适用，下面 test_no_ext_adds_nothing 仍然逐字节核对
            self.assertEqual(hashlib.sha256(pack_bytes(f)).hexdigest(), want[1], f.name)
            checked += 1
        if not checked:
            self.skipTest("夹具全改过，改前哈希已不适用（逐字节不变由 test_no_ext_adds_nothing 继续核对）")

    def test_no_ext_adds_nothing(self):
        """新代码路径对不含新类型的包一个字节都不加：和把探测函数换成恒假时拼出来的完全相同。"""
        for f in SITES:
            got = pack_bytes(f)
            self.assertNotIn(b"min_gateway_version", got, f.name)
            with mock.patch.object(pointmap, "uses_ext", lambda c: False):
                self.assertEqual(pack_bytes(f), got, f.name)

    def test_ext_writes_version(self):
        f = ROOT / "config" / "site-sim.yaml"
        for extra in ({"key": "zz_e", "addr": 0x7000, "type": "uint32", "unit": ""},
                      {"key": "zz_b", "addr": 0x7000, "type": "uint16", "unit": "", "bit": 1}):
            c = ext_conn(f, extra)
            c.devs[0][7]["polls"].append({"fc": 3, "start": 0x7000, "count": 2})
            with env(False):   # 开关关（含开过又关掉）：拼包就拦下，不下发
                self.assertIn("点表用到 uint32 / int32 / 按位取值（bit），这类数据类型暂不支持", siteconf.build_pack(c, c.gw[0])[1])
            with env(True):
                p, errs = siteconf.build_pack(c, c.gw[0])
            self.assertEqual(errs, [], extra)
            self.assertEqual(p["min_gateway_version"], "0.3.0")
            # configd 签发时把它带进 payload：网关收包两处都查
            msg = json.loads(configd.build_message(configd.Signer.generate(), c.gw[0], 1, "v", p, "2026-12-10T00:00:00+00:00"))
            self.assertEqual(json.loads(msg["payload"])["min_gateway_version"], "0.3.0")

    def test_gateway_version_bumped(self):
        self.assertTrue(gwconfig.version_ok(pointmap.EXT_MIN_GATEWAY, gateway.VERSION))
        self.assertFalse(gwconfig.version_ok(pointmap.EXT_MIN_GATEWAY, "0.2.1"))


# 改前（0.2.1）网关的点表结构白名单：数据类型只有三种、没有 bit
OLD_POINT = {**{k: v for k, v in cfgcheck.POINT.items() if k != "bit"}, "type": cfgcheck._enum("float32", "uint16", "int16")}


def ext_pack(**over):
    return pack(templates={"meter": {"transport": "modbus", "byte_order": "ABCD", "points": [U32, I32, RUN, FAULT],
                                     "polls": [{"fc": 3, "start": 0, "count": 5}]}}, **over)


class OldGatewayTest(Base):
    """第三层：老网关兜底——整包拒收、旧配置原样保留；新网关照常收。"""

    version = "0.2.1"

    def applier(self, fault=None, watch=None):   # Base 写死 0.2.0；这里按用例要的网关版本
        return gwconfig.Applier(IDENT["id"], IDENT, self.signer.public_b64, gwconfig.Store(self.d.name, fault), self.version,
                                watch=watch or self.watch, factory=factory, now=self.clk)

    def test_old_gateway_rejects_by_version(self):
        self.ap = self.applier()
        self.apply_ok(5)                                                   # 先有一份旧配置
        self.assert_rejected(self.msg(6, ext_pack(min_gateway_version="0.3.0")), "version")
        self.assertEqual(self.ap.store.linked_seq(), 5)

    def test_old_whitelist_rejects_without_version(self):
        """就算包里没写版本（例如手工拼的），0.2.1 的结构白名单也不认新类型：schema 拒收。"""
        with mock.patch.object(cfgcheck, "POINT", OLD_POINT):
            self.ap = self.applier()
            self.apply_ok(5)
            self.assert_rejected(self.msg(6, ext_pack()), "schema")
            only_bit = pack(templates={"meter": {"transport": "modbus", "points": [RUN], "polls": [{"fc": 3, "start": 4, "count": 1}]}})
            self.assert_rejected(self.msg(7, only_bit), "未知字段 'bit'")
        self.assertEqual(self.ap.store.linked_seq(), 5)

    def test_new_gateway_accepts(self):
        self.version = gateway.VERSION
        self.ap = self.applier()
        self.apply_ok(5, ext_pack(min_gateway_version="0.3.0"))
        pts = {p.key: p for p in self.ap.site.devices[0].template.points.values()}
        self.assertEqual((pts["energy_imp_kwh"].type, pts["fault"].bit), ("uint32", 3))
