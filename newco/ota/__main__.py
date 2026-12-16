"""升级器命令行：bin/ota run（systemd 用）/ selftest（装好槽位后由旧升级器调）/ status（人看）。"""
from __future__ import annotations

import fcntl
import logging
import sys
from pathlib import Path

CONFIG, INITIAL_KEYS, RUN_DIR = "/etc/newco-gateway/config.yaml", "/etc/newco-gateway/ota-keys.json", "/run/newco-gateway"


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


def status() -> int:
    from .state import Layout, read_text
    print(read_text(Layout().var / "status.json") or "还没有状态：升级器没跑过")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    if argv == ["run"]:
        return run()
    if argv == ["status"]:
        return status()
    if argv == ["selftest"]:
        from .selftest import static
        why = static()
        if why:
            print(why, file=sys.stderr)
        return 1 if why else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
