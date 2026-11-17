"""准入控制纯函数测试（不连库）：拒收组合去重 / 截断 / 每批上限、unregistered_device 规则、开关缺省关。"""
import unittest

from newco import diag, ingest


class RejectAggTest(unittest.TestCase):
    def test_dedup_truncate_cap(self):
        s, rej = ingest.Store("", enforce=False), {}
        s._reject(rej, "t", "gw", "dev", "k1", "device_unknown")
        s._reject(rej, "t", "gw", "dev", "k2", "device_unknown")        # 设备类：key 记空串，合并
        s._reject(rej, "t", "gw", "x" * 100, "y" * 100, "point_unknown")
        self.assertEqual(rej[("t", "gw", "dev", "", "device_unknown")], 2)
        self.assertIn(("t", "gw", "x" * 64, "y" * 64, "point_unknown"), rej)
        for i in range(ingest.REJECT_BATCH_MAX + 50):
            s._reject(rej, "t", "gw", "d", f"k{i}", "point_unknown")
        self.assertEqual(len(rej), ingest.REJECT_BATCH_MAX)
        s._reject(rej, "t", "gw", "dev", "k3", "device_unknown")         # 已有组合仍然计数
        self.assertEqual(rej[("t", "gw", "dev", "", "device_unknown")], 3)
        s._reject(None, "t", "gw", "dev", "k", "device_unknown")          # 无收集器：忽略

    def test_env_parse(self):
        for v in (None, "", "0", "off", "false", "no", "2"):
            self.assertFalse(ingest.env_on(v), v)
        for v in ("1", "true", "YES", " on "):
            self.assertTrue(ingest.env_on(v), v)
        self.assertFalse(ingest.Store("", enforce=False).enforce)
        self.assertTrue(ingest.Store("", enforce=True).enforce)


class UnregisteredRuleTest(unittest.TestCase):
    def test_eval(self):
        rules = {"unregistered_device": {"severity": "warning", "window_s": 600}}
        snap = {"gateways": {"gw": None}, "rejects": {"ghost": {"gateway": "gw", "reasons": ["device_unknown"], "count": 5}}}
        out = diag.eval_alarms(snap, rules)
        self.assertEqual(out[("unregistered_device", "ghost")]["value"], 5)
        self.assertEqual(diag.eval_alarms({"gateways": {}}, rules), {})
        self.assertEqual(diag.eval_alarms(snap, {}), {})


if __name__ == "__main__":
    unittest.main()
