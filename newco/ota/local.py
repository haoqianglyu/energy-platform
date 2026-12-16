"""现场手工装包（install.sh 调）：和远程升级用同一段安装代码，只是不试运行。

信任来自执行安装的人：给了发布清单就用本机信任的公钥验一遍；不给（--dev，开发包）就按包的自述装。
都在采集程序照常运行时做完，最后 switch 只换链接；停启服务由 install.sh 做。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import tarfile
from pathlib import Path

from .package import Failed, package_info
from .slots import Slots
from .state import new_state, read_text, remove_tree
from .verify import Rejected, kid, verify_release, vtuple


def in_flight(slots: Slots) -> list[str]:
    """没走完的升级任务留在磁盘上的痕迹。"""
    lay = slots.lay
    return [p.name for p in (lay.busy, lay.trial, lay.trial_done, lay.trial_rb, lay.emergency) if p.exists()]


def abandon(slots: Slots) -> str:
    """--force：人在现场重装，没走完的任务作废。指令水位留着，免得做过的指令再来一遍。
    正在试运行的先换回上一个好版本，返回换到的槽位（调用方要重启采集），没换返回空串。"""
    lay, st = slots.lay, slots.st
    jobs = [read_text(d / "job") for d in (lay.trial, lay.trial_done, lay.trial_rb)]
    slots.save(phase="idle", task=None, watermark=max([st["watermark"], *(int(j) for j in jobs if j.isdecimal())]),
               last={**(st["task"] or {"seq": 0}), "result": "failed", "reason": "manual_install"} if st["phase"] != "idle" else st["last"])
    back = slots.leave_trial()
    with lay.lock():
        for p in (lay.trial, lay.trial_done, lay.trial_rb, lay.emergency, lay.busy):
            remove_tree(p)
    return back


def _describe(pkg: Path) -> dict:
    """开发包的自述。不解包，只读这一个文件。"""
    try:
        with tarfile.open(pkg, "r:gz") as t:
            f = t.extractfile("META/package.json")
            d = json.loads(f.read(1 << 16)) if f else None
        return {k: d[k] for k in ("name", "version", "git", "arch", "python", "glibc", "base_layout", "buffer_format")}
    except (OSError, EOFError, tarfile.TarError, KeyError, TypeError, ValueError) as e:
        raise Failed("bad_package", f"{pkg.name} 不是网关程序包（{type(e).__name__}）") from None


def install(slots: Slots, pkg: Path, manifest: Path | None, selftest) -> tuple[str, str]:
    """装到空闲槽位，返回 (槽位, 版本)。当前槽位装的就是这个包时直接返回当前槽位。不换链接。"""
    lay = slots.lay
    h = hashlib.sha256()
    with open(pkg, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    sha, env = h.hexdigest(), ""
    if manifest:
        env = manifest.read_text()
        tr = slots.trust()
        rel = verify_release(env, tr.keys)
        art = next((a for a in rel["artifacts"] if a["sha256"] == sha), None)
        if art is None:
            raise Failed("bad_package", f"{pkg.name} 的 sha256 不在发布清单里")
        if vtuple(rel["version"]) < vtuple(tr.floor):
            raise Failed("below_floor", f"{rel['version']} 低于本机最低允许版本 {tr.floor}；确实要装回旧版本，先加 --reset-ota-trust")
        print(f"清单验签通过，发布公钥指纹 {json.loads(env)['kid']}（本机信任的：{'、'.join(kid(k) for k in tr.keys)}）", file=sys.stderr)
    else:
        d = _describe(pkg)
        art, rel = {"arch": d["arch"], "python": d["python"], "glibc": d["glibc"], "sha256": sha}, d
    here = (platform.machine(), "{}.{}".format(*sys.version_info[:2]))
    if (art["arch"], art["python"]) != here:
        raise Failed("no_artifact", f"包是 {art['arch']} + Python {art['python']}，本机是 {here[0]} + Python {here[1]}")
    glibc = platform.libc_ver()[1]
    if glibc and vtuple(glibc) < vtuple(art["glibc"]):
        raise Failed("no_artifact", f"包要 glibc {art['glibc']}，本机是 {glibc}")
    base = read_text(lay.var / "base")
    if str(rel["base_layout"]) != base:
        raise Failed("base_layout", f"包要基础布局 {rel['base_layout']}，本机是 {base or '没有'}：install.sh 和包的版本要配套")
    cur = lay.cur()
    if lay.complete(cur) and read_text(lay.slot(cur) / ".complete") == sha:
        if env and read_text(lay.slot(cur) / "META/release.json") != env.strip():
            slots.adopt_release(env)
        return cur, rel["version"]
    return slots.install(pkg, art, rel, env, selftest, by_hand=True), rel["version"]


def reset_trust(slots: Slots) -> None:
    """信任恢复成 /etc 里的初始公钥，最低允许版本和指令水位一起清：平台私钥泄露后有人可以把序号顶到最大，不清就再也收不到指令。"""
    remove_tree(slots.lay.trust)
    slots.save(watermark=0, seen=new_state()["seen"])


def show(slots: Slots) -> str:
    """newco-gw ota status：给人看的现状。"""
    lay = slots.lay
    out = [f"当前槽位 {lay.cur() or '没有'}，认可的 {read_text(lay.good) or '没有'}，应急退路 {read_text(lay.fallback_ok) or '没有'}"]
    for s in ("a", "b"):
        if lay.slot(s).exists():
            signed = "" if (lay.slot(s) / "META/release.json").is_file() and read_text(lay.slot(s) / "META/release.json") else "，开发包（没有发布清单）"
            out.append(f"槽位 {s}：{package_info(lay.slot(s)).get('version', '?')}{signed}{'' if lay.complete(s) else '，不完整'}")
    n = {k: p.stat().st_size if p.is_file() else 0 for k, p in (("连续短命启动", lay.crashes), ("距上次切换（分钟，最多 1440）", lay.since_switch))}
    out.append("；".join(f"{k} {v}" for k, v in n.items()))
    try:
        t = slots.trust()
        out.append(f"最低允许版本 {t.floor}；信任的发布公钥 {'、'.join(kid(k) for k in t.keys) or '没有（不收任何远程升级）'}")
    except Rejected as e:
        out.append(f"信任文件坏了，远程升级都不收：{e}")
    if left := in_flight(slots):
        out.append(f"有升级任务没走完：{'、'.join(left)}")
    out.append(read_text(lay.var / "status.json") or "升级器还没跑过")
    return "\n".join(out)
