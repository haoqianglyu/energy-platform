"""99zi：gateway_new_ip 改为一次性事件（开出即 ended_at = started_at）的数据库测试。没设 TEST_DB_DSN 时跳过（CI 有临时库）。
新 IP 告警插入即结束、不写 recovered、不入队恢复通知；hw_serial_dup 仍是状态类；迁移补值幂等、只动该补的行、
按文件头的回滚 SQL 能恢复，且补值和回滚都不产生时间线事件和通知任务；未确认的事件不参与自动归档。"""
import os
import re
import shutil
import subprocess
import unittest
from contextlib import contextmanager
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
MIG = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init" / "99zi-gateway-new-ip-event.sql"
GW = "zz-99zi-gw"


def rollback_sql() -> str:
    """文件头注释里的回滚 SQL（BEGIN; … COMMIT;），去掉注释前缀和行尾注释。"""
    text = MIG.read_text(encoding="utf-8")
    block = text[text.index("--   BEGIN;"):text.index("--   COMMIT;") + len("--   COMMIT;")]
    return "\n".join(re.sub(r"\s+--.*$", "", ln[len("--   "):]) for ln in block.splitlines()) + "\n"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class GatewayNewIpEventDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.sid, cls.tenant = cls.su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'").fetchone()
        cls.clean()

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.close()

    @classmethod
    def clean(cls):
        ids = [r[0] for r in cls.su.execute("SELECT id FROM alarm WHERE subject LIKE %s", (GW + "%",))]
        cls.su.execute("DELETE FROM alarm_event_fix_99zi WHERE alarm_id = ANY(%s)", (ids,))
        cls.su.execute("DELETE FROM alarm WHERE id = ANY(%s)", (ids,))

    @contextmanager
    def tx(self):
        c = self.psycopg.connect(DSN)
        try:
            yield c
        finally:
            c.rollback()
            c.close()

    def psql(self, sql=None, path=None):
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", *(["-f", str(path)] if path else [])], input=sql,
                           capture_output=True, text=True, env={**os.environ, "PGCLIENTENCODING": "UTF8"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def kinds(self, c, aid):
        return [r[0] for r in c.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (aid,)).fetchall()]

    def tasks(self, c, aid):
        return [r[0] for r in c.execute("SELECT kind FROM notify_task WHERE alarm_id = %s ORDER BY id", (aid,)).fetchall()]

    def ins(self, c, rule, subj, started, ended):
        return c.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at, module) "
                         f"VALUES (%s, %s, %s, %s, 'warning', 'zz-99zi', {started}, {ended}, 'platform') RETURNING id",
                         (self.tenant, self.sid, rule, subj)).fetchone()[0]

    # ---------- 1. 新 IP：插入即结束，只有 triggered，不入队恢复通知；每天最多一条 ----------
    def test_01_new_ip_is_event(self):
        with self.tx() as c:
            c.execute("UPDATE alarm_level SET notify_recovery = true WHERE severity = 'warning'")   # 就算警告级开了恢复通知也不发
            c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (GW, self.tenant, self.sid))
            c.execute("SET ROLE newco_configd")
            ip = lambda x: c.execute("SELECT record_gateway_ip(%s, %s, now())", (GW, x)).fetchone()[0]   # noqa: E731
            self.assertEqual([ip("203.0.113.5"), ip("198.51.100.7"), ip("198.51.100.8")], ["first", "new_ip", "new_ip_quiet"])
            c.execute("RESET ROLE")
            rows = c.execute("SELECT id, ended_at = started_at, closed_at FROM alarm WHERE rule = 'gateway_new_ip' AND subject = %s",
                             (GW,)).fetchall()
            self.assertEqual([r[1:] for r in rows], [(True, None)])   # 当天只一条，已结束、未关闭（等人确认 / 关闭）
            a1 = rows[0][0]
            self.assertEqual(self.kinds(c, a1), ["triggered"])
            self.assertEqual(self.tasks(c, a1), ["triggered"])
            # 第二天又换 IP：新开一条，前一条不动（不再「结束上一条」，不写 recovered）
            c.execute("UPDATE gateway SET last_ip_alert_on = last_ip_alert_on - 1 WHERE id = %s", (GW,))
            c.execute("SET ROLE newco_configd")
            self.assertEqual(ip("192.0.2.9"), "new_ip")
            c.execute("RESET ROLE")
            ids = [r[0] for r in c.execute("SELECT id FROM alarm WHERE rule = 'gateway_new_ip' AND subject = %s AND ended_at = started_at "
                                           "ORDER BY id", (GW,))]
            self.assertEqual(len(ids), 2)
            self.assertEqual([self.kinds(c, a) for a in ids], [["triggered"], ["triggered"]])
            self.assertEqual([self.tasks(c, a) for a in ids], [["triggered"], ["triggered"]])
            # 事件已结束：可以直接人工关闭（alarm_closed_ended_chk 满足）
            c.execute("UPDATE alarm SET closed_at = now(), close_reason = 'other' WHERE id = %s", (a1,))
            self.assertEqual(self.kinds(c, a1), ["triggered", "closed"])

    # ---------- 2. hw_serial_dup 仍是状态类 ----------
    def test_02_hw_serial_dup_unchanged(self):
        with self.tx() as c:
            c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (GW, self.tenant, self.sid))
            c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_hw_serial_dup', 't', 'a')", (GW,))
            c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_hw_serial_dup', 't', 'b')", (GW,))   # 冲突更新说明，不新建
            rows = c.execute("SELECT id, descr, ended_at FROM alarm WHERE rule = 'gateway_hw_serial_dup' AND subject = %s",
                             (GW,)).fetchall()
            self.assertEqual([r[1:] for r in rows], [("b", None)])
            c.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (rows[0][0],))
            self.assertEqual(self.kinds(c, rows[0][0]), ["triggered", "recovered"])

    # ---------- 2b. 自动归档：事件类未确认跳过，确认后照常；状态类不变 ----------
    def test_02b_archive_skips_unacked_event(self):
        from newco.alarm_lifecycle import archive_expired
        with self.tx() as c:
            old = "now() - interval '10 days'"
            ev = self.ins(c, "gateway_new_ip", GW + "1", old, old)
            ev_ack = self.ins(c, "gateway_new_ip", GW + "2", old, old)
            c.execute("UPDATE alarm SET acked_at = now() - interval '9 days' WHERE id = %s", (ev_ack,))
            dup = self.ins(c, "gateway_hw_serial_dup", GW + "3", "now() - interval '11 days'", old)
            c.execute("SET ROLE newco_api")
            while archive_expired(c, 7):   # 临时库里可能还有别的旧行：每轮最多 500，跑到没有为止
                pass
            c.execute("RESET ROLE")
            got = dict(c.execute("SELECT id, close_reason FROM alarm WHERE id = ANY(%s)", ([ev, ev_ack, dup],)).fetchall())
            self.assertEqual(got, {ev: None, ev_ack: "expired", dup: "expired"})
            c.execute("UPDATE alarm SET acked_at = now() WHERE id = %s", (ev,))   # 有人确认后，下一轮就归档
            c.execute("SET ROLE newco_api")
            self.assertEqual(archive_expired(c, 7), 1)
            self.assertEqual(c.execute("SELECT close_reason FROM alarm WHERE id = %s", (ev,)).fetchone()[0], "expired")

    # ---------- 3. 迁移：只补未结束的 gateway_new_ip；两遍幂等；不写时间线、不入队；回滚 SQL 能恢复 ----------
    def test_03_migration_backfill_and_rollback(self):
        su = self.su
        old_rec = su.execute("SELECT notify_recovery FROM alarm_level WHERE severity = 'warning'").fetchone()[0]
        try:
            su.execute("UPDATE alarm_level SET notify_recovery = true WHERE severity = 'warning'")
            # 模拟 99y 时代的数据（旧函数不在了，直接插）
            a_open = self.ins(su, "gateway_new_ip", GW + "1", "now() - interval '6 days'", "NULL")
            a_done = self.ins(su, "gateway_new_ip", GW + "2", "now() - interval '9 days'", "now() - interval '8 days'")
            a_dup = self.ins(su, "gateway_hw_serial_dup", GW + "3", "now() - interval '1 day'", "NULL")
            ids = [a_open, a_done, a_dup]
            snap = lambda: su.execute("SELECT id, ended_at, closed_at, repeat_count, updated_at FROM alarm WHERE id = ANY(%s) "   # noqa: E731
                                      "ORDER BY id", (ids,)).fetchall()
            side = lambda: su.execute("SELECT (SELECT count(*) FROM alarm_event WHERE alarm_id = ANY(%(i)s)), "   # noqa: E731
                                      "(SELECT count(*) FROM notify_task WHERE alarm_id = ANY(%(i)s))", {"i": ids}).fetchone()
            before, side0 = snap(), side()
            self.assertEqual(side0, (3, 3))   # 三条各一个 triggered、一个触发任务

            self.psql(path=MIG)
            after = snap()
            self.psql(path=MIG)   # 第二遍：什么都不变
            self.assertEqual(snap(), after)
            got = {r[0]: r for r in after}
            started = su.execute("SELECT started_at FROM alarm WHERE id = %s", (a_open,)).fetchone()[0]
            self.assertEqual(got[a_open][1], started)                     # 补成 started_at
            self.assertEqual(got[a_open][2:], (None, 0, before[0][4]))    # 不自动关闭、repeat_count / updated_at 不动
            self.assertEqual(got[a_done], before[1])                      # 已结束的旧记录不改
            self.assertEqual(got[a_dup], before[2])                       # 状态类不动
            self.assertEqual(su.execute("SELECT alarm_id, old_ended_at, new_ended_at FROM alarm_event_fix_99zi WHERE alarm_id = ANY(%s)",
                                        (ids,)).fetchall(), [(a_open, None, started)])
            self.assertEqual(side(), side0)                               # 没写 recovered、没入队任何通知
            trg = dict(su.execute("SELECT tgname, tgenabled FROM pg_trigger WHERE tgrelid = 'alarm'::regclass AND NOT tgisinternal"))
            self.assertEqual((trg["alarm_lifecycle_bu"], trg["alarm_event_au"]), ("O", "O"))   # 触发器已恢复

            self.psql(sql=rollback_sql())
            self.assertEqual(snap(), before)                              # 恢复成未结束
            self.assertEqual(side(), side0)                               # 回滚也不写 reopened、不入队
        finally:
            su.execute("UPDATE alarm_level SET notify_recovery = %s WHERE severity = 'warning'", (old_rec,))
            self.psql(path=MIG)   # 把函数 / 数据留在迁移后的状态（回滚 SQL 不改函数）
            self.clean()


if __name__ == "__main__":
    unittest.main()
