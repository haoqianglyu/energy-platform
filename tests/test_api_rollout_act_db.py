"""网关远程升级 P5：开始、放行、暂停、继续、取消、重试、已看，单台网关的升级情况。库用例要 TEST_DB_DSN，没设时跳过。"""
import datetime as dt
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api_ota_db import KEY, NOT_PLATFORM  # noqa: E402
from test_api_rollout_db import URL, RolloutBase  # noqa: E402

from newco import api_admin_rollout, otad  # noqa: E402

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

    def engine(self, up=True):
        """真的 configd 引擎走一轮，返回发给每台网关的东西。up=False：broker 断着。"""
        import psycopg
        sent = {}
        with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as c:
            c.execute("SET ROLE newco_configd")
            otad.OtaEngine(c, lambda topic, msg, retain: sent.setdefault(topic.split("/")[3], []).extend([msg] * up) or up, KEY, on=lambda: True).tick()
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
        self.assertEqual(self.engine(), {})                                     # 暂停着不发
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

    def test_retry_keeps_abort(self):
        """叫停还没送到（网关离线）就点重试、再取消：叫停要一直在，不能让网关回来后自己切换。"""
        self.make()
        self.ok("start", VER)
        first = self.order[0]
        self.engine()
        self.su.execute("UPDATE gateway_config_state SET online = false WHERE gateway_id = %s", (first,))
        self.su.execute("UPDATE gateway_rollout_target SET status = 'accepted', accepted_at = now() - interval '27 hours' WHERE gateway_id = %s", (first,))
        self.assertEqual(self.engine(up=False), {first: []})                    # 判了超时，叫停没发出去（broker 断着）
        self.assertEqual(self.statuses()[0], "timeout")
        self.ok(f"targets/{first}/retry", {"confirm": first})
        self.assertIn("abort", self.engine()[first][-1])                        # 重试排着队，叫停照样补上
        self.assertEqual(self.engine(), {})                                     # 之后不撤
        self.ok("cancel", {**VER, "reason": "不升了"})
        self.assertIn("abort", self.engine()[first][-1])
        self.assertEqual(self.statuses()[0], "cancelled")

    def test_retry_offline_still_skipped(self):
        """带着叫停重试的，网关一直不上线：叫停每小时查一次，不能耽误 24 小时跳过，不然任务收不了尾。"""
        import psycopg
        self.make(1)
        self.ok("start", VER)
        gw, now = self.order[0], [dt.datetime.now(dt.timezone.utc)]
        with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as c:
            c.execute("SET ROLE newco_configd")
            e = otad.OtaEngine(c, lambda *a: True, KEY, now=lambda: now[0], on=lambda: True)     # 一个引擎走到底：新建的会重置排队时间
            e.tick()
            self.su.execute("UPDATE gateway_config_state SET online = false WHERE gateway_id = %s", (gw,))
            self.su.execute("UPDATE gateway_rollout_target SET status = 'accepted', accepted_at = now() - interval '27 hours', next_retry_at = NULL "
                            "WHERE gateway_id = %s", (gw,))
            e.tick()
            e.tick()
            self.assertEqual(self.statuses(), ["timeout"])
            self.ok(f"targets/{gw}/retry", {"confirm": gw})
            self.ok("resume", VER)
            for _ in range(4 * 24 * 3):                 # 三天，15 分钟一轮
                now[0] += dt.timedelta(minutes=15)
                e.tick()
        self.assertEqual(self.statuses(), ["skipped"])
        self.assertEqual(self.q("SELECT status FROM gateway_rollout WHERE id = %s", self.ro)[0], "done")

    def test_retry_while_maybe_in_trial(self):
        self.make()
        self.ok("start", VER)
        first = self.order[0]
        self.su.execute("UPDATE gateway_config_state SET online = false WHERE gateway_id = %s", (first,))
        self.settle(first, "timeout", hours=0, switched_at="2026-12-16T00:00:00Z")
        path = f"targets/{first}/retry"
        self.code(self.act(path, {"confirm": first}), 409, "state_changed")
        self.su.execute("UPDATE gateway_rollout_target SET report = '{\"result\": \"rolled_back\"}' WHERE gateway_id = %s", (first,))
        self.ok(path, {"confirm": first})

    def test_retry_wait_ends_when_back_on_another_version(self):
        """切换过没报结果的：上线报出别的版本 = 现场重装过，不用再等；不在线、或还在跑新版本，接着等。"""
        self.make()
        self.ok("start", VER)
        first = self.order[0]
        path, was = f"targets/{first}/retry", self.q("SELECT sw_version FROM gateway_config_state WHERE gateway_id = %s", first)[0]
        self.settle(first, "timeout", hours=0, switched_at="2026-12-16T00:00:00Z")

        def wait(online, ver):
            self.su.execute("UPDATE gateway_config_state SET online = %s, sw_version = %s WHERE gateway_id = %s", (online, ver, first))
            return self.req("platform-admin", "GET", f"{URL}/{self.ro}").json()["targets"][0]["retry_wait"]
        for online, ver in ((False, was), (True, "0.4.2"), (True, None)):
            self.assertIs(wait(online, ver), True, (online, ver))
            self.code(self.act(path, {"confirm": first}), 409, "state_changed")
        self.assertIs(wait(True, was), False)
        self.assertIs(self.ok(path, {"confirm": first})["retry_wait"], False)
        self.assertIn("install", self.engine()[first][-1])

    def test_already_there_when_its_turn(self):
        self.make()
        self.ok("start", VER)
        self.su.execute("UPDATE gateway_config_state SET sw_version = '0.4.2' WHERE gateway_id = %s", (self.order[0],))      # 排队时有人去现场装了
        self.assertEqual(self.engine(), {})
        self.assertEqual(self.statuses()[0], "skipped")

    def test_retry_earlier_stage_before_done(self):
        """前面批次重试的没走完，任务不能收尾，不然那台永远卡在排队。"""
        self.make()
        self.ok("start", VER)
        self.settle(self.order[0])
        self.ok("advance", {**VER, "stage": 2})
        self.settle(self.order[1], "skipped", hours=3)
        self.ok("advance", {**VER, "stage": 3})
        self.su.execute("UPDATE gateway_config_state SET online = false WHERE gateway_id = %s", (self.order[1],))
        self.ok(f"targets/{self.order[1]}/retry", {"confirm": self.order[1]})
        self.settle(self.order[2])
        self.engine()
        self.assertEqual((self.statuses(), self.q("SELECT status FROM gateway_rollout WHERE id = %s", self.ro)[0]), (["confirmed", "queued", "confirmed"], "running"))
        self.settle(self.order[1], "skipped")
        self.engine()
        self.assertEqual(self.q("SELECT status FROM gateway_rollout WHERE id = %s", self.ro)[0], "done")

    def test_no_deadlock_with_engine(self):
        """接口锁任务再改目标，configd 改目标时外键要看一眼任务行：两边不能互相等。"""
        import psycopg
        self.make()
        self.ok("start", VER)
        self.settle(self.order[0], "failed", hours=0)
        with psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as a, psycopg.connect(os.environ["TEST_DB_DSN"], autocommit=True) as b, a.transaction():
            api_admin_rollout._locked(a, self.ro)
            b.execute("SET lock_timeout = '2s'")
            with b.transaction():
                for n in (1, 2):                                                # 同一事务里第二次改同一行，才会重查外键
                    b.execute("UPDATE gateway_rollout_target SET attempts = %s WHERE gateway_id = %s", (n, self.order[0]))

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
