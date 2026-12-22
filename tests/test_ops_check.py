"""scripts/ops-check.sh：各项阈值、连续两次才算、重启计数、进数断流锁住、通知只在变化时发、文件和通知里没有名称和报错原文。

不碰真的 docker / systemd / 网络：PATH 最前面放假命令，数字从环境变量来。查库那句 SQL 另外拿临时库跑（要 TEST_DB_DSN）。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "scripts" / "ops-check.sh"
STUBS = {
    "docker": r"""#!/bin/sh
case "$*" in
  info*) echo / ;;
  *psql*) [ "${DB_FAIL:-0}" = 1 ] && { echo "FATAL: secret-host refused" >&2; exit 2; }; echo SET; echo "$DB_ROW" ;;
  ps*) [ "${PS_FAIL:-0}" = 1 ] && exit 1; echo ids ;;
  inspect*) printf '%b' "$CONTAINERS" ;;
esac
""",
    "timeout": '#!/bin/sh\nshift; exec "$@"\n',
    "systemctl": '#!/bin/sh\necho "${UNIT:-inactive}"\n',
    "df": r"""#!/bin/sh
case "$1" in *i*) p=${INODE:-5} ;; *) p=${DISK:-40} ;; esac
echo "Filesystem 1024-blocks Used Available Capacity Mounted"; shift
for x in "$@"; do echo "/dev/zz 100000000 1 ${FREE_KB:-50000000} $p% $x"; done
""",
    "curl": r"""#!/bin/sh
[ "${CURL_FAIL:-0}" = 1 ] && exit 22
echo "ARGS $*" >> "$SENT"; cat >> "$SENT"
""",
}
CTN = ["db", "mosquitto", "ingest", "api", "caddy", "simulator"]


def containers(restarts=None, states=None, prefix="id") -> str:
    return "".join(f"{prefix}-{s} {s} {(restarts or {}).get(s, 0)} {(states or {}).get(s, 'running')} -\\n" for s in CTN)


class OpsCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ops-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "bin").mkdir()
        for name, body in STUBS.items():
            (self.tmp / "bin" / name).write_text(body)
            (self.tmp / "bin" / name).chmod(0o755)
        self.state, self.sent, self.backup, self.mem = self.tmp / "state", self.tmp / "sent", self.tmp / "last-success", self.tmp / "meminfo"
        self.backup.write_text("ok\n")
        self.memory(50)

    def memory(self, pct):
        self.mem.write_text(f"MemTotal: 1000000 kB\nMemFree: 1 kB\nMemAvailable: {pct * 10000} kB\n")

    def run_sh(self, *args, **env):
        base = {**os.environ, "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "OPS_ENV_FILE": str(self.tmp / "none"), "OPS_STATE_DIR": str(self.state),
                "OPS_BACKUP_FILE": str(self.backup), "OPS_MEMINFO": str(self.mem), "SENT": str(self.sent), "DB_ROW": "10 30 900 4 4 0 4", "CONTAINERS": containers()}
        r = subprocess.run(["sh", str(SH), *args], env={**base, **env}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def check(self, **env) -> dict:
        self.run_sh(**env)
        d = json.loads((self.state / "status.json").read_text())
        return {"level": d["level"], **{c["id"]: c for c in d["checks"]}}

    def levels(self, item, *envs):
        return [self.check(**e)[item]["level"] for e in envs]

    def test_all_ok(self):
        d = self.check()
        self.assertEqual({k: v["level"] for k, v in d.items() if k != "level"}, dict.fromkeys(("disk", "memory", "db", "ingest", "backup", "containers"), "ok"))
        self.assertEqual(d["level"], "ok")
        self.assertEqual((self.state / "status.json").stat().st_mode & 0o777, 0o644)   # api 容器里读得到
        self.assertLess(abs(json.loads((self.state / "status.json").read_text())["at"] - time.time()), 60)

    def test_disk_and_db(self):
        self.assertEqual(self.levels("disk", {"DISK": "79"}, {"DISK": "80"}, {"DISK": "90"}, {"INODE": "90"}), ["ok", "warn", "crit", "crit"])
        self.assertEqual(self.levels("db", {"DB_ROW": "23 30 900 4 4 0 4"}, {"DB_ROW": "24 30 900 4 4 0 4"}, {"DB_FAIL": "1"}, {"FREE_KB": "1000000"}), ["ok", "warn", "crit", "crit"])
        self.assertEqual(self.check(DB_FAIL="1")["ingest"]["level"], "unknown")
        self.assertEqual(self.check(DB_FAIL="1")["level"], "crit")

    def test_memory_needs_two_in_a_row(self):
        self.memory(14)
        self.assertEqual(self.levels("memory", {}), ["warn"])
        self.memory(7)
        self.assertEqual(self.levels("memory", {}, {}), ["warn", "crit"])
        self.memory(50)
        self.assertEqual(self.levels("memory", {}), ["ok"])
        self.memory(7)
        self.assertEqual(self.levels("memory", {}), ["warn"])

    def test_backup(self):
        for hours, want in ((25, "ok"), (27, "warn"), (51, "crit")):
            t = time.time() - hours * 3600
            os.utime(self.backup, (t, t))
            self.assertEqual(self.levels("backup", {}), [want], hours)
        os.utime(self.backup)
        self.assertEqual(self.levels("backup", {"UNIT": "failed"}), ["crit"])
        self.backup.unlink()
        d = self.check()["backup"]
        self.assertEqual((d["level"], "hours" in d), ("warn", False))

    def test_ingest_total_stop_latches_until_data_returns(self):
        some, none_, empty, back = ({"DB_ROW": f"10 30 900 {x}"} for x in ("4 1 0 1", "4 0 12 0", "0 0 1500 0", "0 0 0 2"))
        self.assertEqual(self.levels("ingest", empty, some, none_, empty, back), ["ok", "ok", "crit", "crit", "ok"])
        self.assertEqual(self.check(**some)["ingest"]["silent"], 3)
        self.assertEqual(self.levels("ingest", none_, {"DB_FAIL": "1"}, empty), ["crit", "unknown", "crit"])   # 中间查不到库也不忘

    def test_restarts(self):
        def c(n, **kw):
            return {"CONTAINERS": containers({"api": n}, **kw)}
        self.assertEqual(self.levels("containers", c(7), c(7), c(8), c(9), c(10)), ["ok", "ok", "warn", "warn", "crit"])   # 第一次见到的累计数不算
        self.assertEqual(self.check(**c(10))["containers"]["restarted"], ["api"])
        old = (self.state / "restarts").read_text()
        (self.state / "restarts").write_text(re.sub(r"^\d+", str(int(time.time()) - 1000), old, flags=re.M))
        self.assertEqual(self.levels("containers", c(10)), ["ok"])                       # 过了 15 分钟
        self.assertEqual(self.levels("containers", c(2, prefix="new")), ["ok"])          # 重新部署换了容器

    def test_services_down(self):
        down, sim, loop = ({"CONTAINERS": containers(states=s)} for s in ({"ingest": "exited"}, {"simulator": "exited"}, {"simulator": "restarting"}))
        self.assertEqual(self.levels("containers", sim, sim), ["ok", "ok"])              # 停着的模拟站不算
        self.assertEqual(self.levels("containers", down, down, {}), ["warn", "crit", "ok"])
        self.assertEqual(self.check(**down)["containers"]["down"], ["ingest"])
        self.assertEqual(self.levels("containers", {}, loop, loop), ["ok", "warn", "crit"])
        self.assertEqual(self.levels("containers", {"PS_FAIL": "1"}), ["unknown"])

    def test_notify_only_on_confirmed_change(self):
        url = {"OPS_NOTIFY_URL": "https://hook.example/SECRET", "OPS_HOST_ALIAS": 'p1"; x'}
        def n():
            return self.sent.read_text().count("ARGS") if self.sent.exists() else 0
        got = []
        for e in ({}, {"DISK": "85"}, {}, {"DISK": "85"}, {"DISK": "85", "CURL_FAIL": "1"}, {"DISK": "85"}, {"DISK": "85"}, {"DISK": "92"}, {"DISK": "92"}, {}, {}, {}):
            self.check(**url, **e)
            got.append(n())
        self.assertEqual(got, [0, 0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 3])
        lines = self.sent.read_text()
        self.assertNotIn("SECRET", "".join(x for x in lines.splitlines(True) if x.startswith("ARGS")))   # 地址不进命令行
        bodies = [json.loads(m) for m in re.findall(r"--data-binary (\{.*\}) -K", lines)]
        self.assertRegex(bodies[0]["text"], r"^平台自检 p1x · 磁盘：要看一下（已用% 85, inode已用% 5） · \d\d-\d\d \d\d:\d\d$")
        self.assertIn("磁盘：恢复正常 ·", bodies[2]["text"])

    def test_notify_robot_format_and_default_off(self):
        self.check(DISK="95"), self.check(DISK="95")
        self.assertFalse(self.sent.exists())
        self.check(DISK="95", DB_FAIL="1", OPS_NOTIFY_URL="https://hook.example/x", OPS_NOTIFY_FORMAT="robot")
        body = json.loads(re.search(r"--data-binary (\{.*\}) -K", self.sent.read_text())[1])
        self.assertEqual(body["msgtype"], "text")
        self.assertIn("磁盘：马上处理", body["text"]["content"])
        self.assertNotIn("secret-host", self.sent.read_text() + (self.state / "status.json").read_text())

    def test_dry_writes_nothing(self):
        r = self.run_sh("--dry", DISK="95", OPS_NOTIFY_URL="https://hook.example/x")
        self.assertEqual(json.loads(r.stdout)["level"], "crit")
        self.assertFalse(self.state.exists() or self.sent.exists())

    def test_install_keeps_config(self):
        (self.tmp / "bin" / "systemctl").write_text('#!/bin/sh\necho "$*" >> "$SENT"\n')
        root = self.tmp / "root"
        for _ in range(2):
            r = subprocess.run(["sh", str(ROOT / "deploy/ops/install.sh")], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "OPS_INSTALL_ROOT": str(root), "SENT": str(self.sent)})
            self.assertEqual(r.returncode, 0, r.stderr)
            env = root / "etc/newco-ops.env"
            self.assertEqual(env.stat().st_mode & 0o777, 0o600)
            env.write_text(env.read_text().replace("OPS_NOTIFY_URL=\n", "OPS_NOTIFY_URL=https://hook.example/keep\n"))
        self.assertIn("/keep", env.read_text())
        self.assertIn("enable --now newco-ops.timer", self.sent.read_text())
        self.assertTrue((root / "etc/systemd/system/newco-ops.timer").exists())


@unittest.skipUnless(os.environ.get("TEST_DB_DSN"), "TEST_DB_DSN 未设置")
class OpsSqlTest(unittest.TestCase):
    def test_counts(self):
        """脚本里那句 SQL 原样在库里跑：在用、断流、只有很久以前上报过的、从没上报过的。"""
        import psycopg
        sql = re.search(r'-c "\n(.*?)" 2>/dev/null', SH.read_text(), re.S)[1].split(";", 1)[1]
        with psycopg.connect(os.environ["TEST_DB_DSN"]) as c:
            c.execute("DELETE FROM ingest_batch")
            t, s = c.execute("SELECT tenant_id, id FROM station ORDER BY id LIMIT 1").fetchone()
            for name, ages in (("a", (60, 1)), ("b", (30,)), ("c", (3000,)), ("d", ())):
                gid = f"zz-ops-{name}-{uuid.uuid4().hex[:6]}"
                c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (gid, t, s))
                for i, m in enumerate(ages):
                    c.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                              "VALUES (%s, %s, gen_random_uuid(), %s, %s, 1, now() - make_interval(mins => %s))", (t, gid, i, i, m))
            row = c.execute(sql).fetchone()
            c.rollback()
        self.assertEqual(tuple(row[3:]), (2, 1, 1, 1))
        self.assertGreater(row[2], 0)


if __name__ == "__main__":
    unittest.main()
