"""「对不上的数」的判定（纯函数）：阈值边界、没法比时不比、合并和文案。"""
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from newco import energy as E
from newco import mismatch as M

NOW = datetime(2026, 1, 6, 2, tzinfo=timezone.utc)
SH = ZoneInfo("Asia/Shanghai")
H = timedelta(hours=1)
HOUR = datetime(2026, 1, 5, tzinfo=timezone.utc)


def meter(i, kwh, total=False, category=None, missing=False, jumps=0):
    m = E.Meter(id=i, code=f"m{i}", name=f"表{i}", is_total=total, category=category, e_pid=i)
    return m, E.Calc(kwh={HOUR: kwh}, present=set() if missing else {HOUR}, expected={HOUR}, jumps=jumps)


def energy(*ms):
    return M.energy_items([m for m, _ in ms], {m.id: c for m, c in ms}, "01-05")


class EnergyTest(unittest.TestCase):
    def test_over_total_and_tolerance(self):
        items, st = energy(meter(1, 100, True), meter(2, 60), meter(3, 43))
        self.assertEqual((st, [i["kind"] for i in items], items[0]["level"]), ("ok", ["energy_over"], "act"))
        self.assertIn("多出 3.0 kWh", items[0]["reason"])
        self.assertEqual(energy(meter(1, 100, True), meter(2, 102)), ([], "ok"))      # 容差 2 %
        self.assertEqual(energy(meter(1, 20, True), meter(2, 21)), ([], "ok"))        # 容差至少 1 度

    def test_gap_needs_share_and_kwh(self):
        items, _ = energy(meter(1, 100, True), meter(2, 65))
        self.assertEqual([(i["kind"], i["level"]) for i in items], [("energy_gap", "note")])
        self.assertIn("35%", items[0]["reason"])
        self.assertEqual(energy(meter(1, 100, True), meter(2, 71)), ([], "ok"))
        self.assertEqual(energy(meter(1, 100, True), meter(2, 70)), ([], "ok"))       # 正好 30 % 不算
        self.assertEqual(energy(meter(1, 20, True), meter(2, 10)), ([], "ok"))        # 50 % 但只有 10 度

    def test_nested_meter_left_uncategorized_is_not_over(self):
        """下级表故意不归类：和用能分析同口径，不算超过总表。"""
        self.assertEqual(energy(meter(1, 100, True), meter(2, 90, category="power"), meter(3, 40)), ([], "ok"))

    def test_not_compared(self):
        self.assertEqual(energy(meter(2, 60))[1], "no_total")
        self.assertEqual(energy(meter(1, 60, True))[1], "no_sub")
        self.assertEqual(energy(meter(1, 100, True, missing=True), meter(2, 500)), ([], "incomplete"))
        self.assertEqual(energy(meter(1, 100, True), meter(2, 10, missing=True)), ([], "incomplete"))
        self.assertEqual(energy(meter(1, 100, True, jumps=1), meter(2, 500)), ([], "jumps"))
        self.assertEqual(energy(meter(1, 9, True), meter(2, 50)), ([], "small"))

    def test_meter_without_points_does_not_block(self):
        bare = meter(3, 0, missing=True)
        bare[0].e_pid = None
        items, st = energy(meter(1, 100, True), meter(2, 50), bare)
        self.assertEqual((st, [i["kind"] for i in items]), ("ok", ["energy_gap"]))
        self.assertTrue(items[0]["reason"].endswith("另有 1 块分表没配测点，没算进来"))
        self.assertEqual(energy(meter(1, 100, True), bare), ([], "no_sub"))


def pt(name, last=None, pending=False, created=NOW - 480 * H, iv=60):
    return {"name": name, "pending": pending, "last": last, "created_at": created, "interval_s": iv}


def dev(code, *pts, gw="g1", created=NOW - 48 * H):
    return {"code": code, "name": f"{code}号", "gateway_id": gw, "created_at": created, "points": list(pts)}


def data(*devs, gws=None):
    return M.data_items(list(devs), {"g1": {"name": "一号网关", "last": NOW}} if gws is None else gws, NOW, SH)


class DataTest(unittest.TestCase):
    def test_whole_gateway_is_one_item(self):
        items = data(dev("a", pt("p")), dev("b", pt("p")), gws={"g1": {"name": "一号网关", "last": None}})
        self.assertEqual([(i["kind"], i["title"], i["target"]["type"]) for i in items], [("silent", "网关 一号网关 没有数据", "gateway")])
        self.assertIn("2 台设备都没有数据：a号、b号", items[0]["reason"])

    def test_silent_device_reason(self):
        one = lambda d: data(d)[0]["reason"]   # noqa: E731
        self.assertEqual(one(dev("a", pt("p", NOW - 25 * H), pt("q", NOW - 30 * H))), "最后一次有效数据在 01-05 09 点多")   # 北京时间
        self.assertEqual(one(dev("a", pt("p", pending=True))), "配好以后一次有效数据都没有")
        self.assertEqual(one(dev("a", pt("p", created=NOW - 30 * H))), "配好以后一次有效数据都没有")   # 地址一开始就错：有空行，测点已经不是 pending
        self.assertEqual(one(dev("a", pt("p"))), "超过 7 天没有有效数据")
        self.assertIn("没有指定由哪台网关", data(dev("a", pt("p"), gw=None))[0]["hint"])

    def test_boundaries(self):
        self.assertEqual(data(dev("a", pt("p", NOW - 24 * H))), [])                      # 正好 24 小时不算
        self.assertEqual(data(dev("a", pt("p", pending=True), created=NOW - 0.9 * H)), [])
        self.assertEqual(data(dev("a", pt("p", NOW), pt("新", pending=True, created=NOW - 0.5 * H))), [])
        self.assertEqual(data(dev("a")), [])                                             # 没配测点的设备不看

    def test_some_points(self):
        items = data(dev("a", pt("好", NOW), pt("旧", NOW - 30 * H), *[pt(f"没{i}", pending=True) for i in range(7)]))
        self.assertEqual([(i["kind"], i["level"], i["title"]) for i in items], [("points", "note", "a号：8 个测点没有数据")])
        self.assertEqual(items[0]["reason"], "7 个从来没有过有效数据：没0、没1、没2、没3、没4 等 7 个；1 个超过 24 小时没有有效数据：旧")

    def test_slow_points_get_three_periods(self):
        """LoRa 电池电量一天一报：晚几个小时不算；温湿度停了，光有昨天的电量还是「没有数据」。"""
        bat = lambda h: pt("电量", NOW - h * H, iv=86400)   # noqa: E731
        self.assertEqual(data(dev("a", pt("温度", NOW), bat(60))), [])
        self.assertEqual([i["kind"] for i in data(dev("a", pt("温度", NOW), bat(74)))], ["points"])
        self.assertEqual([i["kind"] for i in data(dev("a", pt("温度", NOW - 40 * H), bat(30)))], ["silent"])
        self.assertEqual([i["kind"] for i in data(dev("a", bat(26), pt("没有", pending=True)))], ["points"])   # 一天一报的设备晚两小时，不算停了


class RejectTest(unittest.TestCase):
    def test_grouped_and_text_kept_as_is(self):
        items = M.reject_items([("g1", "<b>x", "", "device_unknown", 2), ("g1", "a", "k2", "point_unknown", 2), ("g1", "a", "k1", "point_unknown", 2)])
        self.assertEqual([i["title"] for i in items], ["网关 g1 多报了 <b>x", "网关 g1 多报了 a"])
        self.assertTrue(items[1]["reason"].endswith("：k1、k2"))
        self.assertEqual(len({i["id"] for i in items}), 2)

    def test_many_rejects_are_capped_per_gateway(self):
        items = M.reject_items([("g1", f"x{i}", "", "device_unknown", 25) for i in range(20)] + [("g2", "y", "", "device_unknown", 1)])
        self.assertEqual(len(items), 20 + 1 + 1)
        self.assertEqual(items[-1]["title"], "网关 g1 还多报了 5 条")

    def test_every_reason_has_text(self):
        from newco.ingest import REJECT_REASONS
        self.assertEqual(set(M.REJECT_TEXT), set(REJECT_REASONS))


if __name__ == "__main__":
    unittest.main()
