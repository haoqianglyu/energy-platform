"""网关升级器：升级指令 / 发布清单的验签和规则、公钥轮换、最低允许版本、黑名单。钥匙都是现生成的临时钥匙。"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from newco import configd, gwconfig
from newco.ota import trust, verify
from newco.ota.verify import Machine, Rejected

PLAT, MAIN, SPARE, OTHER = (configd.Signer.generate() for _ in range(4))
GW = "gw-x-01"
M = Machine(version="0.4.0", arch="aarch64", python="3.13", glibc="2.41", base_layout=1, buf_writes=1, buf_reads=(1,))


def seal(signer, payload, **env):
    text = payload if isinstance(payload, str) else configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode()), **env})


def release(**kw):
    v = kw.get("version", "0.4.1")
    arts = [{"arch": a, "python": "3.13", "glibc": "2.34", "file": f"newco-gateway-{v}-{a}-py313.tar.gz", "size": 6_000_000,
             "sha256": c * 64, "tar_sha256": "e" * 64} for a, c in (("aarch64", "a"), ("x86_64", "b"))]
    return {"type": "ota.release.v1", "name": "newco-gateway", "version": v, "git": "0" * 40, "created_at": "2027-01-10T03:00:00Z",
            "rollback_floor": "0.4.0", "min_from": "0.4.0", "base_layout": 1, "buffer_format": {"writes": 1, "reads": [1]},
            "keys": {"seq": 1, "release": [MAIN.public_b64, SPARE.public_b64]}, "artifacts": arts, **kw}


def command(**kw):
    c = {"type": "ota.cmd.v1", "gateway": GW, "seq": 7, "action": "install", "rollout": 12, "issued_at": "2027-01-12T02:10:00+00:00",
         "release": seal(MAIN, release()), "artifact_path": "/api/gateway/ota/a/", "token": "t" * 43, "rate_kbps": 2048}
    return {**c, **kw}


def without(d, *ks):
    return {k: v for k, v in d.items() if k not in ks}


ABORT = without(command(action="abort"), "release", "artifact_path", "token", "rate_kbps")


class Base(unittest.TestCase):
    def rejects(self, reason, fn, *a):
        with self.assertRaises(Rejected) as cm:
            fn(*a)
        self.assertEqual(cm.exception.reason, reason, cm.exception)


class CommandTest(Base):
    def v(self, msg, pub=PLAT.public_b64, gw=GW):
        return verify.verify_command(msg, pub, gw)

    def test_ok(self):
        c = self.v(seal(PLAT, command()))
        self.assertEqual((c["seq"], c["action"], len(c["digest"])), (7, "install", 64))
        self.assertEqual(verify.verify_release(c["release"], [MAIN.public_b64])["version"], "0.4.1")
        self.assertEqual(self.v(seal(PLAT, ABORT).encode())["action"], "abort")

    def test_envelope(self):
        good = json.loads(seal(PLAT, command()))
        self.rejects("too_large", self.v, "x" * (16 * 1024 + 1))
        self.rejects("too_large", self.v, "汉" * 6000)          # 按字节算，不按字数
        for bad in ("", "[]", "null", "{", b"\xff\xfe", "[" * 16000, json.dumps(without(good, "sig")), json.dumps({**good, "x": "1"}),
                    json.dumps({**good, "kid": 1}), json.dumps(good)[:-1] + ',"kid":"' + good["kid"] + '"}'):
            self.rejects("bad_envelope", self.v, bad)
        self.rejects("bad_kid", self.v, seal(OTHER, command()))
        self.rejects("bad_kid", self.v, seal(PLAT, command()), OTHER.public_b64)
        self.rejects("bad_signature", self.v, seal(OTHER, command(), kid=PLAT.kid))
        self.rejects("bad_signature", self.v, json.dumps({**good, "payload": good["payload"].replace('"seq":7', '"seq":8')}))
        self.rejects("bad_signature", self.v, json.dumps({**good, "sig": "不是 base64"}))

    def test_payload(self):
        for p in ("[]", "1", "{", '{"a":NaN}', configd.canonical(command())[:-1] + ',"seq":9}'):
            self.rejects("bad_payload", self.v, seal(PLAT, p))
        self.rejects("wrong_type", self.v, seal(PLAT, command(type="ota.cmd.v2")))
        self.rejects("wrong_gateway", self.v, seal(PLAT, command(gateway="gw-y")))
        for p in (without(command(), "token"), command(extra=1), {**ABORT, "token": "t" * 43}, command(action="rollback"), command(action=["install"]),
                  command(seq=0), command(seq=True), command(seq=1.0), command(seq=2**31), command(rollout="1"), command(issued_at="x" * 41),
                  command(release={}), command(token="t" * 42), command(token="t" * 43 + "\n"), command(rate_kbps=0),
                  *(command(artifact_path=x) for x in ("https://e.com/a/", "//e.com/a/", "/a/../b/", "/a", "/a/\n", "/a/?x=", "/@e.com/"))):
            self.rejects("bad_payload", self.v, seal(PLAT, p))

    def test_not_interchangeable_with_config_push(self):
        cfg = configd.build_message(PLAT, GW, 7, "0" * 12, {"a": 1}, "2027-01-12T02:10:00+00:00")
        self.assertEqual(gwconfig.verify_envelope(cfg, PLAT.public_b64, GW)["seq"], 7)
        self.rejects("wrong_type", self.v, cfg)
        with self.assertRaises(gwconfig.Rejected):
            gwconfig.verify_envelope(seal(PLAT, command()), PLAT.public_b64, GW)
        self.rejects("wrong_type", self.v, seal(PLAT, release()))              # 平台私钥签的清单当不了指令
        self.rejects("bad_release", verify.verify_release, seal(MAIN, command()), [MAIN.public_b64])

    def test_seq(self):
        seen = {7: "d7", 6: "d6"}
        self.assertEqual(verify.seq_state(8, "x", 7, seen), "new")
        self.assertEqual(verify.seq_state(7, "d7", 7, seen), "same")
        self.assertEqual(verify.seq_state(6, "d6", 7, seen), "same")
        for seq, dig in ((7, "other"), (6, "d7"), (5, "d5")):
            self.rejects("stale", verify.seq_state, seq, dig, 7, seen)


class ReleaseTest(Base):
    KEYS = [MAIN.public_b64, SPARE.public_b64]

    def test_signer(self):
        for s in (MAIN, SPARE):
            self.assertEqual(verify.verify_release(seal(s, release()), self.KEYS)["version"], "0.4.1")
        for msg, keys in ((seal(OTHER, release()), self.KEYS), (seal(PLAT, release()), self.KEYS), (seal(MAIN, release()), []),
                          (seal(OTHER, release(), kid=MAIN.kid), self.KEYS), ("{}", self.KEYS), ("x" * 20000, self.KEYS)):
            self.rejects("bad_release_signature", verify.verify_release, msg, keys)

    def test_schema(self):
        def art(**kw):
            r = release()
            r["artifacts"][0].update(kw)
            return r
        dup = release()
        dup["artifacts"].append(copy.deepcopy(dup["artifacts"][0]))
        k = MAIN.public_b64
        bad = [without(release(), "keys"), release(extra=1), release(type="ota.cmd.v1"), release(name="x"), release(git="abc"), release(base_layout=0),
               *(release(version=v) for v in ("0.4", "0.4.1.1", "v0.4.1", "0.04.1", "0.4.1\n", "0.4.-1", "0.4.１", 4, None)),
               release(rollback_floor="0.4.2"), release(min_from="0.5.0"), release(rollback_floor="0"),
               *(release(buffer_format=b) for b in ({}, {"writes": 1, "reads": []}, {"writes": 2, "reads": [1]}, {"writes": True, "reads": [1]},
                                                    {"writes": 1, "reads": [1, "2"]})),
               *(release(keys=x) for x in ({"seq": 0, "release": [k]}, {"seq": 1, "release": []}, {"seq": 1, "release": [k, k]}, {"seq": 1, "release": ["AA=="]},
                                           {"seq": 1, "release": [k[:-1]]}, {"seq": 1, "release": [k], "x": 1}, [k], {"seq": 1, "release": [1]})),
               release(artifacts=[]), release(artifacts={}), dup, art(size=0), art(size=33 * 1024 * 1024), art(sha256="A" * 64), art(sha256="a" * 63),
               art(file="../x.tar.gz"), art(arch="x86_64"), art(python="3"), art(glibc=2.34), art(x=1)]
        for r in bad:
            self.rejects("bad_release", verify.verify_release, seal(MAIN, r), self.KEYS)

    def chk(self, rel=None, m=M, floor="0.0.0", fails=None, **mk):
        return verify.check_release(rel or release(), Machine(**{**m.__dict__, **mk}), floor, fails or {})

    def test_ok_and_artifact_choice(self):
        self.assertEqual(self.chk()["sha256"], "a" * 64)
        self.assertEqual(self.chk(arch="x86_64")["sha256"], "b" * 64)
        self.assertEqual(self.chk(glibc="2.34")["arch"], "aarch64")

    def test_rules(self):
        def r(reason, *a, **kw):
            with self.subTest(reason, a=a, kw=kw):
                self.rejects(reason, lambda: self.chk(*a, **kw))
        r("base_layout", base_layout=2)
        r("no_artifact", arch="armv7l")
        r("no_artifact", python="3.14")
        r("no_artifact", glibc="2.9")                        # 按数比：2.9 < 2.34
        r("same_version", version="0.4.1")
        r("below_floor", floor="0.4.2")
        r("min_from", release(version="0.10.0", min_from="0.9.0"), version="0.8.9")
        r("buffer_format", release(buffer_format={"writes": 2, "reads": [1, 2]}))                     # 退回来读不了
        r("buffer_format", release(buffer_format={"writes": 2, "reads": [2]}), buf_reads=(1, 2))      # 升上去读不了现在的
        r("blocked", fails={"a" * 64: 2})
        self.chk(fails={"a" * 64: 1, "b" * 64: 5})
        self.chk(release(version="0.10.0", min_from="0.9.0"), version="0.9.0")     # 0.10 > 0.9
        self.chk(release(buffer_format={"writes": 2, "reads": [1, 2]}), buf_reads=(1, 2))

    def test_downgrade(self):
        old = release(version="0.4.1", min_from="0.4.1")
        self.assertEqual(self.chk(old, version="0.5.0", floor="0.4.0")["file"], "newco-gateway-0.4.1-aarch64-py313.tar.gz")   # min_from 只管往上升
        self.chk(old, version="0.5.0", floor="0.4.1")          # 正好等于最低允许版本：可以
        self.rejects("below_floor", lambda: self.chk(old, version="0.5.0", floor="0.4.2"))


class TrustTest(Base):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.init, self.path = Path(d.name) / "ota-keys.json", Path(d.name) / "trust.json"
        self.init.write_text(json.dumps({"seq": 1, "release": [MAIN.public_b64, SPARE.public_b64]}))

    def load(self):
        return trust.load(self.init, self.path)

    def test_initial(self):
        t = self.load()
        self.assertEqual((t.keys, t.keys_seq, t.floor), ((MAIN.public_b64, SPARE.public_b64), 1, "0.0.0"))
        self.init.write_text('{"seq": 0, "release": []}')      # 仓库里现在的样子：谁都不信
        self.assertEqual(self.load().keys, ())
        self.rejects("bad_release_signature", verify.verify_release, seal(MAIN, release()), self.load().keys)
        self.init.unlink()
        self.assertEqual(self.load().keys, ())
        for bad in ("{", "[]", '{"seq":1}', json.dumps({"seq": 1, "release": ["x"]})):
            self.init.write_text(bad)
            self.rejects("trust_broken", self.load)

    def test_floor_only_goes_up(self):
        t = self.load().after_commit(release(rollback_floor="0.4.1"))
        self.assertEqual((t.floor, t.after_commit(release(rollback_floor="0.4.0")).floor), ("0.4.1", "0.4.1"))
        self.assertEqual(t.after_commit(release(version="0.10.0", rollback_floor="0.10.0")).floor, "0.10.0")
        trust.save(self.path, t)
        self.assertEqual(self.load(), t)
        self.init.write_text(json.dumps({"seq": 1, "release": [OTHER.public_b64]}))    # 没轮换过：公钥仍跟 /etc 走，最低版本不变
        self.assertEqual((self.load().keys, self.load().floor), ((OTHER.public_b64,), "0.4.1"))

    def test_rotation(self):
        same = release(keys={"seq": 1, "release": [OTHER.public_b64]})
        self.assertEqual(self.load().after_commit(same).keys, self.load().keys)        # seq 没变大：不换
        rel = release(keys={"seq": 2, "release": [OTHER.public_b64, SPARE.public_b64]})
        t = self.load().after_commit(rel)
        self.assertEqual(t, t.after_commit(rel))                                       # 断电重做结果一样
        trust.save(self.path, t)
        t = self.load()
        self.assertEqual((t.keys, t.keys_seq), ((OTHER.public_b64, SPARE.public_b64), 2))
        verify.verify_release(seal(OTHER, release()), t.keys)
        self.rejects("bad_release_signature", verify.verify_release, seal(MAIN, release()), t.keys)
        self.assertEqual(t.after_commit(release()).keys, t.keys)                       # 之后确认旧清单，钥匙不倒退

    def test_broken_file_trusts_nothing(self):
        for bad in ("", "{", "[]", '{"format":2,"floor":"0.4.0","keys":null}', '{"format":1,"floor":"x","keys":null}',
                    '{"format":1,"floor":"0.4.0"}', '{"format":1,"floor":"0.4.0","keys":{"seq":1,"release":[]}}'):
            self.path.write_text(bad)
            self.rejects("trust_broken", self.load)

    def test_power_loss_keeps_old_file(self):
        t = self.load().after_commit(release())
        trust.save(self.path, t)

        def boom(step):
            raise RuntimeError(step)
        with self.assertRaisesRegex(RuntimeError, "before_rename:trust.json"):
            trust.save(self.path, t.after_commit(release(rollback_floor="0.4.1")), fault=boom)
        self.assertEqual(self.load(), t)

    def test_blocklist(self):
        f = trust.record_failure({}, "a" * 64)
        verify.check_release(release(), M, "0.0.0", f)
        f = trust.record_failure(f, "a" * 64)
        self.rejects("blocked", verify.check_release, release(), M, "0.0.0", f)
        for i in range(8):
            f = trust.record_failure(f, f"{i:064x}")
        self.assertEqual((len(f), "a" * 64 in f), (8, False))


class ImportTest(unittest.TestCase):
    def test_no_gateway_modules(self):
        """升级器不能依赖采集程序的模块和它的第三方依赖：那些坏了，升级器还得能退回去。"""
        code = ("import sys; import newco.ota.verify, newco.ota.trust; "
                "print([m for m in sys.modules if (m.startswith('newco.') and not m.startswith('newco.ota')) or m.split('.')[0] in ('yaml', 'pymodbus', 'paho', 'serial')])")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, cwd=Path(__file__).resolve().parents[1], env=dict(os.environ))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "[]"), r.stderr)


if __name__ == "__main__":
    unittest.main()
