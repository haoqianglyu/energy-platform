"""法定节假日种子（99zzf / 99zzg-cn-calendar-<年>.sql）：日期照国务院办公厅通知原文，一年一份，可重复执行，只动自己那一年。

NOTICE 是通知正文里和日期有关的原话（两份都在中国政府网，链接在种子文件头）。测试从原话里解析日期和星期，再和库里逐天比：
抄错日期、漏掉调休、星期对不上都会红。加新的一年：加种子文件、反向 SQL、compose 挂载，再在这里加一段原话。
"""
import os
import re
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


if __name__ == "__main__":
    unittest.main()
