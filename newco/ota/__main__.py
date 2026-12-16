"""升级器命令行。

bin/ota run                                          systemd 用
bin/ota selftest                                     装好槽位后由旧升级器调
bin/ota status                                       给人看现状
下面几个给 install.sh 用：
bin/ota install --package 包 [--manifest 清单]       装到空闲槽位，不切换；打印「槽位 版本」。只自检升级器：现有配置可能正是要换掉的
bin/ota switch a|b                                   换到这个槽位并认可它，不试运行
bin/ota in-flight                                    有没走完的升级任务就打印出来
bin/ota abandon                                      没走完的任务作废；正在试运行的先换回上一个版本，打印换到的槽位
bin/ota reset-trust                                  信任恢复成初始公钥，最低允许版本和指令水位一起清
"""
from __future__ import annotations

import fcntl
import logging
import sys
from pathlib import Path

CONFIG, INITIAL_KEYS, RUN_DIR = "/etc/newco-gateway/config.yaml", "/etc/newco-gateway/ota-keys.json", "/run/newco-gateway"


def _slots():
    from .slots import Slots
    from .state import Layout
    return Slots(Layout(), INITIAL_KEYS)


def run() -> int:
    from . import download, probe, selftest
    from .env import load_conf, slot_selftest
    from .slots import Slots
    from .state import Layout
    from .watch import Updater
    conf, lay = load_conf(CONFIG), Layout()
    with open(lay.var / "updater.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("另一个升级器正在跑", file=sys.stderr)
            return 1
        slots = Slots(lay, INITIAL_KEYS)
        Updater(slots, conf, Path(RUN_DIR), selftest=slot_selftest(CONFIG), probe=lambda: probe.reachable(conf.mqtt, conf.gateway), enabled=lambda: load_conf(CONFIG).enabled,
                check_self=lambda t: selftest.check_self(slots, t, conf.base_url, download.opener(conf.ca_file))).run()
    return 0


def by_hand(argv: list[str]) -> int:
    import argparse

    from . import local
    from .env import slot_selftest
    from .package import Failed
    from .state import Layout
    from .verify import Rejected
    ap = argparse.ArgumentParser(prog="ota")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install")
    p.add_argument("--package", required=True, type=Path)
    p.add_argument("--manifest", type=Path)
    sub.add_parser("switch").add_argument("slot", choices=("a", "b"))
    for c in ("in-flight", "abandon", "reset-trust"):
        sub.add_parser(c)
    a = ap.parse_args(argv)
    if a.cmd == "in-flight":
        print(" ".join(local.in_flight(_slots())))
        return 0
    with open(Layout().var / "updater.lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            slots = _slots()                 # 拿到锁再读状态：先读的话，存回去的可能是旧的
            if a.cmd == "install":
                print(*local.install(slots, a.package, a.manifest, slot_selftest(None)))     # 采集程序的自检由 install.sh 在切换前用新配置做
            elif a.cmd == "switch":
                slots.switch_by_hand(a.slot)
            elif a.cmd == "abandon":
                print(local.abandon(slots))
            else:
                local.reset_trust(slots)
        except BlockingIOError:
            print("升级器正在跑，稍后再来", file=sys.stderr)
            return 1
        except (Failed, Rejected) as e:
            print(f"没做成（{e.reason}）：{e}", file=sys.stderr)
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    if argv == ["run"]:
        return run()
    if argv == ["status"]:
        from .local import show
        print(show(_slots()))
        return 0
    if argv == ["selftest"]:
        from .selftest import static
        why = static()
        if why:
            print(why, file=sys.stderr)
        return 1 if why else 0
    if argv and argv[0] in ("install", "switch", "in-flight", "abandon", "reset-trust"):
        return by_hand(argv)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
