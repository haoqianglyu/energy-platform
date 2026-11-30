"""scripts/backup-db.sh：保留前缀（日 / 周 / 月）、加密分片上传、密钥只在变化时上传、pg_dump 失败不上传。

不连库、不连 OSS：PATH 最前面放假的 docker / age / curl。
- 假 docker：`compose ... exec -T db pg_dump` 输出一段带明文标记的数据；psql 输出版本 / 计数；FAIL_DUMP=1 时 pg_dump 失败。
- 假 age：`-R 公钥文件 -o 输出`，把 stdin 做 base64 写进输出（看不到明文标记 = 明文没落盘）。
- 假 curl：把 `-T 文件` 拷到假桶目录下的对象名，同时记一行 URL。
需要 GNU split / sha256sum（CI 的 ubuntu 有；macOS 本地跳过）。
"""
import datetime as dt
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "scripts" / "backup-db.sh"
PLAIN = "PLAINTEXT-DUMP-MARKER"

DOCKER = r"""#!/bin/sh
echo "docker $*" >> "$CALLS"
case "$*" in
  *pg_dumpall*) echo "CREATE ROLE newco_api; -- $PLAIN"; exit 0 ;;
  *pg_dump*) [ "${FAIL_DUMP:-0}" = 1 ] && { echo boom >&2; exit 3; }
             i=0; while [ $i -lt 400 ]; do echo "row $i $PLAIN"; i=$((i+1)); done; exit 0 ;;
  *server_version*) echo "16.15 timescaledb 2.31.0"; exit 0 ;;
  *count*) [ "${FAIL_COUNT:-0}" = 1 ] && { echo "ERROR: relation" >&2; exit 1; }
           printf 'alarm=264\nalarm_event=670\ntelemetry_max_ts=1796000000\n'; exit 0 ;;
esac
exit 0
"""
AGE = r"""#!/bin/sh
echo "age $*" >> "$CALLS"
out=''; while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift 2 ;; *) shift ;; esac; done
if [ -n "$out" ]; then base64 > "$out"; else base64; fi
"""
CURL = r"""#!/bin/sh
f=''; url=''
while [ $# -gt 0 ]; do case "$1" in -T) f=$2; shift 2 ;; -H|-X|-o|--retry|--retry-delay) shift 2 ;; http*) url=$1; shift ;; *) shift ;; esac; done
echo "curl $url" >> "$CALLS"
case "$url" in *${FAIL_ON:-NEVER-MATCH}*) echo "curl: (22) 503" >&2; exit 22 ;; esac
key=${url#http://*/}
mkdir -p "$BUCKET_DIR/$(dirname "$key")"; cp "$f" "$BUCKET_DIR/$key"
"""


@unittest.skipUnless(shutil.which("sha256sum") and subprocess.run(["split", "--version"], capture_output=True).returncode == 0,
                     "需要 GNU coreutils（CI ubuntu）")
class BackupRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="backup-test-"))
        self.bin = self.tmp / "bin"; self.bin.mkdir()
        for name, body in (("docker", DOCKER), ("age", AGE), ("curl", CURL)):
            p = self.bin / name; p.write_text(body); p.chmod(0o755)
        self.newco = self.tmp / "newco"; (self.newco / "secrets").mkdir(parents=True)
        (self.newco / ".env").write_text("POSTGRES_PASSWORD=x\n")
        (self.newco / "secrets" / "configd-signing.key").write_text("SECRET-KEY\n")
        (self.newco / "compose.yaml").write_text("services: {}\n")
        self.bucket = self.tmp / "bucket"; self.bucket.mkdir()
        self.work = self.tmp / "work"
        self.state = self.tmp / "state"
        rcp = self.tmp / "recipients.txt"; rcp.write_text("age1fakepublickey\n")
        self.calls = self.tmp / "calls.log"
        self.env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "CALLS": str(self.calls),
                    "PLAIN": PLAIN, "BUCKET_DIR": str(self.bucket), "BACKUP_ENV_FILE": str(self.tmp / "none.env"),
                    "BACKUP_BUCKET": "bkt", "BACKUP_ENDPOINT": "oss.example", "BACKUP_AGE_RECIPIENTS": str(rcp),
                    "BACKUP_WORK": str(self.work), "BACKUP_STATE_DIR": str(self.state), "NEWCO_DIR": str(self.newco),
                    "BACKUP_PART_SIZE": "4k", "BACKUP_SIM03_ETC": str(self.tmp / "no-sim03")}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_backup(self, date, **env):
        return subprocess.run(["sh", str(SH)], env={**self.env, "BACKUP_DATE": date, **env},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)

    def objects(self):
        return sorted(str(p.relative_to(self.bucket)) for p in self.bucket.rglob("*") if p.is_file())

    def test_sunday_goes_to_daily_and_weekly_split_and_encrypted(self):
        r = self.run_backup("2026-12-06")
        self.assertEqual(r.returncode, 0, r.stderr)
        objs = self.objects()
        for tier in ("daily", "weekly"):
            self.assertIn(f"{tier}/2026-12-06/manifest.txt", objs)
            self.assertIn(f"{tier}/2026-12-06/globals.sql.age", objs)
            parts = [o for o in objs if o.startswith(f"{tier}/2026-12-06/newco.dump.age.")]
            self.assertGreater(len(parts), 1, "4k 分片应切成多片")
        self.assertFalse([o for o in objs if o.startswith("monthly/")])
        # 明文标记不出现在桶里和本机工作目录（明文不落盘）
        for p in list(self.bucket.rglob("*")) + list(self.work.rglob("*")):
            if p.is_file():
                self.assertNotIn(PLAIN, p.read_text(errors="ignore"), p)
        # 清单里每个分片都有 sha256
        man = (self.bucket / "daily/2026-12-06/manifest.txt").read_text()
        self.assertIn("server=16.15 timescaledb 2.31.0", man)
        for o in objs:
            if o.startswith("daily/2026-12-06/newco.dump.age."):
                self.assertIn(Path(o).name, man)
        # 分片按顺序拼起来 = 加密后的整份（恢复时 cat 拼接）
        parts = sorted((self.bucket / "daily/2026-12-06").glob("newco.dump.age.[0-9][0-9][0-9]"))
        import base64
        plain = base64.b64decode(b"".join(p.read_bytes() for p in parts)).decode()
        self.assertTrue(plain.startswith("row 0 ") and plain.rstrip().endswith(f"row 399 {PLAIN}"))

    def test_first_of_month_goes_to_monthly(self):
        self.assertEqual(self.run_backup("2027-01-01").returncode, 0)
        objs = self.objects()
        self.assertIn("monthly/2027-01-01/manifest.txt", objs)
        self.assertFalse([o for o in objs if o.startswith("weekly/")])   # 2027-01-01 是周五

    def test_keys_uploaded_once_and_again_when_changed(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        keys = [o for o in self.objects() if o.startswith("keys/")]
        self.assertEqual(len([k for k in keys if k.startswith("keys/configd-signing.")]), 1)
        self.assertEqual(len([k for k in keys if k.startswith("keys/secrets.")]), 1)
        self.assertNotIn("SECRET-KEY", (self.bucket / [k for k in keys if "configd" in k][0]).read_text())
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(keys, [o for o in self.objects() if o.startswith("keys/")], "内容没变不重传")
        (self.newco / "secrets" / "configd-signing.key").write_text("ROTATED\n")
        self.assertEqual(self.run_backup("2026-12-09").returncode, 0)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/configd-signing.")]), 2)

    def test_dump_failure_uploads_nothing_and_fails(self):
        r = self.run_backup("2026-12-06", FAIL_DUMP="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.objects(), [])
        self.assertFalse((self.state / "last-success").exists())

    def test_local_keeps_only_latest(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(sorted(p.name for p in self.work.iterdir() if not p.name.startswith(".")), ["2026-12-08"])
        self.assertIn("2026-12-08", (self.state / "last-success").read_text())
        self.assertIn("status/last-success.txt", self.objects())

    def test_no_plaintext_secrets_on_disk_even_when_key_upload_fails(self):
        # 自审必须修 1：.env + secrets 打包走管道加密，keys/ 上传失败时本机也不留明文
        (self.newco / ".env").write_text("POSTGRES_PASSWORD=very-secret-value\n")
        r = self.run_backup("2026-12-07", FAIL_ON="keys/secrets.")
        self.assertNotEqual(r.returncode, 0)
        for p in self.work.rglob("*"):
            if p.is_file():
                self.assertNotIn(b"very-secret-value", p.read_bytes(), p)
                self.assertNotIn(b"SECRET-KEY", p.read_bytes(), p)
        self.assertFalse((self.state / "last-success").exists())

    def test_env_change_reuploads_secrets(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        (self.newco / ".env").write_text("POSTGRES_PASSWORD=changed\n")
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/secrets.")]), 2)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/configd-signing.")]), 1)

    def test_manifest_uploaded_last(self):
        # 分片上传失败时桶里不能有 manifest（manifest = 这份传全了）
        r = self.run_backup("2026-12-07", FAIL_ON="newco.dump.age.001")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("daily/2026-12-07/manifest.txt", self.objects())
        ups = [ln.split("/")[-1] for ln in self.calls.read_text().splitlines() if ln.startswith("curl ")]
        self.assertNotIn("manifest.txt", ups)

    def test_counts_query_failure_fails(self):
        r = self.run_backup("2026-12-07", FAIL_COUNT="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.objects(), [])

    def test_manifest_lists_parts_in_order(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        man = (self.bucket / "daily/2026-12-07/manifest.txt").read_text().splitlines()
        parts = [ln.split()[2] for ln in man if ln.startswith("part ")]
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts, sorted(parts))
        self.assertEqual(set(parts), {p.name for p in (self.bucket / "daily/2026-12-07").glob("newco.dump.age.[0-9]*")})


class BackupPlanTest(unittest.TestCase):
    def plan(self, d):
        r = subprocess.run(["sh", str(SH), "--plan", d], capture_output=True, text=True, timeout=10)
        return r.returncode, r.stdout.split()

    def test_plan_matches_calendar(self):
        d = dt.date(2024, 1, 1)
        while d < dt.date(2028, 1, 1):
            want = ["daily"] + (["weekly"] if d.isoweekday() == 7 else []) + (["monthly"] if d.day == 1 else [])
            self.assertEqual(self.plan(d.isoformat()), (0, want), d)
            d += dt.timedelta(days=13)   # 步长 13 天：几年内覆盖每个星期几和不同月份
        for d in ("2026-12-06", "2027-01-01", "2026-02-01", "2024-02-29"):
            x = dt.date.fromisoformat(d)
            want = ["daily"] + (["weekly"] if x.isoweekday() == 7 else []) + (["monthly"] if x.day == 1 else [])
            self.assertEqual(self.plan(d), (0, want), d)

    def test_plan_rejects_bad_date(self):
        self.assertEqual(self.plan("2026/12/06")[0], 2)


RESTORE = ROOT / "scripts" / "restore-db.sh"
RDOCKER = r"""#!/bin/sh
echo "docker $*" >> "$CALLS"
case "$*" in
  *extversion*) echo "${TS_GOT:-2.31.0}"; exit 0 ;;
  *pg_restore*) cat > "$RESTORE_IN"; [ "${FAIL_RESTORE:-0}" = 1 ] && { echo "pg_restore: error: boom" >&2; exit 1; }; exit 0 ;;
  "exec -i"*) cat > /dev/null; exit 0 ;;
esac
exit 0
"""
RAGE = r"""#!/bin/sh
[ "${BAD_KEY:-0}" = 1 ] && { echo "age: no identity matched" >&2; exit 1; }
f=''; for a in "$@"; do f=$a; done
case "$f" in *.age) cat "$f" ;; *) cat ;; esac
"""


@unittest.skipUnless(shutil.which("sha256sum"), "需要 GNU coreutils（CI ubuntu）")
class RestoreScriptTest(unittest.TestCase):
    """scripts/restore-db.sh：从仓库根目录用相对路径调用时也能读到 compose.yaml 里的镜像（恢复演练发现的问题）；sha256 不符就停。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="restore-test-"))
        self.bin = self.tmp / "bin"; self.bin.mkdir()
        for name, body in (("docker", RDOCKER), ("age", RAGE)):
            p = self.bin / name; p.write_text(body); p.chmod(0o755)
        self.bk = self.tmp / "bk"; self.bk.mkdir()
        import hashlib
        self.parts = {"newco.dump.age.000": b"AAA", "newco.dump.age.001": b"BBB", "newco.dump.age.002": b"CCC"}
        (self.bk / "globals.sql.age").write_bytes(b"G")
        lines = ["stamp=1", "server=16.15 timescaledb 2.31.0", "counts=a=1", f"sha256 {hashlib.sha256(b'G').hexdigest()} globals.sql.age"]
        for f, b in self.parts.items():
            (self.bk / f).write_bytes(b)
            lines.append(f"part {hashlib.sha256(b).hexdigest()} {f}")
        (self.bk / "manifest.txt").write_text("\n".join(lines) + "\n")
        (self.tmp / "key.txt").write_text("AGE-SECRET-KEY-FAKE\n")
        self.calls = self.tmp / "calls.log"
        self.restore_in = self.tmp / "restore-in.bin"
        self.env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "CALLS": str(self.calls),
                    "RESTORE_IN": str(self.restore_in)}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def restore(self, **env):
        return subprocess.run(["sh", str(RESTORE), str(self.bk), str(self.tmp / "key.txt")], cwd=ROOT,
                              env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)

    def test_parts_concatenated_in_manifest_order(self):
        r = self.restore()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.restore_in.read_bytes(), b"AAABBBCCC")
        self.assertIn("TEMPLATE template0", self.calls.read_text())

    def test_pg_restore_failure_is_nonzero(self):
        r = self.restore(FAIL_RESTORE="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pg_restore 有错误", r.stderr)

    def test_bad_key_stops_before_container(self):
        r = self.restore(BAD_KEY="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.calls.exists() and "docker run" in self.calls.read_text())

    def test_extra_or_missing_part_stops(self):
        (self.bk / "newco.dump.age.003").write_bytes(b"OLD")
        r = self.restore()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("分片和 manifest 对不上", r.stderr)
        (self.bk / "newco.dump.age.003").unlink(); (self.bk / "newco.dump.age.001").unlink()
        self.assertIn("分片和 manifest 对不上", self.restore().stderr)

    def test_extension_version_mismatch_stops(self):
        r = self.restore(TS_GOT="2.99.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("版本不符", r.stderr)

    def test_relative_invocation_finds_image(self):
        r = subprocess.run(["sh", "scripts/restore-db.sh", str(self.bk), str(self.tmp / "key.txt")], cwd=ROOT,
                           env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        run = [ln for ln in self.calls.read_text().splitlines() if ln.startswith("docker run")]
        self.assertTrue(run, self.calls.read_text())
        self.assertIn(" timescale/timescaledb:2.31.0-pg16 ", run[0] + " ")
        self.assertIn("--network none", run[0])

    def test_sha_mismatch_stops_before_docker(self):
        (self.bk / "newco.dump.age.000").write_bytes(b"tampered")
        r = subprocess.run(["sh", str(RESTORE), str(self.bk), str(self.tmp / "key.txt")], cwd=ROOT,
                           env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sha256 不符", r.stderr)
        self.assertFalse(self.calls.exists() and "docker run" in self.calls.read_text())


if __name__ == "__main__":
    unittest.main()
