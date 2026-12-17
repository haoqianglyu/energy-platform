"""自动化 A 期 R4b：规则的发布、版本、回滚、停用 / 启用、运行记录（newco/api_admin_rule_versions.py）。夹具同 R4a。要 TEST_DB_DSN。"""
import json
import os
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401 —— 先加载 api，再取路由模块（它们互相引用）
from newco import api_admin_rule_versions as V
from newco.api_admin import PLATFORM_ACTOR_LABEL
from newco import rule_core as C
from newco import rule_schema as S
from tests.test_admin_rules_db import DSN, READERS, WRITERS, ConcurrentBase, RulesApiBase, seen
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
            ("新增条件：1# 空压机正在运行；级别：严重 → 警告", rule(low(), [run], for_s=300, sev="warning")),
            ("告警标题：自动 → 压力低；通知：有改动", rule(low(), for_s=300, actions=[{"type": "alarm", "severity": "critical", "title": "压力低"}, {"type": "notify"}])),
        ):
            self.assertEqual(C.summary(base, new, NAMES), want)
        self.assertEqual(C.summary(None, base, NAMES), "第一版")
        self.assertEqual(C.summary(rule(low(clear=1234567)), rule(low(clear=1234568)), NAMES), "恢复值：1234567 → 1234568")   # 大数不写成 1.23457e+06
        two = [run, {"type": "state", "device": 2, "is": "stopped"}]
        self.assertEqual(C.summary(rule(conds=two), rule(conds=two, op="or"), NAMES), "几个条件：全部满足 → 满足一条就行")
        many = C.Names({i: f"设备{i}" for i in range(1, 9)})
        a, b = (rule({"type": "state_change", "targets": t, "to": "running"}) for t in ([1, 2, 3, 4], [1, 2, 3, 5]))
        self.assertEqual(C.summary(a, b, many), "开始：改了设备或时间")
        self.assertEqual((len(C.clip("x" * 2000, 1000)), C.clip("ab", 2)), (1000, "ab"))

    def test_changes(self):
        """逐条列出来，给搭建页和发布确认看。"""
        run, stop = ({"type": "state", "device": 2, "is": x} for x in ("running", "stopped"))
        day = {"type": "period", "days": "workday", "during": ["08:00", "20:00"]}
        cold = {"type": "compare", "device": 1, "key": "p_outlet", "op": "<", "value": 0.65, "agg": "avg", "window_s": 300}
        one = {"op": "or", "items": [run, cold]}
        says = "出口压力 5 分钟平均值低于 0.65 MPa，或者1# 空压机正在运行"
        for want, a, b in (
            ([("新增条件", "", says), ("新增条件", "", "工作日 08:00 到 20:00")], rule(low()), rule(low(), [day, one])),
            ([("去掉条件", says, "")], rule(low(), [day, one]), rule(low(), [day])),
            ([("去掉条件", "1# 空压机正在运行", ""), ("新增条件", "", "1# 空压机停着")], rule(low(), [day, run]), rule(low(), [day, stop])),
            ([("新增条件", "", "1# 空压机停着"), ("几个条件", "全部满足", "满足一条就行")], rule(low(), [run]), rule(low(), [run, stop], op="or")),
            ([("去掉条件", "1# 空压机正在运行", "")], rule(low(), [run, run, stop]), rule(low(), [stop, run])),
            ([("恢复值", "0.62", "没填")], rule(low(clear=0.62)), rule(low())),
            ([], rule(low(), [day, run]), rule(low(), [run, day])),
        ):
            with self.subTest(want=want):
                self.assertEqual(C.changes(a, b, NAMES), want)
        t = {"type": "schedule", "days": "workday", "at": "08:00"}   # 开始也是时间：照样分得开
        self.assertEqual(C.changes(rule(t), rule(t, [day, run]), NAMES), [("新增条件", "", "工作日 08:00 到 20:00"), ("新增条件", "", "1# 空压机正在运行")])

    def test_changes_contract(self):
        """前端模拟接口（web/src/api/mockRules.js 的 diff）拿同一份对：两边列出来的一样。意思一样的反过来比也是没改。"""
        names = C.Names({1: "出口总管压力变送器", 2: "储气罐压力变送器", 3: "1# 空压机", 4: "1# 空压机电表"}, frozenset({"p_outlet", "p_tank"}))
        for x in json.loads((Path(__file__).parent / "fixtures/rule_changes_cases.json").read_text(encoding="utf-8")):
            with self.subTest(x["what"]):
                self.assertEqual(S.check_shape(x["old"]) + S.check_shape(x["new"]), [])
                self.assertEqual([list(i) for i in C.changes(x["old"], x["new"], names)], x["want"])
                self.assertEqual(bool(C.changes(x["new"], x["old"], names)), bool(x["want"]))

    def test_same_meaning_is_no_change(self):
        """写不写都一样的内容不报改动；意思真变了的要报。"""
        run, stop = ({"type": "state", "device": 2, "is": x} for x in ("running", "stopped"))
        t = {"type": "schedule", "at": "08:00"}
        day = {"type": "period", "during": ["08:00", "20:00"]}
        sc = {"type": "state_change", "to": "running"}
        gap = {"type": "data_gap", "targets": [1], "gap_s": 600}
        cmp_ = {"type": "compare", "device": 1, "key": "p_outlet", "op": "<", "value": 0.6}
        same = (
            (rule(low()), rule({**low(), "agg": "last", "window_s": None, "clear": None})),
            (rule(t), rule({**t, "days": "all", "calendar": False, "during": None})),
            (rule({**t, "days": "workday"}), rule({**t, "days": "workday", "calendar": True})),
            (rule({**t, "days": [2, 1]}), rule({**t, "days": [1, 2], "calendar": False})),
            (rule(t), rule({**t, "days": [1, 2, 3, 4, 5, 6, 7]})),
            (rule({**sc, "targets": [1, 2]}), rule({**sc, "targets": [2, 1]})),
            (rule(gap), rule({**gap, "keys": None})),
            (rule(conds=[cmp_, day]), rule(conds=[{**cmp_, "agg": "last"}, {**day, "days": "all"}])),
            (rule(conds=[run]), rule(conds=[run], op="or")),
            (rule(conds=[run, stop]), rule(conds=[run, {"op": "or", "items": [stop]}])),
            (rule(conds=[run, stop]), rule(conds=[stop, run])),
            (rule(conds=[run, stop, cmp_]), rule(conds=[run, {"op": "and", "items": [stop, cmp_]}])),
            (rule(conds=[run, stop, cmp_], op="or"), rule(conds=[{"op": "or", "items": [cmp_, run]}, stop], op="or")),
            (rule(conds=[run, stop], op="or"), rule(conds=[{"op": "or", "items": [stop, run]}])),
            (rule(conds=[{"type": "fresh", "devices": [1, 2]}]), rule(conds=[{"type": "fresh", "devices": [2, 1], "within_s": 180}])),
            ({**rule(), "conditions": None}, {**rule(), "conditions": {"op": "or", "items": []}}),
            (rule(actions=[{"type": "alarm", "severity": "info"}]), rule(actions=[{"type": "alarm", "severity": "info", "title": None}])),
            (rule(actions=[{"type": "alarm", "severity": "info"}, {"type": "notify"}]), rule(actions=[{"type": "alarm", "severity": "info"}, {"type": "notify", "channel_ids": []}])),
            ({**rule(), "hold": {"for_s": 0}}, {**rule(), "hold": {"for_s": 0, "clear_after_s": 120}}),
        )
        for a, b in same:
            with self.subTest(b=b):
                self.assertEqual((C.summary(a, b, NAMES), C.summary(b, a, NAMES)), ("内容没有变化",) * 2)
        for a, b in (
            (rule(low()), rule({**low(), "agg": "avg", "window_s": 600})),
            (rule({**t, "days": "workday"}), rule({**t, "days": "workday", "calendar": False})),
            (rule(conds=[run, stop]), rule(conds=[stop, {"op": "or", "items": [run, cmp_]}])),
            (rule(conds=[run, stop]), rule(conds=[run, stop], op="or")),
            (rule(conds=[run, stop, cmp_]), rule(conds=[run, {"op": "or", "items": [stop, cmp_]}])),
            (rule(conds=[run, stop, cmp_], op="or"), rule(conds=[run, {"op": "and", "items": [stop, cmp_]}], op="or")),
            (rule(conds=[run, stop]), rule(conds=[{"op": "or", "items": [stop, run]}])),
            (rule(conds=[{"type": "fresh", "devices": [1]}]), rule(conds=[{"type": "fresh", "devices": [1], "within_s": 60}])),
            (rule(low()), rule(low(value=0))),
        ):
            with self.subTest(b=b):
                self.assertNotEqual(C.summary(a, b, NAMES), "内容没有变化")

    def test_quota(self):
        for raw, want in (("0", 200), (" 20 ", 20), ("900", 200)):
            with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": raw}), self.assertNoLogs("automation"):
                self.assertEqual(V.quota(), want, raw)
        for raw in ("", "x", "-3", "2O"):   # 写错了要看得见
            with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": raw}), self.assertLogs("automation", "WARNING"):
                self.assertEqual(V.quota(), 200, raw)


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

    def test_draft_says_what_changed(self):
        """草稿带「和现行版本比改了什么」；没填完、没有草稿、从没发布过的不比；现行版本换了就跟新的比。"""
        rid = self.make()
        get = lambda i=rid: self.req("A", "GET", f"/rules/{i}", want=200).json()["draft"]  # noqa: E731
        self.assertEqual((get()["content"], get()["changes"]), (None, None))
        rev = self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": get()["rev"], "content": self.content(value=0.5)}, 200).json()
        self.assertEqual([c[0] for c in rev["changes"]], ["开始"])
        self.assertTrue(rev["changes"][0][2].endswith("低于 0.5 MPa"))
        self.assertEqual(get()["changes"], rev["changes"])
        self.assertEqual(self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev["rev"], "content": self.content()}, 200).json()["changes"], [])
        self.assertIsNone(self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev["rev"] + 1, "content": {"schema": S.SCHEMA}}, 200).json()["changes"])
        self.assertIsNone(get(self.create("zz 没发布过", self.content())["id"])["changes"])

    def test_permission_matrix(self):
        rid, draft = self.make(), self.create("zz 没发布")["id"]
        calls = {("POST", "/publish"): {"draft_rev": 99}, ("POST", "/rollback"): {"seq": 9}, ("POST", "/disable"): {"reason": "zz"}, ("POST", "/enable"): None,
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
            if path != "/rollback":   # 回滚要两个版本：见 test_rollback_by_each_writer
                for who in WRITERS:
                    self.assertIn(self.req(who, m, p, body).status_code, (200, 409), (who, path))
        with mock.patch.dict(os.environ, {"AUTOMATION_RULES": "0"}):
            for (m, path), body in calls.items():
                self.assertEqual(self.req("platform", m, f"/rules/{rid}" + path.replace("{seq}", "1"), body, 404).json()["code"], "feature_disabled")

    def test_publish(self):
        rid = self.create("zz 规则", self.content(), "A")["id"]
        self.assertEqual(self.post(rid, "publish", {"draft_rev": 0}, 409)["code"], "draft_conflict")
        r = self.post(rid, "publish", {"draft_rev": 1, "note": " 试运行 "})
        self.assertIsNone(r["rule"]["draft"]["changes"])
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

    def test_readers_see_masked_names(self):
        """客户侧看平台账号发布的版本：显示「刻度云平台运维」；运行记录的设备名只认本站的同编码设备。"""
        rid = self.make()
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)}, who="platform")
        for who, want in [*((w, PLATFORM_ACTOR_LABEL) for w in ("tenant", "manager", "operator", "viewer")), ("A", "zz platform"), ("platform", "zz platform")]:
            with self.subTest(who=who):
                self.assertEqual([v["created_by"] for v in self.req(who, "GET", f"/rules/{rid}/versions", want=200).json()["items"]], [want, "zz A"])
                self.assertEqual(self.req(who, "GET", f"/rules/{rid}/versions/2", want=200).json()["created_by"], want)
        self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-pt', 'zz 别站的设备', 'sensor')", (self.t2, self.s2))
        self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind) SELECT id, published_id, station_id, 'zz-pt', 'fired' FROM auto_rule WHERE id = %s", (rid,))
        self.assertEqual([x["device"] for x in self.req("viewer", "GET", f"/rules/{rid}/runs", want=200).json()["items"]], ["zz 压力变送器"])

    def test_publish_returns_warnings(self):
        self.su.execute("DELETE FROM cn_calendar")
        c = {**self.content(), "conditions": {"op": "and", "items": [{"type": "period", "during": ["08:00", "20:00"], "days": "workday"}]}}
        rid = self.create("zz 工作日", c)["id"]
        self.assertIn(("warn", "no_calendar"), [(i["level"], i["code"]) for i in self.post(rid, "publish", {"draft_rev": 1})["issues"]])

    def test_publish_very_long_sentence(self):
        """50 台设备、长名字、9 条「数据新鲜」：一句人话超过 4000 字，截断后照常发布。"""
        ids = [self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, %s, 'sensor') RETURNING id", self.t1, self.s1, f"zz-l{i}", f"{i:02d}" + "长" * 58)[0]
               for i in range(50)]
        for i in ids:
            self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_outlet', 'MPa')", (self.t1, i))
        c = {**self.content(), "conditions": {"op": "and", "items": [{"type": "fresh", "devices": ids, "within_s": 200 + n} for n in range(9)]}}
        rid = self.create("zz 很长", c)["id"]
        self.post(rid, "publish", {"draft_rev": 1})
        self.assertEqual(self.q("SELECT char_length(sentence), right(sentence, 1) FROM auto_rule_version WHERE rule_id = %s", rid), (4000, "…"))

    def test_draft_base_after_rollback(self):
        """草稿从第 2 版改出来，回滚出第 3 版以后接着存：来源仍是第 2 版；发布后来源清空。"""
        rid = self.make()
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        rev = self.edit(rid, 4, value=0.4)
        r = self.post(rid, "rollback", {"seq": 1})
        self.assertIn("0.5 MPa → ", r["summary"])
        self.assertEqual(self.req("A", "GET", f"/rules/{rid}/versions", want=200).json()["items"][0]["note"], "退回到第 1 版")
        self.assertEqual(self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev, "content": self.content(value=0.45)}, 200).json()["base_seq"], 2)
        self.post(rid, "publish", {"draft_rev": rev + 1})
        self.assertEqual(self.q("SELECT draft_base_id, draft_by, draft_at FROM auto_rule WHERE id = %s", rid), (None, None, None))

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
        self.assertEqual(self.post(rid, "rollback", {"seq": 2}, 409)["code"], "state_changed")
        self.post(rid, "rollback", {"seq": 7}, 404)
        r = self.post(rid, "rollback", {"seq": 1})
        self.assertEqual((r["seq"], r["rule"]["content"]["trigger"]["value"], r["rule"]["draft"]["content"]["trigger"]["value"], r["rule"]["draft"]["rev"]), (3, 0.6, 0.4, rev))
        self.assertEqual(self.req("A", "GET", f"/rules/{rid}/versions", want=200).json()["items"][0]["rollback_of_seq"], 1)
        self.assertEqual(self.last_audit()[0], "automation.rule_rollback")
        self.post(rid, "disable", {"reason": "zz"}, 200)
        self.assertEqual(self.post(rid, "rollback", {"seq": 2})["rule"]["status"], "disabled")   # 停用的回滚后仍停用
        self.su.execute("DELETE FROM point WHERE device_id = %s AND key = 'p_outlet'", (self.dev,))
        self.assertEqual(self.post(rid, "rollback", {"seq": 1}, 422)["code"], "rule_invalid")    # 旧内容按现在的设备重新校验
        self.assertEqual(self.post(rid, "enable", want=422)["code"], "rule_invalid")
        self.assertEqual(self.q("SELECT count(*), max(seq) FROM auto_rule_version WHERE rule_id = %s", rid), (4, 4))

    def test_rollback_by_each_writer(self):
        rid = self.make()
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        body, n = {"seq": 1}, 2
        for who in (*READERS, "ai-chat"):
            self.post(rid, "rollback", body, 403, who)
        self.post(rid, "rollback", body, 404, "B")
        self.assertEqual(self.q("SELECT count(*) FROM auto_rule_version WHERE rule_id = %s", rid)[0], n)
        for who in WRITERS:
            with self.subTest(who=who):
                n += 1
                self.assertEqual(self.post(rid, "rollback", body, 201, who)["seq"], n)
                self.assertEqual(self.req(who, "GET", f"/rules/{rid}/versions", want=200).json()["items"][0]["created_by"], f"zz {who}")

    def snapshot(self, rid):
        """和这条规则有关的所有行，一字不差地比。"""
        one = {t: self.su.execute(f"SELECT to_jsonb(t) FROM {t} t WHERE {k} = %s ORDER BY to_jsonb(t)::text", (v,)).fetchall() for t, k, v in (
            ("auto_rule", "id", rid), ("auto_rule_version", "rule_id", rid), ("auto_rule_state", "rule_id", rid), ("auto_rule_run", "rule_id", rid), ("alarm", "rule", f"ur_{rid}"))}
        return {**one, "audit": self.audits()}

    def test_all_or_nothing(self):
        """最后一步（写审计）失败：前面写的全部退回，包括停用函数里结束的告警和清掉的计时。"""
        rid = self.make()
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        rev = self.edit(rid, 4, value=0.4)
        self.alarm(rid)
        self.su.execute("INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, last_eval_at) SELECT id, 'zz-pt', published_id, 'active', now() FROM auto_rule WHERE id = %s", (rid,))

        def fails(what, body=None):
            was = self.snapshot(rid)
            with self.subTest(what=what), mock.patch.object(V, "audit", side_effect=RuntimeError("zz")) as hit:
                self.post(rid, what, body, 500)
                self.assertEqual(hit.call_count, 1)   # 真的走到了最后一步
                self.assertEqual(self.snapshot(rid), was)
        fails("publish", {"draft_rev": rev})
        fails("rollback", {"seq": 1})
        fails("disable", {"reason": "zz"})
        self.post(rid, "disable", {"reason": "zz"}, 200)
        fails("enable")

    def test_refused_publish_changes_nothing(self):
        rid = self.make()
        rev = self.edit(rid, 2, key="zz_没有这个读数")
        was = self.snapshot(rid)
        self.assertEqual(self.post(rid, "publish", {"draft_rev": rev}, 422)["code"], "rule_invalid")
        self.post(rid, "publish", {"draft_rev": rev - 1}, 409)
        self.assertEqual(self.snapshot(rid), was)

    def test_versions_paging(self):
        rid = self.make()
        for i in range(4):
            self.post(rid, "publish", {"draft_rev": self.edit(rid, 2 + 2 * i, value=0.5 + i / 100)})
        pages = [self.req("viewer", "GET", f"/rules/{rid}/versions?page_size=2&page={n}", want=200).json() for n in (1, 2, 3, 4)]
        self.assertEqual([[v["seq"] for v in p["items"]] for p in pages], [[5, 4], [3, 2], [1], []])
        self.assertEqual({p["total"] for p in pages}, {5})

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
        self.assertEqual(self.last_audit(), ("automation.rule_enable", {"name": "zz 规则"}))
        self.assertEqual(self.post(rid, "enable", want=409)["code"], "state_changed")
        self.assertEqual(self.post(self.create("zz 草稿")["id"], "disable", {"reason": "zz"}, 409)["code"], "state_changed")

    def test_publish_enables_disabled_rule(self):
        rid = self.make()
        self.post(rid, "disable", {"reason": "zz"}, 200)
        rev = self.edit(rid, 2, value=0.5)
        self.assertEqual(self.post(rid, "publish", {"draft_rev": rev})["rule"]["status"], "enabled")
        self.assertEqual(self.last_audit()[1]["from_status"], "disabled")

    def test_publish_needs_the_state_the_user_saw(self):
        """停用、启用、回滚都不动 draft_rev：看到的状态或版本过时就 409，什么都不改；照新看到的再发才成。"""
        rid = self.make()
        rev = self.edit(rid, 2, value=0.5)

        def refused(status, seq, say):
            self.su.execute("INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, cond_since, last_eval_at) SELECT id, 'zz-pt', published_id, 'pending', now() - interval '1 minute', now() "
                            "FROM auto_rule WHERE id = %s", (rid,))   # 有攒到一半的计时，拒绝后要原样还在
            before = self.snapshot(rid)
            self.assertEqual(len(before["auto_rule_state"]), 1)
            r = self.post(rid, "publish", {"draft_rev": rev, "seen_status": status, "seen_seq": seq}, 409)
            self.assertEqual(r["code"], "state_changed")
            self.assertIn(say, r["detail"])
            self.assertEqual(self.snapshot(rid), before)
            self.su.execute("DELETE FROM auto_rule_state WHERE rule_id = %s", (rid,))
        self.post(rid, "disable", {"reason": "大修"}, 200)
        refused("enabled", 1, "刚被停用")
        self.post(rid, "enable", None, 200)
        refused("disabled", 1, "状态刚变了")
        self.post(rid, "publish", {"draft_rev": rev, "seen_status": "enabled", "seen_seq": 1})      # 第 2 版
        rev = self.edit(rid, rev + 1, value=0.4)
        self.post(rid, "rollback", {"seq": 1})                                      # 第 3 版，草稿和 rev 不动
        self.assertEqual(self.req("A", "GET", f"/rules/{rid}", want=200).json()["draft"]["rev"], rev)
        refused("enabled", 2, "第 3 版")
        refused("enabled", None, "第 3 版")
        self.assertEqual(self.post(rid, "publish", {"draft_rev": rev, "seen_status": "enabled", "seen_seq": 3})["seq"], 4)
        new = self.create("zz 没发布过", self.content(), "A")["id"]
        self.assertEqual(self.post(new, "publish", {"draft_rev": 1, "seen_status": "enabled", "seen_seq": 1}, 409)["code"], "state_changed")
        self.post(new, "publish", {"draft_rev": 1, "seen_status": "draft", "seen_seq": None})

    def test_rollback_needs_the_state_the_user_saw(self):
        """退回也一样：看到的状态或现行版本过时就 409，什么都不改；漏传 422；从没发布过的没有版本可退。"""
        rid = self.make()
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        self.edit(rid, 4, value=0.4)

        def refused(status, seq, say, to=1):
            before = self.snapshot(rid)
            r = self.post(rid, "rollback", {"seq": to, "seen_status": status, "seen_seq": seq}, 409)
            self.assertEqual(r["code"], "state_changed")
            self.assertIn(say, r["detail"])
            self.assertEqual(self.snapshot(rid), before)
        refused("enabled", 1, "第 2 版")
        refused("enabled", 2, "就是现行版本", to=2)
        self.post(rid, "disable", {"reason": "大修"}, 200)
        refused("enabled", 2, "刚被停用")
        self.assertEqual(self.post(rid, "rollback", {"seq": 1, "seen_status": "disabled", "seen_seq": 2})["seq"], 3)
        refused("disabled", 2, "第 3 版", to=2)
        for body in ({"seq": 1}, {"seq": 1, "seen_status": "disabled"}, {"seq": 1, "seen_seq": 3}, {"seq": 1, "seen_status": "draft", "seen_seq": 3}, {"seq": 1, "seen_status": "disabled", "seen_seq": None}):
            with self.subTest(body):
                self.req("A", "POST", f"/rules/{rid}/rollback", None, 422, json=body)
        new = self.create("zz 没发布过", self.content(), "A")["id"]
        self.req("A", "POST", f"/rules/{new}/rollback", None, 409, json={"seq": 1, "seen_status": "enabled", "seen_seq": 1})

    def test_one_version_says_what_would_change(self):
        """看旧版本：一句人话之外的设置、换成它会改什么（现在 → 换成）、按现在的设备还能不能用。"""
        rid = self.make(clear=0.62)
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        get = lambda n: self.req("viewer", "GET", f"/rules/{rid}/versions/{n}", want=200).json()  # noqa: E731
        one = get(1)
        self.assertEqual((one["current_seq"], one["issues"], one["extras"]), (2, [], [["怎样算恢复", "出口压力回到 0.62 MPa 以上，持续 2 分钟"], ["告警标题", "用规则名"]]))
        self.assertEqual([(k, a[-7:], b[-7:]) for k, a, b in one["changes"]], [("开始", "0.5 MPa", "0.6 MPa"), ("恢复值", "没填", "0.62")])
        self.assertEqual(get(2)["changes"], [])
        self.su.execute("DELETE FROM point WHERE device_id = %s AND key = 'p_outlet'", (self.dev,))
        self.assertIn("error", {i["level"] for i in get(1)["issues"]})

    def run_row(self, rid, kind, mins, subject="zz-pt", aid=None, seq=None, **detail):
        """mins 分钟前记的一条。"""
        return self.q("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind, alarm_id, detail, at) "
                      "SELECT %s, id, %s, %s, %s, %s, %s, now() - %s * interval '1 minute' FROM auto_rule_version WHERE rule_id = %s AND seq = coalesce(%s, 1) RETURNING id",
                      rid, self.s1, subject, kind, aid, json.dumps(detail), mins, rid, seq)[0]

    def runs(self, rid, q=""):
        return {x["id"]: x for x in self.req("viewer", "GET", f"/rules/{rid}/runs{q}", want=200).json()["items"]}

    def test_runs_say_when_it_ended(self):
        """触发的那条：后面同一台设备恢复 / 停用了就是那时结束；中间又触发 = 不知道；后面没有了看告警本身。别的设备、判断不了的不算。"""
        rid, other = self.make(), self.make("zz 另一条")
        aid, gone = self.alarm(rid), self.alarm(rid, "zz-gone")
        self.su.execute("UPDATE alarm SET ended_at = now() - interval '7 minutes' WHERE id = %s", (gone,))
        a = self.run_row(rid, "fired", 90)
        self.run_row(rid, "skipped_unknown", 85)
        self.run_row(rid, "cleared", 84, subject="zz-gone")
        self.run_row(other, "cleared", 83)
        b = self.run_row(rid, "cleared", 80)
        lost = self.run_row(rid, "suppressed", 70)
        off = self.run_row(rid, "fired", 60)
        self.run_row(rid, "disabled", 50)
        still = self.run_row(rid, "fired", 40, aid=aid)
        by_alarm = self.run_row(rid, "fired", 30, subject="zz-gone", aid=gone)
        no_alarm = self.run_row(rid, "fired", 20, subject="zz-none")
        at = {m: t.isoformat() for m, t in self.su.execute("SELECT m, now() - m * interval '1 minute' FROM unnest(ARRAY[80, 50, 7]) m").fetchall()}
        got = {k: (datetime.fromisoformat(x["ended_at"]).astimezone(timezone.utc).isoformat() if x["ended_at"] else None, x["open"]) for k, x in self.runs(rid).items()}
        at = {m: datetime.fromisoformat(t).astimezone(timezone.utc).isoformat() for m, t in at.items()}
        self.assertEqual({k: got[k] for k in (a, b, lost, off, still, by_alarm, no_alarm)},
                         {a: (at[80], False), b: (None, False), lost: (None, False), off: (at[50], False), still: (None, True), by_alarm: (at[7], False), no_alarm: (None, False)})
        self.assertEqual(self.runs(rid, "?kind=fired&page_size=1&with_total=1")[by_alarm if by_alarm > no_alarm else no_alarm]["open"], False)   # 筛选、数总数照常

    def test_runs_say_what_was_judged(self):
        """当时怎么判的：照判的那一版说，不照现行版本；移出的设备说「这台设备」；停用没有。"""
        rid = self.make(clear=0.62)
        self.post(rid, "publish", {"draft_rev": self.edit(rid, 2, value=0.5)})
        a = self.run_row(rid, "fired", 9, value=0.58, limit=0.6, ok=True)
        b = self.run_row(rid, "cleared", 8, seq=2, value=0.51, limit=0.5, ok=False)
        c = self.run_row(rid, "skipped_unknown", 7, subject="zz-gone", value=None, limit=0.62, ok=None)
        d = self.run_row(rid, "disabled", 6, reason="大修")
        got = self.runs(rid)
        self.assertEqual([[{k: f[k] for k in ("text", "value", "ok")} for f in got[i]["facts"]] for i in (a, b, c, d)], [
            [{"text": "出口压力低于 0.6 MPa", "value": "0.58 MPa", "ok": True}], [{"text": "出口压力低于 0.5 MPa", "value": "0.51 MPa", "ok": False}],
            [{"text": "出口压力低于 0.62 MPa", "value": None, "ok": None}], []])

    def test_runs_use_the_version_that_judged(self):
        """条件改过：旧记录配判它的那一版的条件，不配现行的。"""
        one, two = ({**self.content(), "conditions": {"op": "and", "items": [{"type": "period", "during": d}]}} for d in (["08:00", "20:00"], ["09:00", "18:00"]))
        rid = self.create("zz 条件变过", one, "A")["id"]
        self.post(rid, "publish", {"draft_rev": 1})
        self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 2, "content": two}, 200)
        self.post(rid, "publish", {"draft_rev": 3})
        a = self.run_row(rid, "fired", 9, value=0.58, limit=0.6, ok=True, conditions=[{"ok": True}])   # 按第 1 版判的
        self.assertEqual([f["text"] for f in self.runs(rid)[a]["facts"]], ["出口压力低于 0.6 MPa", "每天 08:00 到 20:00"])

    def test_suppressed_runs_end_too(self):
        """维护窗口里触发的一样有结束时间、「还没恢复」。"""
        rid = self.make()
        a = self.run_row(rid, "suppressed", 30)
        self.run_row(rid, "cleared", 20)
        b = self.run_row(rid, "suppressed", 10, aid=self.alarm(rid))
        got = self.runs(rid)
        self.assertEqual((bool(got[a]["ended_at"]), got[a]["open"], got[b]["ended_at"], got[b]["open"]), (True, False, None, True))

    def test_one_bad_run_does_not_take_the_page_down(self):
        rid = self.make()
        good = self.run_row(rid, "fired", 9, value=0.58, limit=0.6, ok=True)
        bad = [self.run_row(rid, "fired", 8 - i, **d) for i, d in enumerate((
            {"ok": True, "value": "坏"}, {"ok": "yes", "value": [1]}, {"ok": None, "limit": {}, "conditions": 5}, {"ok": False, "conditions": ["x", None]}, {"ok": 1, "value": 10**400}))]
        got = self.runs(rid)
        self.assertEqual((got[good]["facts"][0]["value"], [got[i]["facts"][0]["ok"] for i in bad]), ("0.58 MPa", [True, None, None, False, None]))

    def test_disable_is_not_the_end_of_an_alarm_that_was_over(self):
        """整站规则（subject 空串）：告警先被别的途径结束，后来才停用。停用那一行没有结束它，照告警自己的时间说；真由停用结束的还是停用那时。走真的停用函数。"""
        for kind in ("fired", "suppressed"):
            with self.subTest(kind=kind):
                rid = self.make("zz " + kind)
                aid = self.alarm(rid, "")
                self.su.execute("UPDATE alarm SET ended_at = now() - interval '30 minutes' WHERE id = %s", (aid,))
                a = self.run_row(rid, kind, 60, subject="", aid=aid)
                self.post(rid, "disable", {"reason": "大修"}, 200)
                self.assertEqual(self.q("SELECT subject, alarm_id FROM auto_rule_run WHERE rule_id = %s AND kind = 'disabled'", rid), ("", None))
                ended, want = self.q("SELECT r.ended_at, a.ended_at FROM (SELECT %s::timestamptz AS ended_at) r, alarm a WHERE a.id = %s", self.runs(rid)[a]["ended_at"], aid)
                self.assertEqual(ended.replace(microsecond=0), want.replace(microsecond=0))
                self.post(rid, "enable", None, 200)
                live = self.run_row(rid, kind, 5, subject="", aid=self.alarm(rid, ""))
                self.assertTrue(self.runs(rid)[live]["open"])
                self.post(rid, "disable", {"reason": "大修"}, 200)
                got = self.runs(rid)
                self.assertEqual((bool(got[live]["ended_at"]), got[live]["open"]), (True, False))
                self.assertEqual(datetime.fromisoformat(got[a]["ended_at"]).replace(microsecond=0), want.replace(microsecond=0))
                gone = self.make("zz 告警清理掉了 " + kind)
                lost = self.run_row(gone, kind, 50, subject="")
                self.post(gone, "disable", {"reason": "大修"}, 200)
                self.assertEqual((self.runs(gone)[lost]["ended_at"], self.runs(gone)[lost]["open"]), (None, False))   # 分不清是不是停用结束的：不说

    def test_end_belongs_to_the_same_alarm(self):
        """后面那条说的是别的告警 → 看自己的告警；同一条告警又触发（合并重开）→ 不知道；同一时刻的几条按记下来的先后。"""
        rid = self.make()
        one, two = self.alarm(rid), self.alarm(rid, "zz-two")
        self.su.execute("UPDATE alarm SET ended_at = now() - interval '35 minutes' WHERE id = %s", (one,))
        a = self.run_row(rid, "fired", 60, aid=one)
        b = self.run_row(rid, "fired", 50, aid=one)                  # 同一条重开
        c = self.run_row(rid, "fired", 20, aid=two)                  # 另一条
        early = self.run_row(rid, "cleared", 10, subject="zz-x")     # 同一时刻：恢复先记、又触发、又恢复
        d = self.run_row(rid, "fired", 10, subject="zz-x")
        self.run_row(rid, "cleared", 10, subject="zz-x")
        e = self.run_row(rid, "fired", 10, subject="zz-y")
        got = self.runs(rid)
        self.assertIsNone(got[a]["ended_at"])
        self.assertEqual(datetime.fromisoformat(got[b]["ended_at"]) < datetime.fromisoformat(got[c]["at"]), True)
        self.assertEqual((got[c]["ended_at"], got[c]["open"]), (None, True))
        self.assertEqual(got[d]["ended_at"], got[early]["at"])
        self.assertIsNone(got[e]["ended_at"])

    def test_next_run_lost_its_alarm(self):
        """后面那条的告警清理掉了（编号变空）：整页照常；触发的那条照自己的告警说，不拿那条的时间当结束。"""
        for kind in ("fired", "suppressed"):
            with self.subTest(kind=kind):
                rid = self.make("zz " + kind)
                live, done = self.alarm(rid), self.alarm(rid, "zz-done")
                self.su.execute("UPDATE alarm SET ended_at = now() - interval '40 minutes' WHERE id = %s", (done,))
                a = self.run_row(rid, kind, 60, aid=live)
                b = self.run_row(rid, kind, 60, subject="zz-done", aid=done)
                for s in ("zz-pt", "zz-done"):
                    gone = self.alarm(rid, "zz-gone-" + s)
                    self.run_row(rid, "cleared", 20, subject=s, aid=gone)
                    self.su.execute("DELETE FROM alarm WHERE id = %s", (gone,))
                lost = self.run_row(rid, kind, 60, subject="zz-lost")                          # 自己的告警清理掉了，后面是别的告警的恢复：不知道
                self.run_row(rid, "cleared", 20, subject="zz-lost", aid=done)
                got = self.runs(rid)
                self.assertEqual([(got[i]["ended_at"], got[i]["open"]) for i in (a, lost)], [(None, True), (None, False)])
                took = datetime.fromisoformat(got[b]["ended_at"]) - datetime.fromisoformat(got[b]["at"])
                self.assertEqual((round(took.total_seconds() / 60), got[b]["open"]), (20, False))

    def test_publish_must_say_what_was_seen(self):
        """没带看到的状态、版本不能发：老页面、漏传都挡住。"""
        rid = self.create("zz 规则", self.content(), "A")["id"]
        for body in ({"draft_rev": 1}, {"draft_rev": 1, "seen_status": "draft"}, {"draft_rev": 1, "seen_seq": None}, {"draft_rev": 1, "seen_status": "zz", "seen_seq": None},
                     {"draft_rev": 1, "seen_status": "draft", "seen_seq": 0}):
            with self.subTest(body):
                self.req("A", "POST", f"/rules/{rid}/publish", None, 422, json=body)
        self.assertEqual(self.q("SELECT status FROM auto_rule WHERE id = %s", rid)[0], "draft")

    def test_limit(self):
        with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": "2"}):
            a, _ = self.make("zz 1"), self.make("zz 2")
            third = self.create("zz 3", self.content())["id"]
            self.assertEqual(self.post(third, "publish", {"draft_rev": 1}, 409)["code"], "rule_limit")
            self.post(a, "publish", {"draft_rev": self.edit(a, 2, value=0.5)})        # 已启用的再发布不占新名额
            self.post(a, "disable", {"reason": "zz"}, 200)
            self.post(third, "publish", {"draft_rev": 1})
            self.assertEqual(self.post(a, "enable", want=409)["code"], "rule_limit")
            # 上限按项目算：这个项目满了，不挡别的项目
            other = self.q("INSERT INTO auto_rule (tenant_id, station_id, name, draft) VALUES (%s, %s, 'zz 别的项目', '{}') RETURNING id", self.t2, self.s2)[0]
            dev = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-pt', 'zz', 'sensor') RETURNING id", self.t2, self.s2)[0]
            self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_outlet', 'MPa')", (self.t2, dev))
            self.req("B", "PUT", f"/rules/{other}/draft", {"draft_rev": 0, "content": self.content(targets=[dev])}, 200, sid=self.s2)
            self.req("B", "POST", f"/rules/{other}/publish", {"draft_rev": 1}, 201, sid=self.s2)

    def test_runs_paging(self):
        rid = self.make()
        vid = self.q("SELECT published_id FROM auto_rule WHERE id = %s", rid)[0]
        for i, kind in enumerate(("fired", "cleared", "fired")):
            self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind, at) VALUES (%s, %s, %s, 'gone', %s, now() - %s * interval '1 hour')", (rid, vid, self.s1, kind, i))
        one = self.req("viewer", "GET", f"/rules/{rid}/runs?page_size=2", want=200).json()
        two = self.req("viewer", "GET", f"/rules/{rid}/runs", params={"page_size": 2, "cursor": one["next_cursor"]}, want=200).json()
        self.assertEqual(([x["kind"] for x in one["items"] + two["items"]], two["next_cursor"], one["items"][0]["device"]), (["fired", "cleared", "fired"], None, None))
        self.assertEqual(len(self.req("viewer", "GET", f"/rules/{rid}/runs?kind=cleared", want=200).json()["items"]), 1)
        self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, kind, at) SELECT %s, %s, %s, 'gone', 'fired', now() - interval '1 day' FROM generate_series(1, 5)", (rid, vid, self.s1))
        got, cur = [], None
        for _ in range(9):   # 同一时刻的几条跨页：不重不漏，按 id 倒序
            page = self.req("viewer", "GET", f"/rules/{rid}/runs", params={"page_size": 2, **({"cursor": cur} if cur else {})}, want=200).json()
            got, cur = got + [x["id"] for x in page["items"]], page["next_cursor"]
            if not cur:
                break
        self.assertEqual(got, [x[0] for x in self.su.execute("SELECT id FROM auto_rule_run WHERE rule_id = %s ORDER BY at DESC, id DESC", (rid,))])
        self.assertEqual(len(got), 8)
        self.req("viewer", "GET", f"/rules/{rid}/runs?kind=x", want=422)
        self.req("viewer", "GET", f"/rules/{rid}/runs?cursor=zz", want=400)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class VersionsConcurrentTest(ConcurrentBase):
    """真连接、真提交。名额和锁的顺序：先站锁 7202，再规则行。"""
    def setUp(self):
        super().setUp()
        dev = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, 'zz 压力变送器', 'sensor') RETURNING id",
                              (self.tenant, self.sid, "zz-" + uuid.uuid4().hex[:8])).fetchone()[0]
        self.addCleanup(self.su.execute, "DELETE FROM device WHERE id = %s", (dev,))
        self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_outlet', 'MPa')", (self.tenant, dev))
        self.addCleanup(self.su.execute, "DELETE FROM point WHERE device_id = %s", (dev,))
        self.good = json.dumps({"schema": S.SCHEMA, "trigger": {"type": "threshold", "targets": [dev], "key": "p_outlet", "op": "<", "value": 0.6}, "hold": {"for_s": 300},
                                "actions": [{"type": "alarm", "severity": "info"}]})
        self.a, self.b = self.add_rule(self.good), self.add_rule(self.good)
        self.assertEqual(self.enabled(), 0)

    def enabled(self):
        return self.su.execute("SELECT count(*) FROM auto_rule WHERE station_id = %s AND status = 'enabled'", (self.sid,)).fetchone()[0]

    def one(self, rid, what, body=None):
        if what in ("publish", "rollback"):
            body = {**seen(lambda sql, *a: self.su.execute(sql, a).fetchone(), rid), **body}
        return ("POST", "/" + what, body, rid)

    def test_last_place(self):
        """只剩一个名额，两个一起抢：正好一个成。"""
        with mock.patch.dict(os.environ, {"AUTOMATION_QUOTA_PER_STATION": "1"}):
            got = self.together([self.one(self.a, "publish", {"draft_rev": 1}), self.one(self.b, "publish", {"draft_rev": 1})], station=True)
            self.assertEqual((sorted(got), self.enabled()), ([201, 409], 1))
            won, lost = (self.a, self.b) if got[0] == 201 else (self.b, self.a)
            self.assertEqual(self.together([self.one(won, "disable", {"reason": "zz"})], station=True), [200])
            got = self.together([self.one(won, "enable"), self.one(lost, "publish", {"draft_rev": 1})], station=True)
            self.assertIn((got, self.enabled()), (([200, 409], 1), ([409, 201], 1)))

    def test_each_write_waits_for_station_lock(self):
        for what, body, want in (("publish", {"draft_rev": 1}, 201), ("disable", {"reason": "zz"}, 200), ("enable", None, 200)):
            with self.subTest(what=what):
                self.assertEqual(self.together([self.one(self.a, what, body)], station=True), [want])
        self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (self.good, self.a))
        self.assertEqual(self.together([self.one(self.a, "publish", {"draft_rev": 2})], station=True), [201])
        self.assertEqual(self.together([self.one(self.a, "rollback", {"seq": 1})], station=True), [201])

    def test_publish_never_undoes_a_disable(self):
        """发布和停用撞上，谁先谁后都行，最后一定是停用的：别人停用的规则不会被悄悄启用。"""
        self.assertEqual(self.together([self.one(self.a, "publish", {"draft_rev": 1})], station=True), [201])
        for first in ("publish", "disable"):
            with self.subTest(first=first):
                self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (self.good, self.a))
                rev = self.su.execute("SELECT draft_rev FROM auto_rule WHERE id = %s", (self.a,)).fetchone()[0]
                calls = {"publish": self.one(self.a, "publish", {"draft_rev": rev}), "disable": self.one(self.a, "disable", {"reason": "zz"})}
                got = self.together([calls.pop(first), *calls.values()], station=True, in_turn=True)
                self.assertEqual(got, [201, 200] if first == "publish" else [200, 409])
                self.assertEqual(self.su.execute("SELECT status FROM auto_rule WHERE id = %s", (self.a,)).fetchone()[0], "disabled")
                self.assertEqual(self.together([self.one(self.a, "enable")], station=True), [200])

    def test_stale_rollback_changes_nothing(self):
        """退回和停用 / 发布 / 另一个退回撞上，两边看到的是同一个样子：后拿到锁的退回 409、什么都不留；退回先成，后面的发布、退回也 409，停用照停。"""
        rid = self.a
        self.assertEqual(self.together([self.one(rid, "publish", {"draft_rev": 1})], station=True), [201])
        look = lambda: self.su.execute("SELECT r.status, r.draft, r.draft_rev, v.seq, (SELECT count(*) FROM auto_rule_version x WHERE x.rule_id = r.id), "  # noqa: E731
                                       "(SELECT array_agg(action ORDER BY id) FROM audit_log WHERE target_type = 'auto_rule' AND target_id = r.id::text) "
                                       "FROM auto_rule r JOIN auto_rule_version v ON v.id = r.published_id WHERE r.id = %s", (rid,)).fetchone()
        for other in ("disable", "publish", "rollback"):
            for first in ("other", "rollback"):
                with self.subTest(other=other, first=first):
                    self.su.execute("UPDATE auto_rule SET draft = %s, status = 'enabled' WHERE id = %s", (self.good, rid))
                    _, _, rev, seq, n, log = look()
                    self.assertEqual(self.together([self.one(rid, "publish", {"draft_rev": rev})], station=True), [201])   # 第 1 版总不是现行的
                    self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (self.good, rid))
                    _, draft, rev, seq, n, log = look()
                    them = self.one(rid, other, {"disable": {"reason": "zz"}, "publish": {"draft_rev": rev}, "rollback": {"seq": 1}}[other])
                    back = self.one(rid, "rollback", {"seq": 1})
                    got = self.together([them, back] if first == "other" else [back, them], station=True, in_turn=True)
                    won = other if first == "other" else "rollback"
                    also = first == "rollback" and other == "disable"
                    self.assertEqual(got, [200 if won == "disable" else 201, 200 if also else 409])
                    self.assertEqual(look(), ("disabled" if "disable" in (won, also and other) else "enabled", None if won == "publish" else draft, rev + (won == "publish"),
                                              seq + (won != "disable"), n + (won != "disable"), [*log, f"automation.rule_{won}", *(["automation.rule_disable"] if also else [])]))

    def test_against_saving_draft(self):
        """存草稿只锁规则行，发布 / 回滚 / 停用先拿站锁：一起来不死锁，谁的结果都不丢。"""
        self.rid = self.a
        pub, save = self.together([self.one(self.a, "publish", {"draft_rev": 1}), ("PUT", "/draft", {"draft_rev": 1, "content": {"a": 1}})])
        self.assertEqual(sorted((pub, save)), [201, 409] if pub == 201 else [200, 409])
        if pub != 201:
            self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (self.good, self.a))
            self.assertEqual(self.together([self.one(self.a, "publish", {"draft_rev": 2})]), [201])
        self.su.execute("UPDATE auto_rule SET draft = %s WHERE id = %s", (self.good, self.a))
        rev, = self.row("draft_rev")
        self.assertEqual(self.together([self.one(self.a, "publish", {"draft_rev": rev})]), [201])
        back, save, off = self.together([self.one(self.a, "rollback", {"seq": 1}), ("PUT", "/draft", {"draft_rev": rev + 1, "content": {"a": 2}}),
                                         self.one(self.a, "disable", {"reason": "zz"})])
        self.assertIn(back, (201, 409))         # 停用抢在前面，回滚就回 409
        self.assertEqual((save, off, self.row("status, draft, draft_rev")), (200, 200, ("disabled", {"a": 2}, rev + 2)))
        on, save = self.together([self.one(self.a, "enable"), ("PUT", "/draft", {"draft_rev": rev + 2, "content": {"a": 3}})])
        self.assertEqual((on, save, self.row("status, draft")), (200, 200, ("enabled", {"a": 3})))


if __name__ == "__main__":
    unittest.main()
