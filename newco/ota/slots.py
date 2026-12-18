"""两个槽位上的动作：装到空闲的那个、切换、确认、回滚，和断电后的收尾。

不变砖靠四条，每个动作都守着：
  1. current 永远存在，只用 rename 替换；
  2. current 指着的槽位永远是完整的：只往没被指着的那个写，先以 .new 解包、核对、写 .complete，再改成正式名字；
  3. 从切换到确认之间，旧槽位没人碰；
  4. 回滚只有「换回链接 + 给 trial 改名」，不解包、不下载。
确认点是 trial/ 改名成 trial.done：之后守卫不会再回滚。trial.done 留到收尾全做完才删，所以只看磁盘就知道收尾做没做完。

每一步落盘之前调 fault(步骤名)，测试用它在那里模拟断电或磁盘满。不调 systemctl，重启由调用方做。
"""
from __future__ import annotations

import errno
import logging
import os
from pathlib import Path

from . import trust
from .package import Failed, build_slot, package_info
from .state import Layout, fsync_dir, load_state, new_state, read_text, remove_tree, save_state, write_file
from .verify import Rejected, verify_release

log = logging.getLogger("ota")


# ---------------------------------------------------------------- 槽位
class Slots:
    def __init__(self, lay: Layout, initial_keys: str | Path, fault=None, sync=os.sync):
        self.lay, self.initial_keys = lay, Path(initial_keys)
        self.fault = fault or (lambda step: None)
        self.sync = sync
        self.st = load_state(lay.state) or new_state()

    def save(self, **kw) -> None:
        st = {**self.st, **kw}
        save_state(self.lay.state, st, self.fault)
        self.st = st                 # 写成了才算：没写成时内存和磁盘一致

    def trust(self) -> trust.Trust:
        return trust.load(self.initial_keys, self.lay.trust)

    def _installed(self, task: dict) -> bool:
        """任务要切过去的槽位装的就是任务里的那个包。"""
        to = task.get("slot_to", "")
        return self.lay.complete(to) and read_text(self.lay.slot(to) / ".complete") == task.get("sha256")

    def spare(self) -> str:
        return "b" if self.lay.cur() == "a" else "a"

    def _flip(self, name: str) -> None:
        if not self.lay.complete(name):
            raise Failed("slot_incomplete", f"槽位 {name} 不完整，不能指过去")
        tmp = self.lay.prefix / "current.tmp"
        remove_tree(tmp)
        os.symlink(f"slots/{name}", tmp)
        self.fault(f"flip:{name}")
        os.replace(tmp, self.lay.current)
        fsync_dir(self.lay.prefix)

    def _touch(self, p: Path) -> None:
        write_file(p, "")
        fsync_dir(p.parent)

    def _drop(self, p: Path) -> None:
        self.fault(f"drop:{p.name}")
        remove_tree(p)
        fsync_dir(p.parent)

    def _rename(self, a: Path, b: Path) -> None:
        self.fault(f"rename:{b.name}")
        os.replace(a, b)
        fsync_dir(b.parent)

    # ------------------------------------------------------------ 安装
    def install(self, pkg: Path, art: dict, rel: dict, envelope: str, selftest, by_hand: bool = False) -> str:
        """把核对过 sha256 的包装到空闲槽位，返回槽位名。selftest(槽位目录) → 空串 = 过，否则是原因。做不成抛 Failed，当前槽位没被碰过。
        by_hand：现场手工装，当前槽位还没有或者坏了也能装。"""
        lay = self.lay
        try:
            with lay.lock():      # 挑槽位、收回标记、挪走要一气呵成：守卫随时可能用掉应急退路，把 current 换到另一个槽位
                name = self.spare()
                if lay.trial.exists() or lay.emergency.exists() or not (by_hand or lay.complete(lay.cur())):
                    raise Failed("busy", "正在试运行、守卫刚用了应急退路，或当前槽位不完整，不能安装")
                to, new, old = lay.slot(name), lay.slots / f"{name}.new", lay.slots / f"{name}.del"
                self._drop(lay.fallback_ok)     # 先收回「另一个槽位能当退路」的标记，再动它
                self.fault("slot_away")
                remove_tree(old)
                if to.exists():
                    os.replace(to, old)
                    fsync_dir(lay.slots)
            remove_tree(old)
            remove_tree(new)
            self.fault("unpack")
            build_slot(pkg, new, art, rel, envelope, self.fault, self.sync)
            self._rename(new, to)
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                self._drop_new()
                raise Failed("disk_full", "磁盘写满") from None
            log.exception("安装时读写磁盘出错")        # 原样抛出去会反复重装，反复写盘
            raise Failed("io_error", f"读写磁盘出错：{e}") from None
        except Failed:
            self._drop_new()
            raise
        self.fault("selftest")
        if why := selftest(to):
            remove_tree(to / ".complete")
            fsync_dir(to)
            raise Failed("selftest", why)
        if self.st.get("task"):                # 本任务亲手装过：断电重来时只有这样才跳过装包（槽位里碰巧是同一个包不算）
            self.save(task={**self.st["task"], "installed": True})
        return name

    def _drop_new(self) -> None:
        for p in self.lay.slots.glob("*.new"):
            remove_tree(p)

    # ------------------------------------------------------------ 切换
    def switch(self, resume: bool = False) -> bool:
        """从 task 记的旧槽位切到新槽位，开始试运行。返回后调用方重启采集服务和升级器自己。每一步都可以重做。
        resume：上次建好了 trial/ 还没换链接。返回 False = 守卫抢先动过，什么都没做，重新 recover。"""
        lay, t = self.lay, self.st["task"]
        self.save(phase="switching")
        with lay.lock():
            if (lay.cur() != t["slot_from"] or lay.trial.exists() != resume or (lay.trial / "reason").exists() or lay.emergency.exists()
                    or not self._installed(t)):
                return False
            if not resume:
                tmp = lay.var / "trial.tmp"
                remove_tree(tmp)
                tmp.mkdir()
                for k, v in (("slot", t["slot_to"]), ("prev", t["slot_from"]), ("job", str(t["seq"])), ("pkg", t["sha256"])):
                    write_file(tmp / k, v + "\n")
                write_file(tmp / "ticks", "")
                fsync_dir(tmp)
                self._touch(lay.crashes)
                self._rename(tmp, lay.trial)
            self._flip(t["slot_to"])
            self._touch(lay.since_switch)
        self.save(phase="trial")
        return True

    def switch_by_hand(self, name: str) -> None:
        """现场手工装完：不试运行，直接认可（人就在跟前看着），守卫的短命启动保护照样有效。重复做结果相同。"""
        lay = self.lay
        with lay.lock():
            if not lay.complete(name):           # 先看清楚再动标记：切不成时原来的应急退路还在
                raise Failed("slot_incomplete", f"槽位 {name} 不完整，不能指过去")
            self._drop(lay.fallback_ok)          # 里面写的可能正是要切过去的这个槽位
            self._flip(name)
            self._touch(lay.crashes)
            self._touch(lay.since_switch)
            self._accept()
        self.save(fails={})

    def leave_trial(self) -> str:
        """试运行中途作废：还没确认过的不能留着当「当前」，换回上一个好的。返回换到了哪个槽位，空串 = 没换。"""
        lay = self.lay
        with lay.lock():
            prev = read_text(lay.trial / "prev")
            if lay.cur() != read_text(lay.trial / "slot") or prev == lay.cur() or not lay.complete(prev):
                return ""
            self._flip(prev)
            self._touch(lay.crashes)
            return prev

    def adopt_release(self, env: str) -> None:
        """当前槽位先按开发包装过，现在拿来了同一个包的发布清单（调用方验过）：补记上。"""
        with self.lay.lock():
            slot = self.lay.slot(self.lay.cur())
            trust.write_atomic(slot / "META/release.json", env.encode(), fault=self.fault)
            self._save_trust(slot)

    # ------------------------------------------------------------ 确认
    def commit(self) -> bool:
        """试运行通过。守卫抢先回滚了（trial/ 已经不在，或链接已经换回去）返回 False，调用方重新 recover。"""
        self.save(phase="committing")
        with self.lay.lock():
            if not self.lay.trial.exists() or self.lay.cur() != read_text(self.lay.trial / "slot"):
                return False
            self._rename(self.lay.trial, self.lay.trial_done)   # 确认点
        self.finish_commit()
        return True

    def finish_commit(self) -> None:
        """确认点之后的收尾，全部可以重做。"""
        lay = self.lay
        with lay.lock():
            if not lay.emergency.exists():       # 重做收尾时守卫可能刚用掉退路：留给 recover 处理
                self._accept()
        self.finish("committed", fails={}, mark=lay.trial_done)

    def _accept(self) -> None:
        """当前槽位就是以后认可的：更新信任，记下它，另一个槽位留作应急退路。拿着锁调。"""
        lay, slot, other = self.lay, self.lay.cur(), self.spare()
        self._save_trust(lay.slot(slot))
        trust.write_atomic(lay.good, f"{slot}\n".encode(), fault=self.fault)
        if lay.complete(other):                  # 内容是退到哪个槽位：守卫用它时只要改名，磁盘满也做得成
            trust.write_atomic(lay.fallback_ok, f"{other}\n".encode(), fault=self.fault)

    def _save_trust(self, slot: Path) -> None:
        """按装这个槽位时的发布清单更新信任。手工装的开发包没有清单：不动。"""
        env = read_text(slot / "META/release.json")
        if not env:
            return
        t = None
        try:
            t = self.trust()
            new = t.after_commit(verify_release(env, t.keys))
        except Rejected as e:
            if not (t and t.rotated and e.reason == "bad_release_signature"):   # 换过钥匙后重做，旧钥匙签的清单不认了：上次已经写成了
                log.error("确认版本时没能更新信任（%s），保持原样：%s", e.reason, e)
            return
        if new != t:
            trust.save(self.lay.trust, new, fault=self.fault)

    # ------------------------------------------------------------ 回滚
    def rollback(self, reason: str) -> bool:
        """试运行不通过，换回旧槽位。返回后调用方重启采集服务和升级器（旧的来收尾）。守卫抢先做了、或旧槽位不完整换不回去返回 False。
        磁盘满了也要能换回去：只有换链接和改名是必须成的，写文件都是尽力而为。"""
        self._try(lambda: self.save(phase="rolling_back", task={**(self.st["task"] or {}), "reason": reason}))
        return self._rollback_files(reason, must_flip=True)

    def _try(self, fn) -> None:
        try:
            fn()
        except OSError as e:
            log.error("回滚时有一步没写成（不影响换回旧版本）：%s", e)

    def _rollback_files(self, reason: str, must_flip: bool = False) -> bool:
        lay = self.lay
        with lay.lock():
            if not lay.trial.exists():
                return False
            prev = read_text(lay.trial / "prev")
            if must_flip and lay.cur() != prev and not lay.complete(prev):
                log.error("要回滚，但旧槽位 %s 不完整，没有动", prev)
                return False
            if not read_text(lay.trial / "reason"):
                self._try(lambda: trust.write_atomic(lay.trial / "reason", reason.encode(), fault=self.fault))
            if lay.cur() != prev and lay.complete(prev):
                self._flip(prev)
            self._try(lambda: self._touch(lay.crashes))
            remove_tree(lay.trial_rb)
            self._rename(lay.trial, lay.trial_rb)
        return True

    def after_rollback(self) -> dict:
        """旧升级器看到 trial.rb 之后的第一步：给这个包记一次失败、作废那个槽位。只记一次。返回 {slot, pkg, reason}。"""
        lay = self.lay
        info = {k: read_text(lay.trial_rb / k) for k in ("slot", "pkg", "reason", "job")}
        if self.st["phase"] != "control":
            task = self.st["task"] or {"seq": int(info["job"]) if info["job"].isdecimal() else 0, "sha256": info["pkg"], "slot_to": info["slot"]}
            fails = trust.record_failure(self.st["fails"], info["pkg"]) if info["pkg"] else self.st["fails"]
            self.save(phase="control", fails=fails, task={**task, "reason": info["reason"] or "没记下回滚原因（当时磁盘写不进去）"})
        if info["slot"] in ("a", "b") and info["slot"] != lay.cur() and lay.slot(info["slot"]).is_dir():
            self._drop(lay.slot(info["slot"]) / ".complete")
        return info

    def finish_rollback(self, control: str) -> None:
        """对照观察做完。control：recovered / not_recovered / n/a。"""
        self.finish("rolled_back", self.st["task"].get("reason", ""), control=control, mark=self.lay.trial_rb)

    # ------------------------------------------------------------ 结束一个任务
    def finish(self, result: str, reason: str = "", fails: dict | None = None, mark: Path | None = None, **extra) -> None:
        """记下结果、回到空闲、删掉 mark（trial.done / trial.rb）、清暂存。已经是空闲（断电后重做）就不再改结果。
        busy 最后删：它在，守卫就会把升级器叫起来接着收尾。"""
        if self.st["phase"] != "idle":
            t = self.st["task"] or {}
            last = {"result": result, "reason": reason, "seq": t.get("seq", 0), "rollout": t.get("rollout"), "from": t.get("from"), "to": t.get("to"),
                    **({"stats": t["stats"]} if t.get("stats") else {}), **extra}
            self.save(phase="idle", task=None, last=last, fails=self.st["fails"] if fails is None else fails)
        if mark:
            self._drop(mark)
        self._cleanup()

    def _cleanup(self) -> None:
        self.fault("cleanup")
        if self.lay.staging.is_dir():
            for p in self.lay.staging.iterdir():
                remove_tree(p)
        self._drop(self.lay.busy)

    # ------------------------------------------------------------ 断电后收尾
    def recover(self) -> str:
        """每次启动先调。不信内存，也不全信 state.json（可能是另一个版本写的、可能丢了），以 current、trial*、.complete 为准。
        返回接下来做什么：
          idle / download / install / baseline   按阶段接着做
          restart    链接刚换好：重启采集服务和升级器
          trial      正在试运行：接着观察
          control    已回滚：接着做对照观察
        重复调用结果相同。"""
        lay = self.lay
        for p in (lay.prefix / "current.tmp", lay.var / "trial.tmp", *lay.slots.glob("*.new"), *lay.slots.glob("*.del"), *lay.var.glob("*.json.tmp"), lay.var / "good.tmp", lay.var / "fallback-ok.tmp"):
            remove_tree(p)
        self.st = load_state(lay.state) or new_state()
        if load_state(lay.state) is None:     # 丢了 / 坏了 / 别的版本的格式：先落一份空的，下面按磁盘事实补
            self.save()
        for d in (lay.trial, lay.trial_done, lay.trial_rb):
            job = read_text(d / "job")
            if job.isdecimal() and int(job) > self.st["watermark"]:      # 状态丢过：做过的指令不能再收一遍
                self.save(watermark=int(job))
        phase, task = self.st["phase"], self.st["task"] or {}
        with lay.lock():
            if not lay.complete(lay.cur()):   # 守卫启动前也会修；这里再兜一次
                for s in (read_text(lay.good), "a", "b"):
                    if lay.complete(s):
                        log.error("current 不可用，改指槽位 %s", s)
                        self._flip(s)
                        break
        cur = lay.cur()

        if lay.trial.exists():
            slot, prev = (read_text(lay.trial / k) for k in ("slot", "prev"))
            if cur == slot and slot != prev:
                if phase != "trial":          # state.json 丢了或停在前后一步
                    self._adopt_trial(slot, prev)
                with lay.lock():                  # 守卫写了原因、没来得及换链接就断电：接着试运行，旧原因不算数
                    if lay.trial.exists() and lay.cur() == slot:
                        remove_tree(lay.trial / "reason")
                return "trial"
            # reason 在 = 守卫已经判了回滚，断在「链接换回去了、还没改名」：接着回滚，不能再切过去
            if phase == "switching" and cur == prev and task.get("slot_to") == slot and self._installed(task) and not (lay.trial / "reason").exists():
                return "restart" if self.switch(resume=True) else self.recover()
            self._rollback_files("切换没做完就中断了")
        if lay.emergency.exists():                # 先于 trial.done：确认收尾没做完就又崩到用掉应急退路，不能再把退路标记建回来
            to = (read_text(lay.emergency).splitlines() or [""])[0]
            if to != cur and lay.complete(to):     # 守卫记下了要换到哪、还没换就断电了：替它换完
                with lay.lock():
                    self._flip(to)
                self._after_emergency(to)
                return "restart"
            self._after_emergency(cur)
            return "idle"
        if lay.trial_done.exists():
            if phase not in ("idle", "committing"):
                self._adopt_trial(cur, self.spare(), phase="committing")
            self.finish_commit()
            return "idle"
        if lay.trial_rb.exists():
            last = self.st["last"] or {}
            if phase == "idle" and last.get("result") == "rolled_back" and str(last.get("seq")) == read_text(lay.trial_rb / "job"):
                self._drop(lay.trial_rb)      # 结果已经记过，只差删现场
                self._cleanup()
                return "idle"
            self.after_rollback()
            return "control"
        if phase in ("trial", "committing", "rolling_back", "control"):
            # 没有 trial* 却停在这几步：只剩最后一句「回到空闲」没写，或目录被人删了。按 current 现在指着谁定结果
            done = cur == task.get("slot_to")
            self.finish("committed" if done else "rolled_back", "" if done else task.get("reason", ""), fails={} if done else None)
            return "idle"
        if phase != "idle" and cur != task.get("slot_from"):
            self.finish("failed", "slot_changed")  # 还没切换，当前槽位却换了人（坏了被守卫换掉）：重来要平台再发
            return "idle"
        if phase == "switching":
            if self._installed(task):
                return "baseline"             # 还没建 trial：切换的前提条件重新看一遍再切
            return "install"
        if phase == "baseline":                # 另一个槽位碰巧就是这个包（降级回上一版）也要重装：验签和自检用这次的
            return "baseline" if self._installed(task) and task.get("installed") else "install"
        if phase == "installing":
            return "install"
        if phase in ("accepted", "downloading"):
            return "download"
        self._cleanup()                       # 空闲却留着 busy / 暂存：上次结束时断在最后几步
        return "idle"

    def _adopt_trial(self, slot: str, prev: str, phase: str = "trial") -> None:
        """状态文件接不上：用磁盘上的事实补出一个任务。state.json 里还是这个任务的就沿用。"""
        lay = self.lay
        d = lay.trial if lay.trial.exists() else lay.trial_done
        t = self.st["task"] or {}
        if t.get("slot_to") != slot:
            job = read_text(d / "job")
            t = {"seq": int(job) if job.isdecimal() else 0, "sha256": read_text(d / "pkg"), "slot_from": prev, "slot_to": slot,
                 "from": package_info(lay.slot(prev)).get("version"), "to": package_info(lay.slot(slot)).get("version")}
        self.save(phase=phase, task=t)

    def _after_emergency(self, cur: str) -> None:
        """守卫用掉了应急退路：当前槽位就是以后认可的，坏掉的那个作废。在做的任务（还没切换的）也到此为止。"""
        lay = self.lay
        with lay.lock():
            trust.write_atomic(lay.good, f"{cur}\n".encode(), fault=self.fault)
            remove_tree(lay.fallback_ok)
        why = read_text(lay.emergency).partition("\n")[2]        # 第一行是换到哪个槽位，后面是原因
        job = self.st["task"] or self.st["last"] or {}
        last = {"result": "emergency_fallback", "reason": why, "seq": job.get("seq", 0), "rollout": job.get("rollout"),
                "from": package_info(lay.slot(self.spare())).get("version"), "to": package_info(lay.slot(cur)).get("version")}
        self.save(phase="idle", task=None, last=last)
        self._drop(lay.trial_done)
        self._drop(lay.emergency)
        self._cleanup()
