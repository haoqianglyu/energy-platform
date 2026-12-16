"""网关升级器的槽位动作：安装、切换、确认、回滚，以及在每一个落盘点断电 / 磁盘满之后能不能收尾。"""
import contextlib
import errno
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from newco import configd
from newco.ota import package
from newco.ota.package import Failed, check_files, package_info
from newco.ota.slots import Slots
from newco.ota.state import Layout, load_state, read_text
from ota_fixtures import info, make_pkg, tree, with_list

KEY = configd.Signer.generate()
NEXT = configd.Signer.generate()


class Boom(Exception):
    """模拟断电。"""


def seal(payload, signer=KEY):
    text = configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.n = 0
        p = mock.patch.object(package, "compile_pyc")     # 起子进程慢，单独测
        p.start()
        self.addCleanup(p.stop)
        self.fresh()

    def fresh(self):
        """一台刚装好 0.4.0（槽位 a）、接受了升到 0.4.1 的任务、包已下好的网关。"""
        self.n += 1
        root = self.tmp / str(self.n)
        self.lay = lay = Layout(root / "opt", root / "var")
        lay.slots.mkdir(parents=True)
        (lay.staging).mkdir(parents=True)
        for k, v in with_list(tree("0.4.0")).items():
            p = lay.slot("a") / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
        (lay.slot("a") / ".complete").write_text("0" * 64)
        os.symlink("slots/a", lay.current)
        lay.good.write_text("a\n")
        self.keys = root / "ota-keys.json"
        self.keys.write_text(json.dumps({"seq": 1, "release": [KEY.public_b64]}))
        self.pkg = make_pkg(lay.staging / "x.pkg", with_list(tree("0.4.1")))
        self.sha = package._sha256(self.pkg)
        self.art = {"arch": "aarch64", "python": "3.13", "glibc": "2.34", "file": "newco-gateway-0.4.1-aarch64-py313.tar.gz", "size": 1,
                    "sha256": self.sha, "tar_sha256": "e" * 64}
        self.rel = {"type": "ota.release.v1", "created_at": "", "rollback_floor": "0.4.0", "min_from": "0.4.0",
                    "keys": {"seq": 2, "release": [NEXT.public_b64]}, "artifacts": [self.art],
                    **{k: v for k, v in info("0.4.1").items() if k not in ("arch", "python")}}
        lay.busy.touch()
        self.s().save(phase="installing", watermark=7, task={"seq": 7, "rollout": 3, "sha256": self.sha, "slot_from": "a", "slot_to": "b",
                                                             "from": "0.4.0", "to": "0.4.1", "release": seal(self.rel)})

    def s(self, fault=None):
        return Slots(self.lay, self.keys, fault, sync=lambda: None)

    def install(self, s, selftest=lambda d: "", pkg=None):
        return s.install(pkg or self.pkg, self.art, self.rel, seal(self.rel), selftest)

    def fails_with(self, reason, fn, *a, **kw):
        with self.assertRaises(Failed) as cm:
            fn(*a, **kw)
        self.assertEqual(cm.exception.reason, reason, cm.exception)

    def check(self):
        """不变砖的四条 + 没有残留。"""
        lay = self.lay
        self.assertTrue(lay.complete(lay.cur()), lay.cur())
        check_files(lay.slot(lay.cur()))
        if lay.trial.exists():
            self.assertTrue(lay.complete(read_text(lay.trial / "prev")))
        left = [p.name for p in (*lay.slots.iterdir(), *lay.prefix.iterdir(), *lay.var.iterdir())
                if p.suffix in (".new", ".del", ".tmp") or p.name == "trial.done"]
        self.assertEqual(left, [])
        self.assertIsNotNone(load_state(lay.state))


class FlowTest(Base):
    def test_commit(self):
        s = self.s()
        self.lay.fallback_ok.touch()
        self.assertEqual(self.install(s), "b")
        self.assertFalse(self.lay.fallback_ok.exists())
        self.assertEqual(self.lay.cur(), "a")
        self.lay.crashes.write_text("xx")
        self.lay.since_switch.write_text("xxx")
        s.switch()
        self.assertEqual((self.lay.cur(), read_text(self.lay.trial / "prev"), read_text(self.lay.trial / "job")), ("b", "a", "7"))
        self.assertEqual((self.lay.crashes.read_text(), self.lay.since_switch.read_text()), ("", ""))
        self.assertEqual(self.s().trust().floor, "0.0.0")              # 试运行期间信任不变
        s = self.s()                                                  # 新升级器
        self.assertEqual(s.recover(), "trial")
        self.assertTrue(s.commit())
        self.check()
        t = s.trust()
        self.assertEqual((t.floor, t.keys, read_text(self.lay.good), self.lay.fallback_ok.exists(), self.lay.busy.exists()),
                         ("0.4.0", (NEXT.public_b64,), "b", True, False))
        self.assertEqual((s.st["last"]["result"], s.st["last"]["seq"], s.st["fails"], list(self.lay.staging.iterdir())), ("committed", 7, {}, []))
        self.assertEqual(s.recover(), "idle")

    def test_rollback(self):
        s = self.s()
        self.install(s)
        s.switch()
        self.assertTrue(s.rollback("B1: 采集停了"))
        self.assertEqual(self.lay.cur(), "a")
        old = self.s()
        self.assertEqual([old.recover(), self.s().recover()], ["control", "control"])
        old = self.s()
        self.assertEqual(old.recover(), "control")
        self.assertEqual(old.st["fails"], {self.sha: 1})               # 只记一次
        self.assertFalse(self.lay.complete("b"))
        old.finish_rollback("recovered")
        self.check()
        last = old.st["last"]
        self.assertEqual((last["result"], last["reason"], last["control"], last["to"]), ("rolled_back", "B1: 采集停了", "recovered", "0.4.1"))
        self.assertEqual((old.trust().floor, old.recover()), ("0.0.0", "idle"))

    def test_broken_trust_does_not_block_commit(self):
        s = self.s()
        self.install(s)
        s.switch()
        self.lay.trust.write_text("{")
        with self.assertLogs("ota", "ERROR"):
            self.assertTrue(s.commit())
        self.assertEqual((read_text(self.lay.trust), s.recover(), self.lay.cur()), ("{", "idle", "b"))     # 坏的留着：以后一律拒装，等人处理

    def test_guard_wins(self):
        """守卫先回滚了：升级器的确认和回滚都不能再动链接。"""
        for act in (lambda s: s.commit(), lambda s: s.rollback("x")):
            self.fresh()
            s = self.s()
            self.install(s)
            s.switch()
            (self.lay.trial / "reason").write_text("守卫：连续崩溃")
            os.unlink(self.lay.current)
            os.symlink("slots/a", self.lay.current)
            os.replace(self.lay.trial, self.lay.trial_rb)
            self.assertFalse(act(s))
            s = self.s()
            self.assertEqual(s.recover(), "control")
            s.finish_rollback("n/a")
            self.assertEqual((s.st["last"]["result"], s.st["last"]["reason"], read_text(self.lay.good)), ("rolled_back", "守卫：连续崩溃", "a"))

    def test_selftest_failure(self):
        self.fails_with("selftest", self.install, self.s(), selftest=lambda d: "import 不了")
        self.assertFalse(self.lay.complete("b"))
        s = self.s()
        s.finish("failed", "selftest")
        self.check()
        self.assertEqual((self.lay.cur(), s.st["last"]["result"]), ("a", "failed"))

    def test_no_install_during_trial(self):
        s = self.s()
        self.install(s)
        s.switch()
        self.fails_with("busy", self.install, s)

    def test_emergency(self):
        s = self.s()
        self.install(s)
        s.switch()
        s.commit()
        os.unlink(self.lay.current)
        os.symlink("slots/a", self.lay.current)
        self.lay.emergency.write_text("a\n连续 20 次短命启动\n")
        s = self.s()
        self.assertEqual((s.recover(), s.recover()), ("idle", "idle"))
        last = s.st["last"]
        self.assertEqual((last["result"], last["from"], last["to"], read_text(self.lay.good)), ("emergency_fallback", "0.4.1", "0.4.0", "a"))

    def point(self, name):
        os.unlink(self.lay.current)
        os.symlink(f"slots/{name}", self.lay.current)

    def test_emergency_interrupted(self):
        """守卫记下了要换到哪、还没换就断电：升级器替它换完。"""
        s = self.s()
        self.install(s)
        s.switch()
        s.commit()
        self.lay.fallback_ok.unlink()
        self.lay.emergency.write_text("a\n反复崩溃\n")
        self.assertEqual((self.s().recover(), self.lay.cur(), self.s().recover()), ("restart", "a", "idle"))
        self.assertEqual((self.s().st["last"]["result"], self.s().st["last"]["reason"]), ("emergency_fallback", "反复崩溃"))

    def test_emergency_during_download(self):
        """旧版本在下载期间反复崩，守卫换了槽位：任务到此为止，不接着往现在用的槽位里装。"""
        self.install(self.s())
        self.s().save(phase="downloading")
        self.point("b")
        self.lay.emergency.write_text("b\n反复崩溃\n")
        s = self.s()
        self.assertEqual((s.recover(), s.st["phase"], s.st["last"]["result"], s.st["last"]["seq"]), ("idle", "idle", "emergency_fallback", 7))
        self.check()

    def test_slot_changed(self):
        self.install(self.s())
        self.s().save(phase="baseline")
        self.point("b")
        s = self.s()
        self.assertEqual((s.recover(), s.st["last"]["reason"]), ("idle", "slot_changed"))

    def test_guard_acts_before_lock(self):
        """升级器等锁的时候守卫动过了：拿到锁以后按新的样子来。"""
        def guard_first(act):
            lock = Layout.lock

            @contextlib.contextmanager
            def late(lay):
                if acts:
                    acts.pop()()
                with lock(lay):
                    yield
            acts = [act]
            return mock.patch.object(Layout, "lock", late)
        self.install(self.s())                                  # b 完整、能当退路
        s = self.s()
        with guard_first(lambda: self.point("b")):              # 挑槽位之前守卫换到了 b：装到 a，不动 b
            self.assertEqual(self.install(s), "a")
        self.check()

        def rolled_back():
            (self.lay.trial / "reason").write_text("守卫")
            self.point("a")
            os.replace(self.lay.trial, self.lay.trial_rb)
        for cut in (True, False):                               # 断在 trial 已建、链接没换；恢复时守卫抢先回滚
            self.fresh()
            s = self.s()
            self.install(s)
            s.fault = lambda step: (_ for _ in ()).throw(Boom()) if step == "flip:b" else None
            with self.assertRaises(Boom):
                s.switch()
            s = self.s()
            if cut:
                (self.lay.trial / "reason").write_text("")      # 守卫写了原因、换回了链接，还没改名
                self.assertEqual(s.recover(), "control")
            else:
                with mock.patch.object(Slots, "switch", autospec=True, side_effect=lambda me, resume=False, real=Slots.switch: (rolled_back(), real(me, resume))[1]):
                    self.assertEqual(s.recover(), "control")
            self.assertEqual((self.lay.cur(), self.lay.trial.exists()), ("a", False))
        self.assertFalse(self.s().switch())                     # 不在该在的槽位状态上：不切

    def second_task(self):
        """b = 0.4.1 已确认，a = 0.4.0 是应急退路，正在下载 0.4.2。"""
        s = self.s()
        self.install(s)
        s.switch()
        s.commit()
        self.pkg = make_pkg(self.lay.staging / "y.pkg", with_list(tree("0.4.2")))
        self.art = {**self.art, "sha256": package._sha256(self.pkg)}
        self.rel = {**self.rel, "version": "0.4.2", "artifacts": [self.art]}
        self.lay.busy.touch()
        s.save(phase="downloading", task={"seq": 8, "sha256": self.art["sha256"], "slot_from": "b", "slot_to": "a", "from": "0.4.1", "to": "0.4.2"})

    def guard_emergency(self):
        """和守卫的应急分支做同样的动作。"""
        with open(self.lay.fallback_ok, "a") as f:
            f.write("连续 20 次\n")
        os.replace(self.lay.fallback_ok, self.lay.emergency)
        self.point("a")

    def test_install_waits_for_guard(self):
        """升级器等锁时守卫把 current 换到了它原来要装的槽位。"""
        self.second_task()
        seen = []
        s = self.s(lambda step: seen.append((step, self.lay.complete(self.lay.cur()))))
        with self.lay.lock():
            t = threading.Thread(target=self.fails_with, args=("busy", self.install, s))
            t.start()
            time.sleep(0.2)
            self.guard_emergency()
        t.join()
        self.assertEqual([x for x in seen if not x[1]], [])
        self.assertEqual((self.lay.cur(), self.lay.complete("a")), ("a", True))

    def test_install_while_emergency_pending(self):
        """守卫记下了要换到 a、还没换就被杀（不是断电）：不能把没试运行过的新包装进 a。"""
        self.second_task()
        os.replace(self.lay.fallback_ok, self.lay.emergency)
        self.fails_with("busy", self.install, self.s())
        self.assertEqual((self.s().recover(), self.lay.cur(), package_info(self.lay.slot("a"))["version"]), ("restart", "a", "0.4.0"))

    def test_emergency_while_task_runs(self):
        """下载期间、装完等切换期间用了应急退路：都要报出来，也不能把旧版本当新版本确认。"""
        for installed in (False, True):
            self.fresh()
            self.second_task()
            s = self.s()
            if installed:
                (self.lay.slot("a") / ".complete").write_text(self.art["sha256"])
                s.save(phase="baseline")
            self.guard_emergency()
            if installed:                            # 升级器一直在跑，没有经过 recover
                self.assertFalse(s.switch())
            self.assertEqual(s.recover(), "idle")
            last = s.st["last"]
            self.assertEqual((last["result"], last["reason"], last["seq"], last["to"], self.lay.cur()), ("emergency_fallback", "连续 20 次", 8, "0.4.0", "a"))
            self.assertEqual(package_info(self.lay.slot("a"))["version"], "0.4.0")
            self.check()

    def test_slot_holds_other_package(self):
        """要切过去的槽位是完整的，但不是任务里的那个包：重新装，不切。"""
        self.second_task()
        s = self.s()
        for phase in ("baseline", "switching"):
            s.save(phase=phase)
            self.assertEqual((s.switch(), s.recover()), (False, "install"))
            self.assertEqual(self.lay.cur(), "b")

    def test_emergency_before_commit_is_finished(self):
        """确认收尾断在最后几步，新版本又崩到用掉应急退路：退路只许用一次，标记不能建回来。"""
        s = self.s(lambda step: (_ for _ in ()).throw(Boom()) if step == "drop:trial.done" else None)
        self.install(s)
        s.switch()
        with self.assertRaises(Boom):
            s.commit()
        self.assertTrue(self.lay.busy.exists())      # 还在，守卫会把升级器叫起来
        self.guard_emergency()
        s = self.s()
        self.assertEqual((s.recover(), s.recover(), s.st["last"]["result"]), ("idle", "idle", "emergency_fallback"))
        self.assertEqual((self.lay.fallback_ok.exists(), read_text(self.lay.good)), (False, "a"))
        self.check()

    def test_redo_commit_meets_emergency(self):
        """重做确认收尾、等锁的时候守卫用掉了退路：标记不建回来，认可的槽位不改成坏的。"""
        s = self.s()
        self.install(s)
        s.switch()
        s.commit()
        self.assertEqual(self.lay.fallback_ok.read_text(), "a\n")
        self.guard_emergency()
        s.finish_commit()
        self.assertEqual((self.lay.fallback_ok.exists(), s.recover(), read_text(self.lay.good)), (False, "idle", "a"))

    def test_old_rollback_reason_dropped(self):
        s = self.s()
        self.install(s)
        s.switch()
        (self.lay.trial / "reason").write_text("守卫：升级器没有动静")
        self.assertEqual(self.s().recover(), "trial")
        s = self.s()
        s.rollback("B5")
        self.assertEqual(read_text(self.lay.trial_rb / "reason"), "B5")

    def test_commit_after_guard_flipped(self):
        """守卫换回了链接、还没改名就被杀：不能确认。"""
        s = self.s()
        self.install(s)
        s.switch()
        (self.lay.trial / "reason").write_text("守卫：连续崩溃")
        self.point("a")
        self.assertFalse(s.commit())
        self.assertEqual((s.recover(), self.lay.cur(), s.st["task"]["reason"]), ("control", "a", "守卫：连续崩溃"))

    def test_rollback_when_disk_stays_full(self):
        s = self.s()
        self.install(s)
        s.switch()

        def full(*a, **kw):
            raise OSError(errno.ENOSPC, "满了")
        with mock.patch("newco.ota.trust.write_atomic", full), mock.patch("newco.ota.state.write_atomic", full), \
                mock.patch("newco.ota.slots.write_file", full), self.assertLogs("ota", "ERROR"):
            self.assertTrue(s.rollback("B1"))
        self.assertEqual((self.lay.cur(), self.lay.trial_rb.exists()), ("a", True))
        s = self.s()
        self.assertEqual(s.recover(), "control")
        s.finish_rollback("n/a")
        self.assertEqual(s.st["last"]["result"], "rolled_back")
        self.assertIn("没记下", s.st["last"]["reason"])
        self.check()

    def test_rollback_without_old_slot(self):
        """旧槽位不完整（正常不会）：换不回去就留着 trial/，不假装回滚了。"""
        s = self.s()
        self.install(s)
        s.switch()
        (self.lay.slot("a") / ".complete").unlink()
        with self.assertLogs("ota", "ERROR"):
            self.assertFalse(s.rollback("B1"))
        self.assertEqual((s.recover(), self.lay.cur()), ("trial", "b"))

    def test_io_error_ends_task(self):
        with mock.patch("newco.ota.slots.build_slot", side_effect=OSError(errno.EIO, "坏块")), self.assertLogs("ota", "ERROR"):
            self.fails_with("io_error", self.install, self.s())

    def test_watermark_from_trial(self):
        """状态丢了：从 trial 里的序号把水位补回来，同一条指令不再收。"""
        for good in (True, False):
            self.fresh()
            s = self.s()
            self.install(s)
            s.switch()
            self.lay.state.unlink()
            s = self.s()
            self.assertEqual((s.recover(), s.st["watermark"]), ("trial", 7))
            s.commit() if good else s.rollback("B1")
            self.lay.state.unlink()
            s = self.s()
            s.recover()
            self.assertEqual(s.st["watermark"], 0 if good else 7)      # 确认已经全部收尾，盘上没有依据了

    def test_broken_current(self):
        s = self.s()
        os.unlink(self.lay.current)
        self.assertEqual(s.recover(), "install")
        self.assertEqual(self.lay.cur(), "a")


class PowerLossTest(Base):
    """从安装一路跑到确认 / 回滚，把经过的每一个落盘点都断一次电（磁盘满一次），再重启收尾、跑到底。"""

    def drive(self, good, fault=None, selftest=lambda d: ""):
        """像主循环那样按 recover 的结果往下做，直到空闲。"""
        s = self.s(fault)
        for _ in range(12):
            act = s.recover()
            if act == "idle":
                return s
            if act == "install":
                s.save(phase="installing")
                self.install(s, selftest)
                s.save(phase="baseline")
            elif act == "baseline":
                s.switch()
            elif act == "trial":
                s.commit() if good else s.rollback("B5")
            elif act == "control":
                s.finish_rollback("recovered")
            else:
                self.assertEqual(act, "restart")
        self.fail("一直没做完")

    def points(self, good):
        seen = []
        self.fresh()
        self.drive(good, seen.append)
        return seen

    def crash_at(self, i, exc):
        n = [0]

        def fault(step):
            n[0] += 1
            if n[0] == i + 1:
                raise exc
        return fault

    def test_every_point(self):
        for good, want in ((True, ("b", "committed")), (False, ("a", "rolled_back"))):
            pts = self.points(good)
            self.assertGreater(len(pts), 20)
            for i, step in enumerate(pts):
                for lost in ("", "state 丢了", "state 是新格式"):
                    with self.subTest(i=i, step=step, good=good, lost=lost):
                        self.fresh()
                        with self.assertRaises(Boom):
                            self.drive(good, self.crash_at(i, Boom(step)))
                        self.assertTrue(self.lay.complete(self.lay.cur()))     # 这一刻就断电重启，有得启动
                        before = load_state(self.lay.state)
                        if lost == "state 丢了":
                            self.lay.state.unlink()
                        elif lost:
                            self.lay.state.write_text(json.dumps({**(before or {}), "format": 2}))
                        a, b = self.s().recover(), self.s().recover()
                        self.assertEqual(b, {"restart": "trial"}.get(a, a))    # 可重入
                        s = self.drive(good)
                        self.check()
                        if not lost:
                            self.assertEqual((self.lay.cur(), s.st["last"]["result"]), want)
                            self.assertEqual(s.st["fails"], {} if good else {self.sha: 1})
                        elif self.lay.cur() == "b":                            # 状态丢了可以少做，但不能做一半：在 b 上就必须是确认过的
                            self.assertEqual((read_text(self.lay.good), s.trust().floor), ("b", "0.4.0"))
                        else:
                            self.assertEqual(read_text(self.lay.good), "a")
                        self.assertFalse(self.lay.busy.exists())

    def test_crash_during_recovery(self):
        """收尾做到一半又断电。"""
        for good in (True, False):
            for i in range(0, len(self.points(good)), 3):
                for j in range(6):
                    self.fresh()
                    with self.assertRaises(Boom):
                        self.drive(good, self.crash_at(i, Boom()))
                    try:
                        self.drive(good, self.crash_at(j, Boom()))
                    except Boom:
                        pass
                    s = self.drive(good)
                    self.check()
                    self.assertEqual((self.lay.cur(), s.st["last"]["result"]), ("b", "committed") if good else ("a", "rolled_back"), (i, j))

    def test_disk_full(self):
        for good in (True, False):
            for i, step in enumerate(self.points(good)):
                with self.subTest(step=step, good=good):
                    self.fresh()
                    try:
                        self.drive(good, self.crash_at(i, OSError(errno.ENOSPC, "满了")))
                    except (Failed, OSError) as e:
                        if isinstance(e, Failed):
                            self.assertEqual(e.reason, "disk_full")
                            self.assertFalse((self.lay.slots / "b.new").exists())
                    self.assertTrue(self.lay.complete(self.lay.cur()))
                    s = self.drive(good)
                    self.check()
                    self.assertEqual(s.st["last"]["result"], "committed" if good else "rolled_back")


if __name__ == "__main__":
    unittest.main()
