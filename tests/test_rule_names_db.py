"""自动化 A 期 R5a：自动化规则（rule = 'ur_<id>'）的告警处处显示规则名，不显示编码。夹具同 R4a；要库的用例没设 TEST_DB_DSN 时跳过。"""
import unittest
from unittest import mock

from newco import alarm_names as N
from newco import api  # noqa: F401 —— 先加载 api，再取别的路由模块（它们互相引用）
from newco.agent.tools import data
from tests.test_admin_rules_db import DSN, RulesApiBase


class RuleNameTest(unittest.TestCase):
    def test_name(self):
        users = {"ur_7": ("夜里压力偏低", "话"), "ur_8": ("网关离线", "话")}
        for rule, want in (("pressure_low", "出口压力低"), ("zz_没登记", "zz_没登记"), ("ur_7", "夜里压力偏低"), ("ur_9", "自定义规则 #9"),
                           ("ur_8", "网关离线（自定义）"),   # 统计按名字归类：不能和内置规则并成一类
                           ("ur_", "ur_"), ("ur_07", "ur_07"), ("ur_7x", "ur_7x")):
            self.assertEqual(N.rule_name(rule, users), want)
        self.assertEqual(N.rule_name("ur_7"), "自定义规则 #7")

    def test_no_query_without_user_rules(self):
        c = mock.Mock()
        self.assertEqual(N.user_rules(c, ["pressure_low", "ur_x", "ur_0"]), {})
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

    def test_rule_tables_gone(self):
        """迁移回退、规则表没了而告警还在：列表照常出，显示编号。"""
        self.su.execute("ALTER TABLE auto_rule RENAME TO zz_auto_rule")
        got = self.names(self.req("viewer", "GET", f"/api/alarms?station_id={self.s1}&status=all&page_size=100", want=200).json()["items"])
        self.assertEqual(got[f"ur_{self.rid}"], (f"自定义规则 #{self.rid}", ""))

    def test_agent_tool(self):
        """AI 查告警：明细和按规则的统计都是规则名。"""
        fake = mock.Mock()
        fake.get.side_effect = lambda path, params=None: self.req("viewer", "GET", path, params=params, want=200).json()
        tool = next(t for t in data.build(fake) if t.name == "get_alarms")
        out = tool.fn(site=str(self.s1), hours=1, limit=100)
        self.assertEqual(out["by_rule"]["zz 夜里压力偏低"]["count"], 1)
        mine = next(x for x in out["items"] if x["rule_id"] == f"ur_{self.rid}")
        self.assertEqual((mine["rule"], mine["trigger_rule"]), ("zz 夜里压力偏低", self.say))


if __name__ == "__main__":
    unittest.main()
