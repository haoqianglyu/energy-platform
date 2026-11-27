-- 二期第 16 段：告警生命周期（设备与告警管理计划 §5.3 / §5.6）。可重复执行；整文件一个事务。
-- alarm 加处置列和约束、alarm_event（只追加的时间线）、maintenance_window（维护窗口）、存量回填、生命周期触发器、授权。
-- 索引在 99zd（CONCURRENTLY，不包事务）。合并后不要原地改本文件：migrate.sh 会级联重跑 99zd 以及排在后面的所有文件。
-- 第 17 段 PR-0 原地改过一次（② 自动关闭一支的口径和上限、重开重算 suppressed），重跑结果在生产是空操作。
--
-- 生命周期的不变量都在 alarm 的触发器里（写 alarm 的有三方：diag_task.apply_alarms、99w / 99y 的 SECURITY DEFINER 函数、
-- 看板确认接口）：系统事件、提示级恢复自动关闭、repeat_count、suppressed、device_id。触发器不 RAISE（评估线程每 10 秒写一次，
-- 抛错等于该站告警停评）；唯一例外是 alarm_event 的 UPDATE（只追加，没有代码会走到）。
--
-- 停掉自动行为（不回退代码）：
--   DROP TRIGGER alarm_lifecycle_bi ON alarm;  DROP TRIGGER alarm_lifecycle_bu ON alarm;
--   DROP TRIGGER alarm_event_ai ON alarm;      DROP TRIGGER alarm_event_au ON alarm;
-- 归档开关：api 的环境变量 ALARM_ARCHIVE_DAYS=0。
-- 撤销回填 / 归档：UPDATE alarm SET closed_at = NULL, close_reason = NULL WHERE close_reason IN ('legacy', 'expired');
-- 注意（Opus #54 建议 3）：scripts/migrate.sh 只要前面任何文件重跑，就会按序重跑本文件——会重新建四个触发器、并把撤销过的 legacy 再关一遍。
--   所以 DROP TRIGGER 式回滚只能临时用，改动前面的迁移之前要先恢复；撤销 expired 必须同时设 ALARM_ARCHIVE_DAYS=0，否则 60 秒内会再被关掉。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 加列 / 外键 / 触发器要短暂锁 alarm、users、device、station；拿不到就 55P03，migrate.sh 会重试

-- ---------- alarm 加列（常量缺省值只改目录，不重写表） ----------
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS acked_by_id   bigint REFERENCES users(id);   -- acked_by 文本列保留，看板继续读它
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS closed_at     timestamptz;
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS closed_by     bigint REFERENCES users(id);   -- 系统关闭为 NULL
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS close_reason  text;
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS close_note    text;                          -- ≤ 1000 字（接口里判）
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS assignee_id   bigint REFERENCES users(id);
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS device_id     bigint REFERENCES device(id) ON DELETE SET NULL;   -- 按 subject 尽力填
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS suppressed    boolean NOT NULL DEFAULT false;   -- 触发时落在维护窗口内
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS source        text NOT NULL DEFAULT 'platform';
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS prev_alarm_id bigint REFERENCES alarm(id) ON DELETE SET NULL;   -- backfill.py purge 会删 alarm
ALTER TABLE alarm ADD COLUMN IF NOT EXISTS repeat_count  integer NOT NULL DEFAULT 0;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_closed_pair_chk') THEN
        ALTER TABLE alarm ADD CONSTRAINT alarm_closed_pair_chk CHECK ((closed_at IS NULL) = (close_reason IS NULL));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_closed_ended_chk') THEN   -- 不会「已关闭却在触发中」
        ALTER TABLE alarm ADD CONSTRAINT alarm_closed_ended_chk CHECK (closed_at IS NULL OR ended_at IS NOT NULL);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_close_reason_chk') THEN
        -- 人工五种：fixed / threshold / false_alarm / commissioning / other；系统三种：auto_recovered / expired / legacy
        ALTER TABLE alarm ADD CONSTRAINT alarm_close_reason_chk CHECK (close_reason IS NULL OR close_reason IN (
            'fixed', 'threshold', 'false_alarm', 'commissioning', 'other', 'auto_recovered', 'expired', 'legacy'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_source_chk') THEN
        ALTER TABLE alarm ADD CONSTRAINT alarm_source_chk CHECK (source IN ('platform', 'device'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'alarm_repeat_chk') THEN
        ALTER TABLE alarm ADD CONSTRAINT alarm_repeat_chk CHECK (repeat_count >= 0);
    END IF;
END $$;

-- ---------- 时间线（只追加） ----------
-- 状态列的跳变由触发器记（triggered / recovered / reopened / acked / closed / suppressed / unsuppressed），
-- 其余（assigned / note，第 17 段的 escalated / notified）由调用方在同一事务里显式 INSERT。备注 = kind 'note'，detail.text。
CREATE TABLE IF NOT EXISTS alarm_event (
    id          bigserial PRIMARY KEY,
    alarm_id    bigint NOT NULL REFERENCES alarm(id) ON DELETE CASCADE,   -- 删 alarm 级联删（以表属主身份执行，api 不需要 DELETE）
    station_id  bigint NOT NULL,                                          -- 冗余，范围过滤用，不建外键
    at          timestamptz NOT NULL DEFAULT now(),
    kind        text NOT NULL CHECK (kind IN ('triggered', 'recovered', 'reopened', 'acked', 'assigned', 'note',
                                              'closed', 'suppressed', 'unsuppressed', 'escalated', 'notified')),
    actor_id    bigint REFERENCES users(id),                              -- 系统事件为 NULL
    actor_login text NOT NULL DEFAULT '',                                 -- 快照
    detail      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(detail) = 'object')
);
CREATE INDEX IF NOT EXISTS alarm_event_alarm_idx ON alarm_event (alarm_id, at, id);

CREATE OR REPLACE FUNCTION alarm_event_no_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'alarm_event 只追加，不能修改' USING ERRCODE = 'insufficient_privilege';
END $$;
DROP TRIGGER IF EXISTS alarm_event_no_update ON alarm_event;
CREATE TRIGGER alarm_event_no_update BEFORE UPDATE ON alarm_event FOR EACH ROW EXECUTE FUNCTION alarm_event_no_update();

-- ---------- 维护窗口 ----------
-- 生效 = starts_at <= now() < ends_at。库层只卡 30 天上限，按角色的上限在接口里判；没有「永久」。
CREATE TABLE IF NOT EXISTS maintenance_window (
    id               bigserial PRIMARY KEY,
    tenant_id        text NOT NULL,
    station_id       bigint NOT NULL,
    device_id        bigint REFERENCES device(id) ON DELETE CASCADE,       -- NULL = 整个项目
    starts_at        timestamptz NOT NULL,
    ends_at          timestamptz NOT NULL,
    planned_ends_at  timestamptz NOT NULL,                                 -- 创建时的结束时间；提前结束只改 ends_at
    reason           text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
    source_alarm_id  bigint REFERENCES alarm(id) ON DELETE SET NULL,       -- 从告警上点「屏蔽 N 小时」创建的
    created_by       bigint REFERENCES users(id),
    created_by_login text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    ended_by         bigint REFERENCES users(id),
    ended_early_at   timestamptz,
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    CHECK (ends_at >= starts_at AND planned_ends_at > starts_at AND planned_ends_at <= starts_at + interval '30 days')
);
CREATE INDEX IF NOT EXISTS maintenance_window_station_idx ON maintenance_window (station_id, ends_at DESC);

-- ---------- 存量回填（在建触发器之前：重跑时先摘掉触发器，回填不刷出 closed 事件） ----------
-- 截止时间写死（北京时间 2026-11-28 0 点）：本文件以后可能被 migrate.sh 重跑，不带截止时间会把上线后
-- 「已确认已恢复、等人选原因关闭」的告警当历史数据关掉。updated_at 不动（它是「最近一次评估」）。
DROP TRIGGER IF EXISTS alarm_lifecycle_bi ON alarm;
DROP TRIGGER IF EXISTS alarm_lifecycle_bu ON alarm;
DROP TRIGGER IF EXISTS alarm_event_ai ON alarm;
DROP TRIGGER IF EXISTS alarm_event_au ON alarm;

-- ① 确认人 id（按登录名）
UPDATE alarm a SET acked_by_id = u.id FROM users u
WHERE a.acked_by_id IS NULL AND a.acked_by IS NOT NULL AND u.login = a.acked_by;
-- ② 已恢复且（截止前已确认 或 自动关闭级别（提示级））→ 已关闭，原因 legacy；其余（未恢复、已恢复未确认的严重 / 警告）保持未关闭。
--    已确认这一支带截止时间：重跑时不误关上线后「已确认、等着选原因关闭」的。自动关闭这一支：截止后到部署前旧代码开的
--    提示级恢复了也该关（Opus #54 建议 1）。三个条件都要：提示级（以后别的级别打开 auto_close、本文件重跑时，不把上线前
--    已恢复未确认的严重 / 警告历史关成 legacy）、该级 auto_close 开着、恢复早于上限（之后的恢复都由触发器管，某级 auto_close
--    关掉一段时间再打开、重跑本文件也不会把其间恢复的关成 legacy）。
--    上限 2026-11-27 20:27 UTC = 第 16 段上线时刻：PR #54 合并于 20:23:48Z，部署记录 20:26 UTC 完成，取其后一分钟
UPDATE alarm SET closed_at = greatest(ended_at, coalesce(acked_at, ended_at)), close_reason = 'legacy'
WHERE closed_at IS NULL AND ended_at IS NOT NULL
  AND ((severity = 'info' AND ended_at < '2026-11-27 20:27:00+00'::timestamptz
        AND EXISTS (SELECT 1 FROM alarm_level l WHERE l.severity = alarm.severity AND l.auto_close))
       OR (acked_at IS NOT NULL AND ended_at < '2026-11-28 00:00:00+08'::timestamptz
           AND acked_at < '2026-11-28 00:00:00+08'::timestamptz));
-- ③ device_id：subject 的第一段（设备 code 或 code:key）对上本站设备；空串、网关编号对不上，保持 NULL。
--    不带截止时间：截止后到部署前旧代码开的也补上；上线后的由插入触发器填，重跑无副作用
UPDATE alarm a SET device_id = d.id FROM device d
WHERE a.device_id IS NULL AND a.subject <> ''
  AND d.station_id = a.station_id AND d.code = split_part(a.subject, ':', 1);
-- ④ 时间线补种：没有任何事件的行（上线前的，含截止后到部署前旧代码开的），按 started_at / ended_at / acked_at 各补一条；
--    上线后的每行都有触发器写的 triggered，NOT EXISTS 挡住重复
INSERT INTO alarm_event (alarm_id, station_id, at, kind, actor_id, actor_login, detail)
SELECT a.id, a.station_id, e.at, e.kind, e.actor_id, e.actor_login, '{"backfill": true}'::jsonb
FROM alarm a CROSS JOIN LATERAL (VALUES
        (1, a.started_at, 'triggered', NULL::bigint, ''),
        (2, a.ended_at,   'recovered', NULL::bigint, ''),
        (3, a.acked_at,   'acked',     a.acked_by_id, coalesce(a.acked_by, ''))) e(n, at, kind, actor_id, actor_login)
WHERE e.at IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM alarm_event x WHERE x.alarm_id = a.id)
ORDER BY a.id, e.at, e.n;

-- ---------- 触发器 ----------
-- SECURITY DEFINER：99w / 99y 的函数由 newco_configd 调用，它没有 alarm_event / maintenance_window / alarm_level 的权限。

-- BEFORE INSERT：device_id 按 subject 尽力填；触发时被生效窗口覆盖 → suppressed。
-- 99w / 99y 的 INSERT … ON CONFLICT DO UPDATE 冲突时也会跑本触发器：只改 NEW，没有副作用。
CREATE OR REPLACE FUNCTION alarm_lifecycle_bi() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NEW.device_id IS NULL AND NEW.subject <> '' THEN
        NEW.device_id := (SELECT d.id FROM device d WHERE d.station_id = NEW.station_id AND d.code = split_part(NEW.subject, ':', 1));
    END IF;
    NEW.suppressed := coalesce(NEW.suppressed, false) OR EXISTS (
        SELECT 1 FROM maintenance_window w
        WHERE w.station_id = NEW.station_id AND (w.device_id IS NULL OR w.device_id = NEW.device_id)
          AND w.starts_at <= now() AND now() < w.ends_at);
    RETURN NEW;
END $$;

-- BEFORE UPDATE OF ended_at（每 10 秒刷新 value 的 UPDATE 不带 ended_at，不触发）：
-- 恢复 → 级别 auto_close（提示级）就自动关闭；重开 → repeat_count + 1、关闭字段一律清空
-- （人工关闭的不该走到这里，apply_alarms 已挡住；万一走到（代码回滚到旧版本），清空而不是报错，评估不中断），
-- suppressed 按重开那一刻有没有生效窗口重算（条件同 alarm_lifecycle_bi；变了由 alarm_event_au 记 suppressed / unsuppressed）。
CREATE OR REPLACE FUNCTION alarm_lifecycle_bu() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL THEN
        IF NEW.closed_at IS NULL
           AND coalesce((SELECT l.auto_close FROM alarm_level l WHERE l.severity = NEW.severity), false) THEN
            NEW.closed_at := NEW.ended_at;
            NEW.close_reason := 'auto_recovered';
            NEW.closed_by := NULL;
        END IF;
    ELSIF OLD.ended_at IS NOT NULL AND NEW.ended_at IS NULL THEN
        NEW.repeat_count := OLD.repeat_count + 1;
        NEW.closed_at := NULL;
        NEW.closed_by := NULL;
        NEW.close_reason := NULL;
        NEW.close_note := NULL;
        NEW.suppressed := EXISTS (
            SELECT 1 FROM maintenance_window w
            WHERE w.station_id = NEW.station_id AND (w.device_id IS NULL OR w.device_id = NEW.device_id)
              AND w.starts_at <= now() AND now() < w.ends_at);
    END IF;
    RETURN NEW;
END $$;

-- AFTER INSERT / AFTER UPDATE OF ended_at, acked_at, closed_at, suppressed：状态列的跳变记进时间线。
-- 接口里不要重复写 acked / closed。
CREATE OR REPLACE FUNCTION alarm_event_log() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind, detail) VALUES (NEW.id, NEW.station_id, 'triggered',
            jsonb_build_object('severity', NEW.severity, 'value', NEW.value, 'threshold', NEW.threshold,
                               'prev_alarm_id', NEW.prev_alarm_id));
        IF NEW.suppressed THEN
            INSERT INTO alarm_event (alarm_id, station_id, kind) VALUES (NEW.id, NEW.station_id, 'suppressed');
        END IF;
        RETURN NULL;
    END IF;
    IF OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind) VALUES (NEW.id, NEW.station_id, 'recovered');
    ELSIF OLD.ended_at IS NOT NULL AND NEW.ended_at IS NULL THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind, detail)
        VALUES (NEW.id, NEW.station_id, 'reopened', jsonb_build_object('repeat_count', NEW.repeat_count));
    END IF;
    IF OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind, actor_id, actor_login)
        VALUES (NEW.id, NEW.station_id, 'acked', NEW.acked_by_id, coalesce(NEW.acked_by, ''));
    END IF;
    IF OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind, actor_id, actor_login, detail)
        VALUES (NEW.id, NEW.station_id, 'closed', NEW.closed_by,
                coalesce((SELECT u.login FROM users u WHERE u.id = NEW.closed_by), ''),
                jsonb_build_object('reason', NEW.close_reason, 'note', NEW.close_note));
    END IF;
    IF OLD.suppressed IS DISTINCT FROM NEW.suppressed THEN
        INSERT INTO alarm_event (alarm_id, station_id, kind)
        VALUES (NEW.id, NEW.station_id, CASE WHEN NEW.suppressed THEN 'suppressed' ELSE 'unsuppressed' END);
    END IF;
    RETURN NULL;
END $$;

REVOKE ALL ON FUNCTION alarm_lifecycle_bi() FROM PUBLIC;
REVOKE ALL ON FUNCTION alarm_lifecycle_bu() FROM PUBLIC;
REVOKE ALL ON FUNCTION alarm_event_log() FROM PUBLIC;
REVOKE ALL ON FUNCTION alarm_event_no_update() FROM PUBLIC;

CREATE TRIGGER alarm_lifecycle_bi BEFORE INSERT ON alarm FOR EACH ROW EXECUTE FUNCTION alarm_lifecycle_bi();
CREATE TRIGGER alarm_lifecycle_bu BEFORE UPDATE OF ended_at ON alarm FOR EACH ROW EXECUTE FUNCTION alarm_lifecycle_bu();
CREATE TRIGGER alarm_event_ai AFTER INSERT ON alarm FOR EACH ROW EXECUTE FUNCTION alarm_event_log();
CREATE TRIGGER alarm_event_au AFTER UPDATE OF ended_at, acked_at, closed_at, suppressed ON alarm
    FOR EACH ROW EXECUTE FUNCTION alarm_event_log();

-- ---------- 授权（newco_agent、newco_configd 不加） ----------
GRANT SELECT, INSERT ON alarm_event TO newco_api;
GRANT USAGE ON SEQUENCE alarm_event_id_seq TO newco_api;
GRANT SELECT, INSERT, UPDATE ON maintenance_window TO newco_api;
GRANT USAGE ON SEQUENCE maintenance_window_id_seq TO newco_api;

COMMIT;
