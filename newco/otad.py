"""网关程序远程升级的平台引擎，跑在 configd 进程里（主循环每轮调一次 tick，收到 …/ota/ack 调 on_ack）。

api 只写库（建任务、放行、取消、重试）；这里给每台网关签指令、发布、收回执、判结果：

    queued → sent ⇄ waiting → accepted → trial → confirmed      网关确认 + 版本号对 + 之后有数据入库
                                              └→ rolled_back / inconclusive（旧版本也不行，不算新版本的错）
    任意一步 → failed / timeout / cancelled；轮到了却 24 小时都发不出去 → skipped

  - 指令信封先落库再发布，重发的是同一份字节；网关靠序号去重。每个转移都在「先锁 gateway 行、再锁本行」的事务里重读后再改。
  - 网关的回执就是升级器的状态快照：编号 n 只增，按 n 去重；序号对不上本行的不理。
  - 撤回 = 清掉保留消息；已经在做的用 abort 指令叫停。试运行中的一律不叫停，让网关自己判。
  - 网关在做的时候，安装指令要一直留在 broker 上：新版本重新收到它，才算证明自己会转发指令（网关那头的 C3 判据）。
  - 重试由 api 把状态改回 queued、清掉 token_hash 和 cmd_seq（旧回执不再认）；message 留着，没送到的叫停照样送，到新指令签出来为止。
  - clear_pending = 保留消息可能在 broker 上、该撤。信封一落库就先置上，确定发到了才去掉，所以断在哪都不会留下没人管的指令。
任务层面每轮看一次：出了事自动暂停（发出去的让它们走完）、记这一批什么时候全到终态、最后一批走完就收尾。放下一批只能由人点。
开关 GATEWAY_OTA（缺省 0）：关时不发安装指令、不推进；网关还没接的撤回来，叫停照发，回执照记。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import secrets

from .ota.verify import CMD_TYPE, INT_MAX, MAX_CMD, VERSION_RE

log = logging.getLogger("newco.otad")

LIVE = ("queued", "sent", "waiting", "accepted", "trial")
OVER = ("confirmed", "rolled_back", "failed", "inconclusive", "timeout", "skipped", "cancelled")
BAD = ("rolled_back", "failed", "timeout")           # 开告警的（同 raise_ota_alarm）
PHASES = ("idle", "accepted", "downloading", "installing", "baseline", "trial")
RESULTS = ("committed", "rolled_back", "rejected", "failed", "aborted", "emergency_fallback")
PATH, RATE_KBPS = "/api/gateway/ota/a/", 2048
WAITS_S = (120, 300, 900, 900)       # 第 k 次发布后等多久；网关的守卫一分钟才看一次指令，所以第一次就给 2 分钟
OFFLINE_S = 1800                     # 发出后网关离线这么久就撤回，不让它半夜上线时自己升级
MAX_RESUMES = 20
ACCEPTED_MAX_S = 26 * 3600           # 网关自己下载满 24 小时会报失败，平台多等一会儿，拿它的原因
TRIAL_MAX_S, SILENT_MAX_S = 2 * 3600, 24 * 3600
DATA_S = 600                         # 确认后多久内要见到数据和对的版本号
ABORT_KEEP_S, ABORT_SEEN_S = 24 * 3600, 3600     # abort 至少留这么久，而且要等网关回来连着待满一小时（它回了结果就马上撤）
REVIEW_RATIO = 0.7
SKIP_S = 24 * 3600                   # 轮到了却这么久都发不出去：跳过，不卡住这一批
MAX_IN_FLIGHT = 10                   # 全平台同时在做（下载、安装、量基线）的台数
CONFIG_QUIET_S = 900                 # 配置刚生效这么久之内不发：它的观察窗和升级的混在一起谁也判不准
PAUSE_PCT = 5                        # 一批里失败到这个比例就暂停，至少一台
BATCH_AT_ONCE = ("no_data_after_commit", "version_mismatch")       # 这两种失败一台就暂停


def enabled() -> bool:
    return os.environ.get("GATEWAY_OTA", "0") == "1"


def _int(v, lo: int = 0, hi: int = 2**53) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _text(v, n: int) -> str:
    return "".join(ch for ch in v if ch.isprintable())[:n] if isinstance(v, str) else ""


def parse_ack(b: dict) -> dict | None:
    """网关自报的快照 → 只留认识的、格式对的；关键几项不对返回 None。"""
    phase, result = b.get("phase"), b.get("result")
    if not _int(b.get("n"), 1) or phase not in PHASES or result not in (None, *RESULTS) or not (b.get("seq") is None or _int(b["seq"], 0, INT_MAX)):
        return None
    out = {"n": b["n"], "seq": b.get("seq"), "phase": phase, "result": result, "reason": _text(b.get("reason"), 300), "detail": _text(b.get("detail"), 300)}
    out |= {k: b[k] for k in ("from", "to", "running", "prev", "floor", "updater") if isinstance(b.get(k), str) and VERSION_RE.fullmatch(b[k])}
    out |= {k: b[k] for k in ("rollout", "watermark", "elapsed_s") if _int(b.get(k), 0)}
    out |= {k: _text(b[k], 32) for k in ("slot", "waiting", "control") if isinstance(b.get(k), str)}
    p, st = b.get("progress"), b.get("stats")
    if isinstance(p, dict) and _int(p.get("bytes")) and _int(p.get("size")):
        out["progress"] = {"bytes": p["bytes"], "size": p["size"]}
    if isinstance(st, dict):
        out["stats"] = {part: {k: v for k in ("s", "attempts", "ok", "ratio", "devices_ok", "max_gap_s", "restarts")
                               if isinstance(v := st[part].get(k), (int, float)) and not isinstance(v, bool) and 0 <= v <= 1e12}
                        for part in ("baseline", "trial") if isinstance(st.get(part), dict)}
    return out


def stage_sizes(n: int) -> list[int]:
    """n 台分几批，每批的累计台数：1 台、一成、一半、全部；每批至少比上一批多一台。"""
    out: list[int] = []
    for want in (1, -(-n // 10), -(-n // 2), n):
        k = min(n, max(want, out[-1] + 1 if out else 1))
        if not out or k > out[-1]:
            out.append(k)
    return out


def pause_at(n: int) -> int:
    """一批 n 台，失败几台就暂停。"""
    return max(1, -(-n * PAUSE_PCT // 100))


def worse(stats: dict | None) -> bool:
    """成功率比升级前明显变差：照样算成功，但要人看一眼。"""
    s = stats or {}
    a, b = (s.get(k, {}).get("ratio") for k in ("baseline", "trial"))
    return a is not None and b is not None and a > 0 and b < REVIEW_RATIO * a


def verdict(status: str, r: dict) -> tuple[str, str]:
    """回执 → (这台的新状态, 原因)。状态不变就返回原状态。"""
    phase, result, why = r["phase"], r["result"], r["detail"] or r["reason"]
    if result is None:
        if phase == "trial":
            return "trial", ""
        return ("accepted" if phase != "idle" and status != "trial" else status), ""
    if result == "committed":
        return "trial", ""                  # 还要看版本号和数据，tick 里判
    if result == "rolled_back":
        if r.get("control") == "pending":
            return "trial", r["reason"]
        return ("inconclusive" if r.get("control") == "not_recovered" else "rolled_back"), r["reason"]
    return "failed", {"rejected": "网关不接受：", "failed": "没装成：", "aborted": "网关上取消了：",
                      "emergency_fallback": "新版本反复起不来，网关已自动换回旧版本："}[result] + why


class OtaEngine:
    """单线程使用，接口和 configd.Engine 一样：publish(topic, payload, retain) → 收没收到 PUBACK。"""

    def __init__(self, c, publish, signer, now=None, on=None):
        self.c, self.publish, self.signer = c, publish, signer
        self.now = now or (lambda: dt.datetime.now(dt.timezone.utc))
        self.on = on or enabled
        self.resting = True                 # 刚启动、或开关关着：这段时间没看着网关，排队多久不能算数

    # ------------------------------------------------------------ 工具
    def _q(self, sql, *a):
        return self.c.execute(sql, a)

    def _rows(self, where: str, *a) -> list[tuple[int, str]]:
        return self._q("SELECT t.id, t.gateway_id FROM gateway_rollout_target t JOIN gateway_rollout o ON o.id = t.rollout_id "
                       f"JOIN gateway_release r ON r.id = o.release_id WHERE {where} ORDER BY t.stage, t.ord, t.id", *a).fetchall()

    def _lock(self, gw: str, tid: int) -> dict | None:
        """在事务里调：锁住网关，重读本行和网关现状。"""
        from psycopg.rows import dict_row
        self._q("SELECT 1 FROM gateway WHERE id = %s FOR UPDATE", gw)
        with self.c.cursor(row_factory=dict_row) as cur:
            return cur.execute(
                "SELECT t.*, o.status AS rollout_status, o.resumed_at, (%s AT TIME ZONE 'Asia/Shanghai')::time >= o.window_start AND (%s AT TIME ZONE 'Asia/Shanghai')::time < o.window_end AS in_window, r.status AS release_status, g.status AS gw_status, g.caps, coalesce(s.online, false) AS online, "
                "s.sw_version, s.seen_at, 'v1/' || g.tenant_id || '/' || st.code || '/' || g.id || '/ota' AS topic "
                "FROM gateway_rollout_target t JOIN gateway_rollout o ON o.id = t.rollout_id JOIN gateway_release r ON r.id = o.release_id "
                "JOIN gateway g ON g.id = t.gateway_id JOIN station st ON st.id = g.station_id LEFT JOIN gateway_config_state s ON s.gateway_id = g.id "
                "WHERE t.id = %s FOR UPDATE OF t", (self.now(), self.now(), tid)).fetchone()

    def _set(self, t: dict, **kw) -> None:
        from psycopg.types.json import Jsonb
        kw.setdefault("updated_at", self.now())
        vals = [Jsonb(v) if isinstance(v, dict) else v for v in kw.values()]
        self._q(f"UPDATE gateway_rollout_target SET {', '.join(f'{k} = %s' for k in kw)} WHERE id = %s", *vals, t["id"])
        t.update(kw)

    def _over(self, t: dict, status: str, reason: str = "", **kw) -> None:
        """到终态：清保留消息，开或关告警。和状态同一个事务。"""
        self._set(t, status=status, reason=reason[:500], finished_at=self.now(), next_retry_at=None, clear_pending=t["message"] is not None, **kw)
        if status in BAD:
            self._q("SELECT raise_ota_alarm(%s, %s)", t["id"], f"升级到 {t['to_version']} 没成：{reason}"[:500])
        elif status == "confirmed":
            self._q("SELECT clear_ota_alarm(%s)", t["gateway_id"])
        log.info("ota: %s → %s：%s %s", t["gateway_id"], t["to_version"], status, reason)

    def _taken(self, t: dict) -> bool:
        """同一台网关的另一次升级已经把保留消息换成了它自己的：别去动。"""
        return self._q("SELECT 1 FROM gateway_rollout_target WHERE gateway_id = %s AND id <> %s AND status IN ('sent', 'waiting', 'accepted', 'trial')",
                       t["gateway_id"], t["id"]).fetchone() is not None

    # ------------------------------------------------------------ 签指令
    def _sign(self, t: dict, action: str, **kw) -> tuple[int, str]:
        from .configd import canonical
        seq = self._q("INSERT INTO gateway_ota_state (gateway_id, cmd_seq) VALUES (%s, 1) ON CONFLICT (gateway_id) DO UPDATE "
                      "SET cmd_seq = gateway_ota_state.cmd_seq + 1, updated_at = now() RETURNING cmd_seq", t["gateway_id"]).fetchone()[0]
        text = canonical({"type": CMD_TYPE, "gateway": t["gateway_id"], "seq": seq, "action": action, "rollout": t["rollout_id"],
                          "issued_at": self.now().isoformat(timespec="seconds"), **kw})
        return seq, canonical({"kid": self.signer.kid, "payload": text, "sig": self.signer.sign(text.encode())})

    def _issue(self, t: dict) -> bool:
        """给这一台签一条安装指令，落库。重试和换序号也走这里，所以上一次留下的记录都清掉。"""
        token = secrets.token_urlsafe(32)
        rel = self._q("SELECT r.manifest FROM gateway_rollout o JOIN gateway_release r ON r.id = o.release_id WHERE o.id = %s", t["rollout_id"]).fetchone()[0]
        seq, msg = self._sign(t, "install", release=rel, artifact_path=PATH, token=token, rate_kbps=RATE_KBPS)
        if len(msg.encode()) > MAX_CMD:
            self._over(t, "failed", "升级指令太大，网关不收")
            return False
        self._set(t, cmd_seq=seq, message=msg, token_hash=hashlib.sha256(token.encode()).hexdigest(), attempts=0, next_retry_at=None, resumes=0,
                  clear_pending=True, last_n=0, phase="", reason="", report=None, needs_review=False, from_version=t["sw_version"], sent_at=None,
                  accepted_at=None, switched_at=None, committed_at=None, finished_at=None)
        return True

    def _abort(self, t: dict, status: str, reason: str) -> None:
        """叫停已经发出去的：结果先记下，abort 由 _send_abort 发。cmd_seq 留着原来那条的，后面的回执还对得上。"""
        if t["message"] is None:
            return self._over(t, status, reason)
        _, msg = self._sign(t, "abort")
        self._over(t, status, reason, message=msg, token_hash=None, attempts=0)
        self._set(t, clear_pending=False, next_retry_at=self.now())

    # ------------------------------------------------------------ 每轮
    def tick(self) -> None:
        self._each(self._clear, "t.clear_pending")      # 撤和叫停，开关关着也做
        self._each(self._cancel, "o.status = 'cancelled' AND t.status IN ('pending', 'queued', 'sent', 'waiting', 'accepted')")
        self._each(self._send_abort, "(t.status = ANY(%s) OR t.status = 'queued' AND t.token_hash IS NULL) AND t.next_retry_at <= %s", list(OVER), self.now())
        self._each(self._put_back, "t.status IN ('accepted', 'trial') AND t.next_retry_at IS NOT NULL")
        if not self.on():
            self.resting = True
            return self._each(self._withdraw, "t.status IN ('sent', 'waiting')")
        if self.resting:
            self._q("UPDATE gateway_rollout_target SET updated_at = %s WHERE status = 'queued'", self.now())
            self.resting = False
        self._each(self._step, "t.status IN ('sent', 'waiting', 'accepted', 'trial')")
        self._rollouts()
        self._each(self._skip, "t.status = 'queued' AND o.status = 'running' AND t.updated_at <= %s", self.now() - dt.timedelta(seconds=SKIP_S))
        for tid, gw in self._rows("t.status = 'queued' AND o.status = 'running' AND r.status = 'ready'"):
            if self._alone(gw, lambda tid=tid, gw=gw: self._send(tid, gw)) is False:
                return

    # ------------------------------------------------------------ 整个任务
    def _rollouts(self) -> None:
        for (rid,) in self._q("SELECT id FROM gateway_rollout WHERE status IN ('running', 'paused')").fetchall():
            with self.c.transaction():
                self._rollout(rid)

    def _rollout(self, rid: int) -> None:
        status, stage, sizes, resumed, done_at, ready = self._q(
            "SELECT o.status, o.stage, o.stage_sizes, o.resumed_at, o.stage_done_at, r.status = 'ready' FROM gateway_rollout o "
            "JOIN gateway_release r ON r.id = o.release_id WHERE o.id = %s FOR UPDATE OF o", rid).fetchone()
        if status not in ("running", "paused"):
            return
        live, last = self._q("SELECT count(*) FILTER (WHERE status = ANY(%s)), max(finished_at) FROM gateway_rollout_target WHERE rollout_id = %s AND stage = %s",
                             list(LIVE), rid, stage).fetchone()
        if stage and (want := None if live else last) != done_at:          # 重试过的、确认后又换回旧版的，观察期重新算
            self._q("UPDATE gateway_rollout SET stage_done_at = %s, updated_at = %s WHERE id = %s", want, self.now(), rid)
        if status != "running" or not stage:
            return
        if why := "" if ready else "版本已经下架":
            return self._pause(rid, why)
        if why := self._trouble(rid, stage, resumed):
            return self._pause(rid, why)
        if not live and stage >= len(sizes) and not self._q(       # 前面批次里重试的也要走完
                "SELECT 1 FROM gateway_rollout_target WHERE rollout_id = %s AND status = ANY(%s) LIMIT 1", rid, list(LIVE)).fetchone():
            self._q("UPDATE gateway_rollout SET status = 'done', finished_at = %s, updated_at = %s WHERE id = %s", self.now(), self.now(), rid)
            log.info("ota: 升级任务 %s 做完了", rid)

    def _trouble(self, rid: int, stage: int, resumed) -> str:
        """该不该暂停，空串 = 不该。管理员点过「继续」的，之前那些不再算新的由头，但台数照样累计。"""
        n, bad = self._q("SELECT count(*), count(*) FILTER (WHERE status = ANY(%s)) FROM gateway_rollout_target WHERE rollout_id = %s AND stage = %s",
                         list(BAD), rid, stage).fetchone()
        for gw, tstage, status, reason, emergency in self._q(
                "SELECT gateway_id, stage, status, reason, status = 'confirmed' FROM gateway_rollout_target WHERE rollout_id = %s AND finished_at > %s "
                "AND (status = ANY(%s) OR (status = 'confirmed' AND report->>'result' = 'emergency_fallback')) ORDER BY finished_at",
                rid, resumed or dt.datetime.min.replace(tzinfo=dt.timezone.utc), list(BAD)).fetchall():
            if emergency or status == "timeout" or reason.startswith(BATCH_AT_ONCE) or (tstage == stage and bad >= pause_at(n)):
                return f"{gw}：{reason}" + (f"（这一批 {n} 台里失败 {bad} 台）" if tstage == stage and bad > 1 else "")
        return ""

    def _pause(self, rid: int, why: str) -> None:
        self._q("UPDATE gateway_rollout SET status = 'paused', pause_reason = %s, updated_at = %s WHERE id = %s", why[:500], self.now(), rid)
        log.warning("ota: 升级任务 %s 自动暂停：%s", rid, why)

    def _skip(self, t: dict) -> None:
        """轮到了，24 小时都不在线（或停用、没开远程升级）。不看 seen_at：configd 每次重连、网关反复重连都会刷新它。"""
        why = self.unfit(t)
        since = max(t["updated_at"], t["resumed_at"] or t["updated_at"])
        if t["status"] == "queued" and t["rollout_status"] == "running" and why and why == t["reason"] and self._age(since) > SKIP_S:
            self._abort(t, "skipped", f"{why}超过 {SKIP_S // 3600} 小时，这次跳过")

    def _alone(self, gw: str, fn):
        """一台出错只记日志，不耽误别的。"""
        import psycopg
        try:
            return fn()
        except psycopg.Error as e:
            if self.c.closed or self.c.broken:
                raise
            log.error("ota: %s 这一步没做成：%s", gw, f"{type(e).__name__}: {e}"[:300])

    def _each(self, fn, where: str, *a) -> None:
        """逐台做，各自一个事务。"""
        def one(tid, gw):
            with self.c.transaction():
                fn(self._lock(gw, tid))
        for tid, gw in self._rows(where, *a):
            self._alone(gw, lambda tid=tid, gw=gw: one(tid, gw))

    def _clear(self, t: dict) -> None:
        """清保留消息，收到 PUBACK 才撤标记，没清掉下一轮再来。"""
        if t["clear_pending"] and (self._taken(t) or self.publish(t["topic"], "", True)):
            self._set(t, clear_pending=False, **({"message": None} if t["status"] in OVER else {}))

    def _withdraw(self, t: dict) -> None:
        """网关还没接的撤回来。信封留着：它其实收到了的话，回执还认得；再发也还是这一份。"""
        if t["status"] in ("sent", "waiting") and self.publish(t["topic"], "", True):
            self._set(t, status="queued", next_retry_at=None)

    def _put_back(self, t: dict) -> None:
        """撤回之后才知道网关已经在做：把它的指令放回 broker。"""
        if t["status"] in ("accepted", "trial") and t["next_retry_at"] and self.publish(t["topic"], t["message"], True):
            self._set(t, next_retry_at=None, clear_pending=False)

    def _cancel(self, t: dict) -> None:
        if t["status"] in ("pending", "queued", "sent", "waiting", "accepted"):      # 试运行中的不叫停
            self._abort(t, "cancelled", "任务取消")

    def _send_abort(self, t: dict) -> None:
        # 重试了、新指令还没签的（queued、没有令牌）也接着叫停：网关可能装好了在断网等着。新指令一发就把叫停顶掉
        if not (t["status"] in OVER or t["status"] == "queued" and t["token_hash"] is None) or t["next_retry_at"] is None or t["message"] is None:
            return
        keep = {"updated_at": t["updated_at"]}      # 叫停的来回不算动静：_skip 靠 updated_at 算排了多久，这里刷新它就永远等不满
        if self._taken(t):
            self._set(t, **keep, next_retry_at=None)
        elif t["attempts"]:                  # 网关可能装好了在断网等着，没收到叫停就会自己接着切
            if t["online"] and self._age(t["seen_at"]) >= ABORT_SEEN_S:
                self._set(t, **keep, next_retry_at=None, clear_pending=True)
            else:
                self._set(t, **keep, next_retry_at=self.now() + dt.timedelta(seconds=ABORT_SEEN_S))
        elif self.publish(t["topic"], t["message"], True):
            self._set(t, **keep, attempts=1, next_retry_at=self.now() + dt.timedelta(seconds=ABORT_KEEP_S))

    def blocked(self, t: dict) -> str:
        """现在为什么不能给这台发；空串 = 能发。"""
        if t["rollout_status"] != "running" or t["release_status"] != "ready":
            return "任务没在跑，或版本下架了"
        if why := self.unfit(t):
            return why
        if not t["in_window"]:
            return "不在升级时段"
        if self._q("SELECT 1 FROM gateway_config_push WHERE gateway_id = %s AND (status IN ('queued', 'sent', 'waiting', 'received') "
                   "OR (status = 'applied' AND finished_at > %s)) LIMIT 1", t["gateway_id"], self.now() - dt.timedelta(seconds=CONFIG_QUIET_S)).fetchone():
            return "正在下发配置，或配置刚生效"
        if self._q("SELECT count(*) FROM gateway_rollout_target WHERE status IN ('sent', 'waiting', 'accepted')").fetchone()[0] >= MAX_IN_FLIGHT:
            return "同时在做的太多"
        return ""

    def unfit(self, t: dict) -> str:
        """网关这头的原因。"""
        if t["gw_status"] != "active":
            return "网关停用了"
        if not t["online"]:
            return "网关不在线"
        return "" if isinstance(t["caps"], dict) and t["caps"].get("ota.v1") else "网关没有开启远程升级"

    def _send(self, tid: int, gw: str) -> bool:
        """False = 发布没确认，这一轮别再发了。"""
        with self.c.transaction():           # 第一步：信封和「可能已发出」单独提交。发布后、改状态前崩溃，先撤，再发的是库里这同一份
            t = self._lock(gw, tid)
            if t["status"] != "queued":
                return True
            if why := self.blocked(t):       # 写出在等什么。原因没变就不动 updated_at，_skip 靠它算这个样子多久了
                if why != t["reason"]:
                    self._set(t, reason=why)
                return True
            if t["token_hash"] is None:      # 还没签过，或是重试（message 里可能是上一次的指令或叫停）
                if t["sw_version"] == t["to_version"]:
                    self._abort(t, "skipped", "网关已经是这个版本")
                    # 上一次没升成时开的告警也关掉。有哪次接受了、一直没报结果的不关：现在跑的可能就是它的试运行，还会退回去
                    self._q("SELECT clear_ota_alarm(%s) WHERE NOT EXISTS (SELECT 1 FROM gateway_rollout_target WHERE gateway_id = %s "
                            "AND accepted_at IS NOT NULL AND report->>'result' IS NULL)", gw, gw)
                    return True
                if not self._issue(t):
                    return True
            self._set(t, clear_pending=True)
        with self.c.transaction():
            t = self._lock(gw, tid)
            if t["status"] != "queued" or t["message"] is None or self.blocked(t):
                return True
            if not self.publish(t["topic"], t["message"], True):
                return False
            now = self.now()
            self._set(t, status="sent", attempts=1, sent_at=now, next_retry_at=now + dt.timedelta(seconds=WAITS_S[0]), clear_pending=False, reason="")
        log.info("ota: 指令发给 %s，序号 %s，目标 %s", gw, t["cmd_seq"], t["to_version"])
        return True

    def _age(self, at) -> float:
        return (self.now() - at).total_seconds() if at else 0

    def _step(self, t: dict) -> None:
        fn = {"sent": self._sent, "waiting": self._waiting, "accepted": self._accepted, "trial": self._trial}.get(t["status"])
        if fn:
            fn(t)

    def _sent(self, t: dict) -> None:
        now = self.now()
        if not t["online"]:
            return self._set(t, status="waiting", next_retry_at=now + dt.timedelta(seconds=OFFLINE_S))
        if t["next_retry_at"] and t["next_retry_at"] > now:
            return
        if t["attempts"] >= len(WAITS_S):
            self._abort(t, "timeout", "网关在线，但一直没有回音" + (f"（它说：{t['reason']}）" if t["reason"] else ""))
        elif why := self.blocked(t) if t["gw_status"] != "active" or not (t["caps"] or {}).get("ota.v1") else "":
            self._abort(t, "failed", why)
        elif self.publish(t["topic"], t["message"], True):
            self._set(t, attempts=t["attempts"] + 1, next_retry_at=now + dt.timedelta(seconds=WAITS_S[t["attempts"]]))

    def _waiting(self, t: dict) -> None:
        now = self.now()
        if t["online"]:
            if t["resumes"] >= MAX_RESUMES:
                return self._abort(t, "timeout", f"网关反复上下线 {t['resumes']} 次，一直没有回音")
            self._set(t, status="sent", resumes=t["resumes"] + 1, next_retry_at=now + dt.timedelta(seconds=WAITS_S[0]))
        elif t["next_retry_at"] <= now:
            self._withdraw(t)

    def _accepted(self, t: dict) -> None:
        if self._age(t["accepted_at"]) > ACCEPTED_MAX_S:
            self._abort(t, "timeout", f"接受后 {ACCEPTED_MAX_S // 3600} 小时还没切换（最后停在 {t['phase']}）")

    def _trial(self, t: dict) -> None:
        since = t["switched_at"] or t["sent_at"]
        if t["committed_at"]:
            return self._confirm(t, since)
        here = max(since, t["seen_at"] or since)        # 断网时网关按规矩等着：两小时从它最近一次上线算起
        if self._age(since) > SILENT_MAX_S or (t["online"] and t["phase"] != "control" and self._age(here) > TRIAL_MAX_S):
            if t["phase"] == "control":
                self._over(t, "rolled_back", t["reason"])
            else:                            # 不叫停：可能是平台自己的问题让网关在等，由人判断。指令也先留着，它还在试运行就用得上
                self._over(t, "timeout", "试运行一直没有结果")
                self._set(t, clear_pending=False)

    def _confirm(self, t: dict, since) -> None:
        def data(a, b) -> bool:
            return self._q("SELECT 1 FROM ingest_batch WHERE gateway_id = %s AND ts_recv > %s AND ts_recv <= %s AND n_rows > 0 LIMIT 1",
                           t["gateway_id"], a, b).fetchone() is not None
        now, right = self.now(), t["sw_version"] == t["to_version"]
        if right and (data(t["committed_at"], now) or not data(since - dt.timedelta(hours=1), since)):     # 升级前就没数据的不要求
            return self._over(t, "confirmed", needs_review=worse((t["report"] or {}).get("stats")))
        wait_from = max(t["committed_at"], t["seen_at"] or t["committed_at"])      # 中间断过线的，从上线那一刻算起
        if (t["online"] and self._age(wait_from) > DATA_S) or self._age(t["committed_at"]) > SILENT_MAX_S:
            self._over(t, "failed", "no_data_after_commit: 网关确认后一直没有新数据入库" if right else
                       f"version_mismatch: 网关确认了，但报上来的版本是 {t['sw_version'] or '（没报）'}")

    # ------------------------------------------------------------ 收回执
    def on_ack(self, gw: str, b: dict) -> None:
        r = parse_ack(b)
        if r is None or b.get("gateway") not in (None, gw):
            log.warning("ota: %s 的回执格式不对，忽略", gw)
            return
        with self.c.transaction():
            self._q("SELECT 1 FROM gateway WHERE id = %s FOR UPDATE", gw)
            if r["seq"] is None:             # 指令没过验签，网关不知道是哪条：只记下它说了什么，等超时再一起报
                self._q("UPDATE gateway_rollout_target SET reason = %s WHERE gateway_id = %s AND status = 'sent'", r["detail"] or r["reason"], gw)
                return
            row = self._q("SELECT id FROM gateway_rollout_target WHERE gateway_id = %s AND cmd_seq = %s ORDER BY id DESC LIMIT 1", gw, r["seq"]).fetchone()
            t = self._lock(gw, row[0]) if row else None
            if t is None or r["n"] <= t["last_n"] or r.get("rollout") not in (None, t["rollout_id"]):      # 库恢复过、序号退回去时，旧任务的回执会撞号
                return
            self._set(t, last_n=r["n"], report=r, phase="control" if r.get("control") == "pending" else r["phase"])
            (self._ack_over if t["status"] in OVER else self._ack_live)(t, r)

    def _ack_over(self, t: dict, r: dict) -> None:
        if r["phase"] == "trial" and r["result"] is None and t["status"] in BAD and t["switched_at"] is None:
            self._set(t, switched_at=self.now())                # 判完才知道它已经切换了：记下来，重试要等它报结果
        if r["result"] and t["message"] is not None:            # 网关那头已经结束，保留消息不用再留着
            self._set(t, next_retry_at=None, clear_pending=True)
        if r["result"] == "committed" and t["status"] == "timeout" and r.get("running") == t["to_version"]:
            self._set(t, reason=f"{t['reason']}（网关后来报升级成功）"[:500])
            self._q("SELECT clear_ota_alarm(%s)", t["gateway_id"])
        if r["result"] == "emergency_fallback" and t["status"] == "confirmed":
            self._set(t, finished_at=self.now(), reason=f"确认之后反复崩溃，网关已自动换回旧版本：{r['reason']}"[:500])
            self._q("SELECT raise_ota_alarm(%s, %s)", t["id"], f"{t['to_version']} {t['reason']}"[:500])

    def _ack_live(self, t: dict, r: dict) -> None:
        if r["result"] == "rejected" and r["reason"] == "stale" and t["status"] in ("queued", "sent", "waiting"):
            return self._reissue(t, r.get("watermark", 0))
        now, (to, why) = self.now(), verdict(t["status"], r)
        # 撤回过、或撤的时候没收到 PUBACK（还停在 sent / waiting）：把指令放回去（_put_back）
        put = now if t["status"] in ("queued", "waiting") or t["status"] == "sent" and not self.on() else t["next_retry_at"] if t["status"] in ("accepted", "trial") else None
        if to in OVER:
            return self._over(t, to, why)
        if to == "accepted" and t["status"] != "accepted":
            self._set(t, status=to, accepted_at=now, next_retry_at=put, clear_pending=False, reason="")
        elif to == "trial":
            self._set(t, status=to, accepted_at=t["accepted_at"] or now, switched_at=t["switched_at"] or now, next_retry_at=put,
                      clear_pending=False, reason=why[:500], committed_at=(t["committed_at"] or now) if r["result"] == "committed" else None)

    def _reissue(self, t: dict, watermark: int) -> None:
        """网关见过更大的序号（平台的库从备份恢复过）：把序号提上去，重新签一条。"""
        if t["cmd_seq"] > watermark or watermark >= INT_MAX - 1 or t["resumes"] >= MAX_RESUMES:
            return self._over(t, "failed", "网关说指令序号太旧，换了序号也不行；要到现场用 install.sh --reset-ota-trust")
        self._q("UPDATE gateway_ota_state SET cmd_seq = greatest(cmd_seq, %s), updated_at = now() WHERE gateway_id = %s", watermark, t["gateway_id"])
        n = t["resumes"] + 1
        log.warning("ota: %s 的指令序号退回过，从 %s 接着编", t["gateway_id"], watermark)
        if self._issue(t):
            self._set(t, status="queued", resumes=n)
