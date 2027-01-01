"""一个 UC100 接几块电表（开关 UC100_SPLIT，默认关）的纯逻辑：网关驱动怎么分、云端和网关的校验、老点表一个字不变。
没有真机：三块表的帧是按现有解码器认识的格式拼的，寄存器、倍率、分帧要等到货后抓包核对。"""
import base64
import copy
import json
import os
import struct
import unittest
from unittest import mock

from newco import cfgcheck, drivers, gateway, gwconfig, pointmap, registry, siteconf

EUI, EUI2 = "24e124128c147502", "24e124128c147503"
KEYS = [("u_a", "V"), ("u_b", "V"), ("u_c", "V"), ("i_a", "A"), ("i_b", "A"), ("i_c", "A"), ("p_total", "kW"), ("pf_total", ""), ("freq", "Hz"), ("energy_imp_kwh", "kWh")]
SPLIT = {"transport": "lorawan", "decoder": "milesight_uc100", "report_interval_s": 120, "params": {"uc100_split": True},
         "points": [{"key": k, "field": f"modbus_chn_{i}", "unit": u} for i, (k, u) in enumerate(KEYS, 1)]}
PLAIN = {"transport": "lorawan", "decoder": "milesight_uc100", "points": [{"key": "rh_pct", "field": "modbus_chn_1", "unit": "%"}]}


def on(v="1"):
    return mock.patch.dict(os.environ, {"UC100_SPLIT": v})


def dev(i, start=None, t="m", eui=EUI):
    return {"id": i, "bus": "lora", "template": t, "dev_eui": eui, **({} if start is None else {"channel_start": start})}


def pack(*devs, **kw):
    return {"schema": 1, "gateway": {"id": "gw-1", "tenant": "t", "site": "s"}, "buses": [{"id": "lora", "driver": "lorawan_ug65"}, {"id": "lora2", "driver": "lorawan_ug65"}],
            "templates": {"m": copy.deepcopy(SPLIT), "p": copy.deepcopy(PLAIN)}, "devices": list(devs), **kw}


def errs(*devs):
    return cfgcheck.check_config(pack(*devs), {"id": "gw-1", "tenant": "t", "site": "s"})


def drv(*devs):
    site = pointmap.site_from_pack(pack(*devs), "v")
    return drivers.LoraUg65Driver(site.buses["lora"], site.devices)


def frame(fcnt, values, eui=EUI, **msg):
    """values = {通道: 值}，float32，新固件格式 F9 73。"""
    raw = b"".join(bytes([0xF9, 0x73, ch - 1, 0x05]) + struct.pack("<f", v) for ch, v in values.items())
    return json.dumps({"devEUI": eui, "fCnt": fcnt, "data": base64.b64encode(raw).decode(), **msg}).encode()


THREE = dev("m1", 1), dev("m2", 11), dev("m3", 21)


class DriverTest(unittest.TestCase):
    def test_three_meters_one_frame(self):
        d = drv(*THREE)
        with mock.patch.dict(drivers.DECODERS, milesight_uc100=mock.Mock(wraps=drivers.DECODERS["milesight_uc100"])):
            got = {(r.d, r.k): r.v for r in d.handle(frame(1, {c: 100 + c for c in range(1, 31)}))}
            self.assertIsNone(d.handle(frame(1, {1: 5})))   # 同一帧重发
            drivers.DECODERS["milesight_uc100"].assert_called_once()
        self.assertEqual(got, {(f"m{m + 1}", k): 101.0 + m * 10 + i for m in range(3) for i, (k, _) in enumerate(KEYS)})
        self.assertEqual((d.stats["rx"], d.stats["dup"]), (1, 1))

    def test_split_frames_and_one_meter_silent(self):
        d = drv(*THREE)
        self.assertEqual({r.d for r in d.handle(frame(1, {7: 1, 17: 2}))}, {"m1", "m2"})
        self.assertEqual({(r.d, r.k) for r in d.handle(frame(2, {27: 3, 30: 9}))}, {("m3", "p_total"), ("m3", "energy_imp_kwh")})

    def test_bad_value_only_drops_that_point(self):
        d = drv(*THREE)
        obj = {"modbus_chn_7": "坏", "modbus_chn_10": 5, "modbus_chn_17": "NaN", "modbus_chn_27": 3.5, "modbus_chn_28": True, "modbus_chn_20": float("1e400")}
        msg = json.dumps({"devEUI": EUI.upper(), "fCnt": 1, "object": obj}).encode()
        self.assertEqual({(r.d, r.k): r.v for r in d.handle(msg)}, {("m1", "energy_imp_kwh"): 5.0, ("m3", "p_total"): 3.5})
        self.assertEqual(d.stats["bad"], 0)

    def test_plain_device_next_to_split(self):
        d = drv(*THREE, dev("th", t="p", eui=EUI2))
        self.assertEqual([(r.d, r.k, r.v) for r in d.handle(frame(1, {1: 50}, EUI2))], [("th", "rh_pct", 50.0)])

    def test_plain_same_eui_last_wins_as_before(self):
        d = drv(dev("a", t="p"), dev("b", t="p"))
        self.assertEqual(({r.d for r in d.handle(frame(1, {1: 50}))}, d.split), ({"b"}, {}))

    def test_bad_local_yaml_refused(self):
        for ds in ([dev("m1")], [dev("m1", 1), dev("m2", 5)], [dev("m1", 24)], [dev("m1", 1), dev("x", t="p")]):
            with self.subTest(ds), self.assertRaises(ValueError):
                drv(*ds)


    def test_bad_local_field_refused(self):
        """分表点表误写成绝对通道 11：不拒收的话，第一块表会读到第二块的数。"""
        p = pack(dev("m1", 1), dev("m2", 11))
        p["templates"]["m"]["points"][0]["field"] = "modbus_chn_11"
        site = pointmap.site_from_pack(p, "v")
        with self.assertRaisesRegex(ValueError, "相对通道"):
            drivers.LoraUg65Driver(site.buses["lora"], site.devices)


class CheckTest(unittest.TestCase):
    def test_config_rules(self):
        self.assertEqual(errs(*THREE), [])
        self.assertEqual(errs(dev("m1", 1), dev("m2", 1, eui=EUI2)), [])
        for name, ds, want in (("重叠", [dev("m1", 1), dev("m2", 10)], "重叠"), ("两条总线上的同一个 UC100", [dev("m1", 1), {**dev("m2", 1), "bus": "lora2"}], "重叠"), ("没填起点", [dev("m1")], "channel_start"),
                               ("和普通设备抢一个 UC100", [dev("m1", 1), dev("x", t="p")], "重叠"), ("普通点表带了起点", [dev("x", 1, "p")], "只给 UC100"),
                               ("大小写不同也算同一个", [dev("m1", 1), dev("m2", 1, eui=EUI.upper())], "重叠"), ("起点越界", [dev("m1", 24)], "channel_start")):
            with self.subTest(name):
                self.assertIn(want, "；".join(errs(*ds)))

    def test_old_packs_untouched(self):
        # 老包里两台普通设备填了同一个 DevEUI：网关以前收，现在也收（拒收会让整个采集停在旧配置上）
        self.assertEqual(errs(dev("a", t="p"), dev("b", t="p")), [])
        self.assertEqual(siteconf.address_conflicts([dev("a", t="p"), dev("b", t="p")], {"lora": "lorawan_ug65"}),
                         [f"总线 lora 上地址 dev_eui={EUI} 被 a、b 同时使用"])
        self.assertEqual(siteconf.address_conflicts(list(THREE), {"lora": "lorawan_ug65"}), [])

    def test_publish_needs_switch(self):
        with on("0"):
            self.assertEqual(registry.validate_profile(SPLIT), ["UC100 分表点表（params.uc100_split）暂不支持"])
            self.assertEqual(registry.validate_profile(PLAIN), [])
        with on():
            self.assertEqual(registry.validate_profile(SPLIT), [])
            bad = copy.deepcopy(SPLIT)
            bad["points"][0]["field"] = "modbus_chn_11"
            self.assertIn("相对通道", registry.validate_profile(bad)[0])

    def test_conn(self):
        ok = siteconf.check_conn("lorawan_ug65", {"dev_eui": EUI, "channel_start": 11})
        self.assertEqual(ok, [])
        for v in (0, 24, True, "1", None, 1.0):
            self.assertTrue(siteconf.check_conn("lorawan_ug65", {"dev_eui": EUI, "channel_start": v}), v)
        self.assertEqual(siteconf.check_conn("lorawan_ug65", {"dev_eui": EUI, "unit_id": 1}), ["驱动 lorawan_ug65 的地址参数只认 dev_eui，多了 ['unit_id']"])

    def test_gateway_version_and_cap(self):
        self.assertTrue(gwconfig.version_ok(cfgcheck.UC100_MIN_GATEWAY, gateway.VERSION))
        self.assertFalse(gwconfig.version_ok(cfgcheck.UC100_MIN_GATEWAY, "0.4.0"))
        self.assertIn(cfgcheck.UC100_CAP, gwconfig.CAPS)


if __name__ == "__main__":
    unittest.main()
