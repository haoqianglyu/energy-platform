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
  *pg_dumpall*) [ "${FAIL_DUMPALL:-0}" = 1 ] && exit 4; echo "CREATE ROLE newco_api; -- $PLAIN"; exit 0 ;;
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
[ "${FAIL_AGE:-0}" = 1 ] && { cat > /dev/null; exit 5; }
# 只在分片模式（不带 -o，输出给 split）失败，并且先写出一部分数据：钉住 run_enc_split 里对 age 退出码的检查
case " $* " in *" -o "*) ;; *) [ "${FAIL_AGE_SPLIT:-0}" = 1 ] && { head -c 3000 | base64; cat > /dev/null; exit 5; } ;; esac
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
        return subprocess.run(["sh", str(SH)], env={**self.env, "BACKUP_DATE": date, "BACKUP_STAMP": "S1", **env},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)

    def objects(self):
        return sorted(str(p.relative_to(self.bucket)) for p in self.bucket.rglob("*") if p.is_file())

    def test_sunday_goes_to_daily_and_weekly_split_and_encrypted(self):
        r = self.run_backup("2026-12-06")
        self.assertEqual(r.returncode, 0, r.stderr)
        objs = self.objects()
        for tier in ("daily", "weekly"):
            self.assertIn(f"{tier}/2026-12-06/S1/manifest.txt", objs)
            self.assertIn(f"{tier}/2026-12-06/S1/globals.sql.age", objs)
            parts = [o for o in objs if o.startswith(f"{tier}/2026-12-06/S1/newco.dump.age.")]
            self.assertGreater(len(parts), 1, "4k 分片应切成多片")
        self.assertFalse([o for o in objs if o.startswith("monthly/")])
        # 明文标记不出现在桶里和本机工作目录（明文不落盘）
        for p in list(self.bucket.rglob("*")) + list(self.work.rglob("*")):
            if p.is_file():
                self.assertNotIn(PLAIN, p.read_text(errors="ignore"), p)
        # 清单里每个分片都有 sha256
        man = (self.bucket / "daily/2026-12-06/S1/manifest.txt").read_text()
        self.assertIn("server=16.15 timescaledb 2.31.0", man)
        for o in objs:
            if o.startswith("daily/2026-12-06/S1/newco.dump.age."):
                self.assertIn(Path(o).name, man)
        # 分片按顺序拼起来 = 加密后的整份（恢复时 cat 拼接）
        parts = sorted((self.bucket / "daily/2026-12-06/S1").glob("newco.dump.age.[0-9][0-9][0-9]"))
        import base64
        plain = base64.b64decode(b"".join(p.read_bytes() for p in parts)).decode()
        self.assertTrue(plain.startswith("row 0 ") and plain.rstrip().endswith(f"row 399 {PLAIN}"))

    def test_first_of_month_goes_to_monthly(self):
        self.assertEqual(self.run_backup("2027-01-01").returncode, 0)
        objs = self.objects()
        self.assertIn("monthly/2027-01-01/S1/manifest.txt", objs)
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
        self.assertNotIn("daily/2026-12-07/S1/manifest.txt", self.objects())
        ups = [ln.split("/")[-1] for ln in self.calls.read_text().splitlines() if ln.startswith("curl ")]
        self.assertNotIn("manifest.txt", ups)

    def test_counts_query_failure_fails(self):
        r = self.run_backup("2026-12-07", FAIL_COUNT="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.objects(), [])

    def test_manifest_lists_parts_in_order(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        man = (self.bucket / "daily/2026-12-07/S1/manifest.txt").read_text().splitlines()
        parts = [ln.split()[2] for ln in man if ln.startswith("part ")]
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts, sorted(parts))
        self.assertEqual(set(parts), {p.name for p in (self.bucket / "daily/2026-12-07/S1").glob("newco.dump.age.[0-9]*")})

    def test_same_day_retry_keeps_each_run_consistent(self):
        # Codex 第 1 轮必修 1 的复现：同一天第二次（分片数不同）不污染第一次，每个子目录分片 = 清单
        self.assertEqual(self.run_backup("2026-12-07", BACKUP_PART_SIZE="1k").returncode, 0)
        self.assertEqual(self.run_backup("2026-12-07", BACKUP_PART_SIZE="4k", BACKUP_STAMP="S2").returncode, 0)
        for stamp in ("S1", "S2"):
            folder = self.bucket / f"daily/2026-12-07/{stamp}"
            listed = {ln.split()[2] for ln in (folder / "manifest.txt").read_text().splitlines() if ln.startswith("part ")}
            self.assertEqual({p.name for p in folder.glob("newco.dump.age.[0-9][0-9][0-9]")}, listed, stamp)

    def test_same_day_retry_failure_leaves_earlier_run_intact(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        before = {p.name: p.read_bytes() for p in (self.bucket / "daily/2026-12-07/S1").iterdir()}
        r = self.run_backup("2026-12-07", BACKUP_STAMP="S2", FAIL_ON="S2/newco.dump.age.001")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in (self.bucket / "daily/2026-12-07/S1").iterdir()}, before)
        self.assertFalse((self.bucket / "daily/2026-12-07/S2/manifest.txt").exists())

    def test_stale_tmp_dirs_cleaned(self):
        self.assertNotEqual(self.run_backup("2026-12-07", FAIL_DUMP="1").returncode, 0)
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(sorted(p.name for p in self.work.iterdir() if not p.name.startswith(".")), ["2026-12-08"])

    def test_keys_reuploaded_to_new_bucket(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        self.assertEqual(self.run_backup("2026-12-08", BACKUP_BUCKET="bkt2").returncode, 0)
        ups = [ln for ln in self.calls.read_text().splitlines() if ln.startswith("curl http://bkt2.") and "/keys/" in ln]
        self.assertEqual(len(ups), 2, ups)   # configd 私钥 + secrets 包都传到新桶

    def test_age_failure_in_split_mode_after_partial_output(self):
        # 第 2 轮 Opus 建议 1：age 写出一部分后失败，split 照样成功——必须靠 age 的退出码拦下，不能把截断的 dump 当完整备份传上去
        r = self.run_backup("2026-12-07", FAIL_AGE_SPLIT="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("age 加密", r.stderr)
        self.assertEqual(self.objects(), [])
        self.assertFalse((self.state / "last-success").exists())

    def test_secrets_mtime_only_change_not_reuploaded(self):
        # 内容不变只改 mtime（deploy.sh 的 sed -i 就是这样）不重传
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        n = len([o for o in self.objects() if o.startswith("keys/")])
        (self.newco / ".env").write_text((self.newco / ".env").read_text())   # 同内容重写（deploy.sh 的 sed -i 就是这样）
        st = (self.newco / ".env").stat()
        os.utime(self.newco / ".env", (st.st_atime + 3600, st.st_mtime + 3600))   # 写完再挪 mtime，保证整秒也不同
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/")]), n)

    def test_new_recipient_reuploads_keys(self):
        # 第 2 轮 Codex 建议 2：加了接收方，keys/ 要用新的接收方集合重新加密上传
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        rcp = Path(self.env["BACKUP_AGE_RECIPIENTS"])
        rcp.write_text(rcp.read_text() + "age1secondrecipient\n")
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        keys = [o for o in self.objects() if o.startswith("keys/")]
        self.assertEqual(len([k for k in keys if k.startswith("keys/configd-signing.")]), 2, keys)
        self.assertEqual(len([k for k in keys if k.startswith("keys/secrets.")]), 2, keys)

    def test_recipient_order_dup_comment_not_reuploaded(self):
        # Codex 第 1 轮（#69）必修 1：接收方只换行序 / 重复 / 加注释空行不重传；集合变了（少一个）才重传
        rcp = Path(self.env["BACKUP_AGE_RECIPIENTS"])
        rcp.write_text("age1aaa\nage1bbb\n")
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        n = len([o for o in self.objects() if o.startswith("keys/")])
        rcp.write_text("# 备注\n\nage1bbb\nage1aaa\nage1bbb\n")
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/")]), n)
        rcp.write_text("age1aaa\n")
        self.assertEqual(self.run_backup("2026-12-09").returncode, 0)
        self.assertEqual(len([o for o in self.objects() if o.startswith("keys/")]), n + 2)

    def test_secrets_symlink_retarget_reuploads(self):
        # Codex 第 1 轮（#69）必修 1：secrets/ 里的符号链接改指向（目标文件都不变）要重传 secrets 包，configd 私钥不重传
        sd = self.newco / "secrets"
        (sd / "a.pem").write_text("A\n"); (sd / "b.pem").write_text("B\n")
        (sd / "current.pem").symlink_to("a.pem")
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        before = [o for o in self.objects() if o.startswith("keys/")]
        (sd / "current.pem").unlink(); (sd / "current.pem").symlink_to("b.pem")
        self.assertEqual(self.run_backup("2026-12-08").returncode, 0)
        new = sorted(set(o for o in self.objects() if o.startswith("keys/")) - set(before))
        self.assertEqual(len(new), 1, new)
        self.assertTrue(new[0].startswith("keys/secrets."), new)

    def test_other_failures_upload_nothing(self):
        for env in ({"FAIL_AGE": "1"}, {"FAIL_DUMPALL": "1"}):
            r = self.run_backup("2026-12-07", **env)
            self.assertNotEqual(r.returncode, 0, env)
            self.assertEqual(self.objects(), [], env)

    def test_missing_env_file_fails(self):
        (self.newco / ".env").unlink()
        r = self.run_backup("2026-12-07")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.state / "last-success").exists())

    def test_dump_runs_niced_inside_container(self):
        self.assertEqual(self.run_backup("2026-12-07").returncode, 0)
        self.assertIn("exec -T db nice -n 10 pg_dump", self.calls.read_text())
        self.assertIn("--exclude-table-data=agent_chat_file", self.calls.read_text())   # 附件只留 7 天，不进备份


INSTALL = ROOT / "deploy" / "backup" / "install.sh"


class InstallScriptTest(unittest.TestCase):
    """deploy/backup/install.sh：接收方文件的追加（Codex 第 1 轮（#69）必修 1）。BACKUP_INSTALL_ROOT 指到临时目录，假 age / systemctl。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="backup-install-"))
        self.bin = self.root / "bin"; self.bin.mkdir()
        for name in ("age", "systemctl", "apt-get"):
            p = self.bin / name; p.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.root}/calls.log"\n'); p.chmod(0o755)
        (self.root / "etc" / "systemd" / "system").mkdir(parents=True)
        self.rcp = self.root / "etc" / "newco-backup" / "age-recipients.txt"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def install(self, pub):
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "BACKUP_INSTALL_ROOT": str(self.root)}
        r = subprocess.run(["sh", str(INSTALL), pub], env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fresh_install(self):
        self.install("age1new")
        self.assertEqual(self.rcp.read_text(), "age1new\n")
        self.assertIn("BACKUP_BUCKET=keduyun-newco-backup-hz", (self.root / "etc" / "newco-backup.env").read_text())
        self.assertTrue((self.root / "etc" / "systemd" / "system" / "newco-backup.timer").exists())
        self.assertNotIn("apt-get", (self.root / "calls.log").read_text())   # 有 age 就不装

    def test_append_without_trailing_newline_and_idempotent(self):
        self.rcp.parent.mkdir(parents=True)
        self.rcp.write_text("age1old")   # 手工编辑，末尾没换行
        self.install("age1new")
        self.assertEqual(self.rcp.read_text(), "age1old\nage1new\n")
        self.install("age1new")   # 同一个公钥再装一次不重复
        self.install("age1old")
        self.assertEqual(self.rcp.read_text(), "age1old\nage1new\n")

    def test_existing_env_not_overwritten(self):
        env = self.root / "etc" / "newco-backup.env"; env.parent.mkdir(parents=True, exist_ok=True)
        env.write_text("BACKUP_BUCKET=custom\n")
        self.install("age1new")
        self.assertEqual(env.read_text(), "BACKUP_BUCKET=custom\n")

    def test_rejects_non_age_key(self):
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "BACKUP_INSTALL_ROOT": str(self.root)}
        r = subprocess.run(["sh", str(INSTALL), "AGE-SECRET-KEY-1XXX"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.rcp.exists())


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
  "container inspect"*|"volume inspect"*) [ "${EXISTS:-0}" = 1 ] && exit 0; exit 1 ;;
  *extversion*) echo "${TS_GOT:-2.31.0}"; exit 0 ;;
  *AtF=*) cat > /dev/null; printf '%s\n' "${RESTORED:-a=1}"; exit 0 ;;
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

    def test_existing_kept_restore_is_not_deleted(self):
        # Codex 第 1 轮必修 2：上次 --keep 留下的容器 / 卷在，就拒绝，不删
        r = self.restore(EXISTS="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("已有恢复容器", r.stderr)
        log = self.calls.read_text()
        self.assertNotIn("volume rm", log)
        self.assertNotIn("docker rm", log)

    def test_restored_counts_below_manifest_fail(self):
        r = self.restore(RESTORED="a=0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("少于清单", r.stderr)
        self.assertEqual(self.restore(RESTORED="a=5").returncode, 0)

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
