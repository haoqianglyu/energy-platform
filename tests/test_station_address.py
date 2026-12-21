"""改项目地址、改项目名称（开关 ADMIN_STATION_ADDRESS_EDIT）：compose 传开关、迁移 99zza / 99zzm 挂载 / 排序 / 反向 SQL、接口文档。不需要数据库（库测试在 test_admin_db.LedgerDbTest）。"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIG = ROOT / "deploy/db/init/99zza-station-address.sql"


class StationAddressTest(unittest.TestCase):
    def test_compose(self):
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        api = compose.split("\n  api:\n", 1)[1].split("\n  configd:\n", 1)[0]
        self.assertIn("ADMIN_STATION_ADDRESS_EDIT: ${ADMIN_STATION_ADDRESS_EDIT:-0}", api)
        self.assertIn(f"./deploy/db/init/{MIG.name}:/docker-entrypoint-initdb.d/{MIG.name}:ro", compose)

    def test_migration_sorts_last_and_rollback(self):
        # migrate.sh 按 LC_ALL=C 字节序跑：排在 99zz-notify-channels.sql 之后（以后再加迁移不用改这条）
        names = sorted(p.name.encode() for p in (ROOT / "deploy/db/init").glob("[4-9]*.sql"))
        self.assertGreater(names.index(MIG.name.encode()), names.index(b"99zz-notify-channels.sql"))
        self.assertIn("GRANT UPDATE (address, city_code) ON station TO newco_api;", MIG.read_text(encoding="utf-8"))
        rb = (ROOT / "deploy/db/rollback" / MIG.name).read_text(encoding="utf-8")
        self.assertIn("REVOKE UPDATE (address, city_code) ON station FROM newco_api;", rb)
        self.assertIn(f"DELETE FROM schema_migrations WHERE filename = '{MIG.name}'", rb)

    def test_rename_migration(self):
        name = "99zzm-station-rename.sql"
        self.assertIn(f"./deploy/db/init/{name}:/docker-entrypoint-initdb.d/{name}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))
        self.assertGreater(name.encode(), b"99zzl-device-spec-rated.sql")
        sql, rb = ((ROOT / "deploy/db" / d / name).read_text(encoding="utf-8") for d in ("init", "rollback"))
        for t in ("station", "org_unit"):
            self.assertIn(f"GRANT UPDATE (name) ON {t} TO newco_api;", sql)
            self.assertIn(f"REVOKE UPDATE (name) ON {t} FROM newco_api;", rb)
        self.assertIn(f"DELETE FROM schema_migrations WHERE filename = '{name}'", rb)

    def test_name_length_same_as_application(self):
        from newco import api_admin
        limit = next(m.max_length for m in api_admin.ApplicationBody.model_fields["project_name"].metadata if hasattr(m, "max_length"))
        self.assertEqual(api_admin.PROJECT_NAME_MAX, limit)

    def test_flag_default_off(self):
        import os
        from unittest import mock

        from newco import api_admin
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADMIN_STATION_ADDRESS_EDIT", None)
            self.assertFalse(api_admin.address_edit_enabled())
        with mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "1"}):
            self.assertTrue(api_admin.address_edit_enabled())

    def test_openapi_doc(self):
        from newco.api import app
        for path, summary in (("address", "修改项目地址"), ("name", "修改项目名称")):
            op = app.openapi()["paths"]["/api/admin/projects/{station_id}/" + path]["patch"]
            self.assertEqual(op["summary"], summary)
            self.assertEqual(op["x-permission"]["roles"], ["platform_admin", "agent_admin"])
            self.assertTrue({"400", "403", "404"} <= set(op["responses"]))


if __name__ == "__main__":
    unittest.main()
