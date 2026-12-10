"""孪生图文件导入数据库（newco/twin_import.py，组态孪生图 PR-9a）：演示工厂 B 那份旧格式手写布局导入、发布，以 newco_api 库账号跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_twin_import_db

没设 TEST_DB_DSN 时跳过。自己建一个站 zz-twin-imp（借演示站的租户和组织节点），设备编码照演示工厂 B（demo-1205 固定编码表）：
c1、meter-c1、ai8-01、pt-1、pt-2、pump-1；文件用 tests/fixtures/twin_demo_site.json（= demo-1205/twin/demo-site.json，站码 / 租户填本站）。
钉住：--dry-run 不写；导入 = 一个新版本 + 审计 import / publish（操作人 = --as，IP 记 cli）；同一份再跑不新建版本、不记审计；
改了再跑是第 2 版；没有写权限（演示账号、巡查员）不导；校验不过（别站设备、文件写着别的站）不导并列问题；有别人的草稿时要 --replace-draft。
"""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
SEED = "st-demo-01"
ST = "zz-twin-imp"
FIX = Path(__file__).resolve().parent / "fixtures" / "twin_demo_site.json"
DEVS = (("c1", "compressor", "compressor", ()), ("meter-c1", "meter", "power_meter", ("p_total", "energy_imp_kwh")),
        ("ai8-01", "ai_module", "ai_module", ("p_tank", "p_outlet")), ("pt-1", "sensor", "pressure_sensor", ()),
        ("pt-2", "sensor", "pressure_sensor", ()), ("pump-1", "other", "pump", ("run", "freq_hz", "p_total", "p_discharge")))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class TwinImportDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import api
        cls.api = api
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.clean()
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._finish)
        cls.tenant, ou = cls.su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED,)).fetchone()
        cls.sid = cls.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·演示工厂 B 导入') "
                                 "RETURNING id", (cls.tenant, ou, ST)).fetchone()[0]
        for code, kind, dtype, keys in DEVS:
            d = cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type) VALUES (%s, %s, %s, %s, %s, %s) "
                               "RETURNING id", (cls.tenant, cls.sid, code, code, kind, dtype)).fetchone()[0]
            for k in keys:
                cls.su.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, %s, 'active', 5)",
                               (cls.tenant, d, k))

    @classmethod
    def wipe(cls):
        with cls.su.transaction():
            cls.su.execute("SET LOCAL session_replication_role = replica")   # 版本行不可变：只在测试里绕过触发器
            for t in ("twin_layout", "twin_layout_version", "audit_log"):
                cls.su.execute(f"DELETE FROM {t} WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (ST,))

    @classmethod
    def clean(cls):
        cls.wipe()
        dv = "(SELECT id FROM device WHERE station_id IN (SELECT id FROM station WHERE code = %s))"
        cls.su.execute(f"DELETE FROM point WHERE device_id IN {dv}", (ST,))
        cls.su.execute("DELETE FROM device WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (ST,))
        cls.su.execute("DELETE FROM station WHERE code = %s", (ST,))

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.wipe()
        with self.api._cache_lock:
            self.api._cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def doc(self, **kw):
        d = json.loads(FIX.read_text(encoding="utf-8"))
        d.pop("_source", None)
        return {**d, "station": ST, "tenant": self.tenant, **kw}

    def run_cli(self, doc, *args, login="platform-admin"):
        from newco import twin_import
        f = Path(self.tmp.name) / "demo-site.json"
        f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        out = io.StringIO()
        code = twin_import.run(str(f), args[0] if args and not args[0].startswith("-") else ST, login, out=out,
                               dry_run="--dry-run" in args, replace_draft="--replace-draft" in args)
        return code, out.getvalue()

    def versions(self):
        return self.su.execute("SELECT seq, mode, content FROM twin_layout_version WHERE station_id = %s ORDER BY seq", (self.sid,)).fetchall()

    def audits(self):
        return self.su.execute("SELECT action, actor_login, ip, detail FROM audit_log WHERE station_id = %s ORDER BY id", (self.sid,)).fetchall()

    def test_dry_run_writes_nothing(self):
        code, out = self.run_cli(self.doc(), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("校验通过", out)
        self.assertIn("--dry-run", out)
        self.assertEqual((self.versions(), self.audits()), ([], []))
        self.assertIsNone(self.su.execute("SELECT draft FROM twin_layout WHERE station_id = %s", (self.sid,)).fetchone())

    def test_import_publish_then_idempotent_then_new_version(self):
        doc = self.doc()
        code, out = self.run_cli(doc)
        self.assertEqual(code, 0, out)
        self.assertIn("已发布：第 1 版", out)
        self.assertEqual([(s, m, c) for s, m, c in self.versions()], [(1, "full", doc)])
        self.assertEqual([(a, who, ip) for a, who, ip, _ in self.audits()],
                         [("twin_layout.import", "platform-admin", "cli"), ("twin_layout.publish", "platform-admin", "cli")])
        self.assertEqual(self.audits()[1][3]["note"], "从文件导入：demo-site.json")
        st = {"id": self.sid, "code": ST, "name": "x", "tenant_id": self.tenant}
        lay, meta = self.api._twin_compose(st)   # 看板：数据库已发布版本优先（文件删了、容器重建都还在）
        self.assertEqual((meta["source"], lay["title"]), ("db", "演示空压站 · 工艺流程"))
        self.assertEqual({d["id"] for d in lay["devices"]}, {d["id"] for d in doc["devices"]})
        self.assertIsNone(lay["layout_warning"])
        # 同一份再跑：不新建版本、不记审计
        code, out = self.run_cli(doc)
        self.assertEqual(code, 0, out)
        self.assertIn("无变化", out)
        self.assertEqual((len(self.versions()), len(self.audits())), (1, 2))
        # 改了再跑：第 2 版
        code, out = self.run_cli(self.doc(title="演示空压站 · 工艺流程（改）"))
        self.assertEqual(code, 0, out)
        self.assertEqual([v[0] for v in self.versions()], [1, 2])
        # 只把 1 改成 true（Python 里 True == 1）：也算改了，第 3 版（自审细节 1）
        d3 = self.doc(title="演示空压站 · 工艺流程（改）")
        d3["devices"][0]["flag"] = 1
        self.assertEqual(self.run_cli(d3)[0], 0)
        d3["devices"][0]["flag"] = True
        code, out = self.run_cli(d3)
        self.assertNotIn("无变化", out)
        self.assertEqual([v[0] for v in self.versions()], [1, 2, 3, 4])

    def test_long_note_truncated(self):
        from newco import twin_import
        f = Path(self.tmp.name) / "x.json"
        f.write_text(json.dumps(self.doc(), ensure_ascii=False), encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(twin_import.run(str(f), ST, "platform-admin", note="备" * 300, out=out), 0, out.getvalue())
        self.assertEqual(self.su.execute("SELECT length(note) FROM twin_layout_version WHERE station_id = %s", (self.sid,)).fetchone()[0], 200)

    def test_dry_run_validates_even_when_unchanged(self):
        """#140 Codex 第 1 轮必须修 1：发布后图里引用的设备移出了本站，再对原文件 --dry-run：照样按当前站点校验，
        报 device_gone、退出码 1（不被「内容没变」短路）。不带 --dry-run 的重复导入仍是「无变化」、不写。"""
        doc = self.doc()
        self.assertEqual(self.run_cli(doc)[0], 0)
        seed = self.su.execute("SELECT id FROM station WHERE code = %s", (SEED,)).fetchone()[0]
        self.su.execute("UPDATE device SET station_id = %s WHERE station_id = %s AND code = 'pump-1'", (seed, self.sid))
        self.addCleanup(self.su.execute, "UPDATE device SET station_id = %s WHERE station_id = %s AND code = 'pump-1'", (self.sid, seed))
        code, out = self.run_cli(doc, "--dry-run")
        self.assertEqual(code, 1, out)
        self.assertIn("device_gone", out)
        self.assertEqual((len(self.versions()), len(self.audits())), (1, 2))

    def test_readonly_list_account_rejected(self):
        """#140 Opus 第 1 轮建议 1：本来能写的账号（平台管理员）进了只读 / 演示名单，命令也拒绝：退出码 2，不写版本、不记审计。"""
        from unittest import mock

        from newco import authz
        with mock.patch.object(authz, "READONLY_LOGINS", frozenset({"platform-admin"})):
            code, out = self.run_cli(self.doc())
        self.assertEqual(code, 2, out)
        self.assertEqual((self.versions(), self.audits()), ([], []))

    def test_later_connection_timeout_exits_2(self):
        """#140 Codex 第 1 轮必须修 2：第一次取连接成功、后面取连接超时（PoolTimeout）→ 退出码 2，不是 1。"""
        from unittest import mock

        from psycopg_pool import PoolTimeout
        real, n = self.api.pool.connection, [0]

        def flaky(*a, **k):
            n[0] += 1
            if n[0] > 1:
                raise PoolTimeout("couldn't get a connection after 30.00 sec")
            return real(*a, **k)
        with mock.patch.object(self.api.pool, "connection", flaky):
            code, out = self.run_cli(self.doc())
        self.assertEqual(code, 2, out)
        self.assertIn("PoolTimeout", out)
        self.assertEqual(self.versions(), [])

    def test_needs_write_permission(self):
        for login in ("demo-admin", "viewer", "no-such-login"):
            with self.subTest(login=login):
                code, out = self.run_cli(self.doc(), login=login)
                self.assertEqual(code, 2, out)
        self.assertEqual((self.versions(), self.audits()), ([], []))

    def test_invalid_not_imported(self):
        bad = self.doc()
        bad["devices"][0]["device"] = "c2"                      # 本站没有的设备（拷错文件）
        for args in (("--dry-run",), ()):                         # --dry-run 也按同一套校验列出问题
            code, out = self.run_cli(bad, *args)
            self.assertEqual(code, 1, out)
            self.assertIn("device_gone", out)
        code, out = self.run_cli(self.doc(station="st-other"))  # 文件写着别的站
        self.assertEqual(code, 1, out)
        self.assertIn("other_station", out)
        code, out = self.run_cli({"hello": 1})                   # 认不出格式
        self.assertEqual(code, 1, out)
        self.assertEqual((self.versions(), self.audits()), ([], []))

    def test_existing_draft_needs_replace_flag(self):
        self.su.execute("INSERT INTO twin_layout (station_id, tenant_id, draft, draft_mode, draft_rev) VALUES (%s, %s, %s, 'full', 3)",
                        (self.sid, self.tenant, json.dumps(self.doc(title="别人的草稿"))))
        code, out = self.run_cli(self.doc())
        self.assertEqual(code, 2, out)
        self.assertIn("--replace-draft", out)
        self.assertEqual(self.versions(), [])
        code, out = self.run_cli(self.doc(), "--dry-run")         # 只校验：照样校验，提示有草稿（自审细节 2）
        self.assertEqual(code, 0, out)
        self.assertIn("--replace-draft", out)
        self.assertIn("校验通过", out)
        code, out = self.run_cli(self.doc(), "--replace-draft")
        self.assertEqual(code, 0, out)
        self.assertEqual([v[0] for v in self.versions()], [1])


class TwinImportNoDbTest(unittest.TestCase):
    """不连库也能跑：连库失败、没接住的异常都归到退出码 2（1 只表示校验不通过）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f = Path(self.tmp.name) / "x.json"
        self.f.write_text('{"version": 1, "devices": []}', encoding="utf-8")

    def test_first_connection_failure_exits_2(self):
        """#140 Codex 第 1 轮必须修 2：打开连接池失败、第一次取连接超时 → 2。"""
        import psycopg
        from unittest import mock

        from psycopg_pool import PoolTimeout

        from newco import api, twin_import
        for patch in (mock.patch.object(api.pool, "connection", side_effect=PoolTimeout("timeout")),
                      mock.patch.object(api.pool, "open", side_effect=psycopg.OperationalError("connection refused"))):
            with self.subTest(patch=patch.attribute), patch, mock.patch.object(type(api.pool), "closed", new_callable=mock.PropertyMock, return_value=True):
                out = io.StringIO()
                self.assertEqual(twin_import.run(str(self.f), "st-x", "someone", out=out), 2, out.getvalue())

    def test_main_catch_all_exits_2(self):
        """#140 Opus 第 1 轮细节 2：没接住的异常（如 RuntimeError）也是 2，不和「校验不通过」的 1 撞。"""
        from unittest import mock

        from newco import twin_import
        with mock.patch.object(twin_import, "run", side_effect=RuntimeError("boom")):
            self.assertEqual(twin_import.main([str(self.f), "--station", "st-x", "--as", "a"]), 2)


if __name__ == "__main__":
    unittest.main()
