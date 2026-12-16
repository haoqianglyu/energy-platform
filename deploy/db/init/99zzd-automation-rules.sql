-- 自动化 A 期 R2：提醒类规则的库表（docs/platform-plan/自动化A期-提醒类.md §3.1、§3.3）。可重复执行；整文件一个事务。
-- 规则 auto_rule（每条一行：当前发布版本 + 草稿）、版本 auto_rule_version（不可变）、计时状态 auto_rule_state、运行记录 auto_rule_run、
-- 线程心跳 auto_heartbeat、回放任务 auto_job、法定节假日 cn_calendar、项目例外日 auto_calendar_day；停用规则的唯一入口 auto_rule_disable()。
-- 合并时没有代码用这些表：接口在 R4、评估线程在 R5b（开关 AUTOMATION_RULES，默认关）。不改已有表的数据。模板表在 R10。
--
-- 不变量：
--   版本只增不改（触发器拒 UPDATE / DELETE，同 twin_layout_version）；回滚 = 用旧内容发新版本（rollback_of）。
--   版本、运行记录、任务的 station_id 必须是规则自己的站（复合外键）；published_id 等指向的版本必须是本规则的。
--   status = 'draft' 当且仅当从没发布过。从没发布过的规则可以真删；发布过的删不掉：版本行用普通外键指着它（历史告警靠编号显示规则名）。
-- 授权：newco_api 写规则、版本、项目例外日，状态 / 运行记录 / 心跳只读；newco_auto（automation 服务）反过来。
--   newco_auto 写 alarm、读 telemetry 的授权随 R5b（那时才知道要读哪些表）。
-- 反向 SQL：deploy/db/rollback/99zzd-automation-rules.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 拿不到锁就 55P03，migrate.sh 会重试
-- 新外键要锁 alarm / station / users：开头一次拿齐、alarm 在最前（同 99ze、99zz），只挡写不挡读，毫秒级
LOCK TABLE alarm, station, users IN SHARE ROW EXCLUSIVE MODE;

-- ---------- 规则 ----------
CREATE TABLE IF NOT EXISTS auto_rule (
    id               bigserial PRIMARY KEY,                     -- 告警的 rule 写 'ur_<id>'，不随版本变
    tenant_id        text   NOT NULL,
    station_id       bigint NOT NULL,
    name             text   NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60 AND name = btrim(name)),
    kind             text   NOT NULL DEFAULT 'reminder' CHECK (kind = 'reminder'),   -- 控制类在 B 期
    status           text   NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'enabled', 'disabled')),
    published_id     bigint,                                    -- 外键在版本表建好后加
    draft            jsonb  CHECK (draft IS NULL OR (jsonb_typeof(draft) = 'object' AND pg_column_size(draft) <= 65536)),
    draft_rev        int    NOT NULL DEFAULT 0 CHECK (draft_rev >= 0),   -- 乐观锁：保存时带上，不一致 → 409
    draft_base_id    bigint,                                    -- 草稿是从哪个版本改出来的
    draft_by         bigint REFERENCES users(id),
    draft_at         timestamptz,
    disabled_reason  text   CHECK (char_length(disabled_reason) BETWEEN 1 AND 200),
    disabled_by      bigint REFERENCES users(id),
    disabled_at      timestamptz,
    created_by       bigint REFERENCES users(id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (station_id, name),
    UNIQUE (id, station_id),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    CONSTRAINT auto_rule_published_chk CHECK ((status = 'draft') = (published_id IS NULL)),
    CONSTRAINT auto_rule_draft_chk CHECK (published_id IS NOT NULL OR (draft IS NOT NULL AND draft_base_id IS NULL)),
    CONSTRAINT auto_rule_disabled_chk CHECK (CASE WHEN status = 'disabled' THEN num_nulls(disabled_reason, disabled_by, disabled_at) = 0
                                                  ELSE num_nonnulls(disabled_reason, disabled_by, disabled_at) = 0 END)
);

-- 反向 SQL 删表但保留告警：再正迁时编号要接着 alarm 里用过的最大 ur_ 往后排，否则新规则会顶着旧告警的编号
SELECT setval('auto_rule_id_seq', m) FROM (SELECT max(substr(rule, 4)::bigint) AS m FROM alarm WHERE rule ~ '^ur_[0-9]{1,15}$') x
WHERE m >= (SELECT last_value FROM auto_rule_id_seq);

CREATE TABLE IF NOT EXISTS auto_rule_version (
    id           bigserial PRIMARY KEY,
    rule_id      bigint NOT NULL,
    station_id   bigint NOT NULL,
    seq          int    NOT NULL CHECK (seq >= 1),
    content      jsonb  NOT NULL CHECK (jsonb_typeof(content) = 'object' AND pg_column_size(content) <= 65536),   -- newco.rule/1（§3.2）
    sentence     text   NOT NULL CHECK (char_length(sentence) BETWEEN 1 AND 4000),   -- 一句人话，发布那一刻的设备名
    summary      text   NOT NULL DEFAULT '' CHECK (char_length(summary) <= 1000),    -- 和上一版比改了什么
    rollback_of  bigint,
    note         text   NOT NULL DEFAULT '' CHECK (char_length(note) <= 200),
    created_by   bigint REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rule_id, seq),
    UNIQUE (rule_id, id),
    FOREIGN KEY (rule_id, station_id) REFERENCES auto_rule (id, station_id),   -- 不级联：有版本的规则删不掉
    FOREIGN KEY (rule_id, rollback_of) REFERENCES auto_rule_version (rule_id, id)
);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'auto_rule_published_fk') THEN
        ALTER TABLE auto_rule ADD CONSTRAINT auto_rule_published_fk FOREIGN KEY (id, published_id) REFERENCES auto_rule_version (rule_id, id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'auto_rule_draft_base_fk') THEN
        ALTER TABLE auto_rule ADD CONSTRAINT auto_rule_draft_base_fk FOREIGN KEY (id, draft_base_id) REFERENCES auto_rule_version (rule_id, id);
    END IF;
END $$;

CREATE OR REPLACE FUNCTION auto_rule_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '规则版本发布后不可修改或删除' USING ERRCODE = 'check_violation';
END $$;
REVOKE ALL ON FUNCTION auto_rule_version_guard() FROM PUBLIC;
-- CREATE OR REPLACE（不先 DROP）：DROP 要 AccessExclusiveLock，会和正在判的规则线程死锁（它先读规则表、再写 alarm；
-- 本文件先锁 alarm）。死锁报 40P01，migrate.sh 不重试，部署就失败。下面的 auto_rule_lifecycle 同理
CREATE OR REPLACE TRIGGER auto_rule_version_guard BEFORE UPDATE OR DELETE ON auto_rule_version
    FOR EACH ROW EXECUTE FUNCTION auto_rule_version_guard();

-- 生命周期：发布过就退不回「从没发布过」（否则有版本的规则会显示成草稿）；转启用时停用信息一并清掉（newco_api 没有这三列的 UPDATE，
-- 所以它也没法绕过 auto_rule_disable() 直接把规则改成停用：那样告警不恢复、状态不清、没有运行记录）。
CREATE OR REPLACE FUNCTION auto_rule_lifecycle() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF OLD.published_id IS NOT NULL AND NEW.published_id IS NULL THEN
        RAISE EXCEPTION '发布过的规则不能改回没发布过' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status = 'enabled' THEN
        NEW.disabled_reason := NULL;
        NEW.disabled_by := NULL;
        NEW.disabled_at := NULL;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION auto_rule_lifecycle() FROM PUBLIC;
CREATE OR REPLACE TRIGGER auto_rule_lifecycle BEFORE UPDATE ON auto_rule FOR EACH ROW EXECUTE FUNCTION auto_rule_lifecycle();

-- 「有版本 = 发布过」：接口先插版本、再把规则指过去，中间那一刻是矛盾的，所以到事务末尾才查。
-- 约束触发器没有 OR REPLACE，已有就不再建（改函数体即可，不能 DROP，原因见上）
CREATE OR REPLACE FUNCTION auto_rule_version_used() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM auto_rule WHERE id = NEW.rule_id AND published_id IS NULL) THEN
        RAISE EXCEPTION '规则 % 有了版本却还是草稿：插入版本和发布要在同一个事务里', NEW.rule_id USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION auto_rule_version_used() FROM PUBLIC;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'auto_rule_version_used' AND tgrelid = 'auto_rule_version'::regclass) THEN
        CREATE CONSTRAINT TRIGGER auto_rule_version_used AFTER INSERT ON auto_rule_version
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION auto_rule_version_used();
    END IF;
END $$;

-- ---------- 持续计时：一条规则 × 一个对象（设备 code；整站为空串）一行 ----------
-- 时间列全部由调用方用库的 now() 写。相位或 unknown_since 变化时写，另每 60 秒写一次 last_eval_at（R5b）。
CREATE TABLE IF NOT EXISTS auto_rule_state (
    rule_id       bigint NOT NULL REFERENCES auto_rule(id),
    subject       text   NOT NULL,
    version_id    bigint NOT NULL,
    phase         text   NOT NULL CHECK (phase IN ('idle', 'pending', 'active', 'clearing')),
    cond_since    timestamptz,
    clear_since   timestamptz,
    unknown_since timestamptz,                                  -- 数据不可信、没在判（phase 保持原样，计时冻结）；判得出时为空
    last_eval_at  timestamptz NOT NULL,
    last_values   jsonb  NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(last_values) = 'object' AND pg_column_size(last_values) <= 4096),
    alarm_id      bigint REFERENCES alarm(id) ON DELETE SET NULL,
    PRIMARY KEY (rule_id, subject),
    FOREIGN KEY (rule_id, version_id) REFERENCES auto_rule_version (rule_id, id)
);

-- ---------- 运行记录：触发 / 恢复 / 不判 / 停用各一行，保留 180 天（清理在 R5b）----------
CREATE TABLE IF NOT EXISTS auto_rule_run (
    id          bigserial PRIMARY KEY,
    rule_id     bigint NOT NULL,
    version_id  bigint NOT NULL,
    station_id  bigint NOT NULL,
    subject     text   NOT NULL DEFAULT '',
    at          timestamptz NOT NULL DEFAULT now(),
    kind        text   NOT NULL CHECK (kind IN ('fired', 'cleared', 'skipped_unknown', 'suppressed', 'action_failed', 'disabled')),
    alarm_id    bigint REFERENCES alarm(id) ON DELETE SET NULL,
    detail      jsonb  NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(detail) = 'object' AND pg_column_size(detail) <= 8192),
    ledger      jsonb  CHECK (ledger IS NULL OR (jsonb_typeof(ledger) = 'object' AND pg_column_size(ledger) <= 4096)),   -- 「记一笔」（R9）
    FOREIGN KEY (rule_id, station_id) REFERENCES auto_rule (id, station_id),
    FOREIGN KEY (rule_id, version_id) REFERENCES auto_rule_version (rule_id, id)
);
-- 先看有没有，再建：CREATE INDEX IF NOT EXISTS 在索引已有时也会锁表，重跑时和「先写运行记录、再写 alarm」的规则线程死锁（同上）
DO $$ BEGIN
    IF to_regclass('auto_rule_run_rule_idx') IS NULL THEN
        CREATE INDEX auto_rule_run_rule_idx ON auto_rule_run (rule_id, at DESC);
    END IF;
    IF to_regclass('auto_rule_run_at_idx') IS NULL THEN
        CREATE INDEX auto_rule_run_at_idx ON auto_rule_run (at);   -- 180 天清理
    END IF;
    IF to_regclass('auto_rule_run_alarm_idx') IS NULL THEN
        CREATE INDEX auto_rule_run_alarm_idx ON auto_rule_run (alarm_id) WHERE alarm_id IS NOT NULL;
    END IF;
END $$;

-- ---------- 线程心跳：每个线程一行，每轮写一次 ----------
CREATE TABLE IF NOT EXISTS auto_heartbeat (
    thread   text PRIMARY KEY CHECK (thread IN ('rules', 'jobs')),
    at       timestamptz NOT NULL,
    version  text NOT NULL DEFAULT ''
);

-- ---------- 回放任务（R8）：结果保留 7 天 ----------
-- source = 'draft' 时 content 是提交那一刻的草稿快照；'version' 时 version_id 指向本规则的版本。删没发布过的草稿时任务一起删。
CREATE TABLE IF NOT EXISTS auto_job (
    id            bigserial PRIMARY KEY,
    kind          text   NOT NULL DEFAULT 'replay' CHECK (kind = 'replay'),
    rule_id       bigint NOT NULL,
    station_id    bigint NOT NULL,
    source        text   NOT NULL CHECK (source IN ('draft', 'version')),
    version_id    bigint,
    content       jsonb  CHECK (content IS NULL OR (jsonb_typeof(content) = 'object' AND pg_column_size(content) <= 65536)),
    t0            timestamptz NOT NULL,
    t1            timestamptz NOT NULL,
    status        text   NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    progress      int    NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    result        jsonb  CHECK (result IS NULL OR (jsonb_typeof(result) = 'object' AND pg_column_size(result) <= 262144)),
    error         text   CHECK (char_length(error) <= 300),
    requested_by  bigint REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz,
    lease_until   timestamptz,
    FOREIGN KEY (rule_id, station_id) REFERENCES auto_rule (id, station_id) ON DELETE CASCADE,
    FOREIGN KEY (rule_id, version_id) REFERENCES auto_rule_version (rule_id, id),
    CONSTRAINT auto_job_source_chk CHECK (CASE source WHEN 'draft' THEN content IS NOT NULL AND version_id IS NULL
                                                      ELSE content IS NULL AND version_id IS NOT NULL END),
    CONSTRAINT auto_job_range_chk CHECK (t1 > t0 AND t1 <= t0 + interval '30 days')
);
DO $$ BEGIN
    IF to_regclass('auto_job_due_idx') IS NULL THEN
        CREATE INDEX auto_job_due_idx ON auto_job (status, created_at);
    END IF;
    IF to_regclass('auto_job_rule_idx') IS NULL THEN
        CREATE INDEX auto_job_rule_idx ON auto_job (rule_id, created_at DESC);
    END IF;
END $$;

-- ---------- 日历 ----------
-- 工作日 = 周一到周五 − holiday + workday，再按项目例外日覆盖（off 当休息日、on 当工作日）。
-- 法定节假日 / 调休由平台维护，种子另行导入；本文件不带数据。
CREATE TABLE IF NOT EXISTS cn_calendar (
    day   date PRIMARY KEY,
    kind  text NOT NULL CHECK (kind IN ('holiday', 'workday')),
    note  text NOT NULL DEFAULT '' CHECK (char_length(note) <= 100)
);
CREATE TABLE IF NOT EXISTS auto_calendar_day (
    station_id  bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    day         date   NOT NULL,
    kind        text   NOT NULL CHECK (kind IN ('off', 'on')),
    note        text   NOT NULL DEFAULT '' CHECK (char_length(note) <= 100),
    created_by  bigint REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station_id, day)
);

-- ---------- 停用规则：一个事务里恢复它开着的告警、记运行记录、清计时状态、转停用 ----------
-- 为什么是函数：newco_api 写不了状态和运行记录，停用却要动它们。返回恢复了几条告警。
-- 先拿站级咨询锁（7202 = diag_task.ALARM_STATION_LOCK，规则线程判这个站时也拿它），再锁规则行：不会和正在判的一轮互相覆盖。
-- 规则行用 FOR NO KEY UPDATE：不挡外键检查要的 KEY SHARE。调用方不要在调用前自己锁规则行（顺序会反）。
-- 规则不在这个站 / 没在启用 → 报 55000，什么都不改。原因为空或过长、没有操作人由表上的 CHECK 拒。
-- 每条恢复的告警记一行 disabled（恢复通知据此跳过，§6.4）；一条开着的都没有时也记一行，历史里看得到停用。
CREATE OR REPLACE FUNCTION auto_rule_disable(p_station bigint, p_rule bigint, p_user bigint, p_reason text) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    v_version bigint;
    v_ended   int;
    v_now     timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock(7202, p_station::int);
    v_now := clock_timestamp();   -- 不用 now()：那是事务开始的时刻，等锁期间规则线程可能刚开了一条告警，恢复会早于触发
    SELECT published_id INTO v_version FROM auto_rule
    WHERE id = p_rule AND station_id = p_station AND status = 'enabled' FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'auto_rule_disable: 规则 % 不在这个项目或没有启用', p_rule USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    WITH ended AS (
        UPDATE alarm SET ended_at = v_now, updated_at = v_now
        WHERE station_id = p_station AND rule = 'ur_' || p_rule AND ended_at IS NULL RETURNING id, subject)
    INSERT INTO auto_rule_run (rule_id, version_id, station_id, subject, at, kind, alarm_id, detail)
    SELECT p_rule, v_version, p_station, subject, v_now, 'disabled', id, jsonb_build_object('reason', p_reason) FROM ended;
    GET DIAGNOSTICS v_ended = ROW_COUNT;
    IF v_ended = 0 THEN
        INSERT INTO auto_rule_run (rule_id, version_id, station_id, at, kind, detail)
        VALUES (p_rule, v_version, p_station, v_now, 'disabled', jsonb_build_object('reason', p_reason));
    END IF;
    DELETE FROM auto_rule_state WHERE rule_id = p_rule;
    UPDATE auto_rule SET status = 'disabled', disabled_reason = p_reason, disabled_by = p_user, disabled_at = v_now WHERE id = p_rule;
    RETURN v_ended;
END $$;
REVOKE ALL ON FUNCTION auto_rule_disable(bigint, bigint, bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auto_rule_disable(bigint, bigint, bigint, text) TO newco_api;

-- ---------- 授权 ----------
-- newco_api：改不了规则的归属（tenant_id / station_id / kind）；DELETE 只删得掉没有版本的规则（外键挡住）
GRANT SELECT, INSERT, DELETE ON auto_rule TO newco_api;
REVOKE UPDATE ON auto_rule FROM newco_api;   -- 先撤表级（连同各列）再按列授，重跑结果相同
GRANT UPDATE (name, status, published_id, draft, draft_rev, draft_base_id, draft_by, draft_at) ON auto_rule TO newco_api;   -- 没有 disabled_*
GRANT SELECT, INSERT ON auto_rule_version TO newco_api;
GRANT SELECT ON auto_rule_state, auto_rule_run, auto_heartbeat, cn_calendar TO newco_api;
GRANT SELECT, INSERT (rule_id, station_id, source, version_id, content, t0, t1, requested_by), UPDATE (status) ON auto_job TO newco_api;
GRANT SELECT, INSERT, UPDATE (kind, note), DELETE ON auto_calendar_day TO newco_api;
GRANT USAGE ON SEQUENCE auto_rule_id_seq, auto_rule_version_id_seq, auto_job_id_seq TO newco_api;
-- newco_auto：规则、版本、日历只读；状态、运行记录、心跳、任务结果归它写
GRANT SELECT ON auto_rule, auto_rule_version, cn_calendar, auto_calendar_day TO newco_auto;
GRANT SELECT, INSERT, UPDATE, DELETE ON auto_rule_state TO newco_auto;
GRANT SELECT, INSERT, DELETE ON auto_rule_run TO newco_auto;   -- DELETE：180 天清理
GRANT SELECT, INSERT, UPDATE ON auto_heartbeat TO newco_auto;
GRANT SELECT, UPDATE (status, progress, result, error, started_at, finished_at, lease_until), DELETE ON auto_job TO newco_auto;
GRANT USAGE ON SEQUENCE auto_rule_run_id_seq TO newco_auto;
COMMIT;
