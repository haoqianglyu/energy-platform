"""实验台（st-lab-01）：点表编解码、RTU 驱动白名单、调度、LoRa 上行、模拟器物理、启停机诊断、告警、孪生。"""
import base64
import json
import random
import unittest
from unittest import mock

from newco import diag, drivers, twin
from newco.collector import BACKOFF_S, FAIL_BACKOFF_N, due_polls
from newco.device_types import KEYS, stale_s
from newco.modbus_ro import ForbiddenFunctionCode, ReadOnlyModbusRtu
from newco.pointmap import BAD_OPEN, GOOD, _float32_to_regs, decode, encode, load_site

LAB = load_site("config/site-lab.yaml")
DEV = {d.id: d for d in LAB.devices}


class LabPointmapTest(unittest.TestCase):
    def test_ddsu666_registers(self):
        t = DEV["meter-c1"].template
        addrs = {p.key: p.addr for p in t.points.values()}
        self.assertEqual(addrs, {"u": 0x2000, "i": 0x2002, "p_total": 0x2004, "q_total": 0x2006, "pf_total": 0x200A,
                                 "freq": 0x200E, "energy_imp_kwh": 0x4000})
        self.assertNotIn(0x2008, addrs.values())          # 保留地址不读
        self.assertEqual((t.word_order, t.byte_order), ("big", "big"))   # 默认 ABCD
        self.assertEqual([p.interval_s for p in t.polls], [1, 60])
        self.assertEqual(DEV["meter-c1"].unit_id, 1)   # 真表地址 1（2026-11-22 实测）

    def test_byte_order_abcd_vs_cdab(self):
        t = DEV["meter-c1"].template
        p = t.points["p_total"]
        abcd = _float32_to_regs(0.587, "big", "big")
        self.assertAlmostEqual(decode(t, p, abcd)[0], 0.587, places=6)
        from dataclasses import replace
        tc = replace(t, word_order="little")                # CDAB：字序反
        self.assertAlmostEqual(decode(tc, p, list(reversed(abcd)))[0], 0.587, places=6)
        self.assertNotAlmostEqual(decode(t, p, list(reversed(abcd)))[0] or 0, 0.587, places=3)

    def test_rika_int16_and_scale(self):
        t = DEV["env-1"].template
        for key, v in (("temp_c", -5.3), ("temp_c", 23.4), ("rh_pct", 55.2), ("p_atm_kpa", 101.6)):
            got, q = decode(t, t.points[key], encode(t, t.points[key], v))
            self.assertEqual(q, GOOD)
            self.assertAlmostEqual(got, v, places=6)
        self.assertEqual(encode(t, t.points["temp_c"], -5.3), [0x10000 - 53])
        self.assertEqual(DEV["env-1"].unit_id, 2)

    def test_ai8_open_circuit(self):
        t = DEV["ai8-lab"].template
        self.assertEqual(decode(t, t.points["p_outlet"], [8])[1], BAD_OPEN)   # CH1 = PT-1（调压阀后）
        self.assertEqual(t.points["p_outlet"].addr, 0x0000)
        self.assertNotIn("p_tank", t.points)                                  # CH2 未接线，不读不报
        self.assertEqual(DEV["ai8-lab"].unit_id, 4)

    def test_intervals_and_keys(self):
        d = DEV["em300-1"]
        self.assertEqual(d.interval(d.template.points["temp_c"]), 120)     # 真机 EM300 / UC100 都是 2 min 一条
        self.assertEqual(DEV["uc100-1"].interval(DEV["uc100-1"].template.points["rh_pct"]), 120)
        self.assertEqual(DEV["env-1"].interval(DEV["env-1"].template.points["temp_c"]), 10)
        self.assertEqual(DEV["meter-c1"].interval(DEV["meter-c1"].template.points["energy_imp_kwh"]), 60)
        self.assertEqual((stale_s(1), stale_s(10), stale_s(30), stale_s(60)), (60, 60, 90, 180))
        import yaml
        with open("config/pointmap.yaml", encoding="utf-8") as f:
            tpl = yaml.safe_load(f)["templates"]
        for name, td in tpl.items():
            for pd in td["points"]:   # key 冻结：新 key 必须先登记
                self.assertIn(pd["key"], KEYS, f"{name}.{pd['key']} not in device_types.KEYS")


class RtuDriverTest(unittest.TestCase):
    def test_rejected_fc_sends_nothing(self):
        drv = ReadOnlyModbusRtu(link="tcp", host="127.0.0.1", port=1)
        fake = mock.MagicMock()
        drv._ReadOnly__client = fake
        for fc in (1, 2, 5, 6, 15, 16, 23):
            with self.assertRaises(ForbiddenFunctionCode):
                drv.read(fc, 3, 0x2000, 2)
        self.assertEqual(fake.mock_calls, [])                # 连接都没建，没有报文发出

    def test_serial_needs_port(self):
        with self.assertRaises(ValueError):
            drivers.ModbusRtuDriver({"id": "x", "driver": "modbus_rtu", "link": "serial"})

    def test_registry(self):
        self.assertEqual(set(drivers.DRIVERS), {"modbus_tcp", "modbus_rtu", "miot_plug", "lorawan_ug65"})
        self.assertEqual(LAB.buses["rs485-a"]["driver"], "modbus_rtu")
        self.assertEqual(load_site("config/site-sim.yaml").buses["sim"]["driver"], "modbus_tcp")   # 旧写法兼容


class ScheduleTest(unittest.TestCase):
    def test_due_polls(self):
        bus = [d for d in LAB.devices if d.bus == "rs485-a"]
        names = lambda t, f={}: sorted(f"{d.id}@{hex(p.start)}" for d, p in due_polls(bus, t, 1, f))  # noqa: E731
        self.assertEqual(names(1), ["ai8-lab@0x0", "meter-c1@0x2000"])
        self.assertEqual(names(10), ["ai8-lab@0x0", "env-1@0x0", "meter-c1@0x2000"])
        self.assertIn("meter-c1@0x4000", names(120))
        backoff = {"meter-c1": FAIL_BACKOFF_N}
        self.assertNotIn("meter-c1@0x2000", names(1, backoff))
        self.assertIn("meter-c1@0x2000", names(BACKOFF_S * 4, backoff))


class LoraTest(unittest.TestCase):
    def setUp(self):
        self.drv = drivers.LoraUg65Driver(LAB.buses["lora"], [DEV["em300-1"], DEV["uc100-1"]])

    def up(self, dev, fcnt, obj=None, data=None):
        m = {"devEUI": dev.params["dev_eui"], "fCnt": fcnt, "fPort": 85,
             "rxInfo": [{"time": "2026-11-12T01:02:03.456Z", "rssi": -77, "loRaSNR": 7.5}, {"rssi": -90, "loRaSNR": 2}]}
        if obj is not None:
            m["object"] = obj
        if data is not None:
            m["data"] = data
        return json.dumps(m).encode()

    def test_em300_object_and_tlv(self):
        rs = {r.k: r for r in self.drv.handle(self.up(DEV["em300-1"], 10, {"temperature": 21.5, "humidity": 50.5, "battery": 97}))}
        self.assertEqual((rs["temp_c"].v, rs["rh_pct"].v, rs["battery_pct"].v, rs["rssi_dbm"].v, rs["snr_db"].v),
                         (21.5, 50.5, 97, -77, 7.5))
        self.assertEqual(rs["temp_c"].time_source, "ns")
        self.assertIsNotNone(rs["temp_c"].ts_ns)
        raw = base64.b64encode(drivers.encode_em300_tlv(88, -3.2, 61.5)).decode()
        rs = {r.k: r.v for r in self.drv.handle(self.up(DEV["em300-1"], 11, data=raw))}
        self.assertEqual((rs["temp_c"], rs["rh_pct"], rs["battery_pct"]), (-3.2, 61.5, 88))

    def test_uc100_scale(self):
        rs = {r.k: r.v for r in self.drv.handle(self.up(DEV["uc100-1"], 5, {"modbus_chn_1": 523, "modbus_chn_2": 216,
                                                                             "modbus_chn_3": 1016}))}
        self.assertEqual((rs["rh_pct"], rs["temp_c"], rs["p_atm_kpa"]), (52.3, 21.6, 101.6))

    # 11-22 树莓派 mosquitto_sub -t lab/lora/uplink 抓到的真实上行（UG65 → 本机 mosquitto）
    REAL_EM300 = (b'{"applicationID":"2","applicationName":"newco-lab","cellularIP":"0.0.0.0","data":"A2fmAARoTw==",'
                  b'"devEUI":"24e124136062a18f","deviceName":"em300-lab","fCnt":21,"fPort":85,'
                  b'"gatewayTime":"2026-11-22T22:08:13+08:00","rxInfo":[{"altitude":0,"gpsEnable":false,"latitude":0,'
                  b'"loRaSNR":0.8,"longitude":0,"mac":"c0ba1ffffe05b002","name":"Local Gateway","rssi":-39,'
                  b'"time":"2026-11-22T14:08:13.624113Z"}],"time":"2026-11-22T14:08:13.624113Z","txInfo":{"adr":true,'
                  b'"codeRate":"4/5","dataRate":{"bandwidth":125,"modulation":"LORA","spreadFactor":7},"frequency":473100000}}')
    DECODED_ONLY = b'{"modbus_chn_1":316,"modbus_chn_2":231}'   # UG65 配了编解码器时只推解码对象（没有 devEUI）

    def test_real_em300_uplink(self):
        rs = {r.k: r for r in self.drv.handle(self.REAL_EM300)}
        self.assertEqual({k: r.d for k, r in rs.items()}, dict.fromkeys(["temp_c", "rh_pct", "rssi_dbm", "snr_db"], "em300-1"))
        self.assertEqual((rs["temp_c"].v, rs["rh_pct"].v, rs["rssi_dbm"].v, rs["snr_db"].v), (23.0, 39.5, -39, 0.8))
        self.assertEqual(rs["temp_c"].time_source, "ns")
        self.assertEqual(rs["temp_c"].ts_ns, drivers.parse_iso_ns("2026-11-22T14:08:13.624113Z"))
        self.assertEqual(drivers.decode_em300_tlv(base64.b64decode("A2flAARoUA==")), {"temperature": 22.9, "humidity": 40.0})
        self.assertEqual(drivers.decode_em300_tlv(bytes.fromhex("017564036708010468a0")),
                         {"battery": 100, "temperature": 26.4, "humidity": 80.0})

    def test_decoded_only_without_eui_ignored(self):
        with self.assertLogs("drivers", level="DEBUG") as cm:
            self.assertIsNone(self.drv.handle(self.DECODED_ONLY))
        self.assertIn("without devEUI", cm.output[0])
        self.assertEqual((self.drv.stats["no_eui"], self.drv.stats["bad"], self.drv.stats["rx"]), (1, 0, 0))

    # 11-22 22:16:32 UC100 编解码器改 None 后的真实原始上行（同时刻 TE-2 约 31.x % / 23.x ℃）
    REAL_UC100 = (b'{"applicationID":"2","applicationName":"newco-lab","data":"+XMAAzYB+XMBg+cA","devEUI":"24e124621064a3ed",'
                  b'"deviceName":"uc100-lab","fCnt":10,"fPort":85,"rxInfo":[{"loRaSNR":13.5,"rssi":-37,"mac":"c0ba1ffffe05b002"}],'
                  b'"txInfo":{"dataRate":{"spreadFactor":7},"frequency":473300000}}')

    def test_real_uc100_uplink(self):
        # f9 73 00 03 3601 → 通道 1 无符号 16 位 310；f9 73 01 83 e700 → 通道 2 有符号 16 位 231
        self.assertEqual(drivers.decode_uc100_tlv(base64.b64decode("+XMAAzYB+XMBg+cA")), {"modbus_chn_1": 310, "modbus_chn_2": 231})
        rs = {r.k: r for r in self.drv.handle(self.REAL_UC100)}
        self.assertEqual({k: r.d for k, r in rs.items()}, dict.fromkeys(["rh_pct", "temp_c", "rssi_dbm", "snr_db"], "uc100-1"))
        self.assertEqual((rs["rh_pct"].v, rs["temp_c"].v, rs["rssi_dbm"].v, rs["snr_db"].v), (31.0, 23.1, -37, 13.5))
        self.assertEqual((rs["temp_c"].ts_ns, rs["temp_c"].time_source), (None, "gateway"))   # rxInfo 没带 time：网关收到时刻
        self.assertEqual(drivers.decode_uc100_tlv(bytes.fromhex("f97302a3e7ff")), {"modbus_chn_3_reg_2": -25})   # 偏移 1、有符号

    def test_uc100_raw_modbus_channels(self):
        # 0xFF 0x19：chn_id(0 起) + size + data_def + 值（小端）；类型 2/3 int16，bit7 有符号
        raw = bytes.fromhex("ff19000203" "3901" "ff19010283" "e7ff" "ff150002")
        self.assertEqual(drivers.decode_uc100_tlv(raw), {"modbus_chn_1": 313, "modbus_chn_2": -25, "modbus_chn_1_alarm": "read_error"})
        rs = {r.k: r.v for r in self.drv.handle(self.up(DEV["uc100-1"], 7, data=base64.b64encode(raw[:14]).decode()))}
        self.assertEqual((rs["rh_pct"], rs["temp_c"], rs["rssi_dbm"]), (31.3, -2.5, -77))

    def test_dedupe_gap_rejoin(self):
        d = DEV["em300-1"]
        obj = {"temperature": 20, "humidity": 50, "battery": 90}
        self.assertTrue(self.drv.handle(self.up(d, 100, obj)))
        self.assertIsNone(self.drv.handle(self.up(d, 100, obj)))      # 重复（QoS1 重投 / UG65 重发）
        self.assertTrue(self.drv.handle(self.up(d, 103, obj)))        # 空洞 2 帧 = 丢包
        self.assertEqual(self.drv.stats["lost"], 2)
        self.assertTrue(self.drv.handle(self.up(d, 0, obj)))          # 重新入网：fCnt 归零
        self.assertEqual(self.drv.stats["rejoin"], 1)
        self.assertIsNone(self.drv.handle(b'{"devEUI":"ffff","fCnt":1}'))
        self.assertEqual(self.drv.stats["unknown"], 1)


class BenchTest(unittest.TestCase):
    def bench(self, faults=None):
        from newco.sim_lab import Bench, Faults
        f = Faults(None)
        f.d = faults or {}
        cfg = json.loads(json.dumps(LAB.simulator))
        cfg["usage"]["mean_gap_s"] = 1e12   # 不用气
        return Bench(cfg, random.Random(1), f)

    def test_pressure_switch_and_inrush(self):
        b = self.bench()
        b.p, b.running = 0.49, False
        b.step(0.2)
        self.assertTrue(b.running)
        self.assertGreater(b.meter()["p_total"], 1.0)          # 第一秒：启动冲击
        for _ in range(int(20 / 0.2)):
            b.step(0.2)
        m = b.meter()
        self.assertTrue(0.55 <= m["p_total"] - 0.014 <= 0.62, m)   # 运行 0.55–0.6 kW（+ 24 V 电源）
        while b.running:
            b.step(0.2)
        self.assertGreaterEqual(b.p, 0.8)
        fill = b.t
        self.assertTrue(40 < fill < 120, fill)                # 12 L 罐 0.5 → 0.8 MPa 约 1 min
        for _ in range(10):
            b.step(0.2)
        self.assertLess(b.meter()["p_total"], 0.03)           # 停机：只剩电源 10–20 W

    def test_plug_off(self):
        b = self.bench({"plug_off": True})
        b.p = 0.3
        for _ in range(50):
            b.step(0.2)
        self.assertFalse(b.running)


class StartStopDiagTest(unittest.TestCase):
    def test_metrics(self):
        # 合成 1 h：每 600 s 一个周期，运行 60 s（0.5 → 0.8 MPa），停机 540 s 压降 0.3 MPa（含一段用气）
        power, pressure = [], []
        v = 0.0124
        for t in range(3600):
            k = t % 600
            run = k < 60
            power.append((t, 0.58 if run else 0.014))
            if run:
                p = 0.5 + 0.3 * k / 60
            elif k < 400:
                p = 0.8 - 0.0002 * (k - 60)          # 保压段：缓慢泄漏
            else:
                p = 0.8 - 0.0002 * 340 - (0.8 - 0.0002 * 340 - 0.5) * (k - 400) / 200   # 用气
            pressure.append((t, p))
        m = diag.start_stop_metrics(power, pressure, rated_kw=0.6, stop_ratio=0.05, volume_m3=v, p_atm_mpa=0.1013,
                                    fad_assumed_m3min=0.033, window_s=3600, hold_min_s=300)
        self.assertEqual(m["starts"], 5)                       # 第一个周期从窗口开头开始，不算一次启动
        self.assertAlmostEqual(m["run_pct"], 10.0, delta=0.5)
        self.assertAlmostEqual(m["avg_fill_s"], 60, delta=2)
        q_fill = v * 0.3 / 0.1013 / 1.0                       # m³/min
        self.assertAlmostEqual(m["fad_fill_m3min"], q_fill, delta=q_fill * 0.06)
        q_leak = 0.0002 * 60 * v / 0.1013                    # 保压段 0.0002 MPa/s（用气段不参与）
        self.assertAlmostEqual(m["leak"]["q_m3min"], q_leak, delta=q_leak * 0.05)
        self.assertEqual(m["sp"]["basis"], "充气法排气量")


class LabAlarmTest(unittest.TestCase):
    R = {"lora_offline": {"severity": "warning"}, "sensor_open": {"severity": "critical"},
         "plug_off": {"severity": "warning"}, "point_stale": {"severity": "warning", "max_age_s": 60},
         "gateway_offline": {"severity": "critical", "max_age_s": 30}}

    def test_rules(self):
        snap = {"gateways": {"gw-lab-01": 1.0}, "stale": {"env-1": ["temp_c"]}, "stale_thr": {"env-1": 60},
                "lora_stale": {"em300-1": {"name": "LoRa 温湿度 EM300-TH", "age_s": 200.0, "thr": 180, "rssi": -80}},
                "open": {"pt-1": {"name": "压力变送器 #1（储气罐）", "point": "ai8-lab:p_tank", "q": "BAD_OPEN", "value": -0.39}},
                "plug_off": {"plug-c1": {"name": "智能插座"}}}
        out = diag.eval_alarms(snap, self.R)
        self.assertEqual(set(out), {("point_stale", "env-1"), ("lora_offline", "em300-1"), ("sensor_open", "pt-1"),
                                    ("plug_off", "plug-c1")})
        self.assertIn("断线", out[("sensor_open", "pt-1")]["title"])
        self.assertIn("180", out[("lora_offline", "em300-1")]["desc"])
        snap["gateways"]["gw-lab-01"] = 99.0                  # 网关离线：其余全部不报
        self.assertEqual(set(diag.eval_alarms(snap, self.R)), {("gateway_offline", "gw-lab-01")})

    def test_station_override(self):
        from newco.diag_task import load_yaml, rules_for
        r = rules_for(load_yaml("alarm-rules.yaml"), "st-lab-01")
        self.assertEqual((r["pressure_low"]["min_mpa"], r["pressure_low"]["point"], r["pressure_low"]["severity"]),
                         (0.1, "ai8-lab:p_outlet", "warning"))   # 11-22：p_outlet 是调压后压力，停机为 0
        self.assertNotIn("band_wide", r)
        self.assertEqual(rules_for(load_yaml("alarm-rules.yaml"), "st-demo-01")["pressure_low"]["min_mpa"], 0.50)

    def test_ingest_seq_check(self):
        from newco.ingest import BadMessage, check_seqs
        check_seqs({"samples": [{"seq": 5}]}, 5, 5)
        with self.assertRaises(BadMessage):
            check_seqs({"samples": [{"seq": 5}, {"seq": 7}]}, 5, 6)


class LabTwinTest(unittest.TestCase):
    def layout(self):
        raw = twin.load_layout("st-lab-01", "t-demo")
        refs = {r for d in raw["devices"] for r in (d.get("points") or {}).values()}
        devs = [{"code": c, "name": c, "kind": "other", "model": None, "rated": {}, "measures": None}
                for c in ["dlx-c1", "meter-c1", "ai8-lab", "env-1", "uc100-1", "ug65-1", "em300-1", "plug-c1"]]
        devs[0]["rated"] = {"rated_kw": 0.6, "drive": "start_stop"}
        stat = {r: "active" for r in refs}
        self.assertEqual(twin.check_ownership(raw, devs, stat), [])
        return twin.resolve_layout(raw, devs, stat), refs

    def test_live(self):
        lay, refs = self.layout()
        latest = {r: (1.0, "GOOD", 1.0, "active", 1) for r in refs}
        latest["meter-c1:p_total"] = (0.58, "GOOD", 0.5, "active", 1)
        latest["ai8-lab:p_outlet"] = (-0.38, "BAD_OPEN", 0.5, "active", 1)   # CH1 = PT-1（调压后）断线
        latest["ai8-lab:p_tank"] = (None, None, None, "pending", 1)          # CH2 = PT-2 未接（待装三通）
        latest.pop("plug-c1:power_on", None)                                 # 插座暂不接入，布局里不绑
        latest["em300-1:temp_c"] = (21.0, "GOOD", 100.0, "active", 60)    # 100 s 前：LoRa 60 s 周期，仍在线
        latest["em300-1:rssi_dbm"] = (-80, "GOOD", 100.0, "active", 60)
        latest["uc100-1:rssi_dbm"] = (-88, "GOOD", 400.0, "active", 30)   # 超过 90 s：离线
        live = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])
        D = live["devices"]
        self.assertEqual(D["c1"]["state"], "RUN")
        self.assertEqual((D["m1"]["state"], D["m1"]["label"]), ("FAULT", "变送器断线"))
        self.assertEqual((D["v1"]["state"], D["v1"]["label"]), ("OFFLINE", "未接（待装三通）"))
        self.assertIsNone(next(v for v in D["v1"]["values"] if v["key"] == "p")["value"])   # 没有假值
        self.assertEqual(D["ai8"]["state"], "FAULT")
        ch1 = next(v for v in D["ai8"]["values"] if v["key"] == "ch1")
        self.assertLess(ch1["value"], 3.8)                     # 反算电流
        self.assertEqual(D["pl"]["state"], "NO_POINT")
        self.assertEqual(next(v for v in D["em"]["values"] if v["key"] == "temp_c")["value"], 21.0)
        self.assertEqual(D["lg"]["label"], "1/2 节点在线")
        self.assertEqual(D["pi"]["state"], "MEASURED")
        self.assertEqual(D["shelf"]["state"], "NO_POINT")


class LoraStaleTest(unittest.TestCase):
    """LoRa 在线只看上报周期类测点（预期周期 ≤ 模板 report_interval_s）；EM300 电量（86400 s，阈值 72 h）不参与，
    它自己超时照常报「测点无数据」（PR #49 评审第 3 条及复审）。"""

    def snap(self, rows):
        from newco import diag_task
        res = mock.MagicMock()
        res.fetchall.return_value = rows
        res.fetchone.return_value = None
        c = mock.MagicMock()
        c.execute.return_value = res
        out = {"stale": {}}
        diag_task.stale_snapshot(c, {"id": 2}, {"point_stale": {"max_age_s": 60}, "lora_offline": {}}, out)
        return out

    def row(self, key, iv, age):   # (dev, dname, tmpl, key, iv, age, lq, lv, lage, mcode, mname)
        return ("em300-1", "LoRa 温湿度 EM300-TH", "em300_th", key, iv, age, "GOOD", 1.0, age, None, None)

    def test_battery_25h_old_but_th_fresh_not_offline(self):
        out = self.snap([self.row("battery_pct", 86400, 25 * 3600.0),   # 25 h < 72 h 阈值
                         self.row("rh_pct", 120, 30.0), self.row("temp_c", 120, 30.0), self.row("rssi_dbm", 120, 30.0)])
        self.assertNotIn("em300-1", out.get("lora_stale", {}))
        self.assertEqual(out["stale"], {})

    def test_battery_fresh_but_others_stale_is_offline(self):
        # 整机断线：电量 1 h 前来过（在 72 h 阈值内），温湿度 / 信号全超时 → 必须报离线（复审漏报回归）
        out = self.snap([self.row("battery_pct", 86400, 3600.0), self.row("rh_pct", 120, 400.0),
                         self.row("temp_c", 120, 400.0), self.row("rssi_dbm", 120, 400.0)])
        self.assertIn("em300-1", out["lora_stale"])
        self.assertEqual(out["lora_stale"]["em300-1"]["thr"], 360)

    def test_battery_over_72h_is_point_stale_not_offline(self):
        out = self.snap([self.row("battery_pct", 86400, 73 * 3600.0), self.row("temp_c", 120, 30.0)])
        self.assertNotIn("em300-1", out.get("lora_stale", {}))
        self.assertEqual(out["stale"], {"em300-1": ["battery_pct"]})


class StationsCfgTest(unittest.TestCase):
    def test_default_order_sim(self):
        from newco import api
        self.assertEqual(api.STATION_CFG["default"], "st-lab-01")
        self.assertNotIn("st-lab-01", api.STATION_CFG["simulated"])    # site-lab.yaml data_source: field（2026-11-22 切真机）
        codes = ["st-demo-02", "st-lab-01", "st-demo-01", "zz-new"]
        self.assertEqual(sorted(codes, key=lambda c: api.station_sort_key(c, 0))[0], "st-lab-01")
        self.assertEqual(sorted(codes, key=lambda c: api.station_sort_key(c, 0))[-1], "zz-new")


if __name__ == "__main__":
    unittest.main()
