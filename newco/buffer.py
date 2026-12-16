"""网关本地缓存（断网补传，方案 v2 §3.4 / v3 修订 §3.3）：SQLite（WAL，synchronous=FULL）持久化队列。

两张表，一条记录在任一时刻只在其中一张里：
  sample  未封批的采样（seq 已分配、内容已落盘）。对时前的采样可在封批前按单调时钟校正时间。
  batch   已封批的批次：payload（完整 MQTT JSON）封批时生成，**之后不再改**，重发原样（ingest 按
          (gateway, session, seq_from) 去重，同一 seq_from 永远对应同一份内容）。收到 ingest 的应用层 ACK 才删除。

seq 与 sample 同一事务写入（meta.next_seq）：先落盘再发送，崩溃不会出现「同一 seq 两份数据」。
session_uuid 在缓存库新建时生成；缓存库删掉重建 = 新会话（云端去重键随之变化，不会误判重复）。

容量（先到为准，丢最旧的并记 gap 表，健康上报里带出）：max_age_s（缺省 7 天）、max_bytes（缺省 1 GB）、
磁盘剩余 < min_free_bytes（缺省 500 MB）。
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("buffer")

# 库的格式版本（meta.format；没有这一行 = 1）。改格式分两个版本做：先发一个会读新格式的，下一个才开始写，保证升级了退得回来
FORMAT, READS = 1, (1,)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sample (
    seq         INTEGER PRIMARY KEY,
    ts_ms       INTEGER NOT NULL,      -- 采样时刻（UTC ms），校正后会改（封批前）
    mono_ns     INTEGER NOT NULL,
    boot_id     TEXT NOT NULL,
    tq          TEXT NOT NULL,         -- time_quality：SYNCED / UNSYNCED / CORRECTED
    cfg_version TEXT NOT NULL,
    body        TEXT NOT NULL,         -- sample JSON（不含 seq / ts / time_quality，封批时拼上）
    created_ms  INTEGER NOT NULL       -- 落盘时刻（墙钟，只用于判断实时 / 积压）
);
CREATE TABLE IF NOT EXISTS batch (
    seq_from    INTEGER PRIMARY KEY,
    seq_to      INTEGER NOT NULL,
    n           INTEGER NOT NULL,
    ts_first_ms INTEGER NOT NULL,
    ts_last_ms  INTEGER NOT NULL,
    kind        TEXT NOT NULL,         -- live / backfill（决定首次发送走哪个主题；重发一律 backfill）
    payload     TEXT NOT NULL,
    sealed_ms   INTEGER NOT NULL,
    sent_ms     INTEGER,               -- 最近一次发送（墙钟 ms）；NULL = 还没发过
    tries       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS gap (
    id          INTEGER PRIMARY KEY,
    seq_from    INTEGER NOT NULL,
    seq_to      INTEGER NOT NULL,
    n           INTEGER NOT NULL,
    ts_first_ms INTEGER,
    ts_last_ms  INTEGER,
    reason      TEXT NOT NULL,         -- max_age / max_bytes / disk_low / rejected / conflict
    at_ms       INTEGER NOT NULL
);
"""


def iso_ms(ms: int) -> str:
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso_ms(s: str) -> int:
    return int(round(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000))


def format_of(db: sqlite3.Connection) -> int:
    """库的格式版本；空库 / 没有 format 行 = 1，认不出来的值 = 0。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone():
        return 1
    r = db.execute("SELECT v FROM meta WHERE k = 'format'").fetchone()
    return 1 if r is None else int(r[0]) if str(r[0]).isdecimal() else 0


def _read_format(path: str) -> int:
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    try:
        return format_of(db)
    finally:
        db.close()   # 最后一个连接关闭时把 WAL 并回主文件并删掉


def set_aside_unknown(path: str, now_ms: int, held) -> int | None:
    """库是本程序不认识的格式（有人绕过升级器手工换了旧程序）：整个挪到一边等人取，返回它的格式；认识的返回 None。
    不启动失败：采集不能停。只有另一个进程还开着它时才报错退出，等 systemd 再拉起来。
    held：path.lock，每个打开库的进程都拿着共享锁。挪的时候换成独占的：别的进程开着就换不成，挪的中间也没人开得了
    （主库和 WAL 是两个文件，挪的时候有人在写就会拆开）。"""
    if not os.path.exists(path) or _read_format(path) in READS:
        return None
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError(f"缓存库 {path} 的格式不认识，要挪走，但另一个进程还开着它") from None
    try:
        if not os.path.exists(path) or (fmt := _read_format(path)) in READS:   # 等锁的时候别人已经挪过了
            return None
        if os.path.exists(path + "-wal"):      # 有不拿锁的（sqlite3 命令行）开着
            raise RuntimeError(f"缓存库 {path} 是格式 {fmt}，要挪走，但另一个进程还开着它，或磁盘写不进去")
        to = f"{path}.fmt{fmt}.{now_ms}"
        os.replace(path, to)                   # 只剩一个文件，一次改名：断电要么没挪，要么挪完了
    finally:
        fcntl.flock(held, fcntl.LOCK_SH)
    log.error("缓存库 %s 是格式 %s，本程序只认 %s：已挪到 %s，新建空库继续采集；里面没发完的数据要人工处理", path, fmt, READS, to)
    return fmt


def _use_wal(db: sqlite3.Connection, wait_s: float = 30) -> None:
    """切到 WAL。两个进程同时新建一个库时，SQLite 对这一句直接报 locked、不按 timeout 等，所以自己等。"""
    end = time.monotonic() + wait_s
    while True:
        try:
            db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or time.monotonic() >= end:
                raise
            time.sleep(0.02)


class Buffer:
    @classmethod
    def readonly(cls, path: str) -> Buffer:
        """只读打开看状态（newco-gw status）：不建库、不改库，网关在跑时也能用。"""
        b = cls.__new__(cls)
        b.held = None                           # 只读的不挡别人挪：正在读的看到的仍是挪走的那一份
        b.path, b.lock, b.now_ms = path, threading.RLock(), lambda: time.time_ns() // 1_000_000
        b.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=30)
        meta = dict(b.db.execute("SELECT k, v FROM meta").fetchall())
        b.gateway_id, b.session, b.format = meta["gateway_id"], meta["session_uuid"], format_of(b.db)
        return b

    def __init__(self, path: str, gateway_id: str, max_age_s: float = 7 * 86400, max_bytes: int = 1 << 30,
                 min_free_bytes: int = 500 << 20, now_ms=None):
        self.path, self.gateway_id = path, gateway_id
        self.max_age_s, self.max_bytes, self.min_free_bytes = max_age_s, max_bytes, min_free_bytes
        self.now_ms = now_ms or (lambda: time.time_ns() // 1_000_000)
        self.lock = threading.RLock()
        self.adds, self.last_add = 0, None   # 本进程写入的采样数、最近一次的单调时刻（健康文件用）
        if os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.held = open(path + ".lock", "a")   # 开着库就一直拿着共享锁（彼此不冲突），只为不让别的进程在这期间把库挪走
        fcntl.flock(self.held, fcntl.LOCK_SH)
        aside = set_aside_unknown(path, self.now_ms(), self.held)
        new = not os.path.exists(path)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
        if new:
            self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")   # 只能在建表前设
        _use_wal(self.db)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)
        meta = dict(self.db.execute("SELECT k, v FROM meta").fetchall())
        if meta.get("gateway_id") not in (None, gateway_id):
            raise RuntimeError(f"buffer {path} belongs to gateway {meta['gateway_id']}, not {gateway_id}; "
                               f"move it away to start a new session")
        if "session_uuid" not in meta:
            with self.tx():
                for k, v in (("gateway_id", gateway_id), ("session_uuid", str(uuid.uuid4())), ("next_seq", "1"),
                             ("created", iso_ms(self.now_ms()))):
                    self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, v))
            meta = dict(self.db.execute("SELECT k, v FROM meta").fetchall())
            log.info("new buffer %s session %s", path, meta["session_uuid"])
        else:
            log.info("resume buffer %s session %s at seq %s", path, meta["session_uuid"], meta["next_seq"])
        self.session = meta["session_uuid"]
        self.db.execute("INSERT OR IGNORE INTO meta VALUES ('format', ?)", (str(FORMAT),))
        self.format = FORMAT
        if aside is not None:
            with self.tx():
                self._gap(0, 0, 0, None, None, f"buffer_format_{aside}")

    # ------------------------------------------------------------ 基础
    def tx(self):
        buf = self

        class _Tx:
            def __enter__(self):
                buf.lock.acquire()
                try:
                    buf.db.execute("BEGIN IMMEDIATE")
                except BaseException:
                    buf.lock.release()   # BEGIN 失败不能把锁带走（Codex 审 5）
                    raise

            def __exit__(self, et, ev, tb):
                try:
                    if et is None:
                        try:
                            buf.db.execute("COMMIT")
                        except BaseException:
                            try:
                                buf.db.execute("ROLLBACK")
                            except sqlite3.Error:
                                pass
                            raise
                    else:
                        buf.db.execute("ROLLBACK")
                finally:
                    buf.lock.release()
        return _Tx()

    def close(self) -> None:
        with self.lock:
            self.db.close()
            if self.held:
                self.held.close()

    @property
    def next_seq(self) -> int:
        with self.lock:
            return int(self.db.execute("SELECT v FROM meta WHERE k = 'next_seq'").fetchone()[0])

    # ------------------------------------------------------------ 写入
    def add(self, sample: dict, cfg_version: str) -> int:
        """sample = collector.Core.make_sample() 的输出（ts / mono_ns / boot_id / time_quality / ...）。返回分配的 seq。"""
        body = {k: v for k, v in sample.items() if k not in ("ts", "time_quality", "seq")}
        with self.tx():
            seq = int(self.db.execute("SELECT v FROM meta WHERE k = 'next_seq'").fetchone()[0])
            self.db.execute("INSERT INTO sample VALUES (?,?,?,?,?,?,?,?)",
                            (seq, parse_iso_ms(sample["ts"]), int(sample.get("mono_ns", 0)), sample.get("boot_id", ""),
                             sample.get("time_quality", "UNSYNCED"), cfg_version,
                             json.dumps(body, separators=(",", ":")), self.now_ms()))
            self.db.execute("UPDATE meta SET v = ? WHERE k = 'next_seq'", (str(seq + 1),))
        self.adds, self.last_add = self.adds + 1, time.monotonic()
        return seq

    # ------------------------------------------------------------ 对时校正
    def correct_unsynced(self, boot_id: str, wall_ns: int, mono_ns: int) -> int:
        """本次开机（boot_id 相同）对时前的未封批采样：ts = 对时后墙钟 − (当前单调时钟 − 采样单调时钟)，tq = CORRECTED。
        别的开机周期的 UNSYNCED 采样无法校正，保持 UNSYNCED。返回校正条数。"""
        with self.tx():
            # 只校正网关本机采样时刻；LoRa（time_source = ns）的时间来自 UG65，不能用本机单调时钟改（Codex 审 6）
            rows = self.db.execute("SELECT seq, mono_ns FROM sample WHERE tq = 'UNSYNCED' AND boot_id = ? "
                                   "AND coalesce(json_extract(body, '$.time_source'), 'gateway') = 'gateway'",
                                   (boot_id,)).fetchall()
            for seq, m in rows:
                ts_ms = (wall_ns - (mono_ns - m)) // 1_000_000
                self.db.execute("UPDATE sample SET ts_ms = ?, tq = 'CORRECTED' WHERE seq = ?", (ts_ms, seq))
        if rows:
            log.info("corrected %d unsynced samples of this boot", len(rows))
        return len(rows)

    def has_unsynced(self) -> bool:
        with self.lock:
            return self.db.execute("SELECT EXISTS (SELECT 1 FROM sample WHERE tq = 'UNSYNCED')").fetchone()[0] == 1

    # ------------------------------------------------------------ 封批
    def _payload(self, rows: list, cfg_version: str) -> str:
        samples = []
        for seq, ts_ms, tq, body in rows:
            s = {"seq": seq, "ts": iso_ms(ts_ms), "time_quality": tq}
            s.update(json.loads(body))
            samples.append(s)
        return json.dumps({"v": 1, "gateway": self.gateway_id, "session": self.session,
                           "seq_from": rows[0][0], "seq_to": rows[-1][0], "cfg_version": cfg_version,
                           "samples": samples}, separators=(",", ":"))

    def seal(self, live_window_ms: int, batch_max: int, max_batches: int = 50, allow_live: bool = True) -> int:
        """把未封批的采样封成批次：落盘不到 live_window_ms 的，每条自成一个 live 批次；更早的（断网积压）按 seq 连续、
        cfg_version 相同、最多 batch_max 条一批，标 backfill。仍是 UNSYNCED 的采样不封（等对时或由调用方放行）。
        allow_live = False（云端迟迟不确认）时实时采样也按积压攒批，避免攒出大量单条批次。"""
        now = self.now_ms()
        made = 0
        with self.tx():
            rows = self.db.execute(
                "SELECT seq, ts_ms, tq, cfg_version, body, created_ms FROM sample ORDER BY seq LIMIT ?",
                (batch_max * max_batches,)).fetchall()
            run: list = []

            def flush(kind):
                nonlocal made
                if not run:
                    return
                payload = self._payload([(r[0], r[1], r[2], r[4]) for r in run], run[0][3])
                self.db.execute("INSERT INTO batch (seq_from, seq_to, n, ts_first_ms, ts_last_ms, kind, payload, sealed_ms) "
                                "VALUES (?,?,?,?,?,?,?,?)",
                                (run[0][0], run[-1][0], len(run), min(r[1] for r in run), max(r[1] for r in run), kind,
                                 payload, now))
                self.db.execute("DELETE FROM sample WHERE seq BETWEEN ? AND ?", (run[0][0], run[-1][0]))
                made += 1
                run.clear()

            for r in rows:
                if r[2] == "UNSYNCED" and not self.release_unsynced:
                    flush("backfill")
                    break   # 保持顺序：后面的也等
                if allow_live and now - r[5] < live_window_ms:
                    flush("backfill")
                    run.append(r)
                    flush("live")
                    continue
                if run and (r[0] != run[-1][0] + 1 or r[3] != run[0][3] or len(run) >= batch_max):
                    flush("backfill")
                run.append(r)
            flush("backfill")
        return made

    release_unsynced = False     # Uplink 按对时策略设置：True = UNSYNCED 采样也封批发送（带 UNSYNCED 标记）

    # ------------------------------------------------------------ 发送 / 确认
    def due(self, ack_timeout_ms: int, limit: int, kind: str | None = None) -> list[tuple[int, int, int, str, str, int]]:
        """待发批次：从没发过的，或发过但 ack_timeout_ms 内没确认的。首发的 live 先，其余按 seq 正序。
        返回 [(seq_from, seq_to, n, kind, payload, tries)]。"""
        cut = self.now_ms() - ack_timeout_ms
        q = ("SELECT seq_from, seq_to, n, kind, payload, tries FROM batch WHERE (sent_ms IS NULL OR sent_ms < ?) "
             + ("AND kind = ? " if kind else "") +
             "ORDER BY CASE WHEN kind = 'live' AND sent_ms IS NULL THEN 0 ELSE 1 END, "
             "seq_from LIMIT ?")   # 一律按 seq 正序（推送型旧观测先到，ingest 才不会当重发丢掉；Codex 审 2）
        with self.lock:
            return self.db.execute(q, (cut, kind, limit) if kind else (cut, limit)).fetchall()

    def inflight(self, ack_timeout_ms: int) -> int:
        """补传通道上发出后还在等确认（未超时）的批次数（首发的实时批次不算）。"""
        cut = self.now_ms() - ack_timeout_ms
        with self.lock:
            return self.db.execute("SELECT count(*) FROM batch WHERE sent_ms IS NOT NULL AND sent_ms >= ? "
                                   "AND (kind = 'backfill' OR tries > 1)", (cut,)).fetchone()[0]

    def unacked(self) -> int:
        """发过至少一次、还没确认的批次数（含已超时待重发的）。"""
        with self.lock:
            return self.db.execute("SELECT count(*) FROM batch WHERE sent_ms IS NOT NULL").fetchone()[0]

    def mark_sent(self, seq_from: int) -> None:
        with self.lock:
            self.db.execute("UPDATE batch SET sent_ms = ?, tries = tries + 1 WHERE seq_from = ?", (self.now_ms(), seq_from))

    def ack(self, session: str, ranges: list, status: str = "ok") -> int:
        """ingest 的应用层 ACK：删除 seq_from 落在这些区间里的批次。status = rejected / conflict 也删（记 gap）。"""
        if session != self.session:
            return 0
        n = 0
        with self.tx():
            for a, b in ranges:
                if status not in ("ok", "dup"):
                    for r in self.db.execute("SELECT seq_from, seq_to, n, ts_first_ms, ts_last_ms FROM batch "
                                             "WHERE seq_from BETWEEN ? AND ?", (int(a), int(b))).fetchall():
                        self._gap(*r, status)
                n += self.db.execute("DELETE FROM batch WHERE seq_from BETWEEN ? AND ?", (int(a), int(b))).rowcount
        return n

    # ------------------------------------------------------------ 容量
    def size_bytes(self) -> int:
        with self.lock:
            pc = self.db.execute("PRAGMA page_count").fetchone()[0]
            fl = self.db.execute("PRAGMA freelist_count").fetchone()[0]
            ps = self.db.execute("PRAGMA page_size").fetchone()[0]
        return (pc - fl) * ps

    def free_bytes(self) -> int:
        return shutil.disk_usage(os.path.dirname(os.path.abspath(self.path))).free

    def _gap(self, seq_from: int, seq_to: int, n: int, t1, t2, reason: str) -> None:
        """记丢失区间；和上一条同原因且 seq 相接的合并，避免 gap 表无限增长（Codex 审 8）。在事务内调用。"""
        last = self.db.execute("SELECT id, seq_to, reason FROM gap ORDER BY id DESC LIMIT 1").fetchone()
        if last and last[2] == reason and last[1] + 1 >= seq_from:
            self.db.execute("UPDATE gap SET seq_to = max(seq_to, ?), n = n + ?, ts_last_ms = max(coalesce(ts_last_ms, 0), ?), "
                            "at_ms = ? WHERE id = ?", (seq_to, n, t2 or 0, self.now_ms(), last[0]))
        else:
            self.db.execute("INSERT INTO gap (seq_from, seq_to, n, ts_first_ms, ts_last_ms, reason, at_ms) VALUES (?,?,?,?,?,?,?)",
                            (seq_from, seq_to, n, t1, t2, reason, self.now_ms()))

    def _drop_oldest(self, n_rows: int, reason: str) -> int:
        """丢最旧的 n_rows 条（按 seq；批次按整批算），记 gap。"""
        dropped = 0
        with self.tx():
            while dropped < n_rows:
                b = self.db.execute("SELECT seq_from, seq_to, n, ts_first_ms, ts_last_ms FROM batch "
                                    "ORDER BY seq_from LIMIT 1").fetchone()
                s = self.db.execute("SELECT seq, ts_ms FROM sample ORDER BY seq LIMIT 1").fetchone()
                if b is None and s is None:
                    break
                if b is not None and (s is None or b[0] < s[0]):
                    self.db.execute("DELETE FROM batch WHERE seq_from = ?", (b[0],))
                    self._gap(*b, reason)
                    dropped += b[2]
                else:
                    self.db.execute("DELETE FROM sample WHERE seq = ?", (s[0],))
                    self._gap(s[0], s[0], 1, s[1], s[1], reason)
                    dropped += 1
        return dropped

    def _drop_expired(self, cut_ms: int) -> int:
        """按样本时间删过期的（不是按 seq 数数，Codex 审 7）。UNSYNCED 的时间不可信，不按时间删。"""
        n = 0
        with self.tx():
            for b in self.db.execute("SELECT seq_from, seq_to, n, ts_first_ms, ts_last_ms FROM batch WHERE ts_first_ms < ? "
                                     "ORDER BY seq_from", (cut_ms,)).fetchall():
                self.db.execute("DELETE FROM batch WHERE seq_from = ?", (b[0],))
                self._gap(*b, "max_age")
                n += b[2]
            for seq, ts in self.db.execute("SELECT seq, ts_ms FROM sample WHERE ts_ms < ? AND tq <> 'UNSYNCED' ORDER BY seq",
                                           (cut_ms,)).fetchall():
                self.db.execute("DELETE FROM sample WHERE seq = ?", (seq,))
                self._gap(seq, seq, 1, ts, ts, "max_age")
                n += 1
            self.db.execute("DELETE FROM gap WHERE at_ms < ?", (self.now_ms() - 30 * 86400 * 1000,))   # gap 明细留 30 天
        return n

    def _reclaim(self) -> None:
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()   # 要把结果取完才会回收全部空闲页（Codex 审 4）
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def enforce_limits(self) -> dict:
        """按时间 / 大小 / 磁盘剩余丢最旧的。返回本次丢弃数 {reason: n}。"""
        out = {}
        n = self._drop_expired(self.now_ms() - int(self.max_age_s * 1000))
        if n:
            out["max_age"] = n
        for reason, over in (("max_bytes", lambda: self.size_bytes() > self.max_bytes),
                             ("disk_low", lambda: self.free_bytes() < self.min_free_bytes)):
            guard = 0
            while over() and guard < 100:
                total = self.count()["rows"]
                if total == 0:
                    break
                out[reason] = out.get(reason, 0) + self._drop_oldest(max(1, total // 20), reason)   # 每次丢 5%
                self._reclaim()          # 每丢一轮都真正回收、重新量
                guard += 1
        if out:
            log.warning("buffer limits: dropped %s", out)
            self._reclaim()
        return out

    # ------------------------------------------------------------ 状态
    def count(self) -> dict:
        with self.lock:
            s_n, s_min = self.db.execute("SELECT count(*), min(ts_ms) FROM sample").fetchone()
            b_n, b_rows, b_min = self.db.execute("SELECT count(*), coalesce(sum(n), 0), min(ts_first_ms) FROM batch").fetchone()
            g_n, g_rows = self.db.execute("SELECT count(*), coalesce(sum(n), 0) FROM gap").fetchone()
            uns = self.db.execute("SELECT count(*) FROM sample WHERE tq = 'UNSYNCED'").fetchone()[0]
        oldest = min([x for x in (s_min, b_min) if x is not None], default=None)
        return {"samples": s_n, "batches": b_n, "rows": s_n + b_rows, "unsynced": uns,
                "oldest_age_s": None if oldest is None else round((self.now_ms() - oldest) / 1000),
                "gaps": g_n, "gap_rows": g_rows}

    def backlog(self) -> int:
        """没发完的大约条数：下一个 seq − 最旧的 seq，只查索引。count() 要扫全表，积压几十万条时不能每几秒跑一次。"""
        with self.lock:
            old = [r[0] for t, k in (("sample", "seq"), ("batch", "seq_from"))
                   if (r := self.db.execute(f"SELECT min({k}) FROM {t}").fetchone())[0] is not None]
            return self.next_seq - min(old) if old else 0

    def recent_gaps(self, limit: int = 5) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT seq_from, seq_to, n, ts_first_ms, ts_last_ms, reason, at_ms FROM gap "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"seq": [r[0], r[1]], "n": r[2], "from": r[3] and iso_ms(r[3]), "to": r[4] and iso_ms(r[4]),
                 "reason": r[5], "at": iso_ms(r[6])} for r in rows]
