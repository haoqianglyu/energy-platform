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
  *psql*) echo "$*" > "$SQL"; [ "${DB_FAIL:-0}" = 1 ] && { echo "FATAL: secret-host refused" >&2; exit 2; }; echo SET; echo "$DB_ROW" ;;
  ps*) [ "${PS_FAIL:-0}" = 1 ] && exit 1; echo ids ;;
  inspect*.State.Health*) echo 'map has no entry for key "Health"' >&2; exit 1 ;;   # docker 29：没有健康检查的容器，State 里没有这个键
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
echo "ARGS $*" >> "$SENT"; cat >> "$SENT"; printf '%s' "${ANSWER:-}"
""",
}
CTN = ["db", "mosquitto", "ingest", "api", "agent", "caddy", "simulator"]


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
        self.state, self.run_dir, self.sent, self.backup, self.mem = self.tmp / "state", self.tmp / "run", self.tmp / "sent", self.tmp / "last-success", self.tmp / "meminfo"
        self.backup.write_text("ok\n")
        self.memory(50)

    def memory(self, pct, swap=0):
        self.mem.write_text(f"MemTotal: 1000000 kB\nMemFree: 1 kB\nMemAvailable: {pct * 10000} kB\nSwapTotal: 100 kB\nSwapFree: {100 - swap} kB\n")

    def run_sh(self, *args, rc=0, **env):
        base = {**os.environ, "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "OPS_ENV_FILE": str(self.tmp / "none"), "OPS_STATE_DIR": str(self.state), "OPS_RUN_DIR": str(self.run_dir), "SQL": str(self.tmp / "sql"), "NEWCO_DIR": str(ROOT),
                "OPS_BACKUP_FILE": str(self.backup), "OPS_MEMINFO": str(self.mem), "SENT": str(self.sent), "DB_ROW": "10 30 900 4 4 0 4 2 2 2", "CONTAINERS": containers()}
        r = subprocess.run(["sh", str(SH), *args], env={**base, **env}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, rc, r.stderr)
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
        self.assertEqual(self.levels("db", *({"DB_ROW": f"{n} 30 900 4 4 0 4 2 2 2"} for n in (23, 24, 27)), {"DB_FAIL": "1"}, {"DB_ROW": "10 30"}), ["ok", "warn", "crit", "crit", "crit"])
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
        self.memory(50, swap=80)
        self.assertEqual((self.levels("memory", {}), self.check()["memory"]["swap_pct"]), (["warn"], 80))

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
        some, none_, empty, back = ({"DB_ROW": f"10 30 900 {x}"} for x in ("4 1 0 1 1 1 1", "4 0 12 0 0 0 0", "0 0 1500 0 0 0 0", "0 0 0 2 0 0 0"))
        self.assertEqual(self.levels("ingest", empty, some, none_, empty, back), ["ok", "ok", "crit", "crit", "ok"])
        self.assertEqual(self.check(**some)["ingest"]["silent"], 3)
        self.assertEqual(self.levels("ingest", none_, {"DB_FAIL": "1"}, empty), ["crit", "unknown", "crit"])   # 中间查不到库也不忘

    def test_real_gateways_are_judged_apart_from_simulated(self):
        """真网关走外网，模拟站走本机：真的全断了，不能被还在跑的模拟站盖住。"""
        got = self.levels("ingest", *({"DB_ROW": f"10 30 900 5 {n} 0 {n} {x}"} for n, x in ((4, "3 2 2"), (2, "3 0 0"), (5, "1 1 1"), (4, "1 0 0"), (5, "1 1 1"))))
        self.assertEqual(got, ["ok", "crit", "ok", "warn", "ok"])
        # 断满 24 小时、不在「在用」里了：还是断着；刚恢复的头 10 分钟就解除
        for n, want in ((2, "crit"), (1, "warn")):
            got = self.levels("ingest", *({"DB_ROW": f"10 30 900 {x}"} for x in (f"6 4 0 4 {n} 0 0", "4 4 0 4 0 0 0", "4 4 0 4 0 0 0", "4 4 0 5 0 0 1")))
            self.assertEqual(got, [want, want, want, "ok"])
        self.assertEqual(self.check(DB_ROW="10 30 900 5 2 0 2 3 0 0")["ingest"]["real_silent"], 3)
        self.check(OPS_SIM_STATIONS="st-x1, st-x2'; DROP")
        self.assertIn("string_to_array('st-demo-01,st-demo-02,st-demo-03,st-chiller-01,st-x1,st-x2DROP', ',')", (self.tmp / "sql").read_text())

    def test_restarts(self):
        def c(n, **kw):
            return {"CONTAINERS": containers({"api": n}, **kw)}
        self.assertEqual(self.levels("containers", c(7), c(7), c(8), c(9), c(10)), ["ok", "ok", "warn", "warn", "crit"])   # 第一次见到的累计数不算
        self.assertEqual(self.check(**c(10))["containers"]["restarted"], ["api"])
        old = (self.run_dir / "restarts").read_text()
        (self.run_dir / "restarts").write_text(re.sub(r"^\d+", str(int(time.time()) - 1000), old, flags=re.M))
        self.assertEqual(self.levels("containers", c(10)), ["ok"])                       # 过了 15 分钟
        self.assertEqual(self.levels("containers", c(2, prefix="new")), ["ok"])          # 重新部署换了容器

    def test_services_down(self):
        down, sim, loop = ({"CONTAINERS": containers(states=s)} for s in ({"ingest": "exited"}, {"simulator": "exited"}, {"simulator": "restarting"}))
        self.assertEqual(self.levels("containers", sim, sim), ["ok", "ok"])              # 停着的模拟站不算
        self.assertEqual(self.levels("containers", down, down, {}), ["warn", "crit", "ok"])
        self.assertEqual(self.check(**down)["containers"]["down"], ["ingest"])
        self.assertEqual(self.levels("containers", {}, loop, loop), ["ok", "warn", "crit"])
        self.assertEqual(self.levels("containers", {"PS_FAIL": "1"}), ["unknown"])

    URL = {"OPS_NOTIFY_URL": "https://hook.example/s?key=SECRET&a=1", "OPS_HOST_ALIAS": 'p1"; x'}

    def texts(self) -> list[str]:
        lines = self.sent.read_text() if self.sent.exists() else ""
        self.assertNotIn("SECRET", "".join(x for x in lines.splitlines(True) if x.startswith("ARGS")))   # 地址不进命令行
        return [b.get("text") if isinstance(b.get("text"), str) else b["text"]["content"] for b in map(json.loads, re.findall(r"--data-binary (\{.*\}) -K", lines))]

    def counts(self, *envs):
        out = []
        for e in envs:
            self.check(**{**self.URL, **e})
            out.append(len(self.texts()))
        return out

    def test_notify_on_change_and_recovery(self):
        bad, worse = {"DISK": "85"}, {"DISK": "92"}
        self.assertEqual(self.counts({}, bad, {}, {}, {}, bad, {**bad, "CURL_FAIL": "1"}, bad, bad, worse, worse, {}, {}, {}, {}, {}), [0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 2, 2, 2, 2, 3, 3])
        t = self.texts()
        self.assertRegex(t[0], r"^平台自检 p1x · 磁盘：要看一下（已用 85%） · \d\d-\d\d \d\d:\d\d$")
        self.assertIn("磁盘：马上处理（已用 92%）", t[1])
        self.assertIn(" · 磁盘：恢复正常 · ", t[2])

    def test_notify_when_flapping(self):
        down = {"DB_FAIL": "1"}
        self.assertEqual(self.counts({}, down, {}, down, {}, down)[-1], 1)      # 时好时坏：发一次，不来回刷
        self.assertIn("数据库：马上处理（连不上）", self.texts()[0])
        self.assertIn("数据进来：要看一下（这次查不出来）", self.texts()[0])
        self.assertEqual(self.counts(*({}, {}, down) * 5)[-1], 1)              # 三次坏一次：不来回发「恢复 / 有问题」

    def test_no_flood_between_warn_and_crit(self):
        self.assertEqual(self.counts(*({"DISK": "92"}, {"DISK": "88"}, {"DISK": "88"}) * 4)[-1], 2)   # 先「要看一下」，再「马上处理」，之后不来回发
        self.assertEqual(self.counts(*[{"DISK": "88"}] * 4)[-1], 3)

    def test_critical_is_repeated_daily(self):
        worse = {"DISK": "92"}
        self.assertEqual(self.counts(worse, worse, worse), [0, 1, 1])
        f = self.run_dir / "state"
        f.write_text(re.sub(r"^(disk \S+ \S+ \S+) \d+", lambda m: f"{m[1]} {int(time.time()) - 86500}", f.read_text(), flags=re.M))
        self.assertEqual(self.counts(worse, worse), [2, 2])
        self.assertIn("磁盘：还没好，马上处理", self.texts()[1])

    def test_notify_even_when_result_cannot_be_stored(self):
        """磁盘写满：status.json 写不进，照样通知，而且不重复刷。"""
        self.state.write_text("这里是个文件，建不了目录")
        for _ in range(4):
            self.run_sh(rc=1, DISK="99", **self.URL)
        self.assertEqual(len(self.texts()), 1)

    def test_wording(self):
        two = lambda **e: [self.check(**{**self.URL, **e}) for _ in range(2)]   # noqa: E731
        two(CONTAINERS=containers({"api": 1}, {"ingest": "exited"}), UNIT="failed", DB_ROW="28 30 900 5 2 0 2 3 0 0", INODE="93")
        t = self.texts()[-1]
        for want in ("磁盘：马上处理（已用 40%，文件数 93%）", "数据库：马上处理（连接数 28 / 30）", "数据进来：马上处理（在用网关 5 台，断了 3 台；其中真网关 3 台，断了 3 台；最近一条是 0 分钟前；真网关一直没恢复）",
                     "备份：马上处理（上次成功是 0 小时前，最近一次失败了）", "（ingest 没在跑好）"):
            self.assertIn(want, t)
        self.check(CONTAINERS=containers({"api": 4}), **self.URL)
        self.assertIn("服务：马上处理（api 15 分钟内重启了 3 次）", self.texts()[-1])

    def test_robot_needs_errcode_zero_and_default_off(self):
        self.check(DISK="95"), self.check(DISK="95")
        self.assertFalse(self.sent.exists())
        bot = {**self.URL, "DISK": "95", "DB_FAIL": "1", "OPS_NOTIFY_FORMAT": "robot"}
        self.assertEqual(self.counts({**bot, "ANSWER": '{"errcode":93000,"errmsg":"x"}'}, {**bot, "ANSWER": '{"errcode": 0}'}, {**bot, "ANSWER": '{"errcode": 0}'})[-2:], [2, 2])   # 被拒收的下次再发
        self.assertIn("磁盘：马上处理", self.texts()[0])
        self.assertNotIn("secret-host", self.sent.read_text() + (self.state / "status.json").read_text())

    def test_test_notify(self):
        self.assertIn("发出去了", self.run_sh("--test-notify", **self.URL).stdout)
        self.assertIn("测试通知", self.texts()[0])
        self.run_sh("--test-notify", rc=1)
        self.run_sh("--test-notify", rc=1, ANSWER='{"errcode":1}', OPS_NOTIFY_FORMAT="robot", **self.URL)
        self.run_sh("--typo", rc=2)
        self.assertFalse(self.state.exists())

    def test_dry_writes_nothing(self):
        r = self.run_sh("--dry", DISK="95", OPS_NOTIFY_URL="https://hook.example/x")
        self.assertEqual(json.loads(r.stdout)["level"], "crit")
        self.assertFalse(self.state.exists() or self.run_dir.exists() or self.sent.exists())

    def test_install_keeps_config(self):
        (self.tmp / "bin" / "systemctl").write_text('#!/bin/sh\necho "$*" >> "$SENT"\n')
        root = self.tmp / "root"
        for _ in range(2):
            r = subprocess.run(["sh", str(ROOT / "deploy/ops/install.sh")], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "OPS_INSTALL_ROOT": str(root), "SENT": str(self.sent)})
            self.assertEqual(r.returncode, 0, r.stderr)
            env = root / "etc/newco-ops.env"
            self.assertEqual(env.stat().st_mode & 0o777, 0o600)
            env.write_text(env.read_text().replace("OPS_NOTIFY_URL=''\n", "OPS_NOTIFY_URL='https://hook.example/keep?a=1&b=2'\n"))
        self.assertIn("/keep", env.read_text())
        self.assertIn("发出去了", self.run_sh("--test-notify", OPS_ENV_FILE=str(env)).stdout)
        self.assertIn("/keep?a=1&b=2", self.sent.read_text())                 # 带 & 的地址读得完整
        self.assertIn("enable --now newco-ops.timer", self.sent.read_text())
        self.assertTrue((root / "etc/systemd/system/newco-ops.timer").exists())


@unittest.skipUnless(os.environ.get("TEST_DB_DSN"), "TEST_DB_DSN 未设置")
class OpsSqlTest(unittest.TestCase):
    def test_counts(self):
        """脚本里那句 SQL 原样在库里跑：在用、断流、只有很久以前上报过的、从没上报过的。"""
        import psycopg
        sql = re.search(r'-c "\n(.*?)" 2>/dev/null', SH.read_text(), re.S)[1].split(";", 1)[1]
        self.assertIn("'$SIMS'", sql)
        with psycopg.connect(os.environ["TEST_DB_DSN"]) as c:
            c.execute("DELETE FROM ingest_batch")
            c.execute("UPDATE station SET simulated = NULL")   # 没标的看 stations.yaml
            (t, s, _), (t2, s2, sim) = c.execute("SELECT tenant_id, id, code FROM station ORDER BY id LIMIT 2").fetchall()
            for name, ages, t, s in (("a", (60, 1), t, s), ("b", (30,), t, s), ("c", (3000,), t, s), ("d", (), t, s), ("e", (60, 1), t2, s2)):
                gid = f"zz-ops-{name}-{uuid.uuid4().hex[:6]}"
                c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (gid, t, s))
                for i, m in enumerate(ages):
                    c.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                              "VALUES (%s, %s, gen_random_uuid(), %s, %s, 1, now() - make_interval(mins => %s))", (t, gid, i, i, m))
            row = c.execute(sql.replace("$SIMS", sim)).fetchone()
            c.rollback()
        self.assertEqual(tuple(row[3:]), (3, 2, 1, 2, 2, 1, 1))   # e 在模拟站上，不算真网关
        self.assertGreater(row[2], 0)


if __name__ == "__main__":
    unittest.main()
