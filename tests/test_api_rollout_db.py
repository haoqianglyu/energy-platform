"""网关远程升级 P5：挑网关、分批、预览、建任务、详情、能不能放行下一批。库用例要 TEST_DB_DSN，没设时跳过。"""
import datetime as dt
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api_ota_db import NOT_PLATFORM, OtaApiBase  # noqa: E402

from newco import api_admin_rollout as R  # noqa: E402

URL = R.BASE
REL = {"version": "0.4.2", "min_from": "0.4.0", "buffer_reads": [1, 2], "buffer_writes": 1, "packages": {("aarch64", "3.13")}}
GW = {"status": "active", "busy": False, "caps": {"ota.v1": True}, "sw_version": "0.4.1", "sw_arch": "aarch64", "sw_python": "3.13", "ota": {"floor": "0.4.0"},
      "buffer_writes": 1, "buffer_reads": [1], "config_min": None}
NOW = dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc)


class PureTest(unittest.TestCase):
    def test_why_not(self):
        self.assertIsNone(R.why_not(GW, REL, False))
        for kw, want in (({"status": "disabled"}, "inactive"), ({"busy": True}, "busy"), ({"caps": {}}, "no_ota"), ({"caps": None}, "no_ota"),
                         ({"sw_version": None}, "unknown_version"), ({"sw_version": "0.4.1-dev"}, "unknown_version"), ({"sw_arch": None}, "unknown_version"),
                         ({"sw_version": "0.4.2"}, "same_version"), ({"sw_arch": "x86_64"}, "no_package"), ({"sw_python": "3.12"}, "no_package"),
                         ({"sw_version": "0.3.9"}, "below_min_from"), ({"ota": {"floor": "0.4.3"}}, "below_floor"), ({"buffer_writes": 3}, "buffer_format"),
                         ({"config_min": "0.5.0"}, "config_needs_newer"), ({"sw_version": "0.10.0"}, "downgrade"),
                         ({"ota": None}, None), ({"buffer_writes": None}, None), ({"config_min": "0.4.2"}, None), ({"config_min": "x"}, None)):
            got = R.why_not({**GW, **kw}, REL, False)
            self.assertEqual(got and got[0], want, kw)
        self.assertIsNone(R.why_not({**GW, "sw_version": "0.10.0"}, REL, True))
        two = {**REL, "buffer_writes": 2}                           # 新版本写格式 2：现在的版本也要读得了，不然退不回来
        self.assertEqual([(R.why_not({**GW, "buffer_reads": r}, two, False) or ("",))[0] for r in ([1], None, [1, 2])], ["buffer_format", "buffer_format", ""])

    def blockers(self, status="running", stage=1, sizes=(1, 3), done=NOW - dt.timedelta(hours=25), targets=(("confirmed", False),), release="ready"):
        ts = [{"stage": stage, "status": s, "needs_review": r} for s, r in targets]
        return R.blockers(status, stage, list(sizes), done, ts, NOW, release)

    def test_blockers(self):
        self.assertEqual(self.blockers(), ([], NOW - dt.timedelta(hours=1)))
        for kw, want in (({"status": "draft", "stage": 0, "done": None, "targets": ()}, "还没开始"), ({"status": "paused"}, "暂停"), ({"status": "cancelled"}, "结束"),
                         ({"stage": 2}, "没有下一批"), ({"release": "yanked"}, "下架"), ({"targets": (("trial", False),), "done": None}, "1 台没出结果"), ({"targets": (("failed", False),)}, "没升成"),
                         ({"targets": (("confirmed", True),)}, "数据变差"), ({"done": NOW - dt.timedelta(hours=23)}, "观察期到 12-20 21:00"), ({"done": None}, "刚出结果")):
            why = self.blockers(**kw)[0]
            self.assertEqual(len(why), 1, (kw, why))
            self.assertIn(want, why[0])
        self.assertEqual(self.blockers(targets=(("inconclusive", False), ("skipped", False)))[0], [])
        late = {"stage": 2, "sizes": (1, 3, 5)}                     # 第二批起只看两小时
        self.assertEqual(self.blockers(**late, done=NOW - dt.timedelta(hours=3))[0], [])
        self.assertEqual(len(self.blockers(**late, done=NOW - dt.timedelta(hours=1))[0]), 1)


class RolloutBase(OtaApiBase):
    def setUp(self):
        super().setUp()
        self.gws: list[str] = []
        self.addCleanup(self.drop)
        self.rid = self.ready("0.4.2", min_from="0.4.0")

    def drop(self):
        self.clean()
        for t in ("gateway_ota_state", "gateway_config_state"):
            self.su.execute(f"DELETE FROM {t} WHERE gateway_id = ANY(%s)", (self.gws,))
        self.su.execute("DELETE FROM gateway WHERE id = ANY(%s)", (self.gws,))

    def gw(self, station="st-demo-01", ver="0.4.1", caps='{"ota.v1": true}', online=True, status="active"):
        g = f"gw-r{uuid.uuid4().hex[:8]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, caps) SELECT %s, tenant_id, id, '', %s, %s FROM station WHERE code = %s",
                        (g, status, caps, station))
        self.su.execute("INSERT INTO gateway_config_state (gateway_id, online, sw_version, sw_arch, sw_python, ota) VALUES (%s, %s, %s, 'aarch64', '3.13', "
                        "'{\"floor\": \"0.4.0\"}')", (g, online, ver))
        self.gws.append(g)
        return g

    def body(self, gws=None, **kw):
        return {"release_id": self.rid, "scope": {"gateway_ids": gws if gws is not None else self.gws}, **kw}

    def post(self, path="", who="platform-admin", **kw):
        return self.req(who, "POST", URL + path, json=self.body(**kw))


class RolloutDbTest(RolloutBase):
    def test_preview_then_create(self):
        good = [self.gw() for _ in range(5)] + [self.gw(online=False)]
        same, old = self.gw(ver="0.4.2"), self.gw(caps="{}")
        p = self.post("/preview").json()
        self.assertEqual((sorted(t["gateway_id"] for t in p["targets"]), p["stage_sizes"], [t["stage"] for t in p["targets"]]),
                         (sorted(good), [1, 2, 3, 6], [1, 2, 3, 4, 4, 4]))
        self.assertEqual({x["gateway_id"]: x["reason_code"] for x in p["excluded"]}, {same: "same_version", old: "no_ota"})
        self.assertEqual(self.q("SELECT count(*) FROM gateway_rollout")[0], 0)
        r = self.post(window_start="09:00", window_end="11:30", note="试一下")
        self.assertEqual(r.status_code, 201, r.text)
        d = r.json()
        self.assertEqual([(t["gateway_id"], t["stage"], t["status"]) for t in d["targets"]], [(t["gateway_id"], t["stage"], "pending") for t in p["targets"]])
        self.assertEqual((d["status"], d["stage"], d["counts"], d["window_start"], d["window_end"], d["can_advance"], d["advance_blockers"]),
                         ("draft", 0, {"pending": 6}, "09:00", "11:30", False, ["任务还没开始"]))
        a = self.q("SELECT detail, actor_agent_id FROM audit_log WHERE action = 'ota.rollout_create' ORDER BY id DESC LIMIT 1")
        self.assertEqual((a[0]["version"], a[0]["count"], a[0]["first"], a[1]), ("0.4.2", 6, d["targets"][0]["gateway_id"], None))
        self.assertEqual(self.req("platform-admin", "GET", f"{URL}/{d['id']}").json(), d)
        items = self.req("platform-admin", "GET", URL).json()
        self.assertEqual((items["total"], items["items"][0]["id"], "targets" in items["items"][0]), (1, d["id"], False))
        self.assertNotIn("message", r.text)

    def test_who_goes_first(self):
        g = [self.gw() for _ in range(4)]
        lab = self.gw("st-lab-01")
        first = lambda **kw: self.post("/preview", **kw).json()["targets"][0]["gateway_id"]  # noqa: E731
        self.assertEqual((first(), first(first_gateway_id=g[2])), (lab, g[2]))
        bad = self.gw(ver="0.4.2")
        for x in (bad, "gw-none"):
            self.code(self.post("/preview", first_gateway_id=x), 422, "first_gateway_invalid")

    def test_scope(self):
        a, b = self.gw(), self.gw("st-lab-01")
        sid, agent = self.q("SELECT id, agent_id FROM station WHERE code = 'st-demo-01'")
        got = lambda **s: {x["gateway_id"] for k in ("targets", "excluded") for x in self.req(  # noqa: E731
            "platform-admin", "POST", URL + "/preview", json={"release_id": self.rid, "scope": s}).json()[k]} & {a, b}
        self.assertEqual((got(all=True), got(station_ids=[sid]), got(station_ids=[sid], gateway_ids=[b])), ({a, b}, {a}, {a, b}))
        if agent:
            self.assertIn(a, got(agent_ids=[agent]))
        for s, st, code in (({}, 422, "scope_empty"), ({"gateway_ids": ["gw-none"]}, 404, "not_found"), ({"x": 1}, 422, "validation_failed")):
            self.code(self.req("platform-admin", "POST", URL + "/preview", json={"release_id": self.rid, "scope": s}), st, code)

    def test_downgrade(self):
        g = self.gw(ver="0.5.0")
        self.assertEqual(self.post("/preview").json()["excluded"][0]["reason_code"], "downgrade")
        self.assertEqual([(t["gateway_id"], t["downgrade"]) for t in self.post("/preview", allow_downgrade=True).json()["targets"]], [(g, True)])

    def test_refused(self):
        self.gw(ver="0.4.2")
        self.code(self.post(), 422, "scope_empty")                              # 选了，但没有一台能升
        g = self.gw()
        self.code(self.post(window_start="16:00", window_end="10:00"), 422, "validation_failed")
        self.code(self.post(window_start="24:00"), 422, "validation_failed")
        r = self.post()
        self.assertEqual(r.status_code, 201, r.text)
        self.su.execute("UPDATE gateway_rollout SET status = 'paused', stage = 1")
        self.code(self.post(), 409, "rollout_active")
        self.su.execute("UPDATE gateway_rollout_target SET status = 'trial' WHERE gateway_id = %s", (g,))
        self.assertEqual({x["reason_code"] for x in self.post("/preview").json()["excluded"]}, {"same_version", "busy"})
        self.clean()
        self.rid = self.create("0.4.3").json()["id"]
        self.code(self.post("/preview"), 409, "release_not_ready")
        self.rid = 2**40
        self.code(self.post("/preview"), 404, "not_found")

    def test_buffer_format_and_config(self):
        g = self.gw(ver="0.4.3")
        self.su.execute("UPDATE gateway_release SET buffer_writes = 2 WHERE id = %s", (self.ready("0.4.3"),))
        self.assertEqual(self.post("/preview", allow_downgrade=True).json()["excluded"][0]["reason_code"], "buffer_format")
        self.assertEqual(self.q("SELECT count(*) FROM gateway WHERE id = %s", g)[0], 1)

    def test_gate(self):
        for m, p in (("GET", ""), ("POST", "/preview"), ("POST", ""), ("GET", "/1")):
            for who in NOT_PLATFORM:
                self.assertEqual(self.req(who, m, URL + p, json={} if m == "POST" else None).status_code, 403, (who, m, p))
            with mock.patch.dict(os.environ, {"GATEWAY_OTA": "0"}):
                self.code(self.req("platform-admin", m, URL + p, json={} if m == "POST" else None), 404, "not_found")
        self.code(self.req("platform-admin", "GET", URL + "/999"), 404, "not_found")


if __name__ == "__main__":
    unittest.main()
