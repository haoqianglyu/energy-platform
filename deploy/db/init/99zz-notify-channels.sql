-- 自动化 A 期 N1：群机器人通知的库表（docs/platform-plan/自动化A期-提醒类.md §6.1）。可重复执行；整文件一个事务。
-- 渠道 notify_channel、订阅 notify_subscription、发送记录 notify_delivery；api 唯一的写投递入口 notify_request_test()；
-- 库账号 newco_auto（automation 服务用，N3 起）；99ze 留下的积压 pending 一次标掉；收回 99ze 给 newco_api 的
-- notify_task / notification 写权限；严重级升级间隔仍是种子值时改成 30 / 120 分钟。
-- 本段不发任何消息：发送循环在 N3（开关 ALARM_NOTIFY，默认关）。表、函数、角色在 N3 / N4 之前都没有代码用。
--
-- 级联重跑：99ze 每次被 migrate.sh 重跑都会重新 GRANT newco_api 写 notify_task / notification；本文件排在它后面，
-- 一定跟着重跑，REVOKE 再执行一遍，最终仍是收回状态（tests/test_notify_channels_db.py 用真 migrate.sh 钉住）。
-- 反向 SQL：deploy/db/rollback/99zz-notify-channels.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 拿不到锁就 55P03，migrate.sh 会重试；新表的外键要锁 alarm / users / station / agent / tenant
-- 第一把锁是 alarm（理由同 99ze 开头）：本文件要改 notify_task（积压）、alarm_level（最后），写它们的事务都先持有 alarm 的写锁；
-- 先锁 alarm，评估 / 接口的告警写入都等在 alarm 上，不会和本迁移互等。只挡写不挡读，整个文件毫秒级。
LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;

-- ---------- 库账号 newco_auto：automation 服务用（同 99w 的 newco_configd）----------
-- 只建成 NOLOGIN、不带密码（合进 main 也安全）；N3 上线 automation 服务前由运维设密码（§9 profile 的打开前提）。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_auto') THEN
        CREATE ROLE newco_auto NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO newco_auto;

-- ---------- notify_channel：一个群机器人 ----------
-- 地址和钉钉加签密钥只存密文（N2 的 seal：api 只有公钥，私钥只在 automation）；url_tail 是末 4 位，给界面显示；
-- url_hash 是规范化地址的加盐 HMAC-SHA256（不可逆），限频和「这个机器人已登记为渠道 X」按它算，所以只建普通索引。
-- 「一键作废」= 停用 + 三列一起清空（num_nulls 检查）。启用要先测通（verified_at）且有地址。
CREATE TABLE IF NOT EXISTS notify_channel (
    id               bigserial PRIMARY KEY,
    name             text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
    kind             text NOT NULL CHECK (kind IN ('wecom', 'dingtalk')),
    owner_kind       text NOT NULL CHECK (owner_kind IN ('platform', 'agent', 'station')),
    agent_id         bigint REFERENCES agent(id),
    tenant_id        text REFERENCES tenant(id),
    station_id       bigint REFERENCES station(id),
    url_enc          bytea,
    url_tail         text CHECK (char_length(url_tail) BETWEEN 1 AND 4),
    url_hash         bytea,
    secret_enc       bytea,
    mention_mobiles  text[] NOT NULL DEFAULT '{}'   -- 严重级 @ 的值班手机号：≤ 5 个，每个 11 位（拼串后按长度核对，挡住空串 / NULL / 元素里带逗号）
                     CHECK (cardinality(mention_mobiles) <= 5 AND (cardinality(mention_mobiles) = 0 OR
                            (array_to_string(mention_mobiles, ',', '*') ~ '^1[0-9]{10}(,1[0-9]{10})*$'
                             AND char_length(array_to_string(mention_mobiles, ',', '*')) = 12 * cardinality(mention_mobiles) - 1))),
    is_fallback      boolean NOT NULL DEFAULT false,
    enabled          boolean NOT NULL DEFAULT false,
    verified_at      timestamptz,                      -- 最近一次发送测试成功（只有 automation 能写）；换地址 / 密钥时触发器清空
    fail_streak      integer NOT NULL DEFAULT 0 CHECK (fail_streak >= 0),   -- 连续失败次数（限频不算），5 次自动停用（N3）
    disabled_reason  text CHECK (char_length(disabled_reason) <= 200),
    rev              integer NOT NULL DEFAULT 1,
    created_by       bigint REFERENCES users(id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_by       bigint REFERENCES users(id),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT notify_channel_url_chk CHECK (num_nulls(url_enc, url_tail, url_hash) IN (0, 3)),
    CONSTRAINT notify_channel_enable_chk CHECK (NOT enabled OR (verified_at IS NOT NULL AND url_enc IS NOT NULL)),
    CONSTRAINT notify_channel_dingtalk_chk CHECK (kind <> 'dingtalk' OR url_enc IS NULL OR secret_enc IS NOT NULL),   -- 钉钉强制加签
    CONSTRAINT notify_channel_owner_chk CHECK (CASE owner_kind
        WHEN 'platform' THEN num_nonnulls(agent_id, tenant_id, station_id) = 0
        WHEN 'agent'    THEN agent_id IS NOT NULL AND num_nonnulls(tenant_id, station_id) = 0
        ELSE agent_id IS NULL AND tenant_id IS NOT NULL AND station_id IS NOT NULL END),
    CONSTRAINT notify_channel_fallback_chk CHECK (NOT is_fallback OR owner_kind = 'platform')
);
CREATE UNIQUE INDEX IF NOT EXISTS notify_channel_fallback_uniq ON notify_channel (is_fallback) WHERE is_fallback;   -- 兜底群只有一个
CREATE INDEX IF NOT EXISTS notify_channel_url_hash_idx ON notify_channel (url_hash) WHERE url_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS notify_channel_agent_idx ON notify_channel (agent_id) WHERE agent_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS notify_channel_station_idx ON notify_channel (station_id) WHERE station_id IS NOT NULL;
-- 换了机器人地址或加签密钥 → 测通作废、转停用（§11.2 N4「改地址后 verified_at 清空并转停用」落在库里；api 也没有 verified_at 的写权限，
-- 「未测通不能启用」不只靠接口）。地址密文、哈希、密钥密文任何一个变了都算换：库核对不了密文和哈希是否对得上，
-- 所以只改密文也要重测。密文每次加密都不同，同一地址重新加密也要重测——N4 在地址没换时不要重写 url_enc / secret_enc。
CREATE OR REPLACE FUNCTION notify_channel_reverify() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF NEW.url_enc IS DISTINCT FROM OLD.url_enc OR NEW.url_hash IS DISTINCT FROM OLD.url_hash
       OR NEW.secret_enc IS DISTINCT FROM OLD.secret_enc THEN
        NEW.verified_at := NULL;
        NEW.enabled := false;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION notify_channel_reverify() FROM PUBLIC;
DROP TRIGGER IF EXISTS notify_channel_reverify ON notify_channel;
CREATE TRIGGER notify_channel_reverify BEFORE UPDATE ON notify_channel FOR EACH ROW EXECUTE FUNCTION notify_channel_reverify();

-- ---------- notify_subscription：渠道 × 站范围 × 级别门槛 × 静默时段 ----------
-- 严重永远包含：门槛只能是 warning（缺省）或 critical；一般级只进 08:00 汇总（digest_info 可关）。静默时段按北京时间。
CREATE TABLE IF NOT EXISTS notify_subscription (
    id                 bigserial PRIMARY KEY,
    channel_id         bigint NOT NULL REFERENCES notify_channel(id) ON DELETE CASCADE,
    scope              text NOT NULL DEFAULT 'all' CHECK (scope IN ('all', 'stations')),
    station_ids        bigint[] NOT NULL DEFAULT '{}',
    min_severity       text NOT NULL DEFAULT 'warning' CHECK (min_severity IN ('warning', 'critical')),
    digest_info        boolean NOT NULL DEFAULT true,
    quiet_start        time NOT NULL DEFAULT '22:00',
    quiet_end          time NOT NULL DEFAULT '07:00',
    include_simulated  boolean NOT NULL DEFAULT false,   -- 模拟站的告警缺省不发
    enabled            boolean NOT NULL DEFAULT true,
    created_by         bigint REFERENCES users(id),
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_by         bigint REFERENCES users(id),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT notify_subscription_scope_chk CHECK ((scope = 'stations') = (cardinality(station_ids) > 0))
);
CREATE INDEX IF NOT EXISTS notify_subscription_channel_idx ON notify_subscription (channel_id);

-- ---------- notify_delivery：一个任务发到一个渠道 = 一行（另有批量 / 汇总 / 测试 / 系统消息） ----------
-- task_id 不建外键（同 99ze 的 station_id）：告警被删时随 alarm_id 级联；不让 notify_task 的删建（99ze 的测试 / 停用）牵连本表。
-- url_hash 冗余自渠道（限频按机器人算，渠道换地址后旧记录仍按旧机器人算）。body 是发出去的正文（测试消息由发送端生成）。
-- 保留 90 天（清理在 N3 的发送服务里，newco_auto 有 DELETE）。
CREATE TABLE IF NOT EXISTS notify_delivery (
    id            bigserial PRIMARY KEY,
    task_id       bigint,
    alarm_id      bigint REFERENCES alarm(id) ON DELETE CASCADE,
    channel_id    bigint NOT NULL REFERENCES notify_channel(id),
    url_hash      bytea NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('alarm', 'recovered', 'escalate', 'batch', 'digest', 'test', 'system')),
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'held', 'sending', 'sent', 'failed', 'merged', 'skipped')),
    reason        text,                                   -- 跳过 / 合并 / 失败的原因编码
    due_at        timestamptz NOT NULL DEFAULT now(),
    attempts      integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    http_status   integer,
    errcode       integer,
    error         text CHECK (char_length(error) <= 300),   -- 脱敏后
    merged_into   bigint REFERENCES notify_delivery(id) ON DELETE SET NULL,
    body          text,
    lease_until   timestamptz,
    requested_by  bigint REFERENCES users(id),             -- 发送测试的操作人
    created_at    timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz,
    -- 恢复通知由 N6 扫描产生（§6.4），不一定有任务：只要求挂在告警上
    CONSTRAINT notify_delivery_alarm_chk CHECK (kind NOT IN ('alarm', 'escalate') OR (task_id IS NOT NULL AND alarm_id IS NOT NULL)),
    CONSTRAINT notify_delivery_recovered_chk CHECK (kind <> 'recovered' OR alarm_id IS NOT NULL),
    CONSTRAINT notify_delivery_test_chk CHECK (kind <> 'test' OR (task_id IS NULL AND alarm_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS notify_delivery_task_channel_uniq ON notify_delivery (task_id, channel_id);   -- 展开投递的幂等键
CREATE INDEX IF NOT EXISTS notify_delivery_due_idx ON notify_delivery (status, due_at);
CREATE INDEX IF NOT EXISTS notify_delivery_rate_idx ON notify_delivery (url_hash, sent_at DESC);
CREATE INDEX IF NOT EXISTS notify_delivery_alarm_idx ON notify_delivery (alarm_id);

-- ---------- 发送测试：api 写投递的唯一入口 ----------
-- newco_api 对 notify_delivery 只有 SELECT；要发测试只能调本函数：只插 kind = 'test'、body 为空的一行（正文由发送端按
-- §6.5 自己生成，api 塞不进任何内容），地址哈希取自渠道。渠道不存在或已作废（没有地址）时报错。限频在接口里（N4）。
CREATE OR REPLACE FUNCTION notify_request_test(p_channel_id bigint, p_user_id bigint) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    h bytea;
    new_id bigint;
BEGIN
    SELECT url_hash INTO h FROM notify_channel WHERE id = p_channel_id;
    IF h IS NULL THEN
        RAISE EXCEPTION 'notify_request_test: 渠道 % 不存在或没有地址', p_channel_id USING ERRCODE = 'no_data_found';
    END IF;
    INSERT INTO notify_delivery (channel_id, url_hash, kind, requested_by)
    VALUES (p_channel_id, h, 'test', p_user_id) RETURNING id INTO new_id;
    RETURN new_id;
END $$;
REVOKE ALL ON FUNCTION notify_request_test(bigint, bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION notify_request_test(bigint, bigint) TO newco_api;

-- ---------- 授权（DELETE 只给订阅（api）和发送记录的 90 天清理（automation））----------
-- api（N4 渠道 / 订阅接口）：渠道增改（按列：写不了 verified_at，测通只能由发送端记）、订阅增删改；发送记录只读
GRANT SELECT ON notify_channel TO newco_api;
GRANT INSERT (name, kind, owner_kind, agent_id, tenant_id, station_id, url_enc, url_tail, url_hash, secret_enc, mention_mobiles,
              is_fallback, created_by, updated_by) ON notify_channel TO newco_api;
GRANT UPDATE (name, url_enc, url_tail, url_hash, secret_enc, mention_mobiles, is_fallback, enabled, fail_streak, disabled_reason,
              rev, updated_by, updated_at) ON notify_channel TO newco_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON notify_subscription TO newco_api;
GRANT SELECT ON notify_delivery TO newco_api;
GRANT USAGE ON SEQUENCE notify_channel_id_seq, notify_subscription_id_seq TO newco_api;
-- automation（N3 发送循环、N6 升级提醒）：领任务、展开投递、记结果、写时间线（notified）和审计（自动停用）；
-- 渠道只能改测通 / 停用相关的列，改不了地址
GRANT SELECT, INSERT, UPDATE ON notify_task, notify_delivery TO newco_auto;
GRANT DELETE ON notify_delivery TO newco_auto;   -- 保留 90 天的清理
GRANT USAGE ON SEQUENCE notify_task_id_seq, notify_delivery_id_seq TO newco_auto;
GRANT SELECT ON notify_channel, notify_subscription TO newco_auto;
GRANT UPDATE (enabled, verified_at, fail_streak, disabled_reason, rev, updated_at) ON notify_channel TO newco_auto;
GRANT SELECT ON alarm, alarm_level, station, device TO newco_auto;
GRANT SELECT, INSERT ON alarm_event TO newco_auto;
GRANT INSERT, SELECT (id) ON audit_log TO newco_auto;   -- newco/audit.py 的 INSERT … RETURNING id 要读 id
GRANT USAGE ON SEQUENCE alarm_event_id_seq, audit_log_id_seq TO newco_auto;

-- ---------- 收回 99ze 给 newco_api 的写权限（保留 SELECT）----------
-- 全仓库没有代码写 notify_task / notification（入队走 SECURITY DEFINER 触发器），PR 里复跑 grep 贴了结果。
-- 发送改由 newco_auto 做；api 只能经 notify_request_test 这一个口子写投递。notification（站内收件箱）不再使用。
REVOKE INSERT, UPDATE ON notify_task, notification FROM newco_api;
REVOKE USAGE ON SEQUENCE notify_task_id_seq, notification_id_seq FROM newco_api;

-- ---------- 积压标掉 ----------
-- 99ze 上线后任务只进不出：截止时刻前入队、仍是 pending 的一次标成 skipped / backlog（没有消费者，回退也不恢复）。
-- 截止时刻写死为 2026-12-12 07:00 UTC（北京时间 15:00，本 PR 开工之后；写死时刻是 99zc 的先例）：之后入队的不受影响，
-- 由 N3 的发送循环处理（开关关时标 skipped / disabled）。重跑时只会碰到截止前仍 pending 的行，第一次跑完就没有了。
UPDATE notify_task SET status = 'skipped', reason = 'backlog', done_at = now()
WHERE status = 'pending' AND created_at < '2026-12-12 07:00:00+00'::timestamptz;

-- ---------- 严重级升级间隔（放在文件最后，理由同 99ze：alarm_level 的行锁只持有到紧接着的 COMMIT）----------
-- 种子 {10,30}（99zb）改成 §6.3 的 30 分钟 / 2 小时。只在仍是种子值、且没人通过接口改过（updated_by 为空）时改；
-- 不是种子值就不改，并在迁移输出里提示（部署时看到要报告）。重跑时值已是 {30,120}，不再改。
-- 真改了才在 notify_escalate_99zz 记一行原值：反向 SQL 只按这张表恢复，迁移前本来就是 {30,120} 的不会被改成 {10,30}。
-- 这张表只有 postgres 能读写（没有给任何业务账号授权），反向 SQL 用完就删。
CREATE TABLE IF NOT EXISTS notify_escalate_99zz (
    severity   text PRIMARY KEY,
    old_value  integer[] NOT NULL,
    new_value  integer[] NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);
DO $$
DECLARE
    cur integer[];
BEGIN
    WITH ch AS (
        UPDATE alarm_level SET escalate_min = '{30,120}', updated_at = now()
        WHERE severity = 'critical' AND escalate_min = '{10,30}' AND updated_by IS NULL
        RETURNING severity)
    INSERT INTO notify_escalate_99zz (severity, old_value, new_value)
    SELECT severity, '{10,30}', '{30,120}' FROM ch
    ON CONFLICT (severity) DO NOTHING;
    SELECT escalate_min INTO cur FROM alarm_level WHERE severity = 'critical';
    IF cur IS DISTINCT FROM '{30,120}'::integer[] THEN
        RAISE NOTICE '99zz: alarm_level 严重级 escalate_min = %（不是种子值，未改）', cur;
    END IF;
END $$;

COMMIT;
