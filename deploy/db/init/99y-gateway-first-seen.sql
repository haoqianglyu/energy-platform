-- 网关交付加固：首次上线时间 / 来源 IP、最近 IP；新 IP 告警（每网关每天最多一条）；hw_serial 撞号告警。
-- 幂等：IF NOT EXISTS / CREATE OR REPLACE；整段一个事务，拿不到锁 5 秒就放弃（线上 gateway 表很小，正常瞬间完成）。
-- IP 来源：mosquitto 的 connection_messages 日志（共享卷 mqttlog），configd 只读 tail 解析后调 record_gateway_ip（暂定，按 Fable）。
BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE gateway ADD COLUMN IF NOT EXISTS first_seen_at timestamptz;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS first_seen_ip inet;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS last_ip inet;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS last_ip_at timestamptz;
ALTER TABLE gateway ADD COLUMN IF NOT EXISTS last_ip_alert_on date;   -- 新 IP 告警去重：每网关每天（Asia/Shanghai）最多一条

-- 见过的来源 IP（判「没见过的 IP」）；只追加 / 更新 last_at，量很小
CREATE TABLE IF NOT EXISTS gateway_seen_ip (
    gateway_id text NOT NULL REFERENCES gateway(id) ON DELETE CASCADE,
    ip         inet NOT NULL,
    first_at   timestamptz NOT NULL,
    last_at    timestamptz NOT NULL,
    PRIMARY KEY (gateway_id, ip)
);

-- 平台告警（module=platform），只开这两类；configd 不拿 alarm / gateway 写权限，只能调下面的函数
CREATE OR REPLACE FUNCTION _raise_gateway_alarm(p_gateway_id text, p_rule text, p_title text, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    IF p_rule NOT IN ('gateway_new_ip', 'gateway_hw_serial_dup') THEN
        RAISE EXCEPTION '不支持的规则 %', p_rule USING ERRCODE = 'check_violation';
    END IF;
    SELECT tenant_id, station_id INTO r FROM gateway WHERE id = p_gateway_id;
    IF NOT FOUND THEN RETURN; END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, p_rule, p_gateway_id, 'warning', p_title, left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;
REVOKE ALL ON FUNCTION _raise_gateway_alarm(text, text, text, text) FROM PUBLIC;

-- 记一次连上 broker：p_at = mosquitto 日志时间（重放旧日志也幂等：首次只填一次，最近 IP 只往后走）。
-- 返回 'first' / 'new_ip'（已开告警）/ 'new_ip_quiet'（今天已告过警）/ 'seen' / 'unknown'（不是登记的网关）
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
    UPDATE alarm SET ended_at = now(), updated_at = now() WHERE rule = 'gateway_new_ip' AND subject = p_gateway_id AND ended_at IS NULL;
    PERFORM _raise_gateway_alarm(p_gateway_id, 'gateway_new_ip', '网关来源 IP 变化',
        format('网关 %s 从没见过的 IP %s 连上平台（上次 %s）。4G 动态 IP 属正常；非预期请核查是否被盗用账号。', p_gateway_id, host(p_ip), coalesce(host(g.last_ip), '-')));
    RETURN 'new_ip';
END $$;

-- hw_serial 撞号：两台在线网关报了同一个序列号（多半是克隆镜像）。返回撞号的另一台（没有 = NULL）；没撞号时结束旧告警
CREATE OR REPLACE FUNCTION check_gateway_hw_serial(p_gateway_id text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE hw text; other text;
BEGIN
    -- 先收拾全局：已不再撞号（对方离线 / 换了序列号 / 自己离线）的旧告警一律结束
    UPDATE alarm a SET ended_at = now(), updated_at = now()
    WHERE a.rule = 'gateway_hw_serial_dup' AND a.ended_at IS NULL AND NOT EXISTS (
        SELECT 1 FROM gateway_config_state s1 JOIN gateway_config_state s2
          ON s2.hw_serial = s1.hw_serial AND s2.gateway_id <> s1.gateway_id AND s2.online
        WHERE s1.gateway_id = a.subject AND s1.online AND s1.hw_serial <> 'unknown');
    SELECT hw_serial INTO hw FROM gateway_config_state WHERE gateway_id = p_gateway_id AND online;
    IF hw IS NOT NULL AND hw <> 'unknown' THEN
        SELECT string_agg(gateway_id, ', ' ORDER BY gateway_id) INTO other FROM gateway_config_state
        WHERE online AND hw_serial = hw AND gateway_id <> p_gateway_id;
    END IF;
    IF other IS NULL THEN
        UPDATE alarm SET ended_at = now(), updated_at = now() WHERE rule = 'gateway_hw_serial_dup' AND subject = p_gateway_id AND ended_at IS NULL;
        RETURN NULL;
    END IF;
    PERFORM _raise_gateway_alarm(p_gateway_id, 'gateway_hw_serial_dup', '网关硬件序列号重复',
        format('网关 %s 与 %s 上报了相同的 hw_serial %s（多半是克隆镜像没清 machine-id）。请按 deploy/gateway/IMAGE.md 重新生成。', p_gateway_id, other, hw));
    RETURN other;
END $$;
REVOKE ALL ON FUNCTION record_gateway_ip(text, inet, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION check_gateway_hw_serial(text) FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_configd') THEN
        GRANT EXECUTE ON FUNCTION record_gateway_ip(text, inet, timestamptz), check_gateway_hw_serial(text) TO newco_configd;
    END IF;
END $$;
COMMIT;
