"""二期第 6 段：网关登记、库生成 broker 账号（newco/mqttauth.py + api_admin_gateways.py + 99r-gateway-config.sql）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（CI / 服务器临时库）。容器里 SIGHUP 实测见计划进度记录第 6 段。
"""
import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from collections import defaultdict
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin_gateways 由它挂载）
from newco import api_admin_gateways as AG
from newco import authz, mqttauth

ROOT = Path(__file__).resolve().parent.parent
MOSQ = ROOT / "deploy" / "mosquitto"
SQL = ROOT / "deploy" / "db" / "init" / "99r-gateway-config.sql"
DSN = os.environ.get("TEST_DB_DSN")
LEGACY = [{"id": "gw-sim-01", "tenant_id": "t-demo", "station_code": "st-demo-01"},
          {"id": "gw-sim-02", "tenant_id": "t-demo", "station_code": "st-demo-02"},
          {"id": "gw-lab-01", "tenant_id": "t-demo", "station_code": "st-lab-01", "extra_read_topics": ["lora/ug65-lab-01/uplink"]},
          {"id": "gw-chiller-01", "tenant_id": "t-demo", "station_code": "st-chiller-01"}]


def acl_by_user(text: str) -> dict:
    """等价口径（暂定，按 Fable）：去注释和空行，按 user 分组的行集合。"""
    out, cur = defaultdict(set), None
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.startswith("user "):
            cur = ln[5:]
            continue
        out[cur].add(ln)
    return dict(out)


class MqttAuthPureTest(unittest.TestCase):
    def test_caps_compose_docker(self):
        self.assertEqual(authz.ADMIN_CAPS["gateways"]["platform_admin"], "rw")
        self.assertEqual({r: v for r, v in authz.ADMIN_CAPS["gateways"].items() if v == "rw"}, {"platform_admin": "rw", "agent_admin": "rw"})   # 第 11 段：代理商下发；登记等写接口仍只给平台（_platform）
        comp = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        for s in ("99r-gateway-config.sql", "mqttauth:/mosquitto/gen:ro", "mqttauth:/var/lib/newco/mqttauth", "MQTT_DB_AUTH: ${MQTT_DB_AUTH:-0}"):
            self.assertIn(s, comp)
        self.assertIn("/var/lib/newco/mqttauth", (ROOT / "Dockerfile").read_text(encoding="utf-8"))
        s = SQL.read_text(encoding="utf-8")
        self.assertTrue(s.lstrip().split("\n", 3)[3].startswith("BEGIN;") or "\nBEGIN;\n" in s)
        self.assertTrue(s.rstrip().endswith("COMMIT;"))
        self.assertFalse([ln for ln in s.splitlines() if ln.startswith("GRANT") and ("DELETE" in ln or "secret_hash" in ln and "UPDATE" in ln)])

    def test_hash_format_and_verify(self):
        pw = mqttauth.new_password()
        self.assertGreaterEqual(len(pw), 43)
        h = mqttauth.hash_password(pw)
        self.assertRegex(h, mqttauth.HASH_RE)
        self.assertTrue(h.startswith("$7$101$"))
        self.assertTrue(mqttauth.verify_password(pw, h))
        self.assertFalse(mqttauth.verify_password(pw + "x", h))
        self.assertNotEqual(h, mqttauth.hash_password(pw))   # 每次随机盐

    def test_acl_equivalent_to_static_file(self):
        """生成段 + acl.static 和现在的静态 acl 文件按账号逐行等价（验收第 1 条）。"""
        _, gen = mqttauth.render(LEGACY)
        merged = (MOSQ / "acl.static").read_text(encoding="utf-8") + "\n" + gen
        self.assertEqual(acl_by_user(merged), acl_by_user((MOSQ / "acl").read_text(encoding="utf-8")))
        for g in LEGACY:   # 每个网关的 6 行和旧文件同序
            old = (MOSQ / "acl").read_text(encoding="utf-8").split(f"user {g['id']}\n", 1)[1].splitlines()[:6]
            self.assertEqual(mqttauth.acl_lines(g)[1:7], old)

    def test_render_validate_and_reject(self):
        h = mqttauth.hash_password("x")
        pw, acl = mqttauth.render([{**LEGACY[0], "secret_hash": h}, LEGACY[1]])
        self.assertEqual(mqttauth.validate("passwd", pw), 1)
        self.assertEqual(mqttauth.validate("acl", acl), 2)
        self.assertEqual(mqttauth.validate("passwd", mqttauth.render([])[0]), 0)
        for bad in ("", "\n", pw.replace("# end\n", ""), pw.replace("n=1", "n=2"), pw + "evil:plain\n",
                    pw.replace(h, "plaintext")):
            with self.assertRaises(ValueError, msg=repr(bad[:40])):
                mqttauth.validate("passwd", bad)
        for bad in (acl.replace("topic write", "topic readwrite", 1), acl.replace("# end\n", ""), acl + "user x\n# end\n"):
            with self.assertRaises(ValueError):
                mqttauth.validate("acl", bad)
        for bad in ({"id": "gw-x", "tenant_id": "t/../x", "station_code": "s"}, {"id": "gw-x", "tenant_id": "t", "station_code": "+"},
                    {"id": "GW X", "tenant_id": "t", "station_code": "s"}):
            with self.assertRaises(ValueError):
                mqttauth.render([bad])

    def test_write_files_keeps_previous_on_failure(self):
        d = Path(tempfile.mkdtemp())
        try:
            class C:   # 假连接：返回固定行
                def __init__(self, rows):
                    self.rows = rows

                def execute(self, *_):
                    return self

                def fetchall(self):
                    return self.rows
            mqttauth.write_files(C([("gw-sim-01", "t-demo", "st-demo-01", mqttauth.hash_password("a"), [])]), d)
            before = (d / "passwd").read_text(), (d / "acl").read_text()
            with self.assertRaises(ValueError):
                mqttauth.write_files(C([("gw-bad", "t-demo", "st/x", None, [])]), d)
            self.assertEqual(((d / "passwd").read_text(), (d / "acl").read_text()), before)
            self.assertEqual(sorted(p.name for p in d.iterdir()), ["acl", "passwd"])   # 没有残留临时文件
            with mock.patch.dict(os.environ, {"MQTT_DB_AUTH": "0"}):
                self.assertIsNone(mqttauth.refresh(C([])))
        finally:
            shutil.rmtree(d)

    def test_refresh_retries_then_records_status(self):
        """B：失败自动重试（共 3 次），成功清状态；3 次都失败记 last_error，返回 error + broker_sync，不抛。"""
        calls = []

        def flaky(n_fail):
            def f(_c, _d=None):
                calls.append(1)
                if len(calls) <= n_fail:
                    raise OSError("No space left on device")
                return {"passwd": 0, "acl": 0, "dir": "x"}
            return f
        with mock.patch.dict(os.environ, {"MQTT_DB_AUTH": "1"}), mock.patch.object(mqttauth, "BACKOFF_S", (0, 0)):
            with mock.patch.object(mqttauth, "write_files", flaky(2)):
                r = mqttauth.refresh(object())
            self.assertEqual((len(calls), r["broker_sync"]["ok"]), (3, True))
            self.assertIsNotNone(r["broker_sync"]["last_ok_at"])
            calls.clear()
            with mock.patch.object(mqttauth, "write_files", flaky(99)):
                r = mqttauth.refresh(object())
            self.assertEqual((len(calls), r["error"], r["broker_sync"]["ok"]), (3, True, False))
            self.assertIn("No space left", mqttauth.sync_status()["last_error"])

    @unittest.skipUnless(shutil.which("sh") and shutil.which("cmp"), "需要 sh / cmp")
    def test_entrypoint_merge_keeps_old_on_cp_failure(self):
        """C：merge_auth 里 cp 失败 / 磁盘满截断（cp 返回 0 但只写了一半）→ 返回 1，已装的 passwd / acl 原样，没有残留临时文件。"""
        src = (MOSQ / "entrypoint.sh").read_text(encoding="utf-8")
        fns = src[src.index("put_file() {"):src.index('install_auth "$f" "$MOSQ/config/acl"')] + \
            src[src.index("gen_ok() {"):src.index("gen_sig() {")]
        d = Path(tempfile.mkdtemp())
        try:
            mosq, gen, binp = d / "mosq", d / "gen", d / "bin"
            for x in (mosq / "config", mosq / "data", gen, binp):
                x.mkdir(parents=True)
            shutil.copy(MOSQ / "acl.static", mosq / "config" / "acl.static")
            (mosq / "passwd.static").write_text("ingest:$7$101$c2FsdA==$aGFzaA==\n")
            (mosq / "passwd").write_text("OLD-PASSWD\n")
            (mosq / "acl").write_text("OLD-ACL\n")
            pw, acl = mqttauth.render([{**LEGACY[0], "id": "gw-new-01", "secret_hash": mqttauth.hash_password("a")}])
            (gen / "passwd").write_text(pw)
            (gen / "acl").write_text(acl)
            real_cp = shutil.which("cp")
            # 假 cp：FAKE_CP=fail 直接失败；=trunc 只写一半还返回 0（模拟磁盘满截断）；只对 *.new / .merge 目标生效时用 FAKE_ON
            (binp / "cp").write_text(f"""#!/bin/sh
case "$2" in *$FAKE_ON*) ;; *) exec {real_cp} "$@";; esac
[ "$FAKE_CP" = fail ] && {{ echo "cp: No space left on device" >&2; exit 1; }}
[ "$FAKE_CP" = trunc ] && {{ head -c $(( $(wc -c < "$1") / 2 )) "$1" > "$2"; exit 0; }}
exec {real_cp} "$@"
""")
            (binp / "cp").chmod(0o755)
            pre = f'MOSQ="{mosq}"; f="$MOSQ/passwd.static"; LASTGOOD="$MOSQ/data/authgen"\n'
            for mode in ("fail", "trunc"):
                for on in (".new", ".merge", "passwd"):
                    env = {**os.environ, "PATH": f"{binp}:{os.environ['PATH']}", "FAKE_CP": mode, "FAKE_ON": on}
                    r = subprocess.run(["sh", "-c", pre + fns + f'merge_auth "{gen}"'], capture_output=True, text=True, env=env)
                    self.assertEqual(r.returncode, 1, (mode, on, r.stderr))
                    self.assertEqual(((mosq / "passwd").read_text(), (mosq / "acl").read_text()), ("OLD-PASSWD\n", "OLD-ACL\n"), (mode, on))
                    self.assertEqual(sorted(p.name for p in mosq.iterdir()), ["acl", "config", "data", "passwd", "passwd.static"], (mode, on))
            r = subprocess.run(["sh", "-c", pre + fns + f'merge_auth "{gen}"'], capture_output=True, text=True,
                               env={**os.environ, "PATH": f"{binp}:{os.environ['PATH']}", "FAKE_CP": "", "FAKE_ON": "@none@"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("gw-new-01:$7$", (mosq / "passwd").read_text())
            self.assertIn("user gw-new-01", (mosq / "acl").read_text())
            self.assertEqual((mosq / "data" / "authgen" / "passwd").read_text(), pw)
        finally:
            shutil.rmtree(d)

    @unittest.skipUnless(shutil.which("sh"), "需要 sh")
    def test_entrypoint_prep_log_group_readable(self):
        """连接日志预建成 0640、目录 0750（umask 077 下也是），configd 按共享组可读；已有文件只改权限不清空（Codex 审 PR #44 P1）。"""
        src = (MOSQ / "entrypoint.sh").read_text(encoding="utf-8")
        fn = src[src.index("prep_log() {"):src.index("prep_log || echo")]
        with tempfile.TemporaryDirectory() as d:
            sh = f'set -eu; umask 077; MOSQ="{d}"; LOG_GID=$(id -g); lf="$MOSQ/log/mosquitto.log"\n{fn}\nprep_log\n'
            r = subprocess.run(["sh", "-c", sh], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            lf = Path(d) / "log" / "mosquitto.log"
            self.assertEqual((lf.stat().st_mode & 0o777, lf.parent.stat().st_mode & 0o777), (0o640, 0o750))
            lf.write_text("x\n")
            lf.chmod(0o600)
            r = subprocess.run(["sh", "-c", sh], capture_output=True, text=True, timeout=30)
            self.assertEqual((r.returncode, lf.read_text(), lf.stat().st_mode & 0o777), (0, "x\n", 0o640))

    @unittest.skipUnless(shutil.which("sh"), "需要 sh")
    def test_entrypoint_gen_ok_shell(self):
        """entrypoint.sh 的 shell 校验和 Python 校验同口径：合格的过，空 / 截断 / 坏行的不过。"""
        src = (MOSQ / "entrypoint.sh").read_text(encoding="utf-8")
        fn = src[src.index("gen_ok() {"):src.index("merge_auth() {")]
        d = Path(tempfile.mkdtemp())
        try:
            pw, acl = mqttauth.render([{**LEGACY[0], "secret_hash": mqttauth.hash_password("a")}, LEGACY[1]])
            cases = {"good": (pw, acl, 0), "empty": ("", acl, 1), "trunc": (pw.replace("# end\n", ""), acl, 1),
                     "badline": (pw.replace("# end", "x:plain\n# end"), acl, 1), "badacl": (pw, acl.replace("topic read", "topic readwrite"), 1),
                     "count": (pw.replace("n=1", "n=3"), acl, 1)}
            for name, (p, a, want) in cases.items():
                sub = d / name
                sub.mkdir()
                (sub / "passwd").write_text(p)
                (sub / "acl").write_text(a)
                r = subprocess.run(["sh", "-c", fn + f'gen_ok "{sub}" passwd && gen_ok "{sub}" acl'], capture_output=True, text=True)
                self.assertEqual(r.returncode, want, f"{name}: {r.stderr}")
        finally:
            shutil.rmtree(d)

    def test_provision_zip(self):
        import datetime as dt
        gw = {"id": "gw-abc123", "name": "测试", "config_source": "yaml", "project": {"id": 1, "code": "st-demo-01", "name": "x"}}
        data = AG.provision_zip(gw, "t-demo", "s3cret", ("iot.example.com", 8883, True), dt.datetime(2026, 11, 16, 12, 0))
        z = zipfile.ZipFile(io.BytesIO(data))
        self.assertEqual(sorted(z.namelist()), ["README.txt", "config.yaml", "mqtt-password", "site.yaml"])
        self.assertEqual(z.read("mqtt-password").decode(), "s3cret\n")
        self.assertEqual((z.getinfo("mqtt-password").external_attr >> 16) & 0o777, 0o600)
        import yaml
        cfg = yaml.safe_load(z.read("config.yaml"))
        self.assertEqual((cfg["gateway_id"], cfg["site"], cfg["config_source"], cfg["mqtt"]["username"], cfg["mqtt"]["port"]),
                         ("gw-abc123", "st-demo-01", "local", "gw-abc123", 8883))
        self.assertNotIn("s3cret", z.read("config.yaml").decode())
        # 包里的 config.yaml + site.yaml 能直接被 gateway.py 读起来（路径换到临时目录，Codex 审 PR #33）
        from newco import gateway as G
        with tempfile.TemporaryDirectory() as d:
            site = z.read("site.yaml").decode().replace(AG.POINTMAP_PATH, str(ROOT / "config" / "pointmap.yaml"))
            Path(d, "site.yaml").write_text(site)
            Path(d, "config.yaml").write_text(z.read("config.yaml").decode().replace(AG.SITE_PATH, f"{d}/site.yaml"))
            c = G.load_config(f"{d}/config.yaml")
            self.assertEqual((c["site_config"], c["driver"]), (f"{d}/site.yaml", "rtu"))
            s = G.build_site(c)
            self.assertEqual((s.gateway["id"], s.gateway["site"], s.gateway["tenant"], s.buses, s.devices), ("gw-abc123", "st-demo-01", "t-demo", {}, []))

    def test_provision_zip_cloud_pubkey(self):
        """平台管理（db）的开通包：cloud 模式、不带 driver / site_config，带平台公钥且网关能直接加载；读不到公钥照样生成、README 注明另外拷贝。"""
        import datetime as dt

        import yaml

        from newco import configd, gwconfig
        from newco import gateway as G
        s = configd.Signer.generate()
        gw = {"id": "gw-abc123", "name": "测试", "config_source": "db", "project": {"id": 1, "code": "st-demo-01", "name": "x"}}
        with tempfile.TemporaryDirectory() as d:
            Path(d, "pub").write_text(f"kid={s.kid} public={s.public_b64}\n")
            with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": f"{d}/pub"}):
                pk = AG.platform_pubkey()
            with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": "", "CONFIGD_PUBLIC_KEY": s.public_b64}):
                self.assertEqual(AG.platform_pubkey(), pk)
        self.assertEqual(pk, f"kid={s.kid} public={s.public_b64}\n")
        z = zipfile.ZipFile(io.BytesIO(AG.provision_zip(gw, "t-demo", "pw", ("iot.example.com", 8883, True), dt.datetime(2026, 11, 16), pk)))
        self.assertIn("platform-pubkey", z.namelist())
        cfg = yaml.safe_load(z.read("config.yaml"))
        self.assertEqual(cfg["config_source"], "cloud")
        self.assertNotIn("driver", cfg)
        self.assertNotIn("site_config", cfg)
        self.assertIn("platform-pubkey", z.read("README.txt").decode())
        with tempfile.TemporaryDirectory() as d:
            Path(d, "platform-pubkey").write_bytes(z.read("platform-pubkey"))
            self.assertEqual(gwconfig.load_public_key(f"{d}/platform-pubkey"), s.public_b64)
            Path(d, "config.yaml").write_text(z.read("config.yaml").decode())
            self.assertEqual(G.load_config(f"{d}/config.yaml")["config_source"], "cloud")
        with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": "/nonexistent/pub", "CONFIGD_PUBLIC_KEY": ""}):
            self.assertIsNone(AG.platform_pubkey())
        with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": "", "CONFIGD_PUBLIC_KEY": "kid=0000000000000000 public=" + s.public_b64}):
            self.assertIsNone(AG.platform_pubkey())
        z2 = zipfile.ZipFile(io.BytesIO(AG.provision_zip(gw, "t-demo", "pw", ("iot.example.com", 8883, True), dt.datetime(2026, 11, 16))))
        self.assertNotIn("platform-pubkey", z2.namelist())
        self.assertIn("另外拷贝", z2.read("README.txt").decode())

    @unittest.skipUnless(shutil.which("sh"), "需要 sh")
    def test_entrypoint_boot_refuses_without_good_auth(self):
        """MQTT_DB_AUTH=1 冷启动：生成卷和存档都不合格 → boot_db_auth 失败并写明原因（调用方 exit 1，不回落整份静态 acl）。"""
        src = (MOSQ / "entrypoint.sh").read_text(encoding="utf-8")
        fn = src[src.index("boot_db_auth() {"):src.index('if [ "${MQTT_DB_AUTH:-0}" = 1 ]; then')]
        self.assertIn("boot_db_auth || exit 1", src)
        for ok_on, rc in (("@none@", 1), ("/lastgood", 0), ("/gen", 0)):
            stub = f'GEN=/gen; LASTGOOD=/lastgood; gen_sig() {{ echo x; }}; merge_auth() {{ [ "$1" = "{ok_on}" ]; }}\n'
            r = subprocess.run(["sh", "-c", stub + fn + "boot_db_auth"], capture_output=True, encoding="utf-8", errors="replace")
            self.assertEqual(r.returncode, rc, r.stderr)
            if rc:
                self.assertIn("拒绝回落到整份静态 acl", r.stderr)

    def test_extra_read_topics(self):
        """额外订阅随网关段生成（停用 = 不在 active 列表里 = 一并撤销）；acl.static 不再含任何网关账号。"""
        self.assertIn("topic read lora/ug65-lab-01/uplink", mqttauth.acl_lines(LEGACY[2]))
        self.assertNotIn("lora/ug65-lab-01/uplink", mqttauth.render([g for g in LEGACY if g["id"] != "gw-lab-01"])[1])
        static = acl_by_user((MOSQ / "acl.static").read_text(encoding="utf-8"))
        self.assertFalse(set(static) & {g["id"] for g in LEGACY})
        for bad in ("lora/#", "v1/t/s/g/ack", "lora/x/uplink extra"):
            with self.assertRaises(ValueError):
                mqttauth.acl_lines({**LEGACY[2], "extra_read_topics": [bad]})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class GatewayRegistryDbTest(unittest.TestCase):
    ROLES = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin"}

    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth, registry
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in cls.ROLES:
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        with cls.pool.connection() as c:
            registry.import_models(c, registry.load_templates())
            registry.backfill_assets(c)
        cls.dir = Path(tempfile.mkdtemp())
        cls.env = mock.patch.dict(os.environ, {"MQTT_DB_AUTH": "1", "MQTT_AUTH_DIR": str(cls.dir),
                                               "MQTT_PUBLIC_URL": "mqtts://iot.example.com:8883"})
        cls.env.start()
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()[0]   # noqa: E731
        cls.q = staticmethod(q)
        cls.sid = q("SELECT id FROM station WHERE code = 'st-demo-02'")
        cls.agent = q("SELECT agent_id FROM station WHERE id = %s", cls.sid)
        cls.gw_model = q("SELECT m.id FROM device_model m WHERE m.category_code = 'edge_gateway' ORDER BY m.id LIMIT 1")
        cls.admin_id = q("SELECT id FROM users WHERE login = 'platform-admin'")

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        shutil.rmtree(cls.dir, ignore_errors=True)
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                       ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def asset(self, model_id=None):
        """种子库里网关类别只有回填的占位草稿型号（接口不让用草稿录入），直接插一台在库资产。"""
        return self.q("INSERT INTO device_asset (model_id, sn, sn_source, created_by) VALUES (%s, %s, 'vendor', %s) RETURNING id",
                      model_id or self.gw_model, f"zz-gw-{uuid.uuid4().hex[:8]}", self.admin_id)

    def register(self):
        r = self.req("platform-admin", "POST", "/api/admin/gateways", json={"station_id": self.sid, "asset_id": self.asset(), "name": "测试网关"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_register_config_source(self):
        """登记时选配置来源：缺省 yaml；db 只在 CONFIG_PUSH=1 时可选，否则 409 not_enabled。"""
        body = lambda **kw: {"station_id": self.sid, "asset_id": self.asset(), "name": "测试网关", **kw}   # noqa: E731
        with mock.patch.dict(os.environ, {"CONFIG_PUSH": "0"}):
            r = self.req("platform-admin", "POST", "/api/admin/gateways", json=body(config_source="db"))
            self.assertEqual((r.status_code, r.json()["code"]), (409, "not_enabled"))
            self.assertEqual(self.register()["config_source"], "yaml")
            self.assertIs(self.req("platform-admin", "GET", "/api/admin/gateways").json()["config_push"], False)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH": "1"}):
            r = self.req("platform-admin", "POST", "/api/admin/gateways", json=body(config_source="db"))
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual(r.json()["config_source"], "db")
            self.assertEqual(self.q("SELECT detail->>'config_source' FROM audit_log WHERE action = 'gateway.register' AND target_id = %s",
                                    r.json()["id"]), "db")
            r = self.req("platform-admin", "POST", "/api/admin/gateways", json=body(config_source="yaml"))
            self.assertEqual(r.json()["config_source"], "yaml")
            self.assertIs(self.req("platform-admin", "GET", "/api/admin/gateways").json()["config_push"], True)

    def test_migration_idempotent_and_legacy_status(self):
        self.su.execute(SQL.read_text(encoding="utf-8"))
        self.su.execute(SQL.read_text(encoding="utf-8"))
        st = dict(self.su.execute("SELECT id, status FROM gateway WHERE id IN ('gw-sim-01','gw-sim-02','gw-sim-03','gw-lab-01','gw-chiller-01')").fetchall())
        self.assertEqual(st, {"gw-sim-01": "active", "gw-sim-02": "active", "gw-sim-03": "pending", "gw-lab-01": "active", "gw-chiller-01": "active"})

    def test_db_acl_equivalent_to_static(self):
        """从种子库生成（只取老网关）+ acl.static 与静态 acl 逐行等价；gw-sim-03 不出现。"""
        with self.pool.connection() as c:
            rows = [g for g in mqttauth.load(c) if g["id"] in AG.LEGACY_STATIC or g["id"] == "gw-sim-03"]
        _, gen = mqttauth.render(rows)
        merged = (MOSQ / "acl.static").read_text(encoding="utf-8") + "\n" + gen
        self.assertEqual(acl_by_user(merged), acl_by_user((MOSQ / "acl").read_text(encoding="utf-8")))

    def test_disable_lab_revokes_lora_read(self):
        """停用 gw-lab-01：库生成的 LoRa 额外读权限一并从 acl 消失；启用回来（Codex 审 PR #33 第 5 条）。"""
        self.assertEqual(self.q("SELECT extra_read_topics FROM gateway WHERE id = 'gw-lab-01'"), ["lora/ug65-lab-01/uplink"])
        with self.assertRaises(Exception):
            self.su.execute("UPDATE gateway SET extra_read_topics = ARRAY['lora/#'] WHERE id = 'gw-lab-01'")
        try:
            r = self.req("platform-admin", "POST", "/api/admin/gateways/gw-lab-01/disable", json={"confirm_id": "gw-lab-01"})
            self.assertEqual(r.status_code, 200, r.text)
            acl = (self.dir / "acl").read_text()
            self.assertNotIn("lora/ug65-lab-01/uplink", acl)
            self.assertNotIn("user gw-lab-01", acl)
        finally:
            self.assertEqual(self.req("platform-admin", "POST", "/api/admin/gateways/gw-lab-01/enable",
                                      json={"confirm_id": "gw-lab-01"}).status_code, 200)
        self.assertIn("topic read lora/ug65-lab-01/uplink", (self.dir / "acl").read_text())

    def test_register_serialized_with_move_to_direct(self):
        """登记读项目 FOR SHARE：另一事务把项目移回直营（未提交）时登记等它；提交后登记读到直营（触发器把 NULL 补成直营代理商），
        在库资产分配给直营而不是旧代理商。"""
        import psycopg
        aid = self.asset()
        # 种子里 st-demo-02 本来就在直营下：先挂到一个临时普通代理商，再由 mover 移回直营
        old_ag = self.q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-gw-ag-{uuid.uuid4().hex[:6]}", "网关并发测试代理")
        mover = psycopg.connect(DSN)
        res = {}
        try:
            self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (old_ag, self.sid))
            mover.execute("UPDATE station SET agent_id = NULL WHERE id = %s", (self.sid,))
            th = threading.Thread(target=lambda: res.update(r=self.req("platform-admin", "POST", "/api/admin/gateways",
                                                                        json={"station_id": self.sid, "asset_id": aid, "name": "并发"})))
            th.start()
            time.sleep(1.0)
            self.assertTrue(th.is_alive(), "登记没有等项目行锁")
            mover.commit()
            th.join(10)
            self.assertEqual(res["r"].status_code, 201, res["r"].text)
            direct = self.q("SELECT id FROM agent WHERE is_direct")
            self.assertNotEqual(direct, old_ag)
            self.assertEqual(self.q("SELECT status || '/' || coalesce(agent_id::text, '-') FROM device_asset WHERE id = %s", aid),
                             f"installed/{direct}")
        finally:
            mover.rollback()
            mover.close()
            self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.agent, self.sid))

    def test_config_source_switch(self):
        """切换配置来源：只给平台管理员、要确认、CONFIG_PUSH=0 → 409、同来源 → 409、写审计。"""
        gid = self.register()["id"]
        url = f"/api/admin/gateways/{gid}/config-source"
        body = {"confirm_id": gid, "config_source": "db"}
        with mock.patch.dict(os.environ, {"CONFIG_PUSH": "0"}):
            r = self.req("platform-admin", "POST", url, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (409, "not_enabled"), r.text)
        with mock.patch.dict(os.environ, {"CONFIG_PUSH": "1"}):
            self.assertEqual(self.req("platform-admin", "POST", url, json={**body, "confirm_id": "x"}).status_code, 400)
            self.assertEqual(self.req("platform-admin", "POST", url, json={**body, "config_source": "cloud"}).status_code, 422)
            for who in ("agent_demo", "demo-admin"):
                self.assertEqual(self.req(who, "POST", url, json=body).status_code, 403, who)
            r = self.req("platform-admin", "POST", url, json=body)
            self.assertEqual((r.status_code, r.json()["config_source"]), (200, "db"), r.text)
            r = self.req("platform-admin", "POST", url, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))
            r = self.req("platform-admin", "POST", url, json={**body, "config_source": "yaml"})
            self.assertEqual((r.status_code, r.json()["config_source"]), (200, "yaml"), r.text)
        self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE action = 'gateway.config_source' AND target_id = %s", gid), 2)

    def test_register_issue_reset_disable(self):
        gw = self.register()
        gid = gw["id"]
        # 走 asset_id 路径：网关编号 = 这台资产的资产编码小写（P1-09「一个编号」）
        self.assertRegex(gid, r"^kd-gw-[0-9a-hjkmnp-tv-z]{6}$")
        self.assertEqual((gid, gw["display_code"]), (gw["asset"]["asset_code"].lower(), gw["asset"]["asset_code"]))
        self.assertEqual((gw["lifecycle"], gw["config_source"], gw["credentials"]), ("pending", "yaml", []))
        self.assertEqual(self.q("SELECT status FROM device_asset WHERE gateway_id = %s", gid), "installed")
        # 确认码错 → 400；代理商 / 客户 → 403
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": "x"}).status_code, 400)
        for who in ("agent_demo", "demo-admin"):
            r = self.req(who, "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
            self.assertEqual(r.status_code, 403, (who, r.text))
            self.assertEqual(self.req(who, "POST", "/api/admin/gateways", json={"station_id": self.sid, "asset_id": 1, "name": "x"}).status_code, 403)
            self.assertEqual(self.req(who, "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid}).status_code, 403)
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.headers["content-type"], r.headers["cache-control"], r.headers["x-credential-action"]),
                         ("application/zip", "no-store", "issued"))
        pw = zipfile.ZipFile(io.BytesIO(r.content)).read("mqtt-password").decode().strip()
        h = self.q("SELECT secret_hash FROM gateway_credential WHERE gateway_id = %s AND revoked_at IS NULL", gid)
        self.assertTrue(mqttauth.verify_password(pw, h))
        self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE detail::text LIKE %s OR target_id LIKE %s", f"%{pw}%", f"%{pw}%"), 0)
        self.assertEqual(self.q("SELECT count(*) FROM gateway_credential WHERE secret_hash LIKE %s", f"%{pw}%"), 0)
        self.assertIn(f"{gid}:{h}", (self.dir / "passwd").read_text())
        self.assertIn(f"user {gid}", (self.dir / "acl").read_text())
        mqttauth.validate("passwd", (self.dir / "passwd").read_text())
        # 客户侧详情不带凭据；平台带、不含哈希
        self.assertNotIn("credentials", self.req("demo-admin", "GET", f"/api/admin/gateways/{gid}").text)
        d = self.req("platform-admin", "GET", f"/api/admin/gateways/{gid}").json()
        self.assertEqual((d["lifecycle"], len(d["credentials"])), ("active", 1))
        self.assertNotIn("$7$", self.req("platform-admin", "GET", f"/api/admin/gateways/{gid}").text)
        # 重置：旧行吊销，新密码，旧哈希从文件里消失
        r2 = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
        self.assertEqual(r2.headers["x-credential-action"], "reset")
        self.assertEqual(self.q("SELECT count(*) FILTER (WHERE revoked_at IS NULL) || '/' || count(*) FROM gateway_credential WHERE gateway_id = %s", gid), "1/2")
        self.assertNotIn(h, (self.dir / "passwd").read_text())
        with self.assertRaises(Exception):   # 凭据行不可改哈希
            self.su.execute("UPDATE gateway_credential SET secret_hash = %s WHERE gateway_id = %s", (h, gid))
        # 停用：从两份文件摘掉；再停 409；启用回 active
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid}).json()["lifecycle"], "disabled")
        self.assertNotIn(gid, (self.dir / "passwd").read_text() + (self.dir / "acl").read_text())
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/enable", json={"confirm_id": gid}).json()["lifecycle"], "active")
        acts = [r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE target_id = %s ORDER BY id", (gid,)).fetchall()]
        self.assertEqual(acts, ["gateway.register", "gateway.credential.issue", "gateway.credential.reset", "gateway.disable", "gateway.enable"])

    def test_refresh_serialized_by_advisory_lock(self):
        """A：refresh 在事务里先拿 advisory 锁再读库。另一事务持锁时改了库，refresh 等锁、读到提交后的新状态。"""
        gid = self.register()["id"]
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid}).status_code, 200)
        self.assertIn(gid, (self.dir / "passwd").read_text())
        import psycopg
        with psycopg.connect(DSN) as holder:
            holder.execute("SELECT pg_advisory_xact_lock(%s)", (mqttauth.LOCK_KEY,))
            holder.execute("UPDATE gateway SET status = 'disabled' WHERE id = %s", (gid,))
            t = threading.Thread(target=mqttauth.refresh, args=(self.pool,))
            t.start()
            time.sleep(0.8)
            self.assertTrue(t.is_alive(), "refresh 应在等锁")
            self.assertIn(gid, (self.dir / "passwd").read_text())
            holder.commit()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertNotIn(gid, (self.dir / "passwd").read_text())
        self.su.execute("UPDATE gateway SET status = 'active' WHERE id = %s", (gid,))
        mqttauth.refresh(self.pool)

    def test_sync_failure_surfaces(self):
        """B：写文件持续失败 → 签发仍 200 + zip，X-Broker-Sync: failed；停用 200，broker_sync.ok = false；详情带状态；恢复后 ok。"""
        gid = self.register()["id"]
        boom = mock.patch.object(mqttauth, "_write_atomic", side_effect=OSError("No space left on device"))
        with boom, mock.patch.object(mqttauth, "BACKOFF_S", (0, 0)), mock.patch.object(mqttauth, "RETRY_LATER_S", 3600):
            r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
            self.assertEqual((r.status_code, r.headers["x-broker-sync"]), (200, "failed"))
            r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIs(r.json()["broker_sync"]["ok"], False)
            self.assertIn("No space left", r.json()["broker_sync"]["last_error"])
            self.assertIs(self.req("platform-admin", "GET", f"/api/admin/gateways/{gid}").json()["broker_sync"]["ok"], False)
            self.assertNotIn("broker_sync", self.req("demo-admin", "GET", f"/api/admin/gateways/{gid}").text)
        if mqttauth._retry_timer:
            mqttauth._retry_timer.cancel()
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/enable", json={"confirm_id": gid})
        self.assertIs(r.json()["broker_sync"]["ok"], True)
        self.assertIn(gid, (self.dir / "passwd").read_text())

    def test_register_rejects(self):
        other = self.q("SELECT m.id FROM device_model m WHERE m.category_code <> 'edge_gateway' AND m.status = 'active' ORDER BY m.id LIMIT 1")
        r = self.req("platform-admin", "POST", "/api/admin/gateways", json={"station_id": self.sid, "asset_id": self.asset(other), "name": "x"})
        self.assertEqual(r.status_code, 409, r.text)
        gw = self.register()   # 已绑定的资产不能再登记
        r = self.req("platform-admin", "POST", "/api/admin/gateways", json={"station_id": self.sid, "asset_id": gw["asset"]["id"], "name": "x"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/gateways", json={"station_id": 999999, "asset_id": 1, "name": "x"}).status_code, 404)

    def test_mixed_role_no_cross_project_credentials(self):
        """甲项目代理商管理员 + 乙项目 viewer：读乙项目网关看不到凭据历史 / 账号开关 / broker 同步（Codex 关口 F #6）。"""
        gid = self.register()["id"]
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid}).status_code, 200)
        # 库约束 user_scopes_owner_chk 目前禁止同一账号同时持有平台侧（agent_admin）和租户内角色；接口层仍按项目逐个判，防约束放宽后越权
        from types import SimpleNamespace as NS

        from newco import api_admin_gateways as G
        mixed = NS(is_platform_admin=False, stations={self.sid: frozenset({"viewer"}), -1: frozenset({"agent_admin"})})
        self.assertFalse(G._cred_visible(mixed, self.sid))
        self.assertTrue(G._cred_visible(mixed, -1))
        self.assertFalse(G._cred_visible(None, self.sid))
        # 接口：平台能看到；客户侧看不到（种子里 st-demo-02 不在 agent_demo 名下，代理商可见性由上面的纯逻辑断言覆盖）
        self.assertEqual(len(self.req("platform-admin", "GET", f"/api/admin/gateways/{gid}").json()["credentials"]), 1)
        for k in ("credentials", "mqtt_db_auth", "broker_sync"):
            self.assertNotIn(k, self.req("demo-admin", "GET", f"/api/admin/gateways/{gid}").json(), k)
        # /api/admin/me 暴露功能开关（前端据此隐藏「设备配置」页签）
        for v, want in (("0", False), ("1", True)):
            with mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": v}):
                self.assertIs(self.req("platform-admin", "GET", "/api/admin/me").json()["features"]["project_device_config"], want)

    def test_switch_off_and_missing_url(self):
        gid = self.register()["id"]
        with mock.patch.dict(os.environ, {"MQTT_DB_AUTH": "0"}):
            self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid}).status_code, 409)
            # 开关关时停用撤不了权 → 409 not_enabled，状态不变、不写审计（Codex 关口 F #2）
            r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/disable", json={"confirm_id": gid})
            self.assertEqual((r.status_code, r.json()["code"]), (409, "not_enabled"), r.text)
            self.assertEqual(self.q("SELECT status FROM gateway WHERE id = %s", gid), "pending")
            self.assertEqual(self.q("SELECT count(*) FROM audit_log WHERE action = 'gateway.disable' AND target_id = %s", gid), 0)
        with mock.patch.dict(os.environ, {"MQTT_PUBLIC_URL": ""}):
            self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid}).status_code, 409)
        self.assertEqual(self.q("SELECT count(*) FROM gateway_credential WHERE gateway_id = %s", gid), 0)

    def test_legacy_static_rejects_credentials(self):
        """老网关同名静态账号在 broker 合并时优先，库里签发的密码不会生效 → 409，不写凭据。"""
        for gid in sorted(AG.LEGACY_STATIC):
            r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/credentials", json={"confirm_id": gid})
            self.assertEqual(r.status_code, 409, (gid, r.text))
        self.assertEqual(self.q("SELECT count(*) FROM gateway_credential WHERE gateway_id = ANY(%s)", sorted(AG.LEGACY_STATIC)), 0)


if __name__ == "__main__":
    unittest.main()
