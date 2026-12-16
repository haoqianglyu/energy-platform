"""P2-28a 点表 AI 导入：文件白名单（纯函数）、上传 / 列表 / 详情 / 取消接口（越权 6 个角色 + AI 巡检 + 全站只读、开关关 404 和
合并前基线、开关关时畸形请求也 404、费用和条数上限（含并发）、取消状态机和取消后的预占、审计）。迁移和库账号授权见 test_profile_import_migration_db.py。库用例要 TEST_DB_DSN，没设时跳过。
"""
import importlib.util
import io
import json
import os
import threading
import unittest
import uuid
import zipfile
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import auth
from newco import profile_import as PI

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
NOT_PLATFORM = ("agent_demo", "demo-admin", "east", "demo-operator", "viewer", "ai-agent", "ai-chat")
TA = "zz-imp-ta"   # 能写的租户管理员（demo-admin 是只读演示账号，写请求先被中间件拦）
WRITE_CODE = {"demo-admin": "readonly_account", "ai-chat": "readonly_account"}   # 只读账号的写请求先被中间件拦
URL = "/api/admin/profile-imports"


def ooxml(main: str, *extra: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in ("[Content_Types].xml", main, *extra):
            z.writestr(n, "<x/>")
    return b.getvalue()


def encrypted(data: bytes) -> bytes:
    """把 zip 每个条目的加密标志（通用标志位 0x1）置位：本地头偏移 6、中央目录偏移 8。"""
    b = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = b.find(sig)
        while i >= 0:
            b[i + off] |= 1
            i = b.find(sig, i + 4)
    return bytes(b)


class ProfileImportPureTest(unittest.TestCase):
    def test_flag_compose_and_caps(self):
        for v, want in (("", False), ("0", False), ("true", False), ("1", True)):
            with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": v}):
                self.assertIs(PI.enabled(), want)
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("PROFILE_AI_IMPORT", None)
            self.assertIs(PI.enabled(), False)
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("PROFILE_AI_IMPORT: ${PROFILE_AI_IMPORT:-0}", compose)
        self.assertEqual(PI.caps(), {"run_cap_cny": 2.0, "daily_cap_cny": 10.0, "daily_max_uploads": 50.0})

    def test_check_file(self):
        xlsx, docx = ooxml("xl/workbook.xml"), ooxml("word/document.xml")
        for name, data, mime in (("a.xlsx", xlsx, "spreadsheetml"), ("A.DOCX", docx, "wordprocessingml"), ("a.pdf", b"%PDF-1.7\n", "pdf"),
                                 ("a.csv", "地址,名称\n".encode("gbk"), "csv"), ("a.csv", b"\xef\xbb\xbfkey,addr\n", "csv")):
            self.assertIn(mime, PI.check_file(name, data))
        for name, data in (("a.xlsm", xlsx), ("a.xls", b"\xd0\xcf\x11\xe0"), ("a.txt", b"x"), ("a.xlsx", b""),
                           ("a.xlsx", ooxml("xl/workbook.xml", "xl/vbaProject.bin")), ("a.docx", xlsx), ("a.xlsx", b"\xd0\xcf\x11\xe0..."),
                           ("a.xlsx", b"PK\x03\x04broken"), ("a.pdf", b"<html>"), ("a.csv", b"a\x00b"), ("a.csv", xlsx),
                           ("a.csv", b"\xff\xfe\xff"), ("a.pdf", b"%PDF-" + b"0" * PI.MAX_BYTES)):
            with self.subTest(name=name, head=data[:12]), self.assertRaises(ValueError):
                PI.check_file(name, data)
        for name, data, why in (("a.xlsx", encrypted(xlsx), "加密"), ("a.docx", encrypted(docx), "加密"),
                                ("a.docx", ooxml("word/document.xml", *(f"x/{i}" for i in range(PI.MAX_ZIP_ENTRIES))), "条目")):
            with self.assertRaisesRegex(ValueError, why):
                PI.check_file(name, data)
        self.assertIn("spreadsheetml", PI.check_file("a.xlsx", ooxml("xl/workbook.xml", *(f"x/{i}" for i in range(PI.MAX_ZIP_ENTRIES - 2)))))
        self.assertEqual(PI.clean_filename(" C:\\docs\\点表.xlsx "), "点表.xlsx")
        for bad in ("", "  ", "a\nb.csv", "x" * 201):
            with self.assertRaises(ValueError):
                PI.clean_filename(bad)

    def test_octet_stream_only_for_upload_when_on(self):
        h = {"content-type": "application/octet-stream", "content-length": "3"}
        for on, path, want in (("0", URL, 415), ("1", URL, None), ("1", URL + "/1/cancel", 415), ("1", "/api/admin/models", 415)):
            with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": on}):
                got = auth.write_request_problem("POST", path, h, frozenset())
                self.assertEqual(got and got[0], want, (on, path))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProfileImportDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=6, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        cls.pa2 = f"zz-imp-pa2-{uuid.uuid4().hex[:6]}"
        uid = cls.q("INSERT INTO users (login, display_name) VALUES (%s, '另一个平台管理员') RETURNING id", cls.pa2)[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, role) VALUES (%s, 'platform_admin')", (uid,))
        cls.su.execute("DELETE FROM users WHERE login = %s", (TA,))
        uid = cls.q("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', %s, %s) RETURNING id", TA, TA)[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'tenant_admin')", (uid,))
        cls.tokens = {}
        for login in ("platform-admin", cls.pa2, TA, *NOT_PLATFORM):
            cls.tokens[login] = tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(tok), login))
        bid = cls.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        cls.mid = cls.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES ('power_meter', %s, %s) RETURNING id",
                        bid, f"ZZ-IMP-{uuid.uuid4().hex[:8]}")[0]
        cls.vid = cls.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", cls.mid)[0]
        cls.agent_id = cls.q("SELECT id FROM agent ORDER BY id LIMIT 1")[0]

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM profile_import WHERE model_id = %s", (cls.mid,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([auth.token_hash(t) for t in cls.tokens.values()],))
        cls.su.execute("DELETE FROM users WHERE login = ANY(%s)", ([cls.pa2, TA],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def setUp(self):
        self.su.execute("DELETE FROM profile_import")   # 全平台每天合计：每条用例从空表起
        p = mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "1"})
        p.start()
        self.addCleanup(p.stop)

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def up(self, who="platform-admin", name="点表.csv", data=b"key,addr\nu,0\n", **params):
        p = {"model_id": self.mid, "variant_id": self.vid, "filename": name, "confirm": "true", **params}
        return self.req(who, "POST", URL, params=p, content=data, headers={"Content-Type": "application/octet-stream"})

    def row(self, status="saved", cost=0, age_h=0, agent=False, started=False):
        return self.q("INSERT INTO profile_import (model_id, variant_id, agent_id, filename, mime, size, sha256, status, cost_cny, created_at, "
                      "started_at) VALUES (%s, %s, %s, 'a.csv', 'text/csv', 1, repeat('0', 64), %s, %s, now() - make_interval(hours => %s), "
                      "CASE WHEN %s THEN now() END) RETURNING id",
                      self.mid, self.vid, self.agent_id if agent else None, status, cost, age_h, started)[0]

    def assert_until_midnight(self, r):
        """「明天再传」的 Retry-After（头和 retry_after_s 一致）到北京时间次日 0 点，允许几秒误差。"""
        tz = ZoneInfo("Asia/Shanghai")
        now = datetime.now(tz)
        want = (datetime.combine(now.date() + timedelta(days=1), time(0), tz) - now).total_seconds()
        self.assertEqual(r.json()["retry_after_s"], int(r.headers["Retry-After"]))
        self.assertLessEqual(abs(r.json()["retry_after_s"] - want), 5)

    def held(self) -> float:
        """当天全平台的占用（同 _create 的算法）。"""
        return float(self.q(f"SELECT coalesce(sum(CASE WHEN {PI.HELD_SQL} THEN greatest(cost_cny, 2) ELSE cost_cny END), 0) "
                            "FROM profile_import WHERE agent_id IS NULL AND created_at >= date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') "
                            "AT TIME ZONE 'Asia/Shanghai'")[0])

    def cancel(self, pid):
        return self.req("platform-admin", "POST", f"{URL}/{pid}/cancel", json={"confirm": True})

    def test_upload_detail_list_audit(self):
        r = self.up(scope=" 第 2 页 ")
        self.assertEqual(r.status_code, 201, r.text)
        out = r.json()
        self.assertEqual((out["status"], out["mime"], out["size"], out["scope"], out["filename"]), ("uploaded", "text/csv", 13, "第 2 页", "点表.csv"))
        self.assertEqual(self.q("SELECT content, agent_id FROM profile_import_file JOIN profile_import ON id = import_id WHERE id = %s",
                                out["id"]), (b"key,addr\nu,0\n", None))
        d = self.req(self.pa2, "GET", f"{URL}/{out['id']}").json()   # 平台管理员都能看
        self.assertEqual(({k: d[k] for k in out}, d["extracted"]), (out, None))
        self.assertEqual([i["id"] for i in self.req("platform-admin", "GET", URL, params={"status": "uploaded"}).json()["items"]], [out["id"]])
        self.assertEqual(self.req("platform-admin", "GET", URL, params={"status": "saved"}).json(), {"items": [], "page": 1, "page_size": 20, "total": 0})
        a = self.q("SELECT actor_login, actor_agent_id, station_id, detail FROM audit_log WHERE action = 'model.import_upload' "
                   "AND target_id = %s", str(out["id"]))
        self.assertEqual(a[:3], ("platform-admin", None, None))
        self.assertEqual(a[3]["sha256"], out["sha256"])
        self.assertNotIn("key,addr", json.dumps(a[3]))

    def test_detail_leaves_out_the_raw_reply(self):
        pid, res = self.row("need_review"), {"rows": [], "calls": [{"chunk": 1, "pass": 1, "out": "模型原话"}]}
        self.su.execute("UPDATE profile_import SET result = %s WHERE id = %s", (json.dumps(res), pid))
        self.assertEqual(self.req("platform-admin", "GET", f"{URL}/{pid}").json()["result"], {"rows": [], "calls": [{"chunk": 1, "pass": 1}]})
        self.assertEqual(self.q("SELECT result FROM profile_import WHERE id = %s", pid)[0], res)   # 库里留着

    def test_only_platform_admin(self):
        pid = self.up().json()["id"]
        for who in (*NOT_PLATFORM, TA):
            with self.subTest(who=who):
                for r in (self.up(who), self.req(who, "POST", f"{URL}/{pid}/cancel", json={"confirm": True})):
                    self.assertEqual((r.status_code, r.json()["code"]), (403, WRITE_CODE.get(who, "forbidden")))
                for path in (URL, f"{URL}/{pid}"):
                    self.assertEqual(self.req(who, "GET", path).status_code, 403)
        self.assertEqual([self.up(None).status_code, self.req(None, "GET", URL).status_code], [401, 401])
        self.assertEqual(self.q("SELECT count(*), min(status) FROM profile_import"), (1, "uploaded"))

    def test_validation(self):
        other = self.q("SELECT id FROM model_variant WHERE model_id <> %s LIMIT 1", self.mid)[0]
        for kw, code in (({"confirm": "false"}, 422), ({"name": "a.xlsm"}, 422), ({"name": "a.xlsx"}, 422), ({"variant_id": other}, 422),
                         ({"model_id": 2**40}, 404), ({"data": b""}, 422), ({"data": b"x" * (PI.MAX_BYTES + 1)}, 413)):
            with self.subTest(kw=list(kw)):
                self.assertEqual(self.up(**kw).status_code, code)
        # 不带 Content-Length 的分块请求体：读到超过 8 MB 就停，413
        for size in (PI.MAX_BYTES + 1, 9 * 1024 * 1024):
            with self.subTest(chunked=size):
                r = self.up(data=(b"a" * min(1 << 20, size - i) for i in range(0, size, 1 << 20)))
                self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"))
        self.assertEqual(self.q("SELECT count(*) FROM profile_import")[0], 0)

    def test_daily_cap_platform_wide(self):
        """当天已花 + 没结束的按 2 元预占 + 这一次 2 元 > 10 元就拒；昨天的、服务商的不算；换一个平台管理员也拒。"""
        self.row(cost=5.5)
        self.row(status="running", cost=0.5)                  # 预占 2 元
        self.row(cost=50, age_h=25), self.row(cost=50, agent=True)
        self.row(cost=50, age_h=-25)                           # 次日的行（零点前开始的事务等锁时别人已插入）不算进当天
        self.assertEqual(self.up().status_code, 201)          # 5.5 + 2 + 0 + 2 = 9.5
        r = self.up(self.pa2)                                  # 5.5 + 2 + 2 + 2 = 11.5
        self.assertEqual((r.status_code, r.json()["code"]), (429, "daily_quota_exceeded"))
        self.assertEqual(r.json()["retry_after_s"], int(r.headers["Retry-After"]))
        # 已记 5.5 + 0.5（running 已记的）= 6，处理中多占 1.5（running）+ 2（uploaded）= 3.5；等它们结束还放得下 → 稍后再试，不是明天
        self.assertIn("今日额度已用 6.00 元，另有 3.50 元在处理中，稍后再试", r.json()["detail"])
        self.assertLessEqual(r.json()["retry_after_s"], 60)
        self.su.execute("UPDATE profile_import SET status = 'failed' WHERE status = 'uploaded'")   # 失败了没花钱：额度回来
        self.assertEqual(self.up(self.pa2).status_code, 201)

    def test_daily_cap_spent_says_tomorrow(self):
        """实际花费本身已经放不下这一单：提示明天再传，Retry-After 到北京时间次日 0 点；有处理中的也一并报出。"""
        self.row(cost=8.5)
        r = self.up()
        self.assertEqual((r.status_code, r.json()["code"]), (429, "daily_quota_exceeded"))
        self.assertIn("今日额度已用 8.50 元（全平台每天 10 元），明天再传", r.json()["detail"])
        self.assert_until_midnight(r)
        self.row(status="running", cost=0.5)
        self.assertIn("今日额度已用 9.00 元，另有 1.50 元在处理中（全平台每天 10 元），明天再传", self.up().json()["detail"])

    def test_daily_cap_concurrent(self):
        """已占 8 元时两个平台管理员同时上传（各要预占 2 元）：恰好一个 201、一个 429，合计不超过 10 元。"""
        self.row(cost=8)
        barrier, codes = threading.Barrier(2), []

        def go(who):
            barrier.wait()
            codes.append(self.up(who).status_code)
        ts = [threading.Thread(target=go, args=(w,)) for w in ("platform-admin", self.pa2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [201, 429])
        self.assertEqual((self.q("SELECT count(*) FROM profile_import WHERE status = 'uploaded'")[0], self.held()), (1, 10.0))

    def test_daily_upload_count(self):
        """每天全平台最多 50 次（不论成败、取消，没花钱的也算）；昨天的、服务商的不算。"""
        self.row(age_h=25), self.row(agent=True)
        self.su.execute("INSERT INTO profile_import (model_id, variant_id, filename, mime, size, sha256, status) "
                        "SELECT %s, %s, 'a.csv', 'text/csv', 1, repeat('0', 64), 'failed' FROM generate_series(1, 49)", (self.mid, self.vid))
        self.assertEqual(self.up().status_code, 201)
        r = self.up()
        self.assertEqual((r.status_code, r.json()["code"]), (429, "daily_quota_exceeded"))
        self.assertIn("50 次", r.json()["detail"])
        self.assertIn("明天再传", r.json()["detail"])
        self.assert_until_midnight(r)

    def test_cancel_running_keeps_reservation(self):
        """处理中取消：照旧按 2 元预占，直到 agent 记下实际费用（duration_s）；没开始就取消的立刻不占。"""
        self.row(cost=6.5)
        running = self.row(status="running", started=True)
        self.assertEqual(self.up().status_code, 429)                 # 6.5 + 2 + 2 > 10
        self.assertEqual(self.cancel(running).status_code, 200)
        self.assertEqual((self.held(), self.up().status_code), (8.5, 429))   # 取消后仍预占
        self.su.execute("UPDATE profile_import SET cost_cny = 0.3, tokens = 900, duration_s = 4 WHERE id = %s", (running,))   # agent 写回
        self.assertEqual(self.held(), 6.8)
        pid = self.up().json()["id"]                                  # 6.8 + 2 ≤ 10
        self.assertEqual(self.held(), 8.8)
        self.assertEqual(self.cancel(pid).status_code, 200)          # 没开始（started_at 空）就取消：不占
        self.assertEqual(self.held(), 6.8)

    def test_cancel_state_machine(self):
        """已上传、处理中、等人确认 → cancelled（记 finished_at 和审计）；已存草稿、已失败、已取消 → 409，不改、不记审计。"""
        for st, code in (("uploaded", 200), ("running", 200), ("need_review", 200), ("saved", 409), ("failed", 409), ("cancelled", 409)):
            with self.subTest(status=st):
                pid = self.row(status=st, started=st == "running")
                r = self.cancel(pid)
                self.assertEqual(r.status_code, code, r.text)
                after = self.q("SELECT status, finished_at IS NOT NULL FROM profile_import WHERE id = %s", pid)
                aud = self.q("SELECT detail->>'from' FROM audit_log WHERE action = 'model.import_cancel' AND target_id = %s", str(pid))
                self.assertEqual((after, aud), ((("cancelled", True), (st,)) if code == 200 else ((st, False), None)))
        self.assertEqual(self.req("platform-admin", "POST", f"{URL}/{self.row(status='uploaded')}/cancel", json={}).status_code, 422)
        self.assertEqual(self.cancel(2**40).status_code, 404)

    def test_flag_off(self):
        """关：新接口 404、上传发 octet-stream 照旧 415、/api/admin/me 没有新键；和合并前（bd199b4）基线逐字相同。"""
        pid = self.up().json()["id"]
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "0"}):
            for m, path in (("GET", URL), ("GET", f"{URL}/{pid}"), ("POST", f"{URL}/{pid}/cancel")):
                self.assertEqual(self.req("platform-admin", m, path, json={"confirm": True}).status_code, 404)
            # 畸形请求也先 404（开关先于参数和请求体校验，同合并前没有这些路由）；非平台账号也是 404（未登录照旧被中间件 401）
            pa, bad_json = "platform-admin", {"content": b"{", "headers": {"Content-Type": "application/json"}}
            for who, m, path, kw in ((pa, "GET", URL + "?status=bad", {}), (pa, "GET", f"{URL}/abc", {}), (pa, "GET", URL + "?page_size=0", {}),
                                     (pa, "POST", f"{URL}/{pid}/cancel", {"json": {}}), (pa, "POST", f"{URL}/abc/cancel", bad_json),
                                     (pa, "POST", URL, {"json": {}}), ("east", "POST", URL, {"json": {}})):
                with self.subTest(who=who, m=m, path=path, kw=kw):
                    r = self.req(who, m, path, **kw)
                    self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
            self.assertEqual(self.up().status_code, 415)
            for who in NOT_PLATFORM:
                self.assertNotIn("profile_ai_import", self.req(who, "GET", "/api/admin/me").json().get("features", {}), who)
        self.assertIs(self.req("platform-admin", "GET", "/api/admin/me").json()["features"]["profile_ai_import"], True)
        spec = importlib.util.spec_from_file_location("profile_import_off_baseline_gen", FIX / "profile_import_off_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        want = json.loads((FIX / "profile_import_off_baseline.json").read_text(encoding="utf-8"))
        got = gen.scenario(lambda who, method, path, **kw: self.req(who, method, path, **kw))
        self.assertEqual(list(got), list(want))
        for k in want:
            with self.subTest(k=k):
                self.assertEqual(got[k], want[k])
