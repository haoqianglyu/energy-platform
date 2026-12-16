"""自动化 A 期 R4b：规则的发布、版本、回滚、停用 / 启用、运行记录（newco/api_admin_rule_versions.py）。夹具同 R4a。要 TEST_DB_DSN。"""
import json
import os
import unittest
from unittest import mock

from newco import api  # noqa: F401 —— 先加载 api，再取路由模块（它们互相引用）
from newco import api_admin_rule_versions as V
from newco import rule_core as C
from tests.test_admin_rules_db import DSN, READERS, WRITERS, RulesApiBase
from tests.test_rule_schema import low, rule

NAMES = C.Names({1: "出口总管压力变送器", 2: "1# 空压机"}, frozenset({"p_outlet"}))


class SummaryTest(unittest.TestCase):
    def test_summary(self):
        run = {"type": "state", "device": 2, "is": "running"}
        base = rule(low(), for_s=300)
        for want, new in (
            ("内容没有变化", rule(low(), for_s=300)),
            ("开始：出口压力低于 0.6 MPa → 出口压力低于 0.5 MPa；连续多久：5 分钟 → 10 分钟", rule(low(value=0.5), for_s=600)),
            ("恢复值：没填 → 0.62；恢复要持续：2 分钟 → 0 秒", rule(low(clear=0.62), for_s=300, clear_after_s=0)),
            ("条件：0 条 → 1 条；级别：严重 → 警告", rule(low(), [run], for_s=300, sev="warning")),
            ("告警标题：自动 → 压力低；改了通知", rule(low(), for_s=300, actions=[{"type": "alarm", "severity": "critical", "title": "压力低"}, {"type": "notify"}])),
        ):
            self.assertEqual(C.summary(base, new, NAMES), want)
        self.assertEqual(C.summary(None, base, NAMES), "第一版")
        two = [run, {"type": "state", "device": 2, "is": "stopped"}]
        self.assertEqual(C.summary(rule(conds=two), rule(conds=two, op="or"), NAMES), "改了条件")
        many = C.Names({i: f"设备{i}" for i in range(1, 9)})
        a, b = (rule({"type": "state_change", "targets": t, "to": "running"}) for t in ([1, 2, 3, 4], [1, 2, 3, 5]))
        self.assertEqual(C.summary(a, b, many), "改了开始的设备或时间")
        self.assertEqual((len(C.clip("x" * 2000, 1000)), C.clip("ab", 2)), (1000, "ab"))

    def test_quota(self):
        for raw, want in (("", 200), ("0", 200), ("x", 200), ("-3", 200), ("20", 20), ("900", 200)):
            with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": raw}):
                self.assertEqual(V.quota(), want, raw)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class VersionsApiTest(RulesApiBase):
    def post(self, rid, what, body=None, want=201, who="A", **kw):
        return self.req(who, "POST", f"/rules/{rid}/{what}", body, want, **kw).json()

    def make(self, name="zz 规则", **kw):
        rid = self.create(name, self.content(**kw), "A")["id"]
        self.post(rid, "publish", {"draft_rev": 1})
        return rid

    def edit(self, rid, rev, **kw):
        return self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev, "content": self.content(**kw)}, 200).json()["rev"]

    def alarm(self, rid, subject="zz-pt"):
        return self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) VALUES (%s, %s, %s, %s, 'critical', 'zz', now()) RETURNING id",
                      self.t1, self.s1, f"ur_{rid}", subject)[0]

    def last_audit(self):
        return self.q("SELECT action, detail FROM audit_log WHERE id > %s ORDER BY id DESC LIMIT 1", self.audit0)

    def test_permission_matrix(self):
        rid, draft = self.make(), self.create("zz 没发布")["id"]
        calls = {("POST", "/publish"): {"draft_rev": 99}, ("POST", "/rollback"): {"seq": 9, "confirm": "zz 规则"}, ("POST", "/disable"): {"reason": "zz"}, ("POST", "/enable"): None,
                 ("GET", "/versions"): None, ("GET", "/versions/{seq}"): None, ("GET", "/runs"): None}
        self.assertEqual({(m, r.path.split("{rid}", 1)[1]) for r in V.router.routes for m in r.methods}, set(calls))
        for (m, path), body in calls.items():
            p = f"/rules/{rid}" + path.replace("{seq}", "1")
            for who in READERS:
                with self.subTest(who=who, path=path):
                    self.req(who, m, p, body, 200 if m == "GET" else 403)
                    if m == "GET":
                        self.req(who, m, p.replace(str(rid), str(draft), 1), body, 404)   # 没发布过的：当作没有
            self.req("B", m, p, body, 404)
            self.req("ai-chat", m, p, body, 403)
            self.req("A", m, p, body, 404, sid=self.s2)
            self.req("platform", m, p, body, 404, sid=self.s2)
            if path != "/rollback":
                for who in WRITERS:
                    self.assertIn(self.req(who, m, p, body).status_code, (200, 409), (who, path))
        with mock.patch.dict(os.environ, {"AUTOMATION_RULES": "0"}):
            for (m, path), body in calls.items():
                self.assertEqual(self.req("platform", m, f"/rules/{rid}" + path.replace("{seq}", "1"), body, 404).json()["code"], "feature_disabled")

    def test_publish(self):
        rid = self.create("zz 规则", self.content(), "A")["id"]
        self.assertEqual(self.post(rid, "publish", {"draft_rev": 0}, 409)["code"], "draft_conflict")
        r = self.post(rid, "publish", {"draft_rev": 1, "note": " 试运行 "})
        self.assertEqual((r["seq"], r["summary"], r["issues"], r["rule"]["status"], r["rule"]["draft"]["content"], r["rule"]["draft"]["rev"], r["rule"]["content"]),
                         (1, "第一版", [], "enabled", None, 2, self.content()))
        self.assertEqual(self.post(rid, "publish", {"draft_rev": 2}, 409)["code"], "state_changed")   # 没有草稿
        rev = self.edit(rid, 2, value=0.5)
        self.assertEqual(self.post(rid, "publish", {"draft_rev": rev})["seq"], 2)
        act, d = self.last_audit()
        self.assertEqual((act, d["seq"]), ("automation.rule_publish", 2))
        self.assertIn("0.6 MPa → ", d["summary"])
        page = self.req("viewer", "GET", f"/rules/{rid}/versions", want=200).json()
        self.assertEqual([(v["seq"], v["current"], v["note"], v["created_by"]) for v in page["items"]], [(2, True, "", "zz A"), (1, False, "试运行", "zz A")])
        one = self.req("viewer", "GET", f"/rules/{rid}/versions/1", want=200).json()
        self.assertEqual((one["content"]["trigger"]["value"], "".join(p[0] for p in one["parts"])), (0.6, one["sentence"]))
        self.req("A", "GET", f"/rules/{rid}/versions/3", want=404)
        self.su.execute("SET CONSTRAINTS ALL IMMEDIATE")   # 「有版本却还是草稿」在提交时才查：走接口发布的能过

    def test_publish_refuses_bad_content(self):
        rid = self.create("zz 空的")["id"]
        bad = self.post(rid, "publish", {"draft_rev": 1}, 422)
        self.assertEqual((bad["code"], bad["detail"][0]["level"]), ("rule_invalid", "error"))
        other = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) SELECT tenant_id, id, 'zz-o', 'zz 别站的', 'sensor' FROM station WHERE id = %s RETURNING id", self.s2)[0]
        rid = self.create("zz 别站设备", self.content(targets=[other]))["id"]
        bad = self.post(rid, "publish", {"draft_rev": 1}, 422)
        self.assertIn(("device_gone", "trigger.targets"), [(i["code"], i["path"]) for i in bad["detail"]])
        self.assertNotIn("zz 别站的", json.dumps(bad, ensure_ascii=False))
        self.assertEqual(self.q("SELECT status, draft_rev, (SELECT count(*) FROM auto_rule_version WHERE rule_id = r.id) FROM auto_rule r WHERE id = %s", rid), ("draft", 1, 0))

    def test_rollback(self):
        rid = self.make()
        rev = self.edit(rid, 2, value=0.5)
        self.post(rid, "publish", {"draft_rev": rev})
        rev = self.edit(rid, rev + 1, value=0.4)   # 留一份没发布的草稿
        self.assertEqual(self.post(rid, "rollback", {"seq": 1, "confirm": "zz"}, 400)["code"], "confirm_required")
        self.assertEqual(self.post(rid, "rollback", {"seq": 2, "confirm": "zz 规则"}, 409)["code"], "state_changed")
        self.post(rid, "rollback", {"seq": 7, "confirm": "zz 规则"}, 404)
        r = self.post(rid, "rollback", {"seq": 1, "confirm": "zz 规则"})
        self.assertEqual((r["seq"], r["rule"]["content"]["trigger"]["value"], r["rule"]["draft"]["content"]["trigger"]["value"], r["rule"]["draft"]["rev"]), (3, 0.6, 0.4, rev))
        self.assertEqual(self.req("A", "GET", f"/rules/{rid}/versions", want=200).json()["items"][0]["rollback_of_seq"], 1)
        self.assertEqual(self.last_audit()[0], "automation.rule_rollback")
        self.post(rid, "disable", {"reason": "zz"}, 200)
        self.assertEqual(self.post(rid, "rollback", {"seq": 2, "confirm": "zz 规则"})["rule"]["status"], "disabled")   # 停用的回滚后仍停用
        self.su.execute("DELETE FROM point WHERE device_id = %s AND key = 'p_outlet'", (self.dev,))
        self.assertEqual(self.post(rid, "rollback", {"seq": 1, "confirm": "zz 规则"}, 422)["code"], "rule_invalid")    # 旧内容按现在的设备重新校验
        self.assertEqual(self.post(rid, "enable", want=422)["code"], "rule_invalid")
        self.assertEqual(self.q("SELECT count(*), max(seq) FROM auto_rule_version WHERE rule_id = %s", rid), (4, 4))

    def test_disable_and_enable(self):
        rid, other = self.make(), self.make("zz 另一条")
        mine, theirs = self.alarm(rid), self.alarm(other)
        vid = self.q("SELECT published_id FROM auto_rule WHERE id = %s", rid)[0]
        self.su.execute("INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, last_eval_at) VALUES (%s, 'zz-pt', %s, 'active', now())", (rid, vid))
        for bad in ({}, {"reason": " "}, {"reason": "x" * 201}, {"reason": "a\nb"}):
            self.post(rid, "disable", bad, 422)
        r = self.post(rid, "disable", {"reason": "空压机大修"}, 200)
        self.assertEqual((r["ended"], r["rule"]["status"], r["rule"]["disabled_reason"], r["rule"]["disabled_by"], r["rule"]["open_alarms"]), (1, "disabled", "空压机大修", "zz A", 0))
        self.assertEqual(self.q("SELECT (SELECT ended_at IS NULL FROM alarm WHERE id = %s), (SELECT ended_at IS NULL FROM alarm WHERE id = %s), "
                                "(SELECT count(*) FROM auto_rule_state WHERE rule_id = %s)", mine, theirs, rid), (False, True, 0))
        self.assertEqual(self.last_audit(), ("automation.rule_disable", {"name": "zz 规则", "reason": "空压机大修", "ended": 1}))
        run = self.req("viewer", "GET", f"/rules/{rid}/runs", want=200).json()["items"]
        self.assertEqual([(x["kind"], x["alarm_id"], x["detail"], x["device"], x["seq"]) for x in run], [("disabled", mine, {"reason": "空压机大修"}, "zz 压力变送器", 1)])
        self.assertEqual(self.post(rid, "disable", {"reason": "zz"}, 409)["code"], "state_changed")
        r = self.post(rid, "enable", want=200)
        self.assertEqual((r["status"], r["disabled_reason"], r["disabled_by"], r["disabled_at"]), ("enabled", None, None, None))
        self.assertEqual(self.post(rid, "enable", want=409)["code"], "state_changed")
        self.assertEqual(self.post(self.create("zz 草稿")["id"], "disable", {"reason": "zz"}, 409)["code"], "state_changed")

    def test_publish_enables_disabled_rule(self):
        rid = self.make()
        self.post(rid, "disable", {"reason": "zz"}, 200)
        rev = self.edit(rid, 2, value=0.5)
        self.assertEqual(self.post(rid, "publish", {"draft_rev": rev})["rule"]["status"], "enabled")
        self.assertEqual(self.last_audit()[1]["from_status"], "disabled")

    def test_limit(self):
        with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": "2"}):
            a, _ = self.make("zz 1"), self.make("zz 2")
            third = self.create("zz 3", self.content())["id"]
            self.assertEqual(self.post(third, "publish", {"draft_rev": 1}, 409)["code"], "rule_limit")
            self.post(a, "publish", {"draft_rev": self.edit(a, 2, value=0.5)})        # 已启用的再发布不占新名额
            self.post(a, "disable", {"reason": "zz"}, 200)
            self.post(third, "publish", {"draft_rev": 1})
            self.assertEqual(self.post(a, "enable", want=409)["code"], "rule_limit")

    def test_runs_paging(self):
        rid = self.make()
        vid = self.q("SELECT published_id FROM auto_rule WHERE id = %s", rid)[0]
        for i, kind in enumerate(("fired", "cleared", "fired")):
            self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind, at) VALUES (%s, %s, %s, 'gone', %s, now() - %s * interval '1 hour')", (rid, vid, self.s1, kind, i))
        one = self.req("viewer", "GET", f"/rules/{rid}/runs?page_size=2", want=200).json()
        two = self.req("viewer", "GET", f"/rules/{rid}/runs", params={"page_size": 2, "cursor": one["next_cursor"]}, want=200).json()
        self.assertEqual(([x["kind"] for x in one["items"] + two["items"]], two["next_cursor"], one["items"][0]["device"]), (["fired", "cleared", "fired"], None, None))
        self.assertEqual(len(self.req("viewer", "GET", f"/rules/{rid}/runs?kind=cleared", want=200).json()["items"]), 1)
        self.req("viewer", "GET", f"/rules/{rid}/runs?kind=x", want=422)
        self.req("viewer", "GET", f"/rules/{rid}/runs?cursor=zz", want=400)


if __name__ == "__main__":
    unittest.main()
