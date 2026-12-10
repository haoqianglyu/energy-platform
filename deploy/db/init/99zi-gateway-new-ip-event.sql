-- gateway_new_ip（网关来源 IP 变化）改为一次性事件（产品决策）：开出即 ended_at = started_at，不再「进行中」挂到下次换 IP。
-- gateway_hw_serial_dup 仍是状态类（撞号消失才恢复），不变。可重复执行；整文件一个事务。
--
-- 做三件事：
--   ① 现存 ended_at IS NULL 的 gateway_new_ip 补 ended_at = started_at，id 记进 alarm_event_fix_99zi（回滚用）；
--      过去已结束的旧记录不改，不删任何记录。
--   ② _raise_gateway_alarm：gateway_new_ip 插入时就带 ended_at = now()（= started_at），不走 ON CONFLICT
--      （冲突目标是 WHERE ended_at IS NULL 的部分唯一索引，已结束的行不在里面）；每网关每天最多一条仍由
--      record_gateway_ip 的 gateway.last_ip_alert_on（FOR UPDATE 锁网关行）保证。
--   ③ record_gateway_ip：去掉「结束上一条 gateway_new_ip」那句（不会再有未结束的）。其余逐字同 99y。
--
-- 通知：① 绕开 99zc 的 alarm_lifecycle_bu / alarm_event_au（本事务内 DISABLE TRIGGER，提交前恢复），所以补值
--   不写 recovered 时间线 → 99ze 的 notify_enqueue 不入队，不论哪个级别开了 notify_recovery；也不按级别 auto_close。
--   ② 新开的事件只有 AFTER INSERT 的 triggered（照旧按级别发「触发」通知，和改之前一样），不写 recovered：
--   一次性事件没有「恢复」，也不该发恢复通知。auto_close 只在 BEFORE UPDATE OF ended_at 里，插入不走；
--   事件的处置 = 确认 / 人工关闭（已结束，可直接关）；未确认的不参与自动归档（newco/alarm_lifecycle.py），确认后照常归档。
--
-- 锁：先锁 alarm（SHARE ROW EXCLUSIVE，同 99ze 的顺序，只挡写不挡读），再改 alarm 上的触发器开关（同级锁）。
--   alarm 表很小、补值是个位数行，整个文件毫秒级；拿不到锁 5 秒放弃（55P03），migrate.sh 会重试。
-- 级联重跑：99y 及之前的文件重跑会把两个函数改回旧版，本文件排在其后也会被 migrate.sh 按序重跑，再改回来；
--   重跑时 ① 只动仍未结束的行（新函数下不会有），已登记的 id 不覆盖。
--
-- 回滚（先回退代码，再在库里执行；不发任何通知、不写时间线）：
--   BEGIN;
--   SET LOCAL lock_timeout = '5s';
--   LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;
--   ALTER TABLE alarm DISABLE TRIGGER alarm_lifecycle_bu;   -- 否则重开会 repeat_count + 1、写 reopened、入队「重开」通知
--   ALTER TABLE alarm DISABLE TRIGGER alarm_event_au;
--   UPDATE alarm a SET ended_at = f.old_ended_at FROM alarm_event_fix_99zi f
--    WHERE a.id = f.alarm_id AND a.ended_at = f.new_ended_at AND a.closed_at IS NULL;   -- 已被关闭的不能改回（alarm_closed_ended_chk）
--   ALTER TABLE alarm ENABLE TRIGGER alarm_lifecycle_bu;
--   ALTER TABLE alarm ENABLE TRIGGER alarm_event_au;
--   COMMIT;
--   然后 psql < deploy/db/init/99y-gateway-first-seen.sql 恢复旧函数（幂等）。迁移后新开的事件保持已结束，不回滚。
--   最后清掉迁移台账，否则以后再部署同一份 99zi 时 migrate.sh 按 sha256 判「已执行」直接跳过（库里还是旧函数）：
--   DELETE FROM schema_migrations WHERE filename = '99zi-gateway-new-ip-event.sql';
--   同一网关若补值后又开了新事件，回滚只改回补值那条（新事件已结束，不占部分唯一索引）。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;

-- 补值登记：只增不改；不建外键（alarm 被 purge 后登记仍在，回滚 UPDATE 自然跳过）
CREATE TABLE IF NOT EXISTS alarm_event_fix_99zi (
    alarm_id     bigint PRIMARY KEY,
    old_ended_at timestamptz,                         -- 补值前的值（都是 NULL）
    new_ended_at timestamptz NOT NULL,                -- 补成的值 = started_at
    fixed_at     timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON alarm_event_fix_99zi FROM PUBLIC;

-- ① 补值（绕开生命周期 / 时间线触发器，见文件头）
ALTER TABLE alarm DISABLE TRIGGER alarm_lifecycle_bu;
ALTER TABLE alarm DISABLE TRIGGER alarm_event_au;
WITH fixed AS (
    UPDATE alarm SET ended_at = started_at   -- updated_at 不动（口径 = 最近一次评估）
    WHERE rule = 'gateway_new_ip' AND ended_at IS NULL
    RETURNING id, started_at
)
INSERT INTO alarm_event_fix_99zi (alarm_id, old_ended_at, new_ended_at)
SELECT id, NULL, started_at FROM fixed
ON CONFLICT (alarm_id) DO NOTHING;
ALTER TABLE alarm ENABLE TRIGGER alarm_lifecycle_bu;
ALTER TABLE alarm ENABLE TRIGGER alarm_event_au;

-- ② 平台告警：gateway_new_ip 是一次性事件，插入即结束；gateway_hw_serial_dup 照旧（未结束的冲突更新说明）
CREATE OR REPLACE FUNCTION _raise_gateway_alarm(p_gateway_id text, p_rule text, p_title text, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    IF p_rule NOT IN ('gateway_new_ip', 'gateway_hw_serial_dup') THEN
        RAISE EXCEPTION '不支持的规则 %', p_rule USING ERRCODE = 'check_violation';
    END IF;
    SELECT tenant_id, station_id INTO r FROM gateway WHERE id = p_gateway_id;
    IF NOT FOUND THEN RETURN; END IF;
    IF p_rule = 'gateway_new_ip' THEN   -- 事件：同一事务里 now() 不变，ended_at = started_at
        INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, ended_at, module)
        VALUES (r.tenant_id, r.station_id, p_rule, p_gateway_id, 'warning', p_title, left(coalesce(p_descr, ''), 500), now(), now(), 'platform');
        RETURN;
    END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, p_rule, p_gateway_id, 'warning', p_title, left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;
REVOKE ALL ON FUNCTION _raise_gateway_alarm(text, text, text, text) FROM PUBLIC;

-- ③ 同 99y，只去掉结束上一条 gateway_new_ip 的 UPDATE
CREATE OR REPLACE FUNCTION record_gateway_ip(p_gateway_id text, p_ip inet, p_at timestamptz) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE g record; known boolean; today date := (now() AT TIME ZONE 'Asia/Shanghai')::date;
BEGIN
    SELECT first_seen_at, last_ip, last_ip_at, last_ip_alert_on INTO g FROM gateway WHERE id = p_gateway_id FOR UPDATE;
    IF NOT FOUND THEN RETURN 'unknown'; END IF;
    known := EXISTS (SELECT 1 FROM gateway_seen_ip WHERE gateway_id = p_gateway_id AND ip = p_ip);
    INSERT INTO gateway_seen_ip (gateway_id, ip, first_at, last_at) VALUES (p_gateway_id, p_ip, p_at, p_at)
    ON CONFLICT (gateway_id, ip) DO UPDATE SET first_at = least(gateway_seen_ip.first_at, EXCLUDED.first_at),
                                               last_at = greatest(gateway_seen_ip.last_at, EXCLUDED.last_at);
    IF g.first_seen_at IS NULL OR p_at < g.first_seen_at THEN
        UPDATE gateway SET first_seen_at = p_at, first_seen_ip = p_ip WHERE id = p_gateway_id;
    END IF;
    IF g.last_ip_at IS NULL OR p_at >= g.last_ip_at THEN
        UPDATE gateway SET last_ip = p_ip, last_ip_at = p_at WHERE id = p_gateway_id;
    END IF;
    IF g.first_seen_at IS NULL THEN RETURN 'first'; END IF;
    IF known OR p_ip = g.last_ip THEN RETURN 'seen'; END IF;
    -- 内网地址（compose 里的模拟网关、容器重启换 IP）只记不告警
    IF p_ip <<= ANY ('{10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,::1/128,fc00::/7}'::inet[]) THEN RETURN 'seen'; END IF;
    IF g.last_ip_alert_on IS NOT DISTINCT FROM today THEN RETURN 'new_ip_quiet'; END IF;
    UPDATE gateway SET last_ip_alert_on = today WHERE id = p_gateway_id;
    PERFORM _raise_gateway_alarm(p_gateway_id, 'gateway_new_ip', '网关来源 IP 变化',
        format('网关 %s 从没见过的 IP %s 连上平台（上次 %s）。4G 动态 IP 属正常；非预期请核查是否被盗用账号。', p_gateway_id, host(p_ip), coalesce(host(g.last_ip), '-')));
    RETURN 'new_ip';
END $$;
REVOKE ALL ON FUNCTION record_gateway_ip(text, inet, timestamptz) FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_configd') THEN
        GRANT EXECUTE ON FUNCTION record_gateway_ip(text, inet, timestamptz) TO newco_configd;
    END IF;
END $$;
COMMIT;
