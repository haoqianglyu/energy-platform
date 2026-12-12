"""P1-20 点表上传预演（规划 3.9）：newco/pollplan.py 轮询块合并 + POST /api/admin/models/profile-plan。

纯逻辑用例直接跑；接口用例（越权、超大请求、限流）要 TEST_DB_DSN（scripts/test-db.sh / CI 建临时库）。
"""
import os
import random
import unittest

from newco import api  # noqa: F401  先加载 api（api_admin_models 由它挂载）
from newco import api_admin_models as M
from newco import device_types, pointmap, pollplan, registry
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
ROLES6 = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin",
          "lab": "site_manager", "demo-operator": "operator", "viewer": "viewer"}


def pt(addr, key, typ="uint16", **kw):
    """一行测点，单位按字典给（不在字典里的键给空单位）。"""
    return {"addr": addr, "key": key, "type": typ, "unit": device_types.KEYS.get(key, ("",))[0], **kw}


def uniq(addrs, typ="uint16", **kw):
    """一串地址，测点键各不相同（字典里的键用完了就用不在字典里的键，只看轮询块时无所谓）。"""
    keys = list(device_types.KEYS)
    return [{"addr": a, "key": keys[i] if i < len(keys) else f"x{i}", "type": typ,
             "unit": device_types.KEYS[keys[i]][0] if i < len(keys) else "", **kw} for i, a in enumerate(addrs)]


def blocks(r):
    return [(p["fc"], p["start"], p["count"]) for p in r["polls"]]


class PollMergeTest(unittest.TestCase):
    def test_contiguous_one_block(self):
        r = pollplan.plan(uniq([0, 1, 2]))
        self.assertEqual(blocks(r), [(3, 0, 3)])
        self.assertTrue(all(x["included"] and not x["errors"] for x in r["rows"]), r["rows"])
        self.assertEqual(r["errors"], [])

    def test_gap_splits(self):
        r = pollplan.plan(uniq([0, 1, 5, 6, 3]))
        self.assertEqual(blocks(r), [(3, 0, 2), (3, 3, 1), (3, 5, 2)])

    def test_125_limit(self):
        r = pollplan.plan(uniq(range(130)))
        self.assertEqual(blocks(r), [(3, 0, 125), (3, 125, 5)])
        # float32 正好卡在边界：前 62 个占 0–123，第 63 个占 124–125，放不下就整个挪到下一块，不拆开
        r = pollplan.plan(uniq(range(0, 128, 2), typ="float32"))
        self.assertEqual(blocks(r), [(3, 0, 124), (3, 124, 4)])
        self.assertTrue(all(p["count"] <= pollplan.MAX_REGS for p in r["polls"]))
        r = pollplan.plan(uniq(range(125)))
        self.assertEqual(blocks(r), [(3, 0, 125)])

    def test_fc_separate(self):
        rows = uniq([0, 1, 2, 3])
        rows[2]["fc"], rows[3]["fc"] = 4, 4
        rows[1]["fc"] = None   # 不填按 03
        r = pollplan.plan(rows)
        self.assertEqual(blocks(r), [(3, 0, 2), (4, 2, 2)])

    def test_type_width(self):
        r = pollplan.plan([pt(0, "p_total", "float32"), pt(3, "i"), pt(2, "u", "int16")])
        self.assertEqual(blocks(r), [(3, 0, 4)])
        self.assertEqual([p["addr"] for p in r["content"]["points"]], [0, 3, 2])
        # float32 占两个寄存器：0 的 float32 和 1 的 uint16 重叠
        r = pollplan.plan([pt(0, "p_total", "float32"), pt(1, "u")])
        self.assertEqual(r["rows"][1]["included"], False)
        self.assertIn("重叠", r["rows"][1]["errors"][0])

    def test_interval_separate(self):
        rows = uniq([0, 1, 2, 3])
        for x in rows[:2]:
            x["interval_s"] = 1
        for x in rows[2:]:
            x["interval_s"] = 60
        r = pollplan.plan(rows)
        self.assertEqual([(p["start"], p["count"], p.get("interval_s")) for p in r["polls"]], [(0, 2, 1), (2, 2, 60)])
        self.assertTrue(all(p.interval_s in (1, 60) for p in pointmap._load_templates({"templates": {"t": r["content"]}})["t"].polls))

    def test_overlap_any_fc(self):
        rows = [pt(10, "u"), {**pt(10, "i"), "fc": 4}, pt(11, "freq")]
        r = pollplan.plan(rows)
        self.assertEqual([x["included"] for x in r["rows"]], [True, False, True])
        self.assertIn("和第 1 行重叠", r["rows"][1]["errors"][0])
        self.assertEqual(r["rows"][0]["errors"], [], "先收下的那行没问题，只报后来重叠的那行")
        self.assertEqual(blocks(r), [(3, 10, 2)])

    def test_row_problems(self):
        rows = [pt(0, "u", "int32", row=7), {**pt(1, "i"), "fc": 1, "row": 8}, {**pt(2, "freq"), "addr": None, "row": 9},
                pt(70000, "p_total", "float32", row=10), pt(65535, "p_a", "float32", row=11), pt(3, "volt_x", row=12),
                {**pt(4, "u_ab"), "unit": "kV", "row": 13}, pt(5, "u", row=14), {**pt(6, "u_bc"), "scale": 0, "row": 15},
                {**pt(7, "u_ca"), "range": [5, 1], "row": 16}, {**pt(8, "i_a"), "addr": True, "row": 17}]
        r = pollplan.plan(rows)
        got = {x["row"]: (x["included"], " ".join(x["errors"])) for x in r["rows"]}
        self.assertEqual(got[7][0], False)
        self.assertIn("暂不支持", got[7][1])
        self.assertIn("功能码 1 不支持", got[8][1])
        self.assertFalse(got[8][0])
        self.assertFalse(got[9][0])
        self.assertIn("地址缺失", got[9][1])
        self.assertFalse(got[10][0])
        self.assertFalse(got[11][0])
        self.assertIn("超出 0xFFFF", got[11][1])
        self.assertEqual(got[12][0], True)      # 测点键不在字典：能存草稿，发布前要改
        self.assertIn("KEYS", got[12][1])
        self.assertIn("单位", got[13][1])
        self.assertTrue(got[13][0])
        self.assertIn("倍率不能是 0", got[15][1])
        self.assertFalse(got[15][0], "倍率 0 发布校验和网关都不拦，必须挡在点表外")
        self.assertIn("range", got[16][1])
        self.assertFalse(got[17][0])
        # 第 14 行和第 7 行同一个 u：第 7 行没放进点表，所以第 14 行不算重复
        self.assertEqual(got[14], (True, ""))
        self.assertTrue(r["errors"], "发布校验应把字典问题也列出来")
        self.assertEqual(r["stats"]["rows"], len(rows))

    def test_dedup_after_overlap(self):
        """被重叠排除的行不占测点键：后面地址没问题的同键行照常放进点表（「不导入」不会误丢好行）。同一起始地址时文件里先出现的留下。"""
        r = pollplan.plan([pt(0, "p_total", "float32", row=1), pt(1, "i", row=2), pt(5, "i", row=3)])
        self.assertEqual([x["included"] for x in r["rows"]], [True, False, True])
        self.assertIn("重叠", r["rows"][1]["errors"][0])
        self.assertEqual(r["rows"][2]["errors"], [])
        r = pollplan.plan([pt(0, "p_total", "float32", row=1), pt(0, "u", row=2)])
        self.assertEqual([x["included"] for x in r["rows"]], [True, False])
        self.assertIn("和第 1 行重叠", r["rows"][1]["errors"][0])

    def test_key_format_is_row_problem(self):
        r = pollplan.plan([pt(0, "温度", row=7), pt(1, "u", row=8)])
        self.assertFalse(r["rows"][0]["included"])
        self.assertIn("只能用字母", r["rows"][0]["errors"][0])
        self.assertEqual(r["gateway_errors"], [])

    def test_limits_match_cfgcheck(self):
        """上限字面量和网关白名单 cfgcheck 一致（cfgcheck 里是闭包，取不出数值，用边界值核对）。"""
        from newco import cfgcheck
        T, P, PL = cfgcheck.TEMPLATE, cfgcheck.POINT, cfgcheck.POLL
        self.assertTrue(T["polls"]([{}] * pollplan.MAX_POLLS) and not T["polls"]([{}] * (pollplan.MAX_POLLS + 1)))
        self.assertTrue(T["points"]([{}] * pollplan.MAX_POINTS) and not T["points"]([{}] * (pollplan.MAX_POINTS + 1)))
        self.assertTrue(PL["interval_s"](pollplan.MIN_INTERVAL_S) and not PL["interval_s"](pollplan.MIN_INTERVAL_S * 0.9))
        self.assertTrue(P["scale"](pollplan.MAX_SCALE) and not P["scale"](pollplan.MAX_SCALE * 1.1))
        self.assertTrue(PL["count"](pollplan.MAX_REGS) and not PL["count"](pollplan.MAX_REGS + 1))
        for k in ("u", "a.b-c_1", "x" * 64, "x" * 65, "温度", "a b", "", "a/b"):
            self.assertEqual(bool(pollplan.KEY_RE.fullmatch(k)), bool(P["key"](k)), k)

    def test_duplicate_key(self):
        r = pollplan.plan([pt(0, "u", row=3), pt(5, "u", row=4)])
        self.assertEqual([x["included"] for x in r["rows"]], [True, False])
        self.assertIn("和第 3 行重复", r["rows"][1]["errors"][0])

    def test_content_shape_and_publishable(self):
        rows = [pt(4097, "freq_hz", scale=0.01, interval_s=1, range=[0, 50], note="运行频率"),
                pt(4098, "i", scale=0.01, interval_s=1), pt(63241, "run_hours", counter=True, interval_s=60)]
        r = pollplan.plan(rows, "cdab", "某手册 V1")
        c = r["content"]
        self.assertEqual((c["byte_order"], c["manual"]), ("CDAB", "某手册 V1"))
        self.assertEqual(c["points"][0], {"key": "freq_hz", "addr": 4097, "type": "uint16", "unit": "Hz", "scale": 0.01,
                                          "range": [0, 50], "note": "运行频率"})
        self.assertEqual(c["points"][2]["counter"], True)
        self.assertNotIn("scale", c["points"][2])
        self.assertEqual(r["errors"], [])
        self.assertEqual(registry.validate_profile(c), [])
        self.assertEqual(r["stats"], {"rows": 3, "points": 3, "polls": 2, "registers": 3})

    def test_gateway_limits(self):
        """块数 > 64、测点 > 512、读周期 < 0.1 s、倍率超 ±1e9：发布校验不查，网关收配置会拒，预演要提前报。"""
        keys = list(device_types.KEYS)
        r = pollplan.plan([pt(i * 3, keys[i]) for i in range(len(keys))])
        self.assertEqual(r["gateway_errors"], [])
        rows = [{"addr": i * 2, "key": f"k{i}", "type": "uint16", "unit": ""} for i in range(65)]
        r = pollplan.plan(rows)
        self.assertEqual(len(r["polls"]), 65)
        self.assertIn("超过网关上限 64", r["gateway_errors"][0])
        rows = [{"addr": i, "key": f"k{i}", "type": "uint16", "unit": ""} for i in range(513)]
        self.assertTrue(any("超过网关上限 512" in e for e in pollplan.plan(rows)["gateway_errors"]))
        self.assertFalse(any("超过网关上限 64" in e for e in pollplan.plan(rows[:512])["gateway_errors"]))
        r = pollplan.plan([pt(0, "u", interval_s=0.05), pt(1, "i", scale=2e9), pt(2, "freq", interval_s=0.1)])
        self.assertEqual([x["included"] for x in r["rows"]], [False, False, True])
        self.assertIn("读周期不能小于 0.1 秒", r["rows"][0]["errors"])
        self.assertIn("倍率超出 ±1e9", r["rows"][1]["errors"])
        self.assertEqual(r["gateway_errors"], [])

    def test_bad_byte_order(self):
        r = pollplan.plan([pt(0, "u")], "XYZW")
        self.assertNotIn("byte_order", r["content"])
        self.assertIn("字节序", r["errors"][0])

    def test_all_rows_bad(self):
        r = pollplan.plan([pt(0, "u", "bit")])
        self.assertEqual(r["polls"], [])
        self.assertIn("points 不能为空", r["errors"])

    def test_random_invariants(self):
        """随机测点：每个放进点表的测点恰好在一个同功能码的块里、块不重叠、每块 ≤ 125、块里没有空着的寄存器。"""
        rnd = random.Random(20261210)
        for _ in range(200):
            rows = []
            for i in range(rnd.randint(1, 300)):
                rows.append({"addr": rnd.randint(0, 400), "key": f"k{i}", "type": rnd.choice(["uint16", "int16", "float32"]),
                             "unit": "", "fc": rnd.choice([3, 4, None]), "interval_s": rnd.choice([None, 1, 5])})
            r = pollplan.plan(rows)
            used = {}
            for p in r["content"]["points"]:
                for a in range(p["addr"], p["addr"] + pointmap.REG_COUNT[p["type"]]):
                    self.assertNotIn(a, used)
                    used[a] = p
            regs = set()
            for pl in r["polls"]:
                self.assertLessEqual(pl["count"], pollplan.MAX_REGS)
                for a in range(pl["start"], pl["start"] + pl["count"]):
                    self.assertIn(a, used, f"块 {pl} 读了没人用的寄存器 {a}")
                    self.assertNotIn(a, regs)
                    regs.add(a)
            self.assertEqual(set(used), regs)
            t = pointmap._load_templates({"templates": {"t": r["content"]}})["t"]   # 网关同一段解析能读：每个测点都被覆盖
            for pl in t.polls:
                for p in pl.points:
                    self.assertEqual(sum(1 for q in t.polls if p in q.points), 1)


class PlanRateTest(unittest.TestCase):
    def setUp(self):
        M._plan_calls.clear()

    def tearDown(self):
        M._plan_calls.clear()

    def test_limit_per_user(self):
        n, _ = M.PLAN_RATE
        for _ in range(n):
            M._plan_rate(1)
        with self.assertRaises(ApiError) as e:
            M._plan_rate(1)
        self.assertEqual((e.exception.status_code, e.exception.code), (429, "rate_limited"))
        self.assertIn("Retry-After", e.exception.headers)
        M._plan_rate(2)   # 别人不受影响

    def test_window_slides(self):
        n, win = M.PLAN_RATE
        for _ in range(n):
            M._plan_rate(1)
        q = M._plan_calls[1]
        for i in range(len(q)):
            q[i] -= win   # 都过了窗口
        M._plan_rate(1)


@unittest.skipUnless(DSN, "需要 TEST_DB_DSN")
class PlanApiDbTest(unittest.TestCase):
    URL = "/api/admin/models/profile-plan"

    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in ROLES6:
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                       ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def setUp(self):
        M._plan_calls.clear()

    def post(self, who, body, **kw):
        self.client.cookies.clear()
        return self.client.post(self.URL, json=body, cookies={self.auth.COOKIE: self.tokens[who]} if who else {}, **kw)

    BODY = {"byte_order": "ABCD", "points": [{"row": 4, "addr": 4097, "key": "freq_hz", "type": "uint16", "unit": "Hz"},
                                             {"row": 5, "addr": 4098, "key": "i", "type": "uint16", "unit": "A"}]}

    def test_six_roles(self):
        """权限同导入点表草稿：只有平台管理员；服务商（型号库只读）和客户侧 403；未登录 401。不写库、不记审计。"""
        audits = self.su.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        for who, role in ROLES6.items():
            with self.subTest(role=role):
                r = self.post(who, self.BODY)
                self.assertEqual(r.status_code, 200 if role == "platform_admin" else 403, r.text)
        self.assertEqual(self.post(None, self.BODY).status_code, 401)
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log").fetchone()[0], audits)

    def test_ok_shape(self):
        r = self.post("platform-admin", self.BODY).json()
        self.assertEqual(r["polls"], [{"fc": 3, "start": 4097, "count": 2, "interval_s": None}])
        self.assertEqual([x["row"] for x in r["rows"]], [4, 5])
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["content"]["byte_order"], "ABCD")

    def test_point_types_ext_switch(self):
        """P2-27a：开关关时 uint32 / bit 标「暂不支持」、不进点表；开时收下（bit 0–15 之外仍 422）。"""
        from unittest import mock
        body = {"points": [{"row": 2, "addr": 0, "key": "energy_imp_kwh", "type": "uint32", "unit": "kWh"},
                           {"row": 3, "addr": 2, "key": "run", "type": "uint16", "unit": "", "bit": 0}]}
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "0"}):
            r = self.post("platform-admin", body).json()
            self.assertEqual([x["included"] for x in r["rows"]], [False, False])
            self.assertIn("按位取值（bit）暂不支持", r["rows"][1]["errors"])
            self.assertEqual(self.post("platform-admin", self.BODY).json()["content"]["points"][0],
                             {"key": "freq_hz", "addr": 4097, "type": "uint16", "unit": "Hz"})   # 老类型的结果不多带 bit
        with mock.patch.dict(os.environ, {"POINT_TYPES_EXT": "1"}):
            r = self.post("platform-admin", body).json()
            self.assertEqual([x["included"] for x in r["rows"]], [True, True])
            self.assertEqual(r["content"]["points"][1]["bit"], 0)
            bad = {"points": [dict(body["points"][1], bit=16)]}
            self.assertEqual(self.post("platform-admin", bad).status_code, 422)

    def test_too_many_rows_and_bad_fields(self):
        big = {"points": [{"addr": i, "key": "u", "type": "uint16"} for i in range(M.MAX_PLAN_ROWS + 1)]}
        self.assertEqual(self.post("platform-admin", big).status_code, 422)
        self.assertEqual(self.post("platform-admin", {"points": []}).status_code, 422)
        self.assertEqual(self.post("platform-admin", {"points": [{"addr": 1, "evil": 1}]}).status_code, 422)
        self.assertEqual(self.post("platform-admin", {"points": [{"addr": 1, "note": "x" * 301}]}).status_code, 422)
        # NaN / Infinity（Python 的 json 认这两个字面量）被字段约束挡掉，不会进到计算里。注意：全局 422 处理器回显 input 时
        # 序列化不了 NaN，现在会变成 500（老问题，所有带浮点字段的接口都这样，不在本 PR 修），所以这里只断言没有算出结果
        from fastapi.testclient import TestClient
        c = TestClient(api.app, raise_server_exceptions=False)
        for bad in ('{"points": [{"addr": 1, "range": [NaN, 1]}]}', '{"points": [{"addr": 1, "scale": Infinity}]}',
                    '{"points": [{"addr": 1, "interval_s": NaN}]}'):
            r = c.post(self.URL, content=bad, headers={"content-type": "application/json"},
                       cookies={self.auth.COOKIE: self.tokens["platform-admin"]})
            self.assertIn(r.status_code, (422, 500), bad)

    def test_body_too_large(self):
        pad = "x" * 300
        body = {"manual": "m", "points": [{"addr": i, "key": "u", "type": "uint16", "note": pad[:300]} for i in range(900)]}
        r = self.post("platform-admin", body)
        self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"))
        self.assertEqual(self.post("agent_demo", body).status_code, 403, "先鉴权再判大小")

    def test_rate_limited(self):
        n, _ = M.PLAN_RATE
        for _ in range(n):
            self.assertEqual(self.post("platform-admin", self.BODY).status_code, 200)
        r = self.post("platform-admin", self.BODY)
        self.assertEqual((r.status_code, r.json()["code"]), (429, "rate_limited"))
        self.assertTrue(r.headers.get("Retry-After"))
