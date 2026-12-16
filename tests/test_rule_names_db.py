"""自动化 A 期 R5a：自动化规则（rule = 'ur_<id>'）的告警处处显示规则名，不显示编码。夹具同 R4a；要库的用例没设 TEST_DB_DSN 时跳过。"""
import unittest
from unittest import mock

from newco import alarm_names as N
from newco import api  # noqa: F401 —— 先加载 api，再取别的路由模块（它们互相引用）
from newco.agent.tools import data
from tests.test_admin_rules_db import DSN, RulesApiBase


class RuleNameTest(unittest.TestCase):
    def test_name(self):
        for rule, user, want in (("pressure_low", None, "出口压力低"), ("zz_没登记", None, "zz_没登记"), ("ur_7", "夜里压力偏低", "夜里压力偏低"), ("ur_9", None, "自定义规则 #9"),
                                 ("ur_8", "网关离线", "网关离线（自定义）"), ("ur_8", "gateway_offline", "gateway_offline（自定义）"),   # 不和内置规则混成一类
                                 ("ur_", None, "ur_"), ("ur_07", None, "ur_07"), ("ur_7x", None, "ur_7x")):
            self.assertEqual(N.rule_name(rule, user), want)

    def test_no_query_without_user_rules(self):
        c = mock.Mock()
        self.assertEqual(N.user_rules(c, [(1, "pressure_low"), (1, "ur_x"), (1, "ur_0")]), {})
        c.execute.assert_not_called()


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RuleNamesApiTest(RulesApiBase):
    def setUp(self):
        super().setUp()
        self.rid = self.create("zz 夜里压力偏低", self.content(), "A")["id"]
        self.req("A", "POST", f"/rules/{self.rid}/publish", {"draft_rev": 1}, 201)
        self.say = self.q("SELECT sentence FROM auto_rule_version WHERE rule_id = %s", self.rid)[0]
        self.ids = {r: str(self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
                                  "VALUES (%s, %s, %s, 'zz-pt', 'critical', 'zz 标题', now() - interval '2 minutes', now()) RETURNING id", self.t1, self.s1, r)[0])
                    for r in (f"ur_{self.rid}", "ur_999999999999999999", "pressure_low")}

    def names(self, items):
        return {a["rule"]: (a["rule_name"], a["rule_text"]) for a in items if a["id"] in self.ids.values()}

    def check(self, got):
        self.assertEqual(len(got), 3)
        self.assertEqual(got[f"ur_{self.rid}"], ("zz 夜里压力偏低", self.say))
        self.assertIn("低于 0.6 MPa", self.say)
        self.assertEqual(got["ur_999999999999999999"], ("自定义规则 #999999999999999999", ""))
        self.assertEqual(got["pressure_low"][0], "出口压力低")

    def test_lists(self):
        for who, path in (("viewer", f"/api/alarms?station_id={self.s1}&status=all&page_size=100"), ("viewer", f"/api/alarms?station_id={self.s1}&status=all&offset=0"),
                          ("A", "/api/admin/alarms?page_size=100"), ("platform", "/api/admin/alarms?page_size=100")):
            with self.subTest(who=who, path=path):
                self.check(self.names(self.req(who, "GET", path, want=200).json()["items"]))

    def test_details_and_writes(self):
        self.check(self.names([self.req("viewer", "GET", f"/api/alarms/{i}", want=200).json() for i in self.ids.values()]))
        self.check(self.names([self.req("A", "GET", f"/api/admin/alarms/{i}", want=200).json() for i in self.ids.values()]))
        p = f"/api/admin/alarms/{self.ids[f'ur_{self.rid}']}"
        self.assertEqual(self.req("A", "POST", p + "/assign", {"assignee_id": self.uid["A"]}, 200).json()["rule_name"], "zz 夜里压力偏低")
        self.assertEqual(self.req("A", "POST", p + "/close", {"reason": "fixed"}, 200).json()["rule_name"], "zz 夜里压力偏低")

    def test_rename_and_disable_show_up(self):
        self.req("A", "PATCH", f"/rules/{self.rid}", {"name": "zz 新名字"}, 200)
        self.req("A", "POST", f"/rules/{self.rid}/disable", {"reason": "zz"}, 200)
        self.assertEqual(self.req("viewer", "GET", f"/api/alarms/{self.ids[f'ur_{self.rid}']}", want=200).json()["rule_name"], "zz 新名字")

    def everywhere(self, rule):
        """同一条告警在各个入口显示的（规则名, 说明）；总览没有说明。"""
        api._cache.clear()
        i = self.ids[rule]
        rows = [x for who, p in (("viewer", f"/api/alarms?station_id={self.s1}&status=all&page_size=100"), ("A", "/api/admin/alarms?page_size=100"))
                for x in self.req(who, "GET", p, want=200).json()["items"] if x["id"] == i]
        rows += [self.req("viewer", "GET", f"/api/alarms/{i}", want=200).json(), self.req("A", "GET", f"/api/admin/alarms/{i}", want=200).json()]
        self.assertEqual(len(rows), 4)
        over = next(x for x in self.req("viewer", "GET", f"/api/overview?station_id={self.s1}", want=200).json()["alarms"] if x["id"] == i)
        return {(x["rule_name"], x["rule_text"]) for x in rows} | {(over["rule_name"], rows[0]["rule_text"])}

    def test_rule_tables_gone(self):
        """迁移回退、规则表没了而告警还在：各处照常出，显示编号。"""
        self.su.execute("ALTER TABLE auto_rule RENAME TO zz_auto_rule")
        self.assertEqual(self.everywhere(f"ur_{self.rid}"), {(f"自定义规则 #{self.rid}", "")})

    def test_follows_published_version(self):
        """老告警写现行版本的话：存着的草稿不露出来，发布、回滚后跟着变。"""
        rule, at = f"ur_{self.rid}", f"/rules/{self.rid}"
        self.assertEqual(self.everywhere(rule), {("zz 夜里压力偏低", self.say)})
        self.req("A", "PUT", at + "/draft", {"draft_rev": 2, "content": self.content(value=0.5)}, 200)
        self.assertEqual(self.everywhere(rule), {("zz 夜里压力偏低", self.say)})
        self.req("A", "POST", at + "/publish", {"draft_rev": 3}, 201)
        (_, say), = self.everywhere(rule)
        self.assertIn("低于 0.5 MPa", say)
        self.req("A", "POST", at + "/rollback", {"seq": 1, "confirm": "zz 夜里压力偏低"}, 201)
        self.assertEqual(self.everywhere(rule), {("zz 夜里压力偏低", self.say)})

    def test_never_shows_other_stations_or_drafts(self):
        """告警的编号对着别的站的规则、或从没发布过的草稿：只显示编号。"""
        draft = self.create("zz 没发布的", self.content(), "A")["id"]
        dev = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-o', 'zz', 'sensor') RETURNING id", self.t2, self.s2)[0]
        self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_outlet', 'MPa')", (self.t2, dev))
        other = self.req("B", "POST", "/rules", {"name": "zz 别站的", "content": self.content(targets=[dev])}, 201, sid=self.s2).json()["id"]
        self.req("B", "POST", f"/rules/{other}/publish", {"draft_rev": 1}, 201, sid=self.s2)
        for rid in (draft, other):
            rule = f"ur_{rid}"
            self.ids[rule] = str(self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) VALUES (%s, %s, %s, '', 'info', 'zz', now(), now()) RETURNING id",
                                        self.t1, self.s1, rule)[0])
            self.assertEqual(self.everywhere(rule), {(f"自定义规则 #{rid}", "")})
        p = f"/api/admin/alarms/{self.ids[f'ur_{other}']}/assign"
        self.assertEqual(self.req("A", "POST", p, {"assignee_id": self.uid["A"]}, 200).json()["rule_name"], f"自定义规则 #{other}")

    def test_no_extra_query_without_user_rules(self):
        """没有 ur_ 告警：各个入口都不碰规则表。"""
        self.su.execute("DELETE FROM alarm_event WHERE alarm_id IN (SELECT id FROM alarm WHERE rule LIKE 'ur\\_%')")
        self.su.execute("DELETE FROM alarm WHERE rule LIKE 'ur\\_%'")
        seen, orig = [], type(self.su).execute

        def spy(c, sql, *a, **kw):
            seen.append(str(sql))
            return orig(c, sql, *a, **kw)
        with mock.patch.object(type(self.su), "execute", spy):
            self.assertEqual(self.everywhere("pressure_low"), {("出口压力低", self.names([self.req("viewer", "GET", f"/api/alarms/{self.ids['pressure_low']}").json()])["pressure_low"][1])})
        self.assertTrue(seen)
        self.assertEqual([x for x in seen if "auto_rule" in x], [])

    def test_agent_tool(self):
        """AI 查告警：明细和按规则的统计都是规则名。"""
        fake = mock.Mock()
        fake.get.side_effect = lambda path, params=None: self.req("viewer", "GET", path, params=params, want=200).json()
        tool = next(t for t in data.build(fake) if t.name == "get_alarms")
        out = tool.fn(site=str(self.s1), hours=1, limit=100)
        self.assertEqual(out["by_rule"]["zz 夜里压力偏低"]["count"], 1)
        mine = next(x for x in out["items"] if x["rule_id"] == f"ur_{self.rid}")
        self.assertEqual((mine["rule"], mine["trigger_rule"]), ("zz 夜里压力偏低", self.say))

    def test_agent_tool_keeps_rules_apart(self):
        """两条规则显示成同一个名字：统计不并在一起，明细和统计用同一个叫法。"""
        def a(rule, name):
            return {"rule": rule, "rule_name": name, "title": "zz", "duration_s": 60}
        fake = mock.Mock()
        fake.get.return_value = {"items": [a("ur_1", N.rule_name("ur_1", "网关离线")), a("ur_2", N.rule_name("ur_2", "网关离线（自定义）")), a("ur_1", N.rule_name("ur_1", "网关离线")),
                                           a("gateway_offline", "网关离线")]}
        out = next(t for t in data.build(fake) if t.name == "get_alarms").fn(site="st", hours=1)
        self.assertEqual({k: v["count"] for k, v in out["by_rule"].items()}, {"网关离线（自定义）": 2, "网关离线（自定义） #2": 1, "网关离线": 1})
        self.assertEqual([x["rule"] for x in out["items"]], ["网关离线（自定义）", "网关离线（自定义） #2", "网关离线（自定义）", "网关离线"])


if __name__ == "__main__":
    unittest.main()
