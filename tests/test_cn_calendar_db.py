"""法定节假日种子（99zzf / 99zzg-cn-calendar-<年>.sql）：日期照国务院办公厅通知原文，一年一份，可重复执行，只动自己那一年。

NOTICE 是通知正文里和日期有关的原话（两份都在中国政府网，链接在种子文件头）。测试从原话里解析日期和星期，再和库里逐天比：
抄错日期、漏掉调休、星期对不上都会红。加新的一年：加种子文件、反向 SQL、compose 挂载，再在这里加一段原话。
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from newco import rule_core, rule_data
from tests.test_profile_import_migration_db import strip_tx

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FILES = {2026: "99zzf-cn-calendar-2026.sql", 2027: "99zzg-cn-calendar-2027.sql"}
NOTICE = {
    2026: """元旦：1月1日（周四）至3日（周六）放假调休，共3天。1月4日（周日）上班。
春节：2月15日（农历腊月二十八、周日）至23日（农历正月初七、周一）放假调休，共9天。2月14日（周六）、2月28日（周六）上班。
清明节：4月4日（周六）至6日（周一）放假，共3天。
劳动节：5月1日（周五）至5日（周二）放假调休，共5天。5月9日（周六）上班。
端午节：6月19日（周五）至21日（周日）放假，共3天。
中秋节：9月25日（周五）至27日（周日）放假，共3天。
国庆节：10月1日（周四）至7日（周三）放假调休，共7天。9月20日（周日）、10月10日（周六）上班。""",
    2027: """元旦：1月1日（周五）至3日（周日）放假，共3天。
春节：2月5日（农历除夕、周五）至13日（农历正月初八、周六）放假调休，共9天。1月31日（周日）、2月14日（周日）上班。
清明节：4月3日（周六）至5日（周一）放假，共3天。
劳动节：5月1日（周六）至5日（周三）放假调休，共5天。5月8日（周六）上班。
端午节：6月9日（周三）放假，共1天。
中秋节：9月15日（周三）放假，共1天。
国庆节：10月1日（周五）至7日（周四）放假调休，共7天。9月26日（周日）、10月9日（周六）上班。""",
}


def notice(year: int) -> dict[date, tuple[str, str]]:
    """通知原话 → {日期: (kind, note)}；星期和天数对不上就报错。"""
    out = {}

    def day(m: str, d: str, wd: str) -> date:
        x = date(year, int(m), int(d))
        assert "一二三四五六日"[x.weekday()] == wd, (x, wd)
        return x
    for line in NOTICE[year].splitlines():
        name, text = line.split("：")
        off, _, on = text.partition("天。")
        m = re.match(r"(\d+)月(\d+)日（(?:[^）]*、)?周(.)）(?:至(\d+)日（(?:[^）]*、)?周(.)）)?放假(?:调休)?，共(\d+)$", off)
        a = day(m[1], m[2], m[3])
        b = day(m[1], m[4], m[5]) if m[4] else a
        assert (b - a).days + 1 == int(m[6]), line
        out.update({a + timedelta(days=i): ("holiday", name) for i in range(int(m[6]))})
        out.update({day(*x): ("workday", f"{name}调休") for x in re.findall(r"(\d+)月(\d+)日（周(.)）", on)})
    return out


class FileTest(unittest.TestCase):
    def test_files(self):
        self.assertEqual(sorted(FILES.values()), sorted(p.name for p in (ROOT / "deploy/db/init").glob("*cn-calendar*")))   # 加了种子就要加原话
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        for year, name in FILES.items():
            self.assertGreater(name, "99zzd-automation-rules.sql")
            self.assertIn(f"./deploy/db/init/{name}:/docker-entrypoint-initdb.d/{name}:ro", compose)
            fwd = (ROOT / "deploy/db/init" / name).read_text(encoding="utf-8")
            self.assertRegex(fwd, rf"国务院办公厅关于{year}年部分节假日安排的通知（国办发明电〔{year - 1}〕\d+号")
            self.assertRegex(fwd, r"https://www\.gov\.cn/zhengce/content/\d+/content_\d+\.htm")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SeedTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.c = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.c.close)
        tx = self.c.transaction(force_rollback=True)
        tx.__enter__()
        self.addCleanup(tx.__exit__, None, None, None)
        self.c.execute("DELETE FROM cn_calendar")

    def run_sql(self, where, year):
        self.c.execute(strip_tx((ROOT / f"deploy/db/{where}" / FILES[year]).read_text(encoding="utf-8")))

    def rows(self):
        return {d: (k, n) for d, k, n in self.c.execute("SELECT day, kind, note FROM cn_calendar").fetchall()}

    def test_same_as_notice(self):
        for year in FILES:
            self.run_sql("init", year)
            self.assertEqual({d: v for d, v in self.rows().items() if d.year == year}, notice(year))

    def test_rerun_fixes_own_year_only(self):
        self.run_sql("init", 2026)
        self.c.execute("INSERT INTO cn_calendar (day, kind) VALUES ('2027-03-03', 'holiday'), ('2028-01-01', 'holiday')")
        self.c.execute("UPDATE cn_calendar SET kind = 'workday' WHERE day = '2026-10-01'")
        self.run_sql("init", 2027)
        self.run_sql("init", 2027)
        left = {**notice(2026), **notice(2027), date(2026, 10, 1): ("workday", "国庆节"), date(2028, 1, 1): ("holiday", "")}
        self.assertEqual(self.rows(), left)
        self.run_sql("init", 2026)
        self.assertEqual(self.rows(), {**left, **notice(2026)})

    def test_rollback(self):
        self.c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        for year, name in FILES.items():
            self.run_sql("init", year)
            self.c.execute("INSERT INTO schema_migrations VALUES (%s, 'x') ON CONFLICT DO NOTHING", (name,))
        self.run_sql("rollback", 2027)
        self.assertEqual(self.rows(), notice(2026))
        self.assertEqual(self.c.execute("SELECT filename FROM schema_migrations WHERE filename = ANY(%s)", (list(FILES.values()),)).fetchall(), [(FILES[2026],)])

    def test_workday_and_warning(self):
        """导入后：工作日按放假和调休算；发布时不再说没导入，还没公布的年份照样提醒。"""
        for year in FILES:
            self.run_sql("init", year)
        cal = rule_core.Calendar(ZoneInfo("Asia/Shanghai"), {d: k for d, (k, _) in self.rows().items()})
        for d, want in ((date(2027, 1, 1), False), (date(2027, 1, 4), True), (date(2027, 2, 14), True), (date(2027, 2, 8), False), (date(2027, 9, 16), True), (date(2026, 12, 16), True)):
            self.assertEqual(cal.is_workday(d), want, d)
        site = rule_data.Site({}, {}, {}, {})
        for now, missing in ((datetime(2026, 12, 16), []), (datetime(2027, 11, 30), []), (datetime(2027, 12, 1), [2028])):
            ctx = rule_data.context(self.c, site, now)
            self.assertEqual([y for y in ctx.years if y not in ctx.calendar_years], missing, now)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MigrateTest(unittest.TestCase):
    """真 migrate.sh 跑真迁移文件（从第一份日历起只留日历），单独建一个库：首次、重跑、改旧的一年、逐份反向、整条线反向、再正迁。"""
    DB = f"newco_caltest_{os.getpid()}"

    def setUp(self):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        if not shutil.which("psql"):
            if os.environ.get("CI"):
                raise RuntimeError("CI 里找不到 psql，migrate.sh 测试跑不了")
            self.skipTest("psql 不可用（应用镜像内）")
        su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        su.execute(f"DROP DATABASE IF EXISTS {self.DB} WITH (FORCE)")
        su.execute(f"CREATE DATABASE {self.DB}")
        self.addCleanup(su.execute, f"DROP DATABASE IF EXISTS {self.DB} WITH (FORCE)")
        info = conninfo_to_dict(make_conninfo(DSN, dbname=self.DB))
        keys = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD", "dbname": "PGDATABASE"}   # 不出现在命令行
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("PG")}, **{v: str(info[k]) for k, v in keys.items() if info.get(k)},
                    "MIGRATE_PSQL": "psql -X", "PGCLIENTENCODING": "UTF8"}
        tmp = tempfile.TemporaryDirectory(prefix="caltest-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        shutil.copytree(ROOT / "deploy/db", self.tmp / "deploy/db")
        for f in (self.tmp / "deploy/db/init").glob("*.sql"):   # 从第一份日历起只留日历：别的新迁移不影响下面「重跑了哪些」的断言
            if f.name > min(FILES.values()) and f.name not in FILES.values():
                f.unlink()
        (self.tmp / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/migrate.sh", self.tmp / "scripts")
        (self.tmp / ".env").write_text("COMPOSE_PROFILES=sim\n")   # 98-llm 跳过
        for f in ("10-schema", "30-seed"):
            self.psql("init", f"{f}.sql")
        self.db = psycopg.connect(make_conninfo(DSN, dbname=self.DB), autocommit=True)
        self.addCleanup(self.db.close)

    def sh(self, *cmd):
        r = subprocess.run(cmd, env=self.env, cwd=self.tmp, capture_output=True, text=True, errors="replace", timeout=300, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        return r.stdout

    def psql(self, where, name):
        self.sh("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", f"deploy/db/{where}/{name}")

    def migrate(self):
        """跑一遍 → 真执行了的文件。"""
        return re.findall(r"^migrate: deploy/db/init/(\S+\.sql)$", self.sh("sh", "scripts/migrate.sh"), re.M)

    def rows(self):
        return {d: (k, n) for d, k, n in self.db.execute("SELECT day, kind, note FROM cn_calendar").fetchall()}

    def ledger(self):
        return {r[0] for r in self.db.execute("SELECT filename FROM schema_migrations WHERE filename LIKE '%cn-calendar%'")}

    def test_whole_life(self):
        names, both = [FILES[y] for y in sorted(FILES)], {d: v for y in FILES for d, v in notice(y).items()}
        self.assertEqual(self.migrate()[-len(names):], names)
        self.assertEqual((self.rows(), self.ledger()), (both, set(names)))
        self.assertEqual(self.migrate(), [])
        sid = self.db.execute("SELECT min(id) FROM station").fetchone()[0]
        self.db.execute("INSERT INTO auto_calendar_day (station_id, day, kind) VALUES (%s, '2026-10-01', 'on')", (sid,))
        with open(self.tmp / "deploy/db/init" / names[0], "a") as f:   # 国务院临时改安排：改旧的一年，后面的年份按序重跑
            f.write("INSERT INTO cn_calendar VALUES ('2026-12-31', 'holiday', '临时');\n")
        self.assertEqual(self.migrate(), names)
        self.assertEqual(self.rows(), {**both, date(2026, 12, 31): ("holiday", "临时")})
        shutil.copy(ROOT / "deploy/db/init" / names[0], self.tmp / "deploy/db/init")
        self.assertEqual(self.migrate(), names)
        self.assertEqual(self.rows(), both)   # 改回来，多的那天就没了
        self.assertEqual(self.db.execute("SELECT day, kind FROM auto_calendar_day").fetchall(), [(date(2026, 10, 1), "on")])
        for i in reversed(range(len(names))):   # 从后往前一份份撤
            self.psql("rollback", names[i])
            self.assertEqual((self.rows(), self.ledger()), ({d: v for d, v in both.items() if d.year in sorted(FILES)[:i]}, set(names[:i])))
        self.assertEqual(self.migrate(), names)
        self.assertEqual(self.rows(), both)
        for f in ("99zze-automation-eval.sql", "99zzd-automation-rules.sql"):   # 整条规则线撤掉：日历的表和台账行一起没了
            self.psql("rollback", f)
        self.assertEqual((self.db.execute("SELECT to_regclass('cn_calendar')").fetchone(), self.ledger()), ((None,), set()))
        self.assertEqual(self.migrate()[-len(names) - 2:], ["99zzd-automation-rules.sql", "99zze-automation-eval.sql", *names])
        self.assertEqual((self.rows(), self.ledger()), (both, set(names)))


if __name__ == "__main__":
    unittest.main()
