"""网关远程升级 P2：上传发布清单和包、下架、网关下载。清单用现生成的临时钥匙签。库用例要 TEST_DB_DSN，没设时跳过。"""
import hashlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
import uuid
from pathlib import Path
from unittest import mock

from newco import api, auth, configd
from newco import api_admin_ota as O
from newco import api_gateway_ota as D
from newco.ota import download, selftest

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
KEY, OTHER = configd.Signer.generate(), configd.Signer.generate()
NOT_PLATFORM = ("agent_demo", "demo-admin", "east", "demo-operator", "viewer", "ai-agent", "ai-chat")
URL = O.BASE


def seal(payload, signer=KEY):
    text = configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


def sha(b):
    return hashlib.sha256(b).hexdigest()


class PureTest(unittest.TestCase):
    def test_off_by_default(self):
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("GATEWAY_OTA: ${GATEWAY_OTA:-0}", compose)
        for v, want in (("", False), ("0", False), ("true", False), ("1", True)):
            with mock.patch.dict(os.environ, {"GATEWAY_OTA": v}):
                self.assertIs(O.enabled(), want)

    def test_no_release_key_in_repo_yet(self):
        """正式公钥生成前是空的：一份清单都不收。换成真公钥时改这里。"""
        self.assertEqual(json.loads(O.KEYS_FILE.read_text()), {"seq": 0, "release": []})
        with self.assertRaises(O.ApiError) as cm:
            O._check_manifest(seal({}))
        self.assertEqual((cm.exception.status_code, cm.exception.code), (409, "not_configured"))

    def test_raw_body_only_for_upload_when_on(self):
        p = f"{URL}/1/artifacts/{'a' * 64}"
        for on, method, path, ctype, want in (("1", "PUT", p, "application/octet-stream", None), ("1", "PUT", p, "application/gzip", None),
                                              ("0", "PUT", p, "application/gzip", 415), ("1", "POST", p, "application/gzip", 415),
                                              ("1", "PUT", p + "/x", "application/gzip", 415), ("1", "PUT", p, "text/plain", 415),
                                              ("1", "PUT", URL, "application/gzip", 415)):
            with mock.patch.dict(os.environ, {"GATEWAY_OTA": on}):
                got = auth.write_request_problem(method, path, {"content-type": ctype, "content-length": "3"}, frozenset())
                self.assertEqual(got and got[0], want, (on, method, path, ctype))
                bad = auth.write_request_problem("PUT", p, {"content-type": "application/gzip", "origin": "https://evil.example", "host": "x"}, frozenset())
                self.assertEqual(bad[0], 403)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class OtaApiBase(unittest.TestCase):
    """临时库、登录会话、发布清单。test_api_rollout_db.py 也用。"""
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        cls.tokens = {}
        for login in ("platform-admin", *NOT_PLATFORM):
            cls.tokens[login] = tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(tok), login))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def setUp(self):
        self.clean()
        self.addCleanup(self.clean)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = Path(d.name) / "ota"
        keys = Path(d.name) / "keys.json"
        keys.write_text(json.dumps({"seq": 1, "release": [KEY.public_b64]}))
        for p in (mock.patch.dict(os.environ, {"GATEWAY_OTA": "1", "OTA_STORE": str(self.store)}), mock.patch.object(O, "KEYS_FILE", keys)):
            p.start()
            self.addCleanup(p.stop)

    def clean(self):
        for t in ("gateway_rollout_target", "gateway_rollout", "gateway_release_artifact", "gateway_release"):
            self.su.execute(f"DELETE FROM {t}")

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def files(self, version):
        return {a: (f"{version} {a} ".encode() * 20000) for a in ("aarch64", "x86_64")}

    def manifest(self, version="0.4.1", **kw):
        arts = [{"arch": a, "python": "3.13", "glibc": "2.34", "file": f"newco-gateway-{version}-{a}-py313.tar.gz", "size": len(b), "sha256": sha(b),
                 "tar_sha256": "e" * 64} for a, b in self.files(version).items()]
        return {"type": "ota.release.v1", "name": "newco-gateway", "version": version, "git": "0" * 40, "created_at": "", "rollback_floor": "0.4.0",
                "min_from": "0.4.0", "base_layout": 1, "buffer_format": {"writes": 1, "reads": [1]}, "keys": {"seq": 1, "release": [KEY.public_b64]},
                "artifacts": arts, **kw}

    def create(self, version="0.4.1", who="platform-admin", signer=KEY, **kw):
        return self.req(who, "POST", URL, json={"manifest": seal(self.manifest(version, **kw), signer)})

    def put(self, rid, data, name=None, who="platform-admin"):
        return self.req(who, "PUT", f"{URL}/{rid}/artifacts/{name or sha(data)}", content=data, headers={"Content-Type": "application/gzip"})

    def ready(self, version="0.4.1", **kw):
        r = self.create(version, **kw)
        self.assertEqual(r.status_code, 201, r.text)
        for b in self.files(version).values():
            r2 = self.put(r.json()["id"], b)
            self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["release_status"], "ready")
        return r.json()["id"]

    def code(self, r, status, code):
        self.assertEqual((r.status_code, r.json()["code"]), (status, code), r.text)


class OtaApiDbTest(OtaApiBase):
    def test_upload_to_ready_then_yank(self):
        r = self.create()
        self.assertEqual(r.status_code, 201, r.text)
        d = r.json()
        self.assertEqual((d["version"], d["status"], d["kid"], [a["uploaded"] for a in d["artifacts"]]), ("0.4.1", "uploading", KEY.kid, [False, False]))
        self.assertNotIn("manifest", d)
        f = self.files("0.4.1")
        r = self.put(d["id"], f["aarch64"])
        self.assertEqual(r.json(), {"sha256": sha(f["aarch64"]), "size": len(f["aarch64"]), "uploaded": True, "release_status": "uploading"})
        self.assertEqual(self.put(d["id"], f["x86_64"]).json()["release_status"], "ready")
        self.assertEqual(O.file_of(sha(f["x86_64"])).read_bytes(), f["x86_64"])
        O.file_of(sha(f["x86_64"])).unlink()                                        # 卷丢了：重传一次补上，状态不变
        self.assertEqual(self.put(d["id"], f["x86_64"]).json()["release_status"], "ready")
        self.assertEqual(len(list(self.store.iterdir())), 2)
        got = self.req("platform-admin", "GET", URL).json()
        self.assertEqual((got["total"], got["items"][0]["status"], [a["uploaded"] for a in got["items"][0]["artifacts"]]), (1, "ready", [True, True]))
        y = f"{URL}/{d['id']}/yank"
        self.code(self.req("platform-admin", "POST", y, json={"confirm": "0.4.2", "reason": "x"}), 400, "confirm_required")
        self.code(self.req("platform-admin", "POST", y, json={"confirm": "0.4.1", "reason": ""}), 422, "validation_failed")
        for body in ({"url": y, "json": {"confirm": "0.4.1", "reason": "a\0"}}, {"url": URL, "json": {"manifest": "x", "notes": "a\0"}}):
            self.code(self.req("platform-admin", "POST", body["url"], json=body["json"]), 422, "validation_failed")
        r = self.req("platform-admin", "POST", y, json={"confirm": "0.4.1", "reason": "有问题"})
        self.assertEqual((r.json()["status"], r.json()["yank_reason"]), ("yanked", "有问题"))
        self.code(self.req("platform-admin", "POST", y, json={"confirm": "0.4.1", "reason": "x"}), 409, "state_changed")
        self.code(self.put(d["id"], f["x86_64"]), 409, "state_changed")
        self.code(self.create(), 409, "version_exists")                             # 下架的版本号也不能再用
        self.code(self.req("platform-admin", "POST", f"{URL}/999999999/yank", json={"confirm": "x", "reason": "x"}), 404, "not_found")
        acts = [r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE target_type = 'gateway_release' AND target_id = %s ORDER BY id", (str(d["id"]),))]
        self.assertEqual(acts, ["ota.release_upload", *["ota.artifact_upload"] * 3, "ota.release_yank"])

    def test_bad_manifest(self):
        self.code(self.create(signer=OTHER), 400, "manifest_signature")
        good = seal(self.manifest())
        self.code(self.req("platform-admin", "POST", URL, json={"manifest": good.replace("0.4.1", "0.4.2")}), 400, "manifest_signature")
        self.code(self.req("platform-admin", "POST", URL, json={"manifest": "{}"}), 400, "manifest_signature")
        self.code(self.create(min_from="0.5.0"), 400, "manifest_invalid")
        a = self.manifest()["artifacts"]
        odd = {**a[0], "arch": "mips", "file": "newco-gateway-0.4.1-mips-py313.tar.gz"}       # 字段合法，平台不支持
        self.code(self.create(artifacts=[odd]), 400, "manifest_invalid")
        self.code(self.create(artifacts=[a[0], {**a[1], "sha256": a[0]["sha256"]}]), 409, "already_exists")
        self.code(self.req("platform-admin", "POST", URL, json={"manifest": "x" * 20000}), 422, "validation_failed")
        self.code(self.req("platform-admin", "POST", URL, content=b" " * 70000, headers={"Content-Type": "application/json"}), 413, "too_large")
        self.assertEqual(self.q("SELECT count(*) FROM gateway_release")[0], 0)

    def test_order_rules(self):
        self.ready("0.4.1", keys={"seq": 2, "release": [KEY.public_b64]})
        self.code(self.create("0.4.2"), 409, "keys_seq_regress")
        k = {"keys": {"seq": 2, "release": [KEY.public_b64]}}
        new = {"writes": 2, "reads": [1, 2]}
        self.code(self.create("0.5.0", buffer_format=new, **k), 409, "buffer_format_rule")
        r = self.create("0.4.3", buffer_format={"writes": 1, "reads": [1, 2]}, **k)            # 先学会读
        self.assertEqual(r.status_code, 201)
        self.code(self.create("0.5.0", buffer_format=new, **k), 409, "buffer_format_rule")     # 包还没传齐，不算
        for b in self.files("0.4.3").values():
            self.put(r.json()["id"], b)
        self.code(self.create("0.4.2", buffer_format=new, **k), 409, "buffer_format_rule")     # 只有更早的版本才算
        self.assertEqual(self.create("0.5.0", buffer_format=new, **k).status_code, 201)

    def test_bad_artifact(self):
        rid = self.create().json()["id"]
        f = self.files("0.4.1")["aarch64"]
        s = sha(f)
        self.code(self.put(rid, f[:-1], s), 400, "artifact_mismatch")
        self.code(self.put(rid, f[:-1] + b"?", s), 400, "artifact_mismatch")
        self.code(self.put(rid, f + b"?", s), 413, "too_large")
        self.code(self.put(rid, b"", s), 400, "artifact_mismatch")
        self.code(self.put(rid, f + b"x"), 404, "not_found")
        self.code(self.put(rid + 1, f), 404, "not_found")
        self.code(self.put(rid, f, "xyz"), 415, "unsupported_media_type")
        self.assertEqual(list(self.store.iterdir()), [])                                        # 没收下的不留残余
        self.assertIsNone(self.q("SELECT uploaded_at FROM gateway_release_artifact WHERE sha256 = %s", s)[0])
        old, fresh = self.store / "old.part", self.store / "new.part"
        for p in (old, fresh):
            p.touch()
        os.utime(old, (1, 1))
        self.put(rid, f)
        self.assertEqual(sorted(p.name for p in self.store.iterdir()), sorted([fresh.name, f"{s}.tar.gz"]))

    def test_yanked_while_uploading(self):
        rid = self.create().json()["id"]
        f, prepare = self.files("0.4.1")["aarch64"], O._prepare

        def then_yank(*a):
            got = prepare(*a)
            self.su.execute("UPDATE gateway_release SET status = 'yanked', yanked_at = now() WHERE id = %s", (rid,))
            return got
        with mock.patch.object(O, "_prepare", then_yank):
            self.code(self.put(rid, f), 409, "state_changed")
        self.assertEqual(list(self.store.iterdir()), [])
        self.assertIsNone(self.q("SELECT uploaded_at FROM gateway_release_artifact WHERE sha256 = %s", sha(f))[0])

    def test_last_two_at_once(self):
        """最后两个包同时传完：后提交的那个要看到前一个，版本才会变 ready。"""
        import threading
        from concurrent.futures import ThreadPoolExecutor
        rid = self.create().json()["id"]
        both, real = threading.Barrier(2, timeout=20), O._store

        def together(*a):
            both.wait()
            return real(*a)
        with mock.patch.object(O, "_store", together), ThreadPoolExecutor(2) as ex:
            got = [r.json()["release_status"] for r in ex.map(lambda b: self.put(rid, b), self.files("0.4.1").values())]
        self.assertEqual(sorted(got), ["ready", "uploading"])
        self.assertEqual(self.q("SELECT status FROM gateway_release WHERE id = %s", rid)[0], "ready")

    def test_only_platform_admin(self):
        rid = self.create().json()["id"]
        f = self.files("0.4.1")["aarch64"]
        calls = (lambda w: self.req(w, "GET", URL), lambda w: self.create("0.4.9", w), lambda w: self.put(rid, f, who=w),
                 lambda w: self.req(w, "POST", f"{URL}/{rid}/yank", json={"confirm": "0.4.1", "reason": "x"}))
        for who in NOT_PLATFORM:
            for i, call in enumerate(calls):
                self.assertEqual(call(who).status_code, 403, (who, i))
        for call in calls:
            self.assertEqual(call(None).status_code, 401)
        self.assertEqual(self.q("SELECT count(*) FROM gateway_release WHERE status = 'uploading'")[0], 1)

    def test_off(self):
        rid = self.create().json()["id"]
        me = lambda: self.req("platform-admin", "GET", "/api/admin/me").json()["features"]   # noqa: E731
        self.assertIs(me()["gateway_ota"], True)
        with mock.patch.dict(os.environ, {"GATEWAY_OTA": "0"}):
            self.assertNotIn("gateway_ota", me())
            for r in (self.req("platform-admin", "GET", URL), self.req("platform-admin", "POST", URL, json={"x": 1}),
                      self.req("platform-admin", "POST", f"{URL}/{rid}/yank", json={}), self.get("a" * 64, "t" * 43)):
                self.code(r, 404, "not_found")

    # ---------- 下载 ----------
    def get(self, name, token=None, rng=None, **kw):
        h = {**({"Authorization": f"Bearer {token}"} if token else {}), **({"Range": rng} if rng else {})}
        return self.req(None, "GET", D.PREFIX + name, headers=h, **kw)

    def target(self, rid, token, status="accepted"):
        gw = self.q("SELECT id FROM gateway ORDER BY id LIMIT 1")[0]
        ro = self.q("INSERT INTO gateway_rollout (release_id, stage_sizes) VALUES (%s, '{1}') RETURNING id", rid)[0]
        return self.q("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, to_version, status, token_hash) "
                      "VALUES (%s, %s, 1, 1, '0.4.1', %s, %s) RETURNING id", ro, gw, status, sha(token.encode()))[0]

    def test_download(self):
        rid = self.ready()
        f = self.files("0.4.1")["aarch64"]
        s, n, tok = sha(f), len(f), "T" * 43
        tid = self.target(rid, tok)
        r = self.get(s, tok)
        self.assertEqual((r.status_code, r.content == f, r.headers["content-length"], r.headers["accept-ranges"], r.headers["etag"]),
                         (200, True, str(n), "bytes", f'"{s}"'))
        r = self.get(s, tok, "bytes=1000-")
        self.assertEqual((r.status_code, r.content == f[1000:], r.headers["content-range"]), (206, True, f"bytes 1000-{n - 1}/{n}"))
        r = self.get(s, tok, f"bytes={n}-")
        self.code(r, 416, "range_not_satisfiable")
        self.assertEqual(r.headers["content-range"], f"bytes */{n}")
        for a, b in ((0, 1023), (5, 5), (n - 3, n - 1), (n - 3, n + 100)):             # 网关确认前的自检只取一小段
            r, end = self.get(s, tok, f"bytes={a}-{b}"), min(b, n - 1)
            self.assertEqual((r.status_code, r.content == f[a:end + 1], r.headers["content-range"]), (206, True, f"bytes {a}-{end}/{n}"))
        for odd in ("bytes=-5", "bytes=5-1", "bytes=1-,5-", "bytes=1-5,8-9", "x"):
            self.assertEqual(self.get(s, tok, odd).status_code, 200, odd)
        for bad in (self.get(s), self.get(s, "U" * 43), self.get(s, "T"), self.get("b" * 64, tok), self.get("x", tok), self.get(s.upper(), tok),
                    self.req("platform-admin", "GET", D.PREFIX + s)):
            self.code(bad, 404, "not_found")
        other = self.ready("0.4.2")                                                  # 别的版本的包不给
        self.code(self.get(sha(self.files("0.4.2")["aarch64"]), tok), 404, "not_found")
        self.assertNotEqual(other, rid)
        # 同一版本里别的架构、别的 Python 的包：网关报过自己是什么就只给对得上的；没报过（旧程序）不拦，由网关自己挑
        x86, gw = sha(self.files("0.4.1")["x86_64"]), self.q("SELECT gateway_id FROM gateway_rollout_target WHERE id = %s", tid)[0]
        old = self.q("SELECT sw_arch, sw_python FROM gateway_config_state WHERE gateway_id = %s", gw)
        py = self.q("SELECT python FROM gateway_release_artifact WHERE sha256 = %s", s)[0]
        self.assertEqual(self.get(x86, tok).status_code, 200)
        for arch, python, want in (("aarch64", py, (200, 404)), ("x86_64", py, (404, 200)), ("aarch64", None, (200, 404)), ("aarch64", "3.9", (404, 404))):
            self.su.execute("INSERT INTO gateway_config_state (gateway_id, sw_arch, sw_python) VALUES (%s, %s, %s) ON CONFLICT (gateway_id) "
                            "DO UPDATE SET sw_arch = EXCLUDED.sw_arch, sw_python = EXCLUDED.sw_python", (gw, arch, python))
            for rng in (None, "bytes=0-10"):
                got = tuple(self.get(k, tok, rng).status_code for k in (s, x86))
                self.assertEqual(got, tuple(206 if w == 200 and rng else w for w in want), (arch, python, rng))
        self.su.execute("UPDATE gateway_config_state SET sw_arch = %s, sw_python = %s WHERE gateway_id = %s", (*(old or (None, None)), gw))
        for st, want in (("sent", 200), ("waiting", 200), ("trial", 200), ("queued", 404), ("confirmed", 404), ("failed", 404), ("cancelled", 404)):
            self.su.execute("UPDATE gateway_rollout_target SET status = %s WHERE id = %s", (st, tid))
            self.assertEqual(self.get(s, tok).status_code, want, st)
        self.su.execute("UPDATE gateway_rollout_target SET status = 'sent' WHERE id = %s", (tid,))
        for broken in (lambda: O.file_of(s).write_bytes(f[:-1]), O.file_of(s).unlink):          # 截短的也不当好文件发
            broken()
            with self.assertLogs("newco.api_gateway_ota", "ERROR"):
                self.code(self.get(s, tok, "bytes=5-"), 503, "service_unavailable")
        self.assertEqual(D._slots._value, D.MAX_DOWNLOADS)                           # 每条路都把名额还了

    def test_updater_talks_to_this(self):
        """网关那头的真代码（下载、续传、确认前的自检）接到这个接口上：两边对区间的理解要一致。"""
        rid, tok = self.ready(), "T" * 43
        self.target(rid, tok)
        f, seen = self.files("0.4.1")["aarch64"], []
        s = sha(f)

        class Reply(io.BytesIO):
            pass

        class Opener:
            def open(_, req, timeout=None):
                r = self.req(None, "GET", req.full_url, headers=dict(req.header_items()))
                seen.append((req.get_header("Range"), r.status_code))
                if r.status_code >= 400:
                    raise urllib.error.HTTPError(req.full_url, r.status_code, "", r.headers, io.BytesIO(r.content))
                out = Reply(r.content)
                out.status, out.headers = r.status_code, r.headers
                return out
        url, art, op = f"http://testserver{D.PREFIX}{s}", {"sha256": s, "size": len(f)}, Opener()
        kw = {"staging": self.store.parent / "staging", "rate_kbps": 10 ** 9, "free": lambda p: 1 << 40}
        with self.assertRaises(download.Retry):
            download.fetch(op, url, tok, art, stop=lambda: True, **kw)
        pkg = download.fetch(op, url, tok, art, **kw)
        self.assertEqual((pkg.read_bytes() == f, seen), (True, [(None, 200), (f"bytes={download.CHUNK}-", 206)]))
        self.assertEqual(selftest.check_download(pkg, len(f), url, tok, op), "")
        with self.assertRaises(download.Retry) as cm:
            selftest.check_download(pkg, len(f), url, "U" * 43, op)
        self.assertTrue(cm.exception.denied)
        pkg.write_bytes(b"?" * len(f))
        self.assertIn("不一致", selftest.check_download(pkg, len(f), url, tok, op))

    def test_download_limit(self):
        rid, tok = self.ready(), "T" * 43
        self.target(rid, tok)
        s = sha(self.files("0.4.1")["aarch64"])
        for _ in range(D.MAX_DOWNLOADS):
            D._slots.acquire()
        try:
            r = self.get(s, tok)
        finally:
            for _ in range(D.MAX_DOWNLOADS):
                D._slots.release()
        self.code(r, 429, "rate_limited")
        self.assertEqual((r.headers["retry-after"], self.get(s, tok).status_code), ("30", 200))


class StallTest(unittest.IsolatedAsyncioTestCase):
    async def run_with(self, send):
        import asyncio
        import io
        f = io.BytesIO(b"x" * 300_000)
        D._slots.acquire()

        async def receive():
            await asyncio.sleep(60)
        with mock.patch.object(D, "STALL_S", 0.1):
            try:
                await D._File(f, 300_000)({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
            finally:
                self.assertEqual((f.closed, D._slots._value), (True, D.MAX_DOWNLOADS))

    async def test_stalled_or_gone(self):
        import asyncio

        async def stuck(m):
            await asyncio.sleep(60)
        with self.assertLogs("newco.api_gateway_ota", "WARNING"):
            await self.run_with(stuck)

        async def gone(m):
            raise OSError("断了")
        with self.assertLogs("newco.api_gateway_ota", "WARNING"):
            await self.run_with(gone)


if __name__ == "__main__":
    unittest.main()
