"""P2-12a 问答任务通道：建任务 / 取结果接口（越权、只有提问人取得到、开关、费用 / 频率上限、校验、审计）和 agent 领取
（并发不重复领、超时规则、条件写回、步骤进度写入和读取、状态文字不漏别站编码和原始错误、LISTEN 端到端）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_agent_chat_db

库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。接口走 newco_api 账号的连接池，领取走 newco_agent 账号的连接
（同时验证两边的授权够用且不多给）。自己建两个站（借演示站的租户和组织节点），用完删掉（问答行随站级联删）。
"""
import os
import re
import threading
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import agent_chat as AC

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy/db/init/99zs-agent-chat.sql"
ROLLBACK = ROOT / "deploy/db/rollback/99zs-agent-chat.sql"
FILES_MIGRATION = ROOT / "deploy/db/init/99zzn-agent-chat-file.sql"


def _strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


DSN = os.environ.get("TEST_DB_DSN")
NOT_PLATFORM = ("agent_demo", "demo-admin", "east", "demo-operator", "viewer", "ai-agent")   # 服务商、租户管理员、管理员、运维员、巡查员、AI 巡检
TA = "zz-chat-ta"   # 能写的租户管理员（demo-admin 是只读演示账号，写请求先被中间件 403 readonly_account）
WRITE_CODE = {"demo-admin": "readonly_account"}
ASK = "/api/sites/{site}/ai/chat"
GET = "/api/sites/{site}/ai/chat/{id}"
# 合并前（8c6380e，P2-12b 之后、P2-13a 之前）开关关时 /api/stations 的返回，按 stations_shape 归一后存成夹具（生成方法见 stations_shape）
STATIONS_BASE = ROOT / "tests/fixtures/stations-8c6380e.json"
BASE_LOGINS = ("platform-admin", *NOT_PLATFORM, "ai-chat")


def stations_shape(d: dict) -> dict:
    """/api/stations 返回里能和合并前基线比的部分。只动随环境变的值，字段一个不删：
    - 别的用例自己建的站（站码 zz- 开头）去掉，因此变空的分厂 / 集团一起去掉；
    - 站的 online（看网关 30 秒内有没有上报）、许可的 starts_on / ends_on / days_left（迁移补录的许可起始日 = 建库当天）
      换成类型记号（"<bool>"、"<str>"、"<int>"；None 原样），字段在、类型对就算同；许可的 state、reminder、blocked、products 原值比；
    - 分厂的 simulated（其下所有站都是模拟才为 true）：下面去掉过 zz- 站的，按留下的站重算（同接口的算法），没去掉的原值比。
    夹具生成：在 8c6380e 的代码上、用同样的迁移建的空库里，平台管理员 / 服务商 / 客户侧四个角色 / ai-agent / ai-chat 各取一次
    AI_CHAT=0 的 /api/stations，过本函数后按账号写进 STATIONS_BASE（本文件的函数原样拿去跑，不另写一份），每个账号压成一行。"""
    import copy
    d = copy.deepcopy(d)

    def mark(v):
        return v if v is None else f"<{type(v).__name__}>"

    def norm(x):
        if "online" in x:
            x["online"] = mark(x["online"])
        lic = x.get("license")
        if isinstance(lic, dict):
            for k in ("starts_on", "ends_on", "days_left"):
                if k in lic:
                    lic[k] = mark(lic[k])
        return x

    def keep(n):
        """返回 (留不留, 留下的站的 simulated 列表, 去没去掉过站)"""
        if n["type"] == "station":
            norm(n)
            return (not n["code"].startswith("zz-"), [n.get("simulated")], n["code"].startswith("zz-"))
        kept, sims, cut = [], [], False
        for c in n["children"]:
            k, s, x = keep(c)
            cut |= x or not k
            if k:
                kept.append(c)
                sims += s
        n["children"] = kept
        if cut and n["type"] == "org_unit" and isinstance(n.get("simulated"), bool):
            n["simulated"] = all(v is True for v in sims)
        return bool(kept), sims, cut
    d["tree"] = [t for t in d["tree"] if keep(t)[0]]
    d["stations"] = [norm(x) for x in d["stations"] if not x["code"].startswith("zz-")]
    return d



class StationsShapeTest(unittest.TestCase):
    """归一函数只抹掉随环境变的值：许可的稳定值、字段在不在、类型、分厂的 simulated 变了都比得出来。"""
    ST = {"type": "station", "id": 2, "code": "st-lab-01", "online": False, "simulated": False,
          "license": {"state": "internal", "starts_on": "2026-12-11", "ends_on": None, "days_left": None, "reminder": None,
                      "blocked": False, "products": ["energy", "ops"]}}

    def resp(self, **st):
        import copy
        s = {**copy.deepcopy(self.ST), **st}
        zz = {**copy.deepcopy(self.ST), "code": "zz-x", "id": 99}
        ou = {"type": "org_unit", "id": 1, "simulated": False, "children": [s, zz]}
        return {"tree": [{"type": "tenant", "id": "t", "children": [ou]}], "stations": [copy.deepcopy(s)]}

    def test_detects_changes(self):
        base = stations_shape(self.resp())
        self.assertEqual(stations_shape(self.resp(online=True, license={**self.ST["license"], "starts_on": "2027-01-01"})), base)
        for k, v in (("state", "paid"), ("blocked", True), ("products", ["energy"]), ("ends_on", "2027-01-01"), ("days_left", 3)):
            with self.subTest(k=k):
                self.assertNotEqual(stations_shape(self.resp(license={**self.ST["license"], k: v})), base)
        lic = dict(self.ST["license"])
        del lic["starts_on"]
        self.assertNotEqual(stations_shape(self.resp(license=lic)), base)
        self.assertNotEqual(stations_shape(self.resp(online=None)), base)
        r = self.resp()
        del r["stations"][0]["online"]
        self.assertNotEqual(stations_shape(r), base)
        self.assertNotEqual(stations_shape(self.resp(simulated=True)), base)   # 分厂下只剩模拟站 → 重算成 true


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AgentChatDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.psycopg, cls.auth = psycopg, auth
        cls._flag = os.environ.get("AI_CHAT")
        os.environ["AI_CHAT"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.stations, cls.tokens, cls.queues = [], {}, []
        cls.addClassCleanup(cls._finish)
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        cls.pa2 = f"zz-chat-pa2-{uuid.uuid4().hex[:6]}"   # 另一个平台管理员
        uid = cls.q("INSERT INTO users (login, display_name) VALUES (%s, '另一个平台管理员') RETURNING id", cls.pa2)[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, role) VALUES (%s, 'platform_admin')", (uid,))
        cls.pa2_uid = uid   # 同时挂着服务商授权（setUpClass 末尾加），审计不能因此进那家服务商的操作日志
        cls.su.execute("DELETE FROM users WHERE login = %s", (TA,))
        uid = cls.q("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', %s, %s) RETURNING id", TA, TA)[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'tenant_admin')", (uid,))
        for login in ("platform-admin", cls.pa2, TA, *NOT_PLATFORM, "ai-chat"):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.uid = {r[0]: r[1] for r in cls.su.execute("SELECT login, id FROM users WHERE login = ANY(%s)",
                                                        (list(cls.tokens),)).fetchall()}
        cls.tenant, cls.ou = cls.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        cls.agent_a = cls.q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                            "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.a, cls.b = cls.station(), cls.station()
        cls.dev_a = cls.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) "
                          "VALUES (%s, %s, 'ac-1', '1号空压机', 'compressor', 'db') RETURNING id", cls.tenant, cls.a["id"])[0]
        cls.dev_b = cls.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) "
                          "VALUES (%s, %s, 'ac-1', '1号空压机', 'compressor', 'db') RETURNING id", cls.tenant, cls.b["id"])[0]
        cls.retired = cls.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status) "
                            "VALUES (%s, %s, 'ac-9', '9号空压机', 'compressor', 'db', 'retired') RETURNING id", cls.tenant, cls.a["id"])[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s)", (cls.pa2_uid, cls.agent_a))

    @classmethod
    def _finish(cls):
        try:
            for qq in cls.queues:
                qq.close()
            if cls.stations:
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (cls.stations,))
                cls.su.execute("DELETE FROM station_license WHERE station_id = ANY(%s)", (cls.stations,))
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (cls.stations,))   # agent_chat 随站级联删
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            cls.su.execute("DELETE FROM users WHERE login = ANY(%s)", ([cls.pa2, TA],))   # audit_log 没有外键（只追加，留在临时库）
            if cls._flag is None:
                os.environ.pop("AI_CHAT", None)
            else:
                os.environ["AI_CHAT"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.su.execute("DELETE FROM agent_chat WHERE station_id = ANY(%s)", (self.stations,))

    # ---------- 造数据 ----------
    @classmethod
    def station(cls):
        code = f"zz-chat-{uuid.uuid4().hex[:8]}"
        sid = cls.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·问答', %s) "
                    "RETURNING id", cls.tenant, cls.ou, code, cls.agent_a)[0]
        cls.stations.append(sid)
        return {"id": sid, "code": code}

    def row(self, st=None, user="platform-admin", status="queued", age_s=0, cost=0, question="测试问题"):
        """直接插一行（超级用户），created_at 往前推 age_s 秒。"""
        return self.q("INSERT INTO agent_chat (station_id, user_id, question, status, cost_cny_est, created_at) "
                      "VALUES (%s, %s, %s, %s, %s, now() - make_interval(secs => %s)) RETURNING id",
                      (st or self.a)["id"], self.uid[user], question, status, cost, age_s)[0]

    def get_row(self, cid):
        return self.q("SELECT status, fail_reason, steps, answer, tokens, cost_cny_est FROM agent_chat WHERE id = %s", cid)

    def count(self, st=None):
        return self.q("SELECT count(*) FROM agent_chat WHERE station_id = %s", (st or self.a)["id"])[0]

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def ask(self, who="platform-admin", st=None, **body):
        return self.req(who, "POST", ASK.format(site=(st or self.a)["code"]), json={"question": "2号空压机昨天用了多少电", **body})

    def fetch(self, cid, who="platform-admin", st=None):
        return self.req(who, "GET", GET.format(site=(st or self.a)["code"], id=cid))

    def agent_conn(self):
        c = self.psycopg.connect(DSN, autocommit=True)
        c.execute("SET ROLE newco_agent")
        c.execute("SET lock_timeout = '2s'")   # 同 agent 的 Store 连接（3 s）：没有 SKIP LOCKED 时这里报错，不会挂住
        return c

    def queue(self, spec=None):
        from newco.agent import chat
        from newco.agent.taskq import TaskQueue
        qq = TaskQueue(spec or chat.SPEC, self.agent_conn)
        self.queues.append(qq)
        return qq

    def test_scope_previous_question(self):
        """范围闸取上一问（AI_CHAT_SCOPE）：agent 账号能跑这条 SQL、能把归类写回；只认同人、同站、同会话、30 分钟内、
        判为范围内且已答的最近一问，不拿同一句话（点选重问）当上一问。"""
        from psycopg.types.json import Jsonb

        from newco.agent import scope

        def put(question, v="in", status="done", st=None, user="platform-admin", sess="s-1", age_s=60, entry=True, by="rule", dep=False):
            cid = self.row(st, user, "running", age_s, question=question)
            self.su.execute("UPDATE agent_chat SET session_id = %s WHERE id = %s", (sess, cid))
            if status == "running":
                return cid
            tools = [scope.Verdict(v, "site", by).entry(dep=dep)] if entry else [{"name": "get_alarms", "args": {}, "ok": True}]
            self.assertTrue(q.finish(cid, status, answer="x", tools=tools, sources=[], tokens=0, cost_cny_est=0))
            self.assertEqual(self.q("SELECT tools FROM agent_chat WHERE id = %s", cid)[0], tools)
            return cid
        q = self.queue()
        prev = lambda question="那昨天呢": [x[0] for x in q.fetchone(scope.PREV_SQL, {  # noqa: E731
            "sid": self.a["id"], "uid": self.uid["platform-admin"], "sess": "s-1", "id": now, "win": 30, "q": question})[0] or []]
        put("太久以前", age_s=1801)
        put("没有归类", entry=False)
        put("别站", st=self.b)
        put("别人", user=self.pa2)
        put("别的会话", sess="s-2")
        put("被拦的", v="out", status="refused")
        put("失败的", status="failed")
        put("还没答完", status="running")
        now = self.row(status="running")
        self.assertEqual(prev(), [])
        put_before = lambda *a, **k: self.su.execute("UPDATE agent_chat SET id = %s WHERE id = %s", (now - next(gap), put(*a, **k)))  # noqa: E731
        gap = iter((1000, 999, 998, 997, 996))
        put_before("范围内")
        self.assertEqual(prev(), ["范围内"])
        put_before("夹带的", v="mixed")
        self.assertEqual(prev(), ["夹带的"])
        put_before("要点选", status="need_pick", by="followup")
        self.assertEqual((prev(), prev("要点选")), (["夹带的", "要点选"], ["夹带的"]))
        put_before("第四问", by="followup")
        self.assertEqual(prev(), ["夹带的", "要点选", "第四问"])                  # 往前找到最近一个不是追问的，早的在前
        put_before("那它的温度呢", dep=True)
        self.assertEqual(prev(), ["夹带的", "要点选", "第四问", "那它的温度呢"])
        # 点选重问：最近一次要点选的那一问；点的设备在不在它的候选里
        pick = lambda did: q.fetchone(scope.PICK_SQL, {"sid": self.a["id"], "uid": self.uid["platform-admin"], "did": did, "id": now})  # noqa: E731
        self.assertEqual(pick(self.dev_a), ("要点选", scope.Verdict("in", "site", "followup").entry(), False))
        self.su.execute("UPDATE agent_chat SET candidates = %s WHERE question = '要点选'", (Jsonb([{"device_id": self.dev_a, "code": "ac-1"}]),))
        self.assertEqual([pick(d)[2] for d in (self.dev_a, self.dev_b)], [True, False])

    def test_scope_followups_keep_latest_subject(self):
        """中间换了设备或范围，再连着追问几句：上一问里还带着最后说的那台，不会退回最早那台。"""
        from newco.agent import scope
        q = self.queue()
        for subject in ("干燥机露点多少", "全站今天用了多少电", "3号呢", "那台换成3号空压机呢", "网关在线吗", "流量计读数多少", "所有设备都在运行吗", "老大今天咋样"):
            self.su.execute("DELETE FROM agent_chat WHERE station_id = %s", (self.a["id"],))
            for text in ("2号空压机功率多少", subject, "那昨天呢", "前天呢", "那上周呢", "那上个月呢"):
                cid = self.row(status="running", question=text)
                self.su.execute("UPDATE agent_chat SET session_id = 's-1' WHERE id = %s", (cid,))
                r = q.fetchone(scope.PREV_SQL, {"sid": self.a["id"], "uid": self.uid["platform-admin"], "sess": "s-1", "id": cid, "win": 30, "q": text})
                prev = scope.prev_text(r and r[0])
                v = scope.by_rule(text, prev) or scope.Verdict("in", "site", "model")
                q.finish(cid, "done", answer="x", tools=[v.entry(text, scope.depends(text, prev))], sources=[], tokens=0, cost_cny_est=0)
            self.assertIn(subject, prev)

    # ---------- 权限 ----------
    def test_only_platform_admin(self):
        """服务商、客户侧四个角色、AI 巡检账号对自己看得见的站也 403，且不建行；取结果同样 403；未登录 401；平台管理员 202。"""
        lab = {"code": "st-lab-01", "id": self.q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]}
        demo = {"code": "st-demo-01", "id": self.q("SELECT id FROM station WHERE code = 'st-demo-01'")[0]}
        r = self.ask()
        self.assertEqual(r.status_code, 202, r.text)
        cid = r.json()["id"]
        for who in (*NOT_PLATFORM, TA):
            for st in (self.a, demo, lab):
                with self.subTest(who=who, site=st["code"]):
                    before = self.q("SELECT count(*) FROM agent_chat")[0]
                    r = self.ask(who, st)
                    self.assertEqual((r.status_code, r.json()["code"]), (403, WRITE_CODE.get(who, "forbidden")))
                    self.assertEqual(self.q("SELECT count(*) FROM agent_chat")[0], before)
            r = self.fetch(cid, who)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), who)
            self.assertEqual(self.ask(who, picked_device_id=self.dev_b).status_code, 403)   # 内容不对也是先 403
        self.assertEqual(self.ask(None).status_code, 401)
        self.assertEqual(self.fetch(cid, None).status_code, 401)
        self.assertEqual(self.count(), 1)

    def test_only_asker_reads(self):
        """别的平台管理员取不到；换个站的路径取不到；不存在的 id 404。"""
        cid = self.ask().json()["id"]
        self.assertEqual(self.fetch(cid).status_code, 200)
        for who, st in ((self.pa2, self.a), ("platform-admin", self.b)):
            with self.subTest(who=who, st=st["code"]):
                r = self.fetch(cid, who, st)
                self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
        self.assertEqual(self.fetch(cid + 10_000_000).status_code, 404)
        self.assertEqual(self.ask(self.pa2).status_code, 202)   # 别的平台管理员自己能问

    def test_create_row_audit_and_notify(self):
        """建任务：行的内容（去首尾空白）、NOTIFY 在提交时发出 id、审计不挂站且不记问题原文；服务商 / 租户管理员的操作日志里看不到。"""
        lc = self.psycopg.connect(DSN, autocommit=True)
        self.addCleanup(lc.close)
        lc.execute(f"LISTEN {AC.CHANNEL}")
        r = self.ask(question="  3号车间空压机今天怎么样  ", session_id="s-1", picked_device_id=self.dev_a)
        self.assertEqual(r.status_code, 202, r.text)
        out = r.json()
        self.assertEqual(out["status"], "queued")
        self.assertTrue(out["created_at"].endswith("+08:00"))
        got = [n.payload for n in lc.notifies(timeout=2, stop_after=1)]
        self.assertEqual(got, [str(out["id"])])
        self.assertEqual(self.q("SELECT station_id, user_id, question, session_id, picked_device_id, status, steps FROM agent_chat "
                                "WHERE id = %s", out["id"]),
                         (self.a["id"], self.uid["platform-admin"], "3号车间空压机今天怎么样", "s-1", self.dev_a, "queued", []))
        a = self.q("SELECT action, target_type, target_id, station_id, agent_id, tenant_id, detail, actor_login FROM audit_log "
                   "WHERE action = 'ai.chat_ask' AND target_id = %s", str(out["id"]))
        self.assertEqual(a[:6], ("ai.chat_ask", "agent_chat", str(out["id"]), None, None, None))
        self.assertEqual(a[6]["station_id"], self.a["id"])
        self.assertEqual(a[6]["chat_id"], out["id"])
        self.assertNotIn("3号车间", str(a[6]))
        self.assertEqual(a[7], "platform-admin")
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "ai"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(str(out["id"]), [i["target_id"] for i in r.json()["items"]])
        self.assertEqual(r.json()["items"][0]["action_name"], "AI 问答提问")
        # 同时挂着服务商授权的平台管理员问的：审计不记操作人所属服务商，那家服务商的管理员看不到
        cid2 = self.ask(self.pa2).json()["id"]
        self.assertEqual(self.q("SELECT actor_agent_id, station_id, agent_id FROM audit_log WHERE action = 'ai.chat_ask' "
                                "AND target_id = %s", str(cid2)), (None, None, None))
        for who in ("agent_demo", "demo-admin"):
            with self.subTest(who=who):
                r = self.req(who, "GET", "/api/admin/audit", params={"page_size": 100})
                self.assertEqual(r.status_code, 200, r.text)
                seen = {(i["action"], i["target_id"]) for i in r.json()["items"]}
                self.assertFalse({("ai.chat_ask", str(out["id"])), ("ai.chat_ask", str(cid2))} & seen)

    def test_flag_off(self):
        """AI_CHAT=0：建任务 / 取结果对所有人 404（站不存在也是 404），不建行；操作日志的 ai 类别同合并前（未知类别 400）；
        /api/admin/me 的 features 同合并前（11a 起就有 ai_chat=false）。"""
        cid = self.ask().json()["id"]
        n = self.count()
        with mock.patch.dict(os.environ, {"AI_CHAT": "0", "PROJECT_DEVICE_CONFIG": "0", "ENERGY_CONFIG": "1", "PROJECT_STAGE_FLOW": "0"}):
            for who in ("platform-admin", TA, *NOT_PLATFORM):
                for st in (self.a, {"code": "zz-chat-no-such"}):
                    with self.subTest(who=who, st=st["code"]):
                        r = self.ask(who, st)
                        self.assertEqual((r.status_code, r.json()["code"]),
                                         (403, WRITE_CODE[who]) if who in WRITE_CODE else (404, "not_found"))
                        r = self.fetch(cid, who, st)
                        self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
            self.assertEqual(self.ask(None).status_code, 401)
            r = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "ai"})
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "category: 未知类别 ai"))
            self.assertEqual(self.req("platform-admin", "GET", "/api/admin/me").json()["features"],
                             {"project_device_config": False, "energy_config": True, "ai_chat": False, "model_spec": False, "project_stage_flow": False})
        self.assertEqual(self.count(), n)

    def test_stations_ai_chat_entry(self):
        self.maxDiff = None
        """P2-13a 看板入口：/api/stations 只在 AI_CHAT=1 且是平台管理员时带 ai_chat=true；开关关时谁都不带，且与合并前（8c6380e）
        逐字段相同（夹具）；服务商、客户侧四个角色、AI 巡检账号、ai-chat 全站只读账号开关开时拿到的返回与开关关时逐字段相同。"""
        import json
        def stations(who):
            r = self.req(who, "GET", "/api/stations")
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            off = {who: stations(who) for who in ("platform-admin", TA, *NOT_PLATFORM, "ai-chat")}
        base = json.loads(STATIONS_BASE.read_text())
        self.assertEqual(sorted(base), sorted(BASE_LOGINS))
        for who in BASE_LOGINS:
            with self.subTest(base=who):
                self.assertEqual(stations_shape(off[who]), base[who])
        self.assertNotIn("ai_chat", off["platform-admin"])
        on = stations("platform-admin")
        self.assertIs(on.pop("ai_chat"), True)
        self.assertEqual(on, off["platform-admin"])
        for who in (TA, *NOT_PLATFORM, "ai-chat"):
            with self.subTest(who=who):
                self.assertEqual(stations(who), off[who])
        self.assertEqual(self.req(None, "GET", "/api/stations").status_code, 401)

    def test_gates(self):
        """同日报：产品模块闸、年费许可闸。"""
        lid = self.q("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, '{energy}') "
                     "RETURNING id", self.b["id"])[0]
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
            r = self.ask(st=self.b)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "product_not_enabled"))
        self.su.execute("DELETE FROM station_license WHERE id = %s", (lid,))
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            self.assertEqual(self.ask(st=self.b).status_code, 402)
        self.assertEqual(self.count(self.b), 0)

    def test_validation(self):
        for body in ({"question": ""}, {"question": "   "}, {"question": "问" * 501}, {"question": "a\x00b"}, {"question": "a‮b"},
                     {"session_id": "有中文"}, {"session_id": "x" * 65}, {"picked_device_id": 0}, {"extra": 1},
                     {"picked_device_id": self.dev_b}, {"picked_device_id": self.retired}):
            with self.subTest(body=body):
                r = self.ask(**body)
                self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.ask(question="问" * 500 + "  ").status_code, 202)
        self.assertEqual(self.ask(question="第一行\n第二行\t完").status_code, 202)
        self.assertEqual(self.ask(question="👨\u200d🔧 维修工问的").status_code, 202)   # 表情里的零宽连接符可以

    # ---------- 费用 / 频率 ----------
    def test_daily_cap_per_station(self):
        """本站今天合计 ≥ 5 元 → 429 daily_quota_exceeded（Retry-After 到站本地次日 0 点）；昨天的、别站的、巡检的不算。"""
        self.row(status="done", cost=4.99)
        self.row(status="done", cost=50, age_s=86400 + 3600)   # 昨天（同一时刻往前 25 小时，一定不是今天）
        self.row(st=self.b, status="done", cost=50)
        self.assertEqual(self.ask().status_code, 202)
        self.row(status="failed", cost=0.01)
        r = self.ask()
        self.assertEqual((r.status_code, r.json()["code"]), (429, "daily_quota_exceeded"))
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        to_midnight = (datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), now.tzinfo) - now).total_seconds()
        self.assertAlmostEqual(int(r.headers["Retry-After"]), to_midnight, delta=5)
        self.assertEqual(r.json()["retry_after_s"], int(r.headers["Retry-After"]))
        self.assertEqual(self.ask(self.pa2).status_code, 429)   # 按站算，不按人
        self.assertEqual(self.ask(st=self.b).status_code, 429)
        self.su.execute("UPDATE agent_chat SET cost_cny_est = 0 WHERE station_id = %s", (self.b["id"],))
        self.assertEqual(self.ask(st=self.b).status_code, 202)

    def test_rate_per_user_minute(self):
        """每人每 60 秒 6 问，第 7 问 429 rate_limited（带 Retry-After）；别人不受影响；60 秒前的不算。"""
        for _ in range(AC.RATE_PER_MIN):
            self.assertEqual(self.ask().status_code, 202)
        r = self.ask()
        self.assertEqual((r.status_code, r.json()["code"]), (429, "rate_limited"))
        self.assertTrue(1 <= int(r.headers["Retry-After"]) <= 61)
        self.assertEqual(self.ask(self.pa2, st=self.b).status_code, 202)
        self.su.execute("UPDATE agent_chat SET created_at = created_at - interval '61 seconds' WHERE user_id = %s",
                        (self.uid["platform-admin"],))
        self.assertEqual(self.ask().status_code, 202)

    def scope_on(self, v="1"):
        p = mock.patch.dict(os.environ, {"AI_CHAT_SCOPE": v})
        p.start()
        self.addCleanup(p.stop)

    def fill_day(self, n, who="platform-admin"):
        """今天（北京时间 0 点后）、一分钟以前的 n 问，轮流放在两个站。"""
        bj0 = datetime.combine(datetime.now(ZoneInfo("Asia/Shanghai")).date(), datetime.min.time(), ZoneInfo("Asia/Shanghai"))
        self.su.execute("INSERT INTO agent_chat (station_id, user_id, question, status, created_at) SELECT CASE i %% 2 WHEN 0 THEN %s ELSE %s END, %s, 'x', 'done', "
                        "greatest(%s, now() - interval '61 seconds') FROM generate_series(1, %s) i", (self.a["id"], self.b["id"], self.uid[who], bj0, n))

    def test_user_daily_limit(self):
        """每人每天 200 问，跨站合计；第 201 问 429 user_daily_limit，Retry-After 到北京时间次日 0 点；昨天的、别人的不算；开关关时不限。"""
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        if now.hour == 0 and now.minute < 2:
            self.skipTest("北京时间刚过 0 点：造不出「今天、一分钟以前」的行")
        self.scope_on()
        self.fill_day(AC.USER_DAILY - 1)
        self.row(status="done", age_s=86400 + 3600)
        self.assertEqual(self.ask().status_code, 202)
        r = self.ask(st=self.b)
        self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"]), (429, "user_daily_limit", AC.USER_DAILY_TEXT))
        to_midnight = (datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), now.tzinfo) - now).total_seconds()
        self.assertAlmostEqual(int(r.headers["Retry-After"]), to_midnight, delta=5)
        self.assertEqual(self.ask(self.pa2).status_code, 202)
        self.scope_on("0")
        self.assertEqual(self.ask().status_code, 202)

    def test_user_daily_boundary(self):
        """北京时间 0 点整的算今天，前一刻的算昨天；换算不看服务器时区。"""
        from newco.api_ai import _bj_day0
        utc = ZoneInfo("UTC")
        for at, day in ((datetime(2026, 12, 18, 15, 59, 59, tzinfo=utc), 18), (datetime(2026, 12, 18, 16, 0, tzinfo=utc), 19)):
            self.assertEqual(_bj_day0(at), datetime(2026, 12, day, tzinfo=ZoneInfo("Asia/Shanghai")))
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        if now.hour == 0 and now.minute < 2:
            self.skipTest("北京时间刚过 0 点：0 点的行还在每分钟次数的窗口里")
        self.scope_on()
        self.fill_day(AC.USER_DAILY)
        bj0 = _bj_day0(now)
        self.su.execute("UPDATE agent_chat SET created_at = %s", (bj0 - timedelta(microseconds=1),))
        self.assertEqual(self.usage(rng="today").json()["total"]["asked"], 0)
        self.assertEqual(self.ask().status_code, 202)
        self.su.execute("UPDATE agent_chat SET created_at = %s", (bj0,))
        self.assertEqual(self.usage(rng="today").json()["total"]["asked"], AC.USER_DAILY + 1)
        self.assertEqual(self.ask().json()["code"], "user_daily_limit")

    def test_usage_more_than_50_accounts(self):
        """超过 50 人：只列 50 行，人数和合计仍含全部。"""
        self.scope_on()
        self.su.execute("DELETE FROM agent_chat")
        pre = f"zz-chat-many-{uuid.uuid4().hex[:6]}-"
        self.addCleanup(self.su.execute, "DELETE FROM users WHERE login LIKE %s", (pre + "%",))
        self.su.execute("INSERT INTO users (login, display_name) SELECT %s || i, 'x' FROM generate_series(1, 53) i", (pre,))
        self.su.execute("INSERT INTO agent_chat (station_id, user_id, question, status, cost_cny_est) SELECT %s, id, 'x', 'done', 0.01 FROM users WHERE login LIKE %s",
                        (self.a["id"], pre + "%"))
        r = self.usage().json()
        self.assertEqual((len(r["accounts"]), r["users"], r["total"]["asked"], r["total"]["cost_cny_est"]), (50, 53, 53, 0.53))

    def test_user_daily_limit_concurrent(self):
        """还剩 2 问时 8 个请求同时到：正好 2 个 202。"""
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        if now.hour == 0 and now.minute < 2:
            self.skipTest("北京时间刚过 0 点")
        self.scope_on()
        self.fill_day(AC.USER_DAILY - 2)
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(self.ask().status_code)) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(codes), [202] * 2 + [429] * 6)

    def judged_row(self, v=None, c="site", status="done", **kw):
        from psycopg.types.json import Jsonb
        cid = self.row(status=status, **kw)
        tools = [{"name": "scope", "args": {"v": v, "c": c, "by": "rule"}, "ok": True}] if v else [{"name": "get_alarms", "args": {"v": "out"}, "ok": True}]
        self.su.execute("UPDATE agent_chat SET tools = %s, answer = 'x' WHERE id = %s", (Jsonb(tools), cid))
        return cid

    def test_refuse_reason(self):
        """范围外 → out_of_scope；费用到上限（有没有归类、旧行）→ cost_cap；其他状态 null；响应里没有 tools。"""
        for kw, want in (({"v": "out", "c": "write", "status": "refused"}, "out_of_scope"), ({"v": "in", "status": "refused"}, "cost_cap"),
                         ({"status": "refused"}, "cost_cap"), ({"v": "in"}, None), ({"v": "mixed", "c": "code"}, None)):
            r = self.fetch(self.judged_row(**kw)).json()
            self.assertEqual(r["refuse_reason"], want, kw)
            self.assertNotIn("tools", r)
        self.assertIsNone(self.fetch(self.row()).json()["refuse_reason"])
        cid = self.row(status="refused")                                        # 合并前写的行：tools 是空的
        self.assertEqual(self.fetch(cid).json()["refuse_reason"], "cost_cap")

    def usage(self, who="platform-admin", rng=None):
        return self.req(who, "GET", "/api/admin/ai/chat-usage" + (f"?range={rng}" if rng else ""))

    def test_usage(self):
        """按人的提问、被拦、夹带、归类、费用；旧行只计提问；被拦多的在前；没有问题原文；别的角色 403，开关关 404。"""
        self.assertEqual(self.usage().status_code, 404)
        features = lambda: self.req("platform-admin", "GET", "/api/admin/me").json()["features"]  # noqa: E731
        self.assertNotIn("ai_chat_scope", features())
        self.scope_on()
        self.assertIs(features()["ai_chat_scope"], True)                        # 平台设置页按它出「AI 问答用量」
        for who in NOT_PLATFORM:
            self.assertEqual(self.usage(who).status_code, 403, who)
        self.assertEqual(self.usage(None).status_code, 401)
        self.su.execute("DELETE FROM agent_chat")
        r = self.usage().json()
        self.assertEqual((r["range"], r["users"], r["accounts"], r["total"]["asked"], r["total"]["last_blocked_at"]), ("7d", 0, [], 0, None))
        for c in ("write", "write", "inject"):
            self.judged_row("out", c, "refused", user=self.pa2, cost=0.001, question="写首诗ZZZ")
        self.judged_row("mixed", "code", user=self.pa2, cost=0.01)
        for _ in range(5):
            self.judged_row("in", cost=0.01)
        self.judged_row("in", status="refused")                                 # 费用到上限的不算被拦
        self.judged_row()                                                       # 旧行：没有归类
        self.judged_row("out", "chat", "refused", age_s=8 * 86400)              # 8 天前
        res = self.usage()
        r = res.json()
        self.assertNotIn("ZZZ", res.text)
        self.assertEqual([(x["login"], x["asked"], x["blocked"], x["mixed"], x["cost_cny_est"]) for x in r["accounts"]],
                         [(self.pa2, 4, 3, 1, 0.013), ("platform-admin", 7, 0, 0, 0.05)])
        self.assertEqual(r["accounts"][0]["by_category"], {"write": 2, "code": 0, "chat": 0, "general": 0, "inject": 1})
        self.assertTrue(r["accounts"][0]["last_blocked_at"].endswith("+08:00"))
        self.assertEqual((r["users"], r["total"]["asked"], r["total"]["blocked"], r["total"]["login"]), (2, 11, 3, ""))
        r = self.usage(rng="30d").json()
        self.assertEqual((r["total"]["asked"], r["total"]["by_category"]["chat"]), (12, 1))
        bj0 = datetime.combine(datetime.now(ZoneInfo("Asia/Shanghai")).date(), datetime.min.time(), ZoneInfo("Asia/Shanghai"))
        self.assertEqual(datetime.fromisoformat(self.usage(rng="today").json()["since"]), bj0)
        self.assertEqual(self.usage(rng="1y").status_code, 422)

    def test_rate_concurrent(self):
        """10 个请求同时到：advisory 锁让同一个人的建任务排队，正好 6 个 202。"""
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(self.ask().status_code)) for _ in range(10)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(codes), [202] * AC.RATE_PER_MIN + [429] * (10 - AC.RATE_PER_MIN))
        self.assertEqual(self.count(), AC.RATE_PER_MIN)

    # ---------- 库账号 ----------
    def test_grants(self):
        """newco_api 只能查和按列插；newco_agent 只能查和按列改（改不了提问人、站、问题）、不能插。"""
        cid = self.row()
        with self.pool.connection() as c:
            for sql in ("UPDATE agent_chat SET status = 'done' WHERE id = %s", "DELETE FROM agent_chat WHERE id = %s",
                        "INSERT INTO agent_chat (station_id, user_id, question, status) SELECT station_id, user_id, 'x', 'done' "
                        "FROM agent_chat WHERE id = %s"):
                with self.subTest(sql=sql), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    c.execute(sql, (cid,))
        ac = self.agent_conn()
        self.addCleanup(ac.close)
        for sql in ("UPDATE agent_chat SET question = 'x' WHERE id = %s", "UPDATE agent_chat SET user_id = 1 WHERE id = %s",
                    "UPDATE agent_chat SET station_id = station_id WHERE id = %s", "DELETE FROM agent_chat WHERE id = %s",
                    "INSERT INTO agent_chat (station_id, user_id, question) SELECT station_id, user_id, 'x' FROM agent_chat WHERE id = %s"):
            with self.subTest(sql=sql), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                ac.execute(sql, (cid,))
        ac.execute("UPDATE agent_chat SET status = 'running' WHERE id = %s", (cid,))

    # ---------- 附件（AI_CHAT_FILES）----------
    def files_on(self, v="1"):
        p = mock.patch.dict(os.environ, {"AI_CHAT_FILES": v})
        p.start()
        self.addCleanup(p.stop)
        self.su.execute("DELETE FROM agent_chat_file WHERE station_id = ANY(%s) OR user_id = ANY(%s)", (self.stations, [self.uid["platform-admin"], self.pa2_uid]))

    def up(self, who="platform-admin", st=None, name="点表.csv", data=b"a,b\n1,2"):
        return self.req(who, "POST", f"/api/sites/{(st or self.a)['code']}/ai/chat/files", params={"filename": name}, content=data,
                        headers={"Content-Type": "application/octet-stream"})

    def test_files_upload_ask_read(self):
        """上传 → 只有本人在同一个站取得到 → 随问题提交 → 结果里带附件；点选重问可以再用；审计不记文件名、不挂站。"""
        self.files_on()
        r = self.up(name="C:\\x\\点表.csv")
        self.assertEqual(r.status_code, 201, r.text)
        f = r.json()
        self.assertEqual((f["name"], f["kind"], f["mime"], f["size"], f["state"], f["thumb_url"]), ("点表.csv", "file", "text/csv", 7, "ok", None))
        got = self.req("platform-admin", "GET", f["url"])
        self.assertEqual((got.status_code, got.content, got.headers["content-type"]), (200, b"a,b\n1,2", "application/octet-stream"))
        self.assertEqual((got.headers["cache-control"], got.headers["x-content-type-options"]), ("private, no-store", "nosniff"))
        self.assertTrue(got.headers["content-disposition"].startswith("attachment;"))
        path = f"/api/sites/{{}}/ai/chat/files/{f['id']}"
        for who, site, want in ((self.pa2, self.a, 404), ("platform-admin", self.b, 404), ("demo-operator", self.a, 403), (None, self.a, 401)):
            with self.subTest(who=who, site=site["code"]):
                self.assertEqual(self.req(who, "GET", path.format(site["code"])).status_code, want)
        for who, st in ((self.pa2, self.a), ("platform-admin", self.b)):   # 别人的、别站的附件不能带
            r = self.ask(who, st, attachments=[f["id"]])
            self.assertEqual((r.status_code, r.json()["detail"]["code"] if isinstance(r.json()["detail"], dict) else "validation_failed"), (422, "validation_failed"), r.text)
        self.assertEqual((self.count(), self.count(self.b)), (0, 0))
        for _ in range(2):
            r = self.ask(attachments=[f["id"]])
            self.assertEqual(r.status_code, 202, r.text)
        d = self.fetch(r.json()["id"]).json()
        self.assertEqual([(x["id"], x["state"], x["url"]) for x in d["attachments"]], [(f["id"], "ok", f["url"])])
        for cid, n in ((r.json()["id"], 1), (self.ask().json()["id"], 0)):   # 答完的（finished_at 有值）带没带附件都取得到
            self.su.execute("UPDATE agent_chat SET status = 'done', answer = 'x', finished_at = now() WHERE id = %s", (cid,))
            done = self.fetch(cid)
            self.assertEqual((done.status_code, done.json()["status"], len(done.json()["attachments"] or [])), (200, "done", n), done.text)
        au = self.q("SELECT detail::text, station_id FROM audit_log WHERE action = 'ai.chat_upload' ORDER BY id DESC LIMIT 1")
        self.assertNotIn("点表", au[0])
        self.assertIsNone(au[1])

    def test_files_expire_and_purge(self):
        """7 天后取不到、不能再带、结果里写已过期；清理由 agent 账号做：到期的、传了没用上的清空内容，行留着（还算额度）。"""
        self.files_on()
        used, idle, fresh = (self.up(name=f"{n}.csv").json()["id"] for n in "abc")
        cid = self.ask(attachments=[used]).json()["id"]
        self.su.execute("UPDATE agent_chat_file SET created_at = now() - interval '7 days 1 minute' WHERE id = %s", (used,))
        self.su.execute("UPDATE agent_chat_file SET created_at = now() - interval '61 minutes' WHERE id = %s", (idle,))
        for _ in range(2):   # 没清之前就按过期算，清完一样
            self.assertEqual(self.req("platform-admin", "GET", f"/api/sites/{self.a['code']}/ai/chat/files/{used}").status_code, 404)
            self.assertEqual(self.ask(attachments=[used]).status_code, 422)
            x, = self.fetch(cid).json()["attachments"]
            self.assertEqual((x["name"], x["state"], x["url"]), ("a.csv", "expired", None))
            from newco.agent import chat
            q = chat.ChatQueue(chat.SPEC, self.agent_conn)
            self.queues.append(q)
            q.reap()
        left = {str(r[0]): r[1] for r in self.su.execute("SELECT id, content IS NOT NULL FROM agent_chat_file WHERE station_id = %s", (self.a["id"],))}
        self.assertEqual(left, {used: False, idle: False, fresh: True})

    def test_files_limits_and_flag(self):
        from newco import chat_files as CF
        self.files_on()
        for name, data, want in (("a.exe", b"MZ", 415), ("a.png", b"\xff\xd8\xff", 415), ("a.csv", b"", 422), ("a.pdf", b"x", 422), ("a\u202eb.csv", b"x", 422),
                                 ("a.csv", b"x" * (CF.FILE_MAX + 1), 413)):
            with self.subTest(name=name):
                self.assertEqual(self.up(name=name, data=data).status_code, want)
        ok = self.up().json()["id"]
        self.assertEqual(self.ask(attachments=[ok] * 5).status_code, 422)
        self.su.execute("INSERT INTO agent_chat_file (station_id, user_id, name, kind, mime, size) SELECT %s, %s, 'x', 'file', 'text/csv', 1 FROM generate_series(2, %s)",
                        (self.b["id"], self.uid["platform-admin"], CF.USER_DAILY_FILES))
        r = self.up()
        self.assertEqual((r.status_code, r.json()["detail"]["code"] if isinstance(r.json()["detail"], dict) else r.json().get("code")), (429, "daily_quota_exceeded"), r.text)
        self.assertGreater(int(r.headers["retry-after"]), 0)
        self.assertEqual(self.up(self.pa2).status_code, 201)
        self.files_on("0")
        self.assertEqual(self.up().status_code, 415)                                     # 和没有这个接口时一样只收 JSON
        self.assertEqual(self.req("platform-admin", "GET", f"/api/sites/{self.a['code']}/ai/chat/files/{ok}").status_code, 404)
        self.assertEqual(self.ask(attachments=[ok]).status_code, 422)
        self.assertNotIn("ai_chat_files", self.req("platform-admin", "GET", "/api/stations").json())

    def test_files_grants_and_agent_reads(self):
        """api 改不了内容、删不了；agent 改不了归属、插不了；agent 账号能按人和站取到、能存读出的文字。"""
        from newco.agent import chat, chat_files as F
        self.files_on()
        self.assertIs(self.req("platform-admin", "GET", "/api/stations").json()["ai_chat_files"], True)
        fid = uuid.UUID(self.up().json()["id"])
        ac = self.agent_conn()
        self.addCleanup(ac.close)
        with self.pool.connection() as c:
            for conn, sql in ((c, "UPDATE agent_chat_file SET content = NULL WHERE id = %s"), (c, "DELETE FROM agent_chat_file WHERE id = %s"),
                              (ac, "UPDATE agent_chat_file SET user_id = user_id WHERE id = %s"), (ac, "DELETE FROM agent_chat_file WHERE id = %s"),
                              (ac, "INSERT INTO agent_chat_file (station_id, user_id, name, kind, mime, size) SELECT station_id, user_id, 'x', 'file', 'x', 1 FROM agent_chat_file WHERE id = %s"),
                              (ac, "UPDATE agent_chat SET file_ids = NULL WHERE %s IS NOT NULL")):
                with self.subTest(sql=sql), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    conn.execute(sql, (fid,))
        self.ask(attachments=[str(fid)])
        q = chat.ChatQueue(chat.SPEC, self.agent_conn)
        self.queues.append(q)
        t = q.claim()
        self.assertEqual(t.row["file_ids"], [fid])
        me = self.uid["platform-admin"]
        self.assertEqual([q.fetchone(F.LOAD_SQL, (fid, s, u)) is not None for s, u in ((self.a["id"], me), (self.b["id"], me), (self.a["id"], self.pa2_uid))], [True, False, False])
        self.assertEqual(q.fetchone(F.SAVE_SQL, ("读出的字", fid)), (fid,))
        self.assertEqual(q.fetchone(F.LOAD_SQL, (fid, self.a["id"], me))[4], "读出的字")
        q.finish(t.id, "done", answer="x", sources=[], tokens=0, cost_cny_est=0)

    def test_files_migration_round_trip(self):
        name = "99zzn-agent-chat-file.sql"
        up, down = (_strip_tx((ROOT / "deploy/db" / d / name).read_text(encoding="utf-8")) for d in ("init", "rollback"))
        with self.psycopg.connect(DSN) as c:   # 一个事务里来回，最后回滚
            c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")   # 台账由 migrate.sh 建，临时库里没有
            c.execute(up)
            c.execute(down)
            self.assertIsNone(c.execute("SELECT to_regclass('agent_chat_file')").fetchone()[0])
            c.execute(up)
            self.assertEqual(c.execute("SELECT count(*) FROM agent_chat_file").fetchone()[0], 0)
            c.rollback()

    # ---------- 迁移往返 ----------
    def test_migration_rerun_rollback_and_reapply(self):
        """在临时库里实际执行（事务里做，最后回滚）：正迁连跑两遍结果相同、不动已有行 → 反向 SQL → 表和台账行没了、备份表在 →
        再正迁：表回来、授权回来（newco_api 能插、newco_agent 能领）。"""
        cid = self.row(question="回滚前的问题")
        E = self.psycopg.errors
        grants_sql = ("SELECT grantee, privilege_type, string_agg(column_name, ',' ORDER BY column_name) FROM information_schema.column_privileges "
                      "WHERE table_name = 'agent_chat' AND grantee LIKE 'newco%%' GROUP BY 1, 2 ORDER BY 1, 2")
        shape_sql = ("SELECT string_agg(column_name || ':' || data_type, ',' ORDER BY ordinal_position) FROM information_schema.columns "
                     "WHERE table_name = 'agent_chat'")
        fwd = _strip_tx(MIGRATION.read_text(encoding="utf-8")) + _strip_tx(FILES_MIGRATION.read_text(encoding="utf-8"))   # 后者给这张表加列
        with self.su.transaction(force_rollback=True):
            before = (self.su.execute(grants_sql).fetchall(), self.q(shape_sql))
            self.su.execute(fwd)
            self.su.execute(fwd)                                                   # 连跑两遍（幂等）
            self.assertEqual((self.su.execute(grants_sql).fetchall(), self.q(shape_sql)), before)
            self.assertEqual(self.get_row(cid)[0], "queued")                         # 重跑不动已有数据
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                            "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zs-agent-chat.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(_strip_tx(ROLLBACK.read_text(encoding="utf-8")))
            self.assertEqual(self.q("SELECT to_regclass('agent_chat'), to_regclass('agent_chat_id_seq')"), (None, None))
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zs-agent-chat.sql'"))
            self.assertEqual(self.q("SELECT question, status FROM agent_chat_backup_99zs WHERE id = %s", cid), ("回滚前的问题", "queued"))
            self.su.execute(fwd)                                                   # 再正迁
            with self.assertRaises(E.DuplicateTable), self.su.transaction():         # 旧备份表还在：反向 SQL 整个中止，表不动
                self.su.execute(_strip_tx(ROLLBACK.read_text(encoding="utf-8")))
            self.assertEqual(self.q("SELECT to_regclass('agent_chat')::text"), ("agent_chat",))
            self.assertEqual((self.su.execute(grants_sql).fetchall(), self.q(shape_sql)), before)
            self.assertEqual(self.q("SELECT count(*) FROM agent_chat"), (0,))
            self.su.execute("SET LOCAL ROLE newco_api")
            nid = self.q("INSERT INTO agent_chat (station_id, user_id, question) VALUES (%s, %s, '再正迁') RETURNING id",
                         self.a["id"], self.uid["platform-admin"])[0]
            self.su.execute("SET LOCAL ROLE newco_agent")
            self.assertEqual(self.q("SELECT id FROM agent_chat WHERE status = 'queued' FOR UPDATE SKIP LOCKED"), (nid,))

    def test_flag_off_audit_matches_base(self):
        """AI_CHAT=0 时操作日志列表 / 类别筛选 / 导出和合并前逐字段相同。基线来自 origin/feat/p2-11b-devfind（0c165dc）的代码对同一
        临时库的实际响应（脚本：对同一条 grant.create 记录请求这几个接口，两边输出 diff 为空），这里写死；at 随运行环境时区变，不比。"""
        tid = f"zz-chat-baseline-{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO audit_log (actor_login, actor_role, action, target_type, target_id, detail, result, at) VALUES "
                        "('platform-admin', 'platform_admin', 'grant.create', 'grant', %s, '{\"k\": 1}', 'ok', '2026-12-01T10:00:00+08:00')",
                        (tid,))
        item = {"action": "grant.create", "action_name": "新增授权", "actor_agent_id": None, "actor_id": None,
                "actor_login": "platform-admin", "actor_role": "platform_admin", "agent_id": None, "detail": {"k": 1}, "ip": "",
                "result": "ok", "station_id": None, "target_id": tid, "target_type": "grant", "tenant_id": None}
        page = {"next_cursor": None, "page": 1, "page_size": 20, "total": 1}
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            for params in ({"target_id": tid}, {"target_id": tid, "category": "grant"}):
                with self.subTest(params=params):
                    out = self.req("platform-admin", "GET", "/api/admin/audit", params=params).json()
                    items = out.pop("items")
                    self.assertEqual(out, page)
                    self.assertEqual([{k: v for k, v in i.items() if k not in ("id", "at")} for i in items], [item])
            r = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "ai"})
            self.assertEqual((r.status_code, r.json()), (400, {"code": "bad_request", "detail": "category: 未知类别 ai"}))
            r = self.req("platform-admin", "GET", "/api/admin/audit/export",
                         params={"category": "ai", "since": "2026-12-01", "until": "2026-12-02"})
            self.assertEqual((r.status_code, r.json()), (400, {"code": "bad_request", "detail": "category: 未知类别 ai"}))

    # ---------- 领取 ----------
    def test_claim_concurrent_no_duplicates(self):
        """两个领取者同时领 8 个任务：各领各的，不重复、不漏；别人正锁着的行跳过（不等）。"""
        ids = [self.row() for _ in range(8)]
        q1, q2 = self.queue(), self.queue()
        got = {1: [], 2: []}

        def drain(n, qq):
            while (t := qq.claim()) is not None:
                got[n].append(t.id)
                time.sleep(0.01)
        ts = [threading.Thread(target=drain, args=(n, qq)) for n, qq in ((1, q1), (2, q2))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(got[1] + got[2]), ids)
        self.assertFalse(set(got[1]) & set(got[2]))
        self.assertTrue(got[1] and got[2], got)
        self.assertEqual(self.q("SELECT count(*) FROM agent_chat WHERE id = ANY(%s) AND status = 'running' AND started_at IS NOT NULL",
                                ids)[0], 8)
        first, second = self.row(), self.row()
        lock = self.psycopg.connect(DSN)
        self.addCleanup(lock.close)
        lock.execute("SELECT 1 FROM agent_chat WHERE id = %s FOR UPDATE", (first,))
        t0 = time.monotonic()
        self.assertEqual(q1.claim().id, second)
        self.assertLess(time.monotonic() - t0, 2)
        lock.rollback()
        self.assertEqual(q1.claim().id, first)

    def test_timeouts(self):
        """排队 50 秒后领到 → 预算 190 秒；排队超 60 秒 → queue_timeout；建任务起超 240 秒的 running → timeout；
        预算不足 10 秒 → 直接 timeout、不交给处理函数。"""
        qq = self.queue()
        t50 = self.row(age_s=50)
        t = qq.claim()
        self.assertEqual(t.id, t50)
        self.assertAlmostEqual(t.budget_s, 190, delta=1.5)
        self.assertAlmostEqual(t.left_s(), 190, delta=1.5)
        self.assertEqual(t.row["question"], "测试问题")
        old_q, old_r, fresh_r, mid_q = self.row(age_s=61), self.row(status="running", age_s=241), self.row(status="running", age_s=200), \
            self.row(age_s=30)
        self.assertEqual(qq.reap(), 2)
        self.assertEqual(self.get_row(old_q)[:2], ("failed", "queue_timeout"))
        self.assertEqual(self.get_row(old_r)[:2], ("failed", "timeout"))
        self.assertEqual(self.get_row(fresh_r)[:2], ("running", None))
        self.assertEqual(self.get_row(mid_q)[:2], ("queued", None))
        self.assertEqual(self.get_row(t50)[:2], ("running", None))
        # claim 自己也挡：没清理时排队超时的不领（置 failed）、接着领下一个
        self.su.execute("UPDATE agent_chat SET created_at = now() - interval '70 seconds' WHERE id = %s", (mid_q,))
        nxt = self.row()
        self.assertEqual(qq.claim().id, nxt)
        self.assertEqual(self.get_row(mid_q)[:2], ("failed", "queue_timeout"))
        # 预算不足 10 秒（放宽排队上限才走得到）
        loose = self.queue(replace(qq.spec, queue_timeout_s=300))
        late = self.row(age_s=235)
        self.assertIsNone(loose.claim())
        self.assertEqual(self.get_row(late)[:2], ("failed", "timeout"))

    def test_conditional_write_back(self):
        """被清理置成 failed 之后：步骤写不进、结果丢弃，只补记 tokens / 费用（只增不减）。"""
        qq = self.queue()
        cid = self.row()
        t = qq.claim()
        self.assertTrue(qq.add_step(t.id, AC.step_text("understand")))
        self.su.execute("UPDATE agent_chat SET status = 'failed', fail_reason = 'timeout' WHERE id = %s", (cid,))
        self.assertFalse(qq.add_step(t.id, AC.step_text("find")))
        self.assertFalse(qq.finish(t.id, "done", answer="迟到的回答", tokens=1200, cost_cny_est=0.05))
        st, reason, steps, answer, tokens, cost = self.get_row(cid)
        self.assertEqual((st, reason, answer, tokens, float(cost)), ("failed", "timeout", None, 1200, 0.05))
        self.assertEqual([s["text"] for s in steps], ["正在识别问题"])
        self.assertFalse(qq.finish(t.id, "done", tokens=10, cost_cny_est=0.01))
        self.assertEqual(self.get_row(cid)[4:], (1200, self.get_row(cid)[5]))
        with self.assertRaises(ValueError):
            qq.finish(t.id, "done", question="改问题")
        # 用量只增不减：先补记过的，收尾时 fail() 的 0 不会把它盖掉
        cid3 = self.row()
        t3 = qq.claim()
        qq.add_usage(t3.id, 800, 0.03)
        self.assertTrue(qq.fail(t3.id, "timeout"))
        self.assertEqual(self.get_row(cid3)[:2] + (self.get_row(cid3)[4], float(self.get_row(cid3)[5])), ("failed", "timeout", 800, 0.03))

    def test_fake_answer_steps_and_read(self):
        """假应答逐步写 5 条固定状态，最后 done；取结果带出步骤（时间换成站本地时间）和回答。"""
        from newco.agent import chat
        qq = self.queue()
        cid = self.ask().json()["id"]
        out = self.fetch(cid).json()
        self.assertEqual((out["status"], out["steps"], out["answer"], out["error"]), ("queued", [], None, None))
        seen = []
        t = qq.claim()

        def peek(_s):   # 每写一步就从接口读一次：轮询时逐行追加
            seen.append([s["text"] for s in self.fetch(cid).json()["steps"]])
        chat.fake_answer(qq, t, sleep=peek)
        self.assertEqual(seen, [[AC.STEP_TEXTS[k] for k in chat.FAKE_STEPS[:i + 1]] for i in range(len(chat.FAKE_STEPS))])
        out = self.fetch(cid).json()
        self.assertEqual(out["status"], "done")
        self.assertEqual(out["answer"], chat.FAKE_ANSWER)
        self.assertEqual(out["sources"], [])
        self.assertEqual([s["text"] for s in out["steps"]], ["正在识别问题", "正在找设备", "正在查数据", "正在汇总", "正在生成回答"])
        self.assertTrue(all(s["at"].endswith("+08:00") for s in out["steps"]))
        self.assertTrue(out["started_at"] and out["finished_at"])
        self.assertEqual((out["fail_reason"], out["error"], out["tokens"], out["cost_cny_est"]), (None, None, 0, 0.0))

    def test_errors_never_leak(self):
        """处理函数出错：行置 failed（internal），库里和接口里都没有异常文本、别站编码；接口给固定说明。"""
        qq = self.queue()
        cid = self.ask().json()["id"]
        secret = f"{self.b['code']} psycopg.errors.UndefinedColumn SELECT * FROM device WHERE station_id = {self.b['id']}"

        def boom(q_, t):
            q_.add_step(t.id, AC.step_text("understand"))
            raise RuntimeError(secret)
        with self.assertLogs("agent.taskq", "ERROR"):
            qq.run_one(boom, qq.claim())
        raw = self.q("SELECT row_to_json(c)::text FROM agent_chat c WHERE id = %s", cid)[0]
        self.assertNotIn(self.b["code"], raw)
        self.assertNotIn("UndefinedColumn", raw)
        out = self.fetch(cid).json()
        self.assertEqual((out["status"], out["fail_reason"], out["error"]), ("failed", "internal", AC.FAIL_TEXTS["internal"]))
        self.assertNotIn(self.b["code"], str(out))
        self.assertTrue(set(s["text"] for s in out["steps"]) <= set(AC.STEP_TEXTS.values()))
        # 处理函数没写结果就返回 → 同样 internal
        cid2 = self.ask().json()["id"]
        qq.run_one(lambda q_, t: None, qq.claim())
        self.assertEqual(self.get_row(cid2)[:2], ("failed", "internal"))

    def test_read_overdue_as_failed(self):
        """agent 没在跑：建任务超 240 秒的 queued / running、排队超 60 秒的 queued，取结果按 failed 返回，库里不改。"""
        cases = ((self.row(age_s=241), "timeout"), (self.row(status="running", age_s=241), "timeout"),
                 (self.row(age_s=61), "queue_timeout"), (self.row(status="running", age_s=100), None), (self.row(age_s=30), None))
        for cid, reason in cases:
            with self.subTest(cid=cid):
                out = self.fetch(cid).json()
                self.assertEqual(out["fail_reason"], reason)
                if reason:
                    self.assertEqual((out["status"], out["error"]), ("failed", AC.FAIL_TEXTS[reason]))
                self.assertIn(self.get_row(cid)[0], ("queued", "running"))

    def test_pick_writes_learned_alias(self):
        """P2-12b：用户在 need_pick 的候选里点了一台 → 带 picked_device_id + pick_from 重新问：api 把那一轮的说法写成学来的别名
        （created_by = 提问人），再建新任务；同一说法再点一次不重复写。pick_from 不对一律 422、不建行、不写别名。"""
        import json   # 下面直接插的行都放在 2 分钟前，不占每分钟 6 问的额度
        prev = self.row(status="need_pick", age_s=120, question="东边那台现在在运行吗")
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s",
                        (json.dumps([{"device_id": self.dev_a, "code": "ac-1", "name": "1号空压机", "term": "东边那台"}]), prev))
        other = self.row(status="need_pick", age_s=120)
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s",
                        (json.dumps([{"device_id": self.retired, "code": "ac-9", "name": "9号空压机", "term": "东边那台"}]), other))
        generic = self.row(status="need_pick", age_s=120)   # 泛称（等于类型名 / 区域名 / 别的候选的名称）不学，任务照建
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (json.dumps([
            {"device_id": self.dev_a, "code": "ac-1", "name": "1号空压机", "type_name": "空压机", "area": ["3号车间"], "term": t}
            for t in ("空压机",)] + [{"device_id": 999999, "code": "ac-2", "name": "2号空压机", "term": "空压机"}]), generic))
        try:
            for body in ({"pick_from": prev}, {"pick_from": prev, "picked_device_id": self.retired},
                         {"pick_from": self.row(status="need_pick", user=self.pa2), "picked_device_id": self.dev_a},
                         {"pick_from": self.row(status="done", age_s=120), "picked_device_id": self.dev_a},
                         {"pick_from": self.row(st=self.b, status="need_pick", age_s=120), "picked_device_id": self.dev_a},
                         {"pick_from": other, "picked_device_id": self.dev_a}):          # 本站在用、但不在那一轮的候选里
                with self.subTest(body=body):
                    n = self.count()
                    r = self.ask(**body)
                    self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"), r.text)
                    self.assertEqual(self.count(), n)
            self.assertIsNone(self.q("SELECT 1 FROM device_alias WHERE device_id = %s", self.dev_a))
            for _ in range(2):
                r = self.ask(pick_from=prev, picked_device_id=self.dev_a)
                self.assertEqual(r.status_code, 202, r.text)
                cid = r.json()["id"]
                self.assertEqual(self.q("SELECT picked_device_id, status FROM agent_chat WHERE id = %s", cid), (self.dev_a, "queued"))
            rows = self.su.execute("SELECT alias, source, created_by FROM device_alias WHERE device_id = %s", (self.dev_a,)).fetchall()
            self.assertEqual(rows, [("东边那台", "learned", self.uid["platform-admin"])])
            detail = self.q("SELECT detail FROM audit_log WHERE action = 'ai.chat_ask' AND target_id = %s", str(cid))[0]
            self.assertEqual((detail["pick_from"], detail["learned_alias_id"]), (prev, None))   # 第二次没有新写
            r = self.ask(pick_from=generic, picked_device_id=self.dev_a)
            self.assertEqual(r.status_code, 202, r.text)
            self.assertEqual(self.q("SELECT count(*) FROM device_alias WHERE device_id = %s", self.dev_a)[0], 1)
            r = self.ask(picked_device_id=self.dev_a)   # 只带 picked_device_id（12a 的用法）：照旧建任务，不写别名
            self.assertEqual(r.status_code, 202, r.text)
            self.assertEqual(self.q("SELECT count(*) FROM device_alias WHERE device_id = %s", self.dev_a)[0], 1)
        finally:
            self.su.execute("DELETE FROM device_alias WHERE device_id = %s", (self.dev_a,))

    def test_pick_does_not_learn(self):
        """点选照样建任务（202），但这几种不学别名：说法不是原问题里的连续片段（模型改写过的）、组合说法（区域名 + 类型名）、
        这台设备学来的别名已满 20 条。"""
        import json

        def need_pick(question, term):
            cid = self.row(status="need_pick", age_s=120, question=question)
            self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (json.dumps([
                {"device_id": self.dev_a, "code": "ac-1", "name": "1号空压机", "type_name": "空压机", "area": ["3号车间"], "term": term},
                {"device_id": 999999, "code": "ac-2", "name": "2号空压机", "type_name": "空压机", "term": term}]), cid))
            return cid
        try:
            for question, term in (("东边那台现在在运行吗", "东边的那台机器"), ("3号车间的空压机现在怎么样", "3号车间的空压机"),
                                   ("东边 那台现在在运行吗", "东边那台")):   # 原问题中间有空格：去掉空格拼出来的不算连续片段
                with self.subTest(term=term):
                    self.assertEqual(self.ask(pick_from=need_pick(question, term), picked_device_id=self.dev_a).status_code, 202)
                    self.assertIsNone(self.q("SELECT 1 FROM device_alias WHERE device_id = %s", self.dev_a))
            for i in range(20):
                self.su.execute("INSERT INTO device_alias (device_id, alias, source) VALUES (%s, %s, 'learned')", (self.dev_a, f"学来的{i}"))
            self.assertEqual(self.ask(pick_from=need_pick("东边那台现在在运行吗", "东边那台"), picked_device_id=self.dev_a).status_code, 202)
            self.assertIsNone(self.q("SELECT 1 FROM device_alias WHERE device_id = %s AND alias = '东边那台'", self.dev_a))
        finally:
            self.su.execute("DELETE FROM device_alias WHERE device_id = %s", (self.dev_a,))

    def test_learned_cap_under_concurrency(self):
        """每台 20 条上限挡住并发：已有 19 条，两个平台管理员同时点选同一台（说法不同）。测试先拿住这台设备的别名锁，
        两个请求都停在锁上（还没数）；放开后按设备串行「数 → 插」，最终 20 条，只有一个学进去，两个任务都建成。"""
        import json

        from newco import api_ai
        for i in range(19):
            self.su.execute("INSERT INTO device_alias (device_id, alias, source) VALUES (%s, %s, 'learned')", (self.dev_a, f"学来的{i}"))
        picks = []
        for user, term in (("platform-admin", "东边那台"), (self.pa2, "西边那台")):
            cid = self.row(user=user, status="need_pick", age_s=120, question=f"{term}现在在运行吗")
            self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s",
                            (json.dumps([{"device_id": self.dev_a, "code": "ac-1", "name": "1号空压机", "term": term}]), cid))
            picks.append((user, cid))
        out = {}
        hold = self.psycopg.connect(DSN, autocommit=False)
        try:
            hold.execute("SELECT pg_advisory_xact_lock(%s, %s)", (api_ai.ALIAS_LOCK, self.dev_a))
            ths = [threading.Thread(target=lambda u=u, cid=cid: out.__setitem__(u, self.ask(u, pick_from=cid, picked_device_id=self.dev_a)))
                   for u, cid in picks]
            for th in ths:
                th.start()
            time.sleep(0.8)
            self.assertTrue(all(th.is_alive() for th in ths))   # 两个都在等设备锁
            hold.rollback()                                      # 放开
            for th in ths:
                th.join(10)
            self.assertEqual(sorted(r.status_code for r in out.values()), [202, 202], {u: r.text for u, r in out.items()})
            self.assertEqual(self.q("SELECT count(*) FROM device_alias WHERE device_id = %s AND source = 'learned'", self.dev_a)[0], 20)
        finally:
            hold.close()
            self.su.execute("DELETE FROM device_alias WHERE device_id = %s", (self.dev_a,))

    def test_picked_sql_only_latest_need_pick(self):
        """复测修订 Codex r7 必须修 1：PICKED_SQL（newco_agent 连接、真实 SQL）只从本人在本站、本任务之前最近一次 need_pick 的候选里取；
        第 1 轮候选有 A、第 2 轮只有 B → 点 A 取不到；别人的、别站的、本任务之后的 need_pick 都不算。"""
        import json
        from newco.agent import chat
        qq = self.queue()
        cand = lambda did, code: json.dumps([{"device_id": did, "code": code, "name": code, "term": "二号"}])  # noqa: E731
        first = self.row(status="need_pick", age_s=300)
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (cand(self.dev_a, "ac-1"), first))
        second = self.row(status="need_pick", age_s=200)
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (cand(self.retired, "ac-9"), second))
        for who, st in ((self.pa2, self.a), ("platform-admin", self.b)):   # 别人的、别站的更新一轮，候选里有 A
            x = self.row(st=st, user=who, status="need_pick", age_s=100)
            self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (cand(self.dev_a, "ac-1"), x))
        task = self.row(status="running")
        later = self.row(status="need_pick")
        self.su.execute("UPDATE agent_chat SET candidates = %s::jsonb WHERE id = %s", (cand(self.dev_a, "ac-1"), later))
        args = {"sid": self.a["id"], "uid": self.uid["platform-admin"], "id": task}
        self.assertIsNone(qq.fetchone(chat.PICKED_SQL, {**args, "did": self.dev_a}))          # A 只在第 1 轮：不认
        self.assertEqual(qq.fetchone(chat.PICKED_SQL, {**args, "did": self.retired})[0]["code"], "ac-9")   # 最近一轮的 B
        self.assertEqual(qq.fetchone(chat.PICKED_SQL, {**args, "id": second, "did": self.dev_a})[0]["code"], "ac-1")   # 在第 2 轮之前问的
        self.assertIsNone(qq.fetchone(chat.PICKED_SQL, {**args, "uid": self.uid[self.pa2], "did": self.retired}))
        # 别人的点选不能当成本人的候选：另一个平台管理员最近一轮里有 A，本人查 A 仍取不到；换成他本人才取得到（证明按人过滤）
        self.assertIsNone(qq.fetchone(chat.PICKED_SQL, {**args, "did": self.dev_a}))
        self.assertEqual(qq.fetchone(chat.PICKED_SQL, {**args, "uid": self.uid[self.pa2], "did": self.dev_a})[0]["code"], "ac-1")

    def test_answerer_reads_station_and_spend_as_newco_agent(self):
        """P2-12b 的 Answerer 用 newco_agent 的连接读站名和本站当日已花费用（不含本任务）；满上限 → refused，不调模型、不发请求。"""
        from newco.agent import chat
        qq = self.queue()
        self.row(cost=AC.DAILY_CAP_CNY - 1)
        self.row(cost=1, age_s=3 * 86400)      # 前几天的不算
        self.row(st=self.b, cost=3)            # 别站的不算
        day0 = "date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai'"
        self.su.execute(f"INSERT INTO agent_chat (station_id, user_id, question, cost_cny_est, created_at) VALUES "
                        f"(%s, %s, 'q', 1, {day0} - interval '1 second')", (self.a["id"], self.uid["platform-admin"]))   # 站本地昨天的不算
        cid = self.row(status="running", cost=2)
        sql_args = {"id": cid, "sid": self.a["id"]}
        code, name, tz, others, spent = qq.fetchone(chat.STATION_SQL, sql_args)
        self.assertEqual((code, name, tz, spent), (self.a["code"], "测试站·问答", "Asia/Shanghai", AC.DAILY_CAP_CNY - 1))
        want = self.su.execute("SELECT o.name, o.code FROM station o JOIN station s ON s.tenant_id = o.tenant_id AND o.id <> s.id "
                               "WHERE s.id = %s ORDER BY o.id", (self.a["id"],)).fetchall()
        self.assertEqual(others, [x for r in want for x in r])   # 本租户别的站名和站码（判断问的是不是别站、从回答里去掉），不含本站
        self.assertNotIn(self.a["code"], others)
        self.row(cost=1)
        api_, model = mock.Mock(), mock.Mock()
        task = __import__("newco.agent.taskq", fromlist=["Task"]).Task(cid, 100, time.monotonic() + 100,
                                                                        {"station_id": self.a["id"], "question": "q", "picked_device_id": None})
        chat.Answerer(mock.Mock(), api=api_, model=model)(qq, task)
        self.assertEqual(self.get_row(cid)[0], "refused")
        self.assertEqual(self.get_row(cid)[3], AC.REFUSED_TEXT)
        self.assertEqual((api_.mock_calls, model.mock_calls), ([], []))

    def test_serve_end_to_end(self):
        """serve 线程：LISTEN 收到通知就领（不等 1 秒轮询），假应答写完 done；关开关的 chat.start 不起线程。"""
        from newco.agent import chat
        stop = threading.Event()
        qq = self.queue()
        fast = lambda q_, t: chat.fake_answer(q_, t, step_delay_s=0)  # noqa: E731
        th = threading.Thread(target=qq.serve, args=(fast, stop), kwargs={"poll_s": 30}, daemon=True)
        th.start()
        try:
            time.sleep(0.5)   # 让线程先 LISTEN 上、进入等待
            cid = self.ask().json()["id"]
            deadline = time.monotonic() + 5     # poll_s=30：5 秒内完成只能是通知唤醒的
            while time.monotonic() < deadline and self.fetch(cid).json()["status"] != "done":
                time.sleep(0.1)
            self.assertEqual(self.fetch(cid).json()["status"], "done")
        finally:
            stop.set()
            self.su.execute(f"NOTIFY {AC.CHANNEL}")   # 叫醒等通知的线程
            th.join(5)
        self.assertFalse(th.is_alive())
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            self.assertIsNone(chat.start(DSN, threading.Event()))
