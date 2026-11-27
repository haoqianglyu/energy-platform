-- 二期第 17 段 PR-A：通知库表和入队触发器（设备与告警管理计划 §5.5；方案 s17-design.md §2）。可重复执行；整文件一个事务。
-- notify_task（判一次通知的任务）、notification（站内收件箱）、入队触发器、授权，最后是 alarm_level 修正和加列（顺序见该节注释）。
-- alarm 上的索引在 99zf（CONCURRENTLY，不包事务）；两张新表是空的，索引和表一起建在这里。
-- 本段只入队：发送循环（PR-B1）上线前任务只进不出（按现在的量一天约 20 行）。合并后不要原地改本文件（migrate.sh 会级联重跑 99zf）。
--
-- 任务由 alarm_event 上的触发器入队：写 alarm 的三方（diag_task.apply_alarms、99w / 99y 的函数、接口）都经 99zc 的触发器写
-- alarm_event，所以「告警状态变化和任务同一事务」，三方都不用改。一行 notify_task = 某条告警的某个事件要判一次通知，
-- 不带接收人；接收人由发送循环到点时按当时的授权反查，每人一行 notification（幂等键 = 任务 + 接收人）。
--
-- 停用入队（不回退代码）：DROP TRIGGER notify_enqueue ON alarm_event;
-- 注意：同 99zc，migrate.sh 只要前面任何文件重跑就会按序重跑本文件，把触发器建回来；DROP TRIGGER 只能临时用。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 先锁 alarm，再锁 users / alarm_event，最后锁 alarm_level（3 行）；拿不到就 55P03，migrate.sh 会重试
-- 第一把锁就是 alarm（Opus #57 必须修 1）：首次部署和级联重跑走同一道屏障。拿到之后评估 / 接口 / configd 的告警写入都等在
-- alarm 上，没有哪个事务能再去读 alarm_level 或写 alarm_event，后面换触发器、改 alarm_level 不会和它们互等（死锁）。
-- 只挡写（SHARE ROW EXCLUSIVE 不挡 SELECT），整个文件毫秒级；不锁的话重跑时 CREATE TABLE IF NOT EXISTS 不再碰 alarm，
-- 迁移会先持有 alarm_event（DROP TRIGGER）再要 alarm_level，评估恢复告警时正好反过来 → 40P01。
LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;

-- ---------- notify_task：一个事件（或一条告警的某一级升级）判一次通知 ----------
CREATE TABLE IF NOT EXISTS notify_task (
    id          bigserial PRIMARY KEY,
    alarm_id    bigint NOT NULL REFERENCES alarm(id) ON DELETE CASCADE,   -- backfill.py purge 会删 alarm
    station_id  bigint NOT NULL,                                          -- 冗余，不建外键（同 alarm_event）
    event_id    bigint,                                                   -- 触发它的 alarm_event.id，不建外键；升级任务为 NULL
    kind        text NOT NULL CHECK (kind IN ('triggered', 'reopened', 'unsuppressed', 'recovered', 'assigned', 'escalate')),
    level       smallint NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 3), -- 升级的级数，其他为 0
    due_at      timestamptz NOT NULL DEFAULT now(),                       -- 计划时间；失败重试时往后推
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'skipped', 'cancelled', 'failed')),
    reason      text,                                                     -- 跳过 / 作废 / 合并的原因编码
    recipients  integer,                                                  -- 实际发给了几个人
    attempts    integer NOT NULL DEFAULT 0,
    last_error  text,                                                     -- 截到 300 字
    created_at  timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz,
    CHECK ((kind = 'escalate') = (level > 0)),
    CHECK ((kind = 'escalate') = (event_id IS NULL))
);
-- 幂等（和计划 §5.5「告警 + 事件 + 接收人 + 渠道」的出入：拆成两层，这里是告警 + 事件 / 告警 + 级数，每人一行落在 notification）
CREATE UNIQUE INDEX IF NOT EXISTS notify_task_event_uniq ON notify_task (event_id) WHERE kind <> 'escalate';
CREATE UNIQUE INDEX IF NOT EXISTS notify_task_escalate_uniq ON notify_task (alarm_id, level) WHERE kind = 'escalate';
CREATE INDEX IF NOT EXISTS notify_task_due_idx ON notify_task (due_at, id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS notify_task_alarm_idx ON notify_task (alarm_id);

-- ---------- notification：站内收件箱（每人一行） ----------
-- 快照里不放操作人登录名（客户侧看到内部账号登录名的问题留到第 18 段前统一处理）
CREATE TABLE IF NOT EXISTS notification (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id),
    task_id     bigint REFERENCES notify_task(id) ON DELETE CASCADE,      -- 风暴摘要为 NULL
    alarm_id    bigint REFERENCES alarm(id) ON DELETE CASCADE,            -- 风暴摘要为 NULL
    station_id  bigint NOT NULL,                                          -- 读的时候按当前可见站过滤
    kind        text NOT NULL CHECK (kind IN ('triggered', 'reopened', 'unsuppressed', 'recovered', 'assigned', 'escalated', 'storm')),
    level       smallint NOT NULL DEFAULT 0,
    severity    text CHECK (severity IS NULL OR severity IN ('critical', 'warning', 'info')),
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),    -- 快照：告警标题 / 摘要标题
    body        text NOT NULL DEFAULT '' CHECK (length(body) <= 500),     -- 快照：告警描述
    count       integer NOT NULL DEFAULT 1 CHECK (count >= 1),            -- 风暴摘要合并的条数
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),                       -- 风暴摘要加条数时更新
    read_at     timestamptz,
    CHECK ((kind = 'storm') = (alarm_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS notification_task_user_uniq ON notification (task_id, user_id) WHERE task_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS notification_user_idx ON notification (user_id, id DESC);
CREATE INDEX IF NOT EXISTS notification_unread_idx ON notification (user_id) WHERE read_at IS NULL;
CREATE INDEX IF NOT EXISTS notification_alarm_idx ON notification (alarm_id, user_id, created_at DESC) WHERE alarm_id IS NOT NULL;

-- ---------- 入队触发器 ----------
-- SECURITY DEFINER：99w / 99y 的函数由 newco_configd 调用，它没有 notify_task 的权限。
-- 只做一条 INSERT，不查授权、不算接收人；整体包在 EXCEPTION 里，不让 alarm / alarm_event 的写入失败
-- （评估线程每 10 秒写一次，抛错等于该站告警停评）。例外：超时取消（QUERY_CANCELED，如 statement_timeout）和
-- ASSERT_FAILURE，WHEN OTHERS 接不住；那时调用方的语句本来也会被取消。代价：出错时丢这一条任务，只在库日志里有 WARNING
-- （PR 里有对账语句）。
-- 锁等待有上限（Codex #57 必须修 1）：函数级 SET lock_timeout = '200ms' 只在函数执行期间生效、返回时恢复。notify_task 被别的
-- 事务锁住（或唯一键上有未提交的同键行）时，等 200 毫秒就报 55P03，被 EXCEPTION 接住、丢这条任务，评估不被卡住。
-- statement_timeout 写在这里不管用：它的计时从调用方的顶层语句开始，函数里改值不会重新计时，所以只设 lock_timeout。
-- 不产生任务的：补种的历史事件（99zc ④）；提示级（notify = false）；被屏蔽的（suppressed，alarm 的触发器已算好）；
-- 恢复只在级别 notify_recovery 时；取消指派（to 为空）；指派不看级别和屏蔽（人的直接操作）。
-- 合并窗口内重开时如果屏蔽状态也变了，99zc 在同一事务里先写 reopened、再写 suppressed / unsuppressed：
-- 进窗口（suppressed）本来就不入队；出窗口时只入队 reopened 一条，同一事务里紧跟着的 unsuppressed 不再入队（at = 事务开始时间）。
CREATE OR REPLACE FUNCTION notify_enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp SET lock_timeout = '200ms' AS $$
BEGIN
    BEGIN
        INSERT INTO notify_task (alarm_id, station_id, event_id, kind)
        SELECT a.id, a.station_id, NEW.id, NEW.kind
        FROM alarm a JOIN alarm_level l ON l.severity = a.severity
        WHERE a.id = NEW.alarm_id AND NOT (NEW.detail ? 'backfill')
          AND CASE NEW.kind
                WHEN 'assigned'     THEN NEW.detail->>'to' IS NOT NULL
                WHEN 'recovered'    THEN l.notify AND l.notify_recovery AND NOT a.suppressed
                WHEN 'unsuppressed' THEN l.notify AND NOT a.suppressed AND NOT EXISTS (
                    SELECT 1 FROM alarm_event x WHERE x.alarm_id = NEW.alarm_id AND x.at = NEW.at AND x.id < NEW.id
                      AND x.kind = 'reopened')
                ELSE l.notify AND NOT a.suppressed END
        ON CONFLICT DO NOTHING;
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'notify_enqueue 失败（告警照常写入）：% %', SQLSTATE, SQLERRM;
    END;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION notify_enqueue() FROM PUBLIC;
DROP TRIGGER IF EXISTS notify_enqueue ON alarm_event;
-- 备注、确认、关闭、notified / escalated 等事件不进函数
CREATE TRIGGER notify_enqueue AFTER INSERT ON alarm_event FOR EACH ROW
    WHEN (NEW.kind IN ('triggered', 'reopened', 'unsuppressed', 'recovered', 'assigned'))
    EXECUTE FUNCTION notify_enqueue();

-- ---------- 授权（不给 DELETE；newco_agent、newco_configd 不加）----------
-- newco_api 的 INSERT / UPDATE 是给 PR-B1 的发送循环预留的（本 PR 没有代码写这两张表；入队走 SECURITY DEFINER 触发器）
GRANT SELECT, INSERT, UPDATE ON notify_task, notification TO newco_api;
GRANT USAGE ON SEQUENCE notify_task_id_seq, notification_id_seq TO newco_api;

-- ---------- alarm_level（必须放在文件最后） ----------
-- 顺序有讲究（自审必须修 1、Opus #57 必须修 1）：加列 / 加约束 / 换触发器要 alarm_level 的 ACCESS EXCLUSIVE，持有到 COMMIT；
-- 评估线程恢复告警时先持有 alarm 的写锁，再由 alarm_lifecycle_bu 读 alarm_level、由 alarm_event_au 写 alarm_event。
-- 本文件开头已锁 alarm（首次部署和重跑都一样）：能走到这里，说明已没有持有 alarm 写锁的事务，新来的都等在 alarm 上，
-- 不会再有谁持有 alarm_level / alarm_event 又等本迁移 → 不死锁（40P01 不在 migrate.sh 的重试名单里）。放在最后是为了让
-- alarm_level 的排他锁只持有到紧接着的 COMMIT（看板 / 接口读 alarm_level 时少等）。
-- 99zb 的种子把「管理员」写成了 admin，角色编码是 site_manager（第 16 段核对第 4 条）。幂等
UPDATE alarm_level SET notify_roles = array_replace(notify_roles, 'admin', 'site_manager') WHERE 'admin' = ANY (notify_roles);
-- 99zb 被级联重跑时它的种子 INSERT … ON CONFLICT DO NOTHING 仍带 admin：CHECK 在冲突判断之前就检查新行，会让 99zb 报错。
-- 所以 INSERT 时先把 admin 换成 site_manager（只影响 INSERT；UPDATE 不改写，非法值由下面的 CHECK 拒绝）。
-- 本触发器只为兼容 99zb 的种子而存在：它对以后所有 INSERT 都会悄悄改写 admin，PR-D 的级别接口不能指望它，
-- 必须自己校验角色编码（级别只有三行、接口只做 UPDATE，本来也走不到这里）。
-- CHECK 只许 4 个可配置的通知角色编码：以后新增角色要另起迁移改约束（PR-D 的接口也同样校验）
CREATE OR REPLACE FUNCTION alarm_level_seed_fix() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    NEW.notify_roles := array_replace(NEW.notify_roles, 'admin', 'site_manager');
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION alarm_level_seed_fix() FROM PUBLIC;
DROP TRIGGER IF EXISTS alarm_level_seed_fix ON alarm_level;
CREATE TRIGGER alarm_level_seed_fix BEFORE INSERT ON alarm_level FOR EACH ROW EXECUTE FUNCTION alarm_level_seed_fix();

DO $$
BEGIN
    -- 恢复时发不发通知（计划：只有严重级发）。只在第一次加列时把严重级设成 true，重跑不覆盖以后改过的值
    IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'alarm_level'::regclass AND attname = 'notify_recovery'
                   AND NOT attisdropped) THEN
        ALTER TABLE alarm_level ADD COLUMN notify_recovery boolean NOT NULL DEFAULT false;
        UPDATE alarm_level SET notify_recovery = true WHERE severity = 'critical';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_level_roles_chk') THEN   -- 只许可配置的通知角色编码
        ALTER TABLE alarm_level ADD CONSTRAINT alarm_level_roles_chk
            CHECK (notify_roles <@ ARRAY['site_manager', 'operator', 'tenant_admin', 'agent_admin']::text[]);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_level_escalate_chk') THEN   -- 最多 3 级、1–1440 分钟；递增在接口里判
        ALTER TABLE alarm_level ADD CONSTRAINT alarm_level_escalate_chk
            CHECK (cardinality(escalate_min) <= 3 AND 0 < ALL (escalate_min) AND 1440 >= ALL (escalate_min));
    END IF;
END $$;

COMMIT;
