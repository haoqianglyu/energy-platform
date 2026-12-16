#!/usr/bin/env python3
"""网关程序发布：生成发布钥匙、核对 CI 打的包并签发布清单。只在负责人自己的电脑上跑，步骤见 docs/ota-release.md。

  scripts/ota-release.py keygen FILE.age                 生成一对钥匙；私钥直接交给 age 加口令，不落明文
  age -d FILE.age | scripts/ota-release.py pub           看公钥，顺便确认口令和文件是好的
  age -d FILE.age | scripts/ota-release.py sign --dir 下载目录 --tag gateway-v0.4.1 --rollback-floor 0.4.0 --min-from 0.4.0

sign 不相信 CI：标签要在 origin/main 上，再从本机 git 的同一个标签重打一遍，tar 的内容、装机文件都逐字节一样才签。私钥只从标准输入读，不接受文件名或环境变量。
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import gzip
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from newco.ota.verify import MAX_CMD, MAX_PKG, RELEASE_TYPE, check_keys, kid, loads, verify_release  # noqa: E402

_spec = importlib.util.spec_from_file_location("ota_build", ROOT / "scripts/ota-build.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)
KEYS, TAG = "config/ota-release-keys.json", "gateway-v"
MAX_TAR = 256 * 1024 * 1024
KIT = ("deploy/gateway/install.sh", "deploy/gateway/guard.sh", "newco/gwinstall_cfg.py", KEYS)     # 草稿里和包一起挂的装机文件，同 ota-release.yml


def public(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def read_key(stream=None) -> Ed25519PrivateKey:
    f = stream or sys.stdin
    if f.isatty():
        raise SystemExit("私钥要从标准输入喂进来：age -d 钥匙文件 | scripts/ota-release.py …")
    try:
        raw = base64.b64decode(f.read(200).strip(), validate=True)
        if len(raw) != 32:
            raise ValueError
    except ValueError:
        raise SystemExit("标准输入里不是发布私钥（口令不对，或文件选错了）") from None
    return Ed25519PrivateKey.from_private_bytes(raw)


def keygen(out: Path, run=subprocess.run) -> str:
    """私钥经管道交给 age，age 自己在终端上问口令。已有的文件不覆盖：覆盖了就再也签不了。"""
    if out.exists():
        raise SystemExit(f"{out} 已经有了，换个名字")
    key = Ed25519PrivateKey.generate()
    raw = base64.b64encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    old = os.umask(0o077)
    try:
        r = run(["age", "-p", "-a", "-o", str(out)], input=raw + b"\n")
    except FileNotFoundError:
        raise SystemExit("没装 age：brew install age") from None
    finally:
        os.umask(old)
    if r.returncode or not out.is_file():
        raise SystemExit("age 没有加密成功，钥匙作废，重新来")
    return public(key)


def check_kit(d: Path, c) -> None:
    """装机文件和标签提交里的逐字节比：现场以 root 跑 install.sh，网关的初始公钥也从这里来，清单的签名管不到它们。"""
    for p in KIT:
        f = d / Path(p).name
        if not f.is_file():
            raise SystemExit(f"{d} 里没有 {f.name}")
        if f.read_bytes() != c.read(p):
            raise SystemExit(f"{f.name} 和标签提交里的不一样，不签。先查清楚为什么")


def check_files(d: Path, mine: dict) -> list[dict]:
    """CI 的包逐个和本机重打的比：解开以后的 tar 要逐字节一样。清单里写的大小、哈希从 CI 的文件现算，不抄它的 artifacts.json。"""
    out = []
    for a in mine["artifacts"]:
        f = d / a["file"]
        if not f.is_file():
            raise SystemExit(f"{d} 里没有 {a['file']}")
        with f.open("rb") as fh:
            data = fh.read(MAX_PKG + 1)
        if len(data) > MAX_PKG:
            raise SystemExit(f"{a['file']} 超过 {MAX_PKG} 字节，不签")
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
                tar = g.read(MAX_TAR + 1)
        except (OSError, EOFError):
            raise SystemExit(f"{a['file']} 解不开，重新下载") from None
        if hashlib.sha256(tar).hexdigest() != a["tar_sha256"]:
            raise SystemExit(f"{a['file']} 和本机从同一个提交重打的内容不一样，不签。先查清楚为什么")
        out.append({**a, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return out


def manifest(c, mine: dict, arts: list[dict], floor: str, min_from: str, now: dt.datetime) -> dict:
    try:
        keys = loads(c.read(KEYS))
    except ValueError:
        keys = None
    if not check_keys(keys):
        raise SystemExit(f"这个提交里的 {KEYS} 还没有填正式的公钥（seq 从 1 起），签出来的清单没人认")
    return {"type": RELEASE_TYPE, **{k: mine[k] for k in ("name", "version", "git", "base_layout", "buffer_format")},
            "created_at": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "rollback_floor": floor, "min_from": min_from, "keys": keys, "artifacts": arts}


def seal(p: dict, key: Ed25519PrivateKey) -> str:
    pub = public(key)
    if pub not in p["keys"]["release"]:
        raise SystemExit(f"这把私钥的公钥不在清单要带的公钥里（{KEYS}），不签")
    payload = json.dumps(p, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    text = json.dumps({"kid": kid(pub), "payload": payload, "sig": base64.b64encode(key.sign(payload.encode())).decode()})
    if len(text.encode()) > MAX_CMD:
        raise SystemExit("清单太大，网关不收")
    verify_release(text, [pub])          # 用网关的代码验一遍，验不过的不交付
    return text


def sign(a, key: Ed25519PrivateKey, repo: Path = ROOT) -> Path:
    if not a.tag.startswith(TAG):
        raise SystemExit(f"标签要写成 {TAG}0.4.1 这样")
    c = B.Commit(f"refs/tags/{a.tag}", repo)
    if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", c.sha, "refs/remotes/origin/main"], stderr=subprocess.DEVNULL).returncode:
        raise SystemExit(f"{a.tag} 指的提交 {c.sha[:12]} 不在 origin/main 上，没评审过的代码不签。刚合的话先 git fetch")
    check_kit(a.dir, c)
    rel = B.describe(c)
    if a.tag != TAG + rel["version"]:
        raise SystemExit(f"标签是 {a.tag}，程序里的 VERSION 是 {rel['version']}")
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        cache = a.wheels or tmp / "wheels"
        cache.mkdir(parents=True, exist_ok=True)
        (tmp / "out").mkdir()
        mine = {**rel, "artifacts": [B.build(c, *x.split(":"), tmp / "out", cache) for x in B.TARGETS]}
    p = manifest(c, mine, check_files(a.dir, mine), a.rollback_floor, a.min_from, dt.datetime.now(dt.timezone.utc))
    try:
        text = seal(p, key)
    except ValueError as e:           # Rejected：版本号写法不对、floor 高于自己之类
        raise SystemExit(f"清单不合规：{e}") from None
    out = a.dir / f"release-{rel['version']}.json"
    out.write_text(text)
    print(f"提交 {c.sha}\n版本 {rel['version']}，能从 {p['min_from']} 及以上升上来，装了以后最低退回到 {p['rollback_floor']}")
    print(f"信任的公钥（序号 {p['keys']['seq']}）：{'、'.join(kid(k) for k in p['keys']['release'])}；这次用 {kid(public(key))} 签")
    for x in p["artifacts"]:
        print(f"  {x['file']}  {x['size']} 字节  和本机重打的一致")
    print(f"  {'、'.join(Path(p).name for p in KIT)}  和标签提交里的一致")
    print(f"签好了：{out}")
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen", help="生成钥匙").add_argument("out", type=Path)
    sub.add_parser("pub", help="看公钥（私钥从标准输入来）")
    s = sub.add_parser("sign", help="核对 CI 的包并签清单（私钥从标准输入来）")
    s.add_argument("--dir", required=True, type=Path, help="从 GitHub Release 草稿下载的文件所在目录，签好的清单也写到这里")
    s.add_argument("--tag", required=True)
    s.add_argument("--rollback-floor", required=True, help="装了这个版本以后，网关最低还能装哪个版本；只升不降")
    s.add_argument("--min-from", required=True, help="不低于这个版本的网关才能直接升上来")
    s.add_argument("--wheels", type=Path, help="轮子缓存目录，缺省用临时目录")
    a = ap.parse_args(argv)
    if a.cmd == "keygen":
        pub = keygen(a.out)
        print(f"公钥 {pub}\n指纹 {kid(pub)}\n私钥已加密存到 {a.out}。现在就试一次：age -d {a.out} | scripts/ota-release.py pub")
    elif a.cmd == "pub":
        pub = public(read_key())
        print(f"公钥 {pub}\n指纹 {kid(pub)}")
    else:
        sign(a, read_key())


if __name__ == "__main__":
    main()
