"""网关远程升级 P5：开始、放行、暂停、继续、取消、重试、已看，单台网关的升级情况。库用例要 TEST_DB_DSN，没设时跳过。"""
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api_ota_db import KEY, NOT_PLATFORM  # noqa: E402
from test_api_rollout_db import URL, RolloutBase  # noqa: E402

from newco import otad  # noqa: E402

VER = {"confirm": "0.4.2"}


class ActionDbTest(RolloutBase):
    def setUp(self):
        super().setUp()
        self.su.execute("INSERT INTO configd_heartbeat (id, beat_at, pushing) VALUES (1, now(), false) ON CONFLICT (id) DO UPDATE SET beat_at = now(), pushing = false")

    def act(self, what, body, who="platform-admin"):
        return self.req(who, "POST", f"{URL}/{self.ro}/{what}", json=body)

    def ok(self, what, body):
        r = self.act(what, body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def make(self, n=3, **kw):
        for _ in range(n):
            self.gw()
        r = self.post(window_start="00:00", window_end="23:59", **kw)
        self.assertEqual(r.status_code, 201, r.text)
        self.ro, self.order = r.json()["id"], [t["gateway_id"] for t in r.json()["targets"]]

    def settle(self, gw, status="confirmed", hours=25, **kw):
        """当作 configd 已经判出结果。"""
        kw = {"status": status, "reason": "", **kw}
        self.su.execute(f"UPDATE gateway_rollout_target SET {', '.join(f'{k} = %s' for k in kw)}, finished_at = now() - make_interval(hours => %s) "
                        "WHERE rollout_id = %s AND gateway_id = %s", (*kw.values(), hours, self.ro, gw))
        self.su.execute("UPDATE gateway_rollout SET stage_done_at = now() - make_interval(hours => %s) WHERE id = %s", (hours, self.ro))

    def statuses(self):
        return [r[0] for r in self.su.execute("SELECT status FROM gateway_rollout_target WHERE rollout_id = %s ORDER BY ord", (self.ro,)).fetchall()]

    def audit(self, action):
        return self.q("SELECT detail, station_id, target_id FROM audit_log WHERE action = %s ORDER BY id DESC LIMIT 1", action)

    def engine(self):
        """真的 configd 引擎走一轮，返回每台网关保留消息里的东西。"""
        import psycopg
        sent = {}
        with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as c:
            c.execute("SET ROLE newco_configd")
            otad.OtaEngine(c, lambda topic, msg, retain: sent.setdefault(topic.split("/")[3], []).append(msg) or True, KEY, on=lambda: True).tick()
        return sent

    def test_start(self):
        self.make()
        self.code(self.act("start", {"confirm": "0.4.1"}), 400, "confirm_required")
        self.assertEqual(self.engine(), {})                                     # 草稿不发
        d = self.ok("start", VER)
        self.assertEqual((d["status"], d["stage"], self.statuses()), ("running", 1, ["queued", "pending", "pending"]))
        self.assertEqual(self.audit("ota.rollout_start")[0]["first"], self.order[0])
        self.assertEqual(list(self.engine()), [self.order[0]])
        self.code(self.act("start", VER), 409, "state_changed")

    def test_start_refused(self):
        self.make()
        self.su.execute("UPDATE configd_heartbeat SET beat_at = now() - interval '10 minutes'")
        self.code(self.act("start", VER), 503, "configd_unavailable")
        self.su.execute("UPDATE configd_heartbeat SET beat_at = now()")
        self.su.execute("UPDATE gateway_config_state SET sw_version = '0.4.2' WHERE gateway_id = %s", (self.order[0],))
        self.code(self.act("start", VER), 409, "not_ready")
        self.assertEqual(self.q("SELECT status, stage FROM gateway_rollout WHERE id = %s", self.ro), ("draft", 0))
        first = self.ro
        self.su.execute("UPDATE gateway_config_state SET sw_version = '0.4.1' WHERE gateway_id = %s", (self.order[0],))
        self.make(0)
        self.ok("start", VER)
        self.ro = first
        self.code(self.act("start", VER), 409, "rollout_active")                # 两个草稿只能有一个在跑
        self.su.execute("UPDATE gateway_release SET status = 'yanked'")
        self.su.execute("UPDATE gateway_rollout SET status = 'cancelled' WHERE id <> %s", (first,))
        self.code(self.act("start", VER), 409, "release_not_ready")

    def test_advance(self):
        self.make()
        self.ok("start", VER)
        self.code(self.act("advance", {**VER, "stage": 2}), 409, "not_ready")
        self.settle(self.order[0], hours=23)
        self.assertIn("观察期", self.act("advance", {**VER, "stage": 2}).json()["detail"][0])
        self.settle(self.order[0])
        for st in (3, 4):
            self.code(self.act("advance", {**VER, "stage": st}), 409, "state_changed")
        self.code(self.act("advance", {"confirm": "x", "stage": 2}), 400, "confirm_required")
        d = self.ok("advance", {**VER, "stage": 2})
        self.assertEqual((d["stage"], self.statuses(), d["can_advance"]), (2, ["confirmed", "queued", "pending"], False))
        self.code(self.act("advance", {**VER, "stage": 2}), 409, "state_changed")       # 连点两次只放一批
        self.settle(self.order[1], hours=3)
        self.su.execute("UPDATE gateway SET caps = '{}' WHERE id = %s", (self.order[2],))   # 建任务以后关掉了远程升级
        self.ok("advance", {**VER, "stage": 3})
        self.assertEqual(self.statuses(), ["confirmed", "confirmed", "skipped"])
        self.engine()
        self.assertEqual(self.q("SELECT status FROM gateway_rollout WHERE id = %s", self.ro)[0], "done")

    def test_review(self):
        self.make()
        self.ok("start", VER)
        self.settle(self.order[0], needs_review=True)
        self.assertIn("数据变差", self.act("advance", {**VER, "stage": 2}).json()["detail"][0])
        path = f"targets/{self.order[0]}/reviewed"
        self.assertFalse(self.ok(path, {"note": "现场在换表"})["needs_review"])
        a = self.audit("ota.target_reviewed")
        self.assertEqual((a[0]["note"], a[2]), ("现场在换表", self.order[0]))
        self.assertIsNotNone(a[1])
        self.code(self.act(path, {}), 409, "state_changed")
        self.ok("advance", {**VER, "stage": 2})

    def test_pause_resume(self):
        self.make()
        self.ok("start", VER)
        self.assertEqual(self.ok("pause", {"reason": "现场检修"})["pause_reason"], "管理员暂停：现场检修")
        self.code(self.act("pause", {"reason": "x"}), 409, "state_changed")
        self.assertEqual(self.engine(), {})
        self.settle(self.order[0], "failed", hours=0)
        self.code(self.act("resume", {"confirm": "x"}), 400, "confirm_required")
        d = self.ok("resume", VER)
        self.assertEqual((d["status"], d["pause_reason"]), ("running", ""))
        self.assertEqual(self.audit("ota.rollout_resume")[0]["failed"], 1)
        self.engine()
        self.assertEqual(self.q("SELECT status FROM gateway_rollout WHERE id = %s", self.ro)[0], "running")     # 看过的失败不再让它停
        self.code(self.act("advance", {**VER, "stage": 2}), 409, "not_ready")                                   # 但下一批还是不放
        self.ok("pause", {"reason": "x"})
        self.su.execute("UPDATE gateway_release SET status = 'yanked'")
        self.code(self.act("resume", VER), 409, "release_not_ready")

    def test_retry(self):
        self.make()
        self.ok("start", VER)
        first = self.order[0]
        old = self.engine()[first][-1]
        path = f"targets/{first}/retry"
        self.code(self.act(path, {"confirm": first}), 409, "state_changed")     # 还在等回音
        self.settle(first, "timeout", hours=0)
        self.code(self.act(path, {"confirm": self.order[1]}), 400, "confirm_required")
        self.code(self.act(f"targets/{self.order[1]}/retry", {"confirm": self.order[1]}), 409, "state_changed")     # 还没轮到
        self.code(self.act("targets/gw-none/retry", {"confirm": "gw-none"}), 404, "not_found")
        self.ok("pause", {"reason": "x"})
        t = self.ok(path, {"confirm": first})
        self.assertEqual((t["status"], t["reason"], t["finished_at"]), ("queued", "", None))
        self.assertEqual(self.engine(), {first: [""]})                          # 暂停着：只把旧指令撤掉
        self.ok("resume", VER)
        new = self.engine()[first]
        self.assertEqual(len(new), 1)
        self.assertNotIn(new[0], ("", old))
        self.assertEqual(self.audit("ota.target_retry")[0]["was"], "timeout")
        self.settle(first, "failed", hours=0)
        self.su.execute("UPDATE gateway_config_state SET sw_version = '0.4.2' WHERE gateway_id = %s", (first,))
        self.code(self.act(path, {"confirm": first}), 409, "state_changed")
        self.settle(first)
        self.code(self.act(path, {"confirm": first}), 409, "state_changed")     # 成功的不用重试

    def test_cancel(self):
        self.make()
        self.ok("start", VER)
        self.engine()
        self.code(self.act("cancel", {"confirm": "x", "reason": "y"}), 400, "confirm_required")
        self.assertEqual(self.ok("cancel", {**VER, "reason": "换版本"})["status"], "cancelled")
        self.assertIn('abort', self.engine()[self.order[0]][-1])
        self.assertEqual(self.statuses(), ["cancelled"] * 3)
        for what, body in (("cancel", {**VER, "reason": "y"}), ("resume", VER), (f"targets/{self.order[0]}/retry", {"confirm": self.order[0]})):
            self.code(self.act(what, body), 409, "state_changed")
        self.make(0)                                                            # 取消了就能建新的
        self.ok("start", VER)

    def test_one_gateway(self):
        self.make(1)
        get = lambda g, who="platform-admin": self.req(who, "GET", f"/api/admin/gateways/{g}/ota")  # noqa: E731
        d = get(self.order[0]).json()
        self.assertEqual((d["sw_version"], d["arch"], d["caps_ok"], d["ota"], d["history"]), ("0.4.1", "aarch64", True, {"floor": "0.4.0"}, []))
        self.ok("start", VER)
        self.settle(self.order[0])
        h = get(self.order[0]).json()["history"]
        self.assertEqual([(x["rollout_id"], x["from_version"], x["to_version"], x["status"]) for x in h], [(self.ro, "0.4.1", "0.4.2", "confirmed")])
        self.code(get("gw-none"), 404, "not_found")
        self.assertEqual(get(self.order[0], "agent_demo").status_code, 403)

    def test_gate(self):
        self.make(1)
        g = self.order[0]
        for what in ("start", "advance", "pause", "resume", "cancel", f"targets/{g}/retry", f"targets/{g}/reviewed"):
            for who in NOT_PLATFORM:
                self.assertEqual(self.act(what, {}, who).status_code, 403, (what, who))
            with mock.patch.dict(os.environ, {"GATEWAY_OTA": "0"}):
                self.code(self.act(what, {}), 404, "not_found")
        self.assertEqual(self.statuses(), ["pending"])
        self.ro = 999999
        self.code(self.act("start", VER), 404, "not_found")
