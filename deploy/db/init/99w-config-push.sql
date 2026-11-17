-- 配置下发（设备与告警管理计划 §4，二期第 11 段）：下发任务 / 网关运行状态 / configd 心跳 / 平台告警函数 + 库账号 newco_configd。
-- 可重复执行、整文件一个事务、lock_timeout。已有数据卷用 scripts/migrate.sh 补跑。
-- newco_configd 在这里只建成 NOLOGIN（不带密码，合进 main 也安全）；上线时（关口 G）由运维 ALTER ROLE ... LOGIN PASSWORD。
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_configd') THEN
        CREATE ROLE newco_configd NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO newco_configd;

-- 下发任务：一个配置版本最多一个任务（重推 = 复制内容出新版本，暂定，按 Fable）
CREATE TABLE IF NOT EXISTS gateway_config_push (
    id             bigserial PRIMARY KEY,
    gateway_id     text NOT NULL REFERENCES gateway(id),
    config_id      bigint NOT NULL UNIQUE REFERENCES gateway_config(id),
    seq            int NOT NULL CHECK (seq >= 1),
    kind           text NOT NULL DEFAULT 'push' CHECK (kind IN ('push', 'rollback')),
    status         text NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued', 'sent', 'waiting', 'received', 'applied', 'failed', 'timeout', 'superseded')),
    initiator      bigint REFERENCES users(id),
    initiator_role text NOT NULL CHECK (initiator_role IN ('platform', 'agent')),
    message        text,                                   -- 发出去的签名信封原文（公开内容，重发同字节）；不含私钥
    attempts       int NOT NULL DEFAULT 0,
    next_retry_at  timestamptz,
    reason         text NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
    created_at     timestamptz NOT NULL DEFAULT now(),
    sent_at        timestamptz,
    received_at    timestamptz,
    ack_applied_at timestamptz,
    finished_at    timestamptz,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
-- 每个网关最多一个进行中任务；新任务在同一事务里把旧任务置 superseded
CREATE UNIQUE INDEX IF NOT EXISTS gateway_config_push_active_key ON gateway_config_push (gateway_id)
    WHERE status IN ('queued', 'sent', 'waiting', 'received');
CREATE INDEX IF NOT EXISTS gateway_config_push_gw_idx ON gateway_config_push (gateway_id, id DESC);
ALTER TABLE gateway_config_push ADD COLUMN IF NOT EXISTS clear_pending boolean NOT NULL DEFAULT false;   -- 待清保留消息（收到 PUBACK 才清）
ALTER TABLE gateway_config_push ADD COLUMN IF NOT EXISTS issued_at timestamptz;   -- 信封落库时刻 = 发布时间下界（数据确认以它为界）
ALTER TABLE gateway_config_push ADD COLUMN IF NOT EXISTS resumes int NOT NULL DEFAULT 0;   -- sent ⇄ waiting 次数（抖动上限）
CREATE INDEX IF NOT EXISTS gateway_config_push_clear_idx ON gateway_config_push (id) WHERE clear_pending;
CREATE INDEX IF NOT EXISTS gateway_config_push_queued_idx ON gateway_config_push (id) WHERE status = 'queued';

-- 网关运行状态（configd 从 status 保留消息解析；api 只读）。caps 不在这里，判定用 gateway.caps（暂定，按 Fable）
CREATE TABLE IF NOT EXISTS gateway_config_state (
    gateway_id          text PRIMARY KEY REFERENCES gateway(id),
    online              boolean NOT NULL DEFAULT false,
    running_seq         int,
    running_cfg_version text,
    hw_serial           text CHECK (hw_serial IS NULL OR length(hw_serial) <= 64),
    seen_at             timestamptz,
    drift               boolean NOT NULL DEFAULT false,      -- 对账：期望 ≠ 运行且无进行中任务 →「配置不一致」
    checked_at          timestamptz
);

CREATE TABLE IF NOT EXISTS configd_heartbeat (
    id      int PRIMARY KEY CHECK (id = 1),
    beat_at timestamptz NOT NULL,
    key_fp  text NOT NULL DEFAULT '',                        -- 公钥指纹（不是私钥）
    pushing boolean NOT NULL DEFAULT false                   -- configd 自己读到的 CONFIG_PUSH
);

-- 平台告警 config_push_failed：configd 不拿 alarm 表权限，只能调这两个函数（暂定，按 Fable）
CREATE OR REPLACE FUNCTION raise_config_push_alarm(p_push_id bigint, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    SELECT p.gateway_id, g.tenant_id, g.station_id INTO r FROM gateway_config_push p JOIN gateway g ON g.id = p.gateway_id
    WHERE p.id = p_push_id AND p.status IN ('timeout', 'failed');
    IF NOT FOUND THEN
        RAISE EXCEPTION '下发任务 % 不在 timeout / failed', p_push_id USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, 'config_push_failed', r.gateway_id, 'warning', '配置下发失败', left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;

CREATE OR REPLACE FUNCTION clear_config_push_alarm(p_gateway_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    UPDATE alarm SET ended_at = now(), updated_at = now()
    WHERE rule = 'config_push_failed' AND subject = p_gateway_id AND ended_at IS NULL;
END $$;
REVOKE ALL ON FUNCTION raise_config_push_alarm(bigint, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION clear_config_push_alarm(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION raise_config_push_alarm(bigint, text), clear_config_push_alarm(text) TO newco_configd;

-- configd：读网关 / 版本 / 数据批次的版本号，写任务状态、运行状态、心跳；期望版本只能指回（desired_config_id），caps 由 status 消息更新
GRANT SELECT ON gateway, station, gateway_config TO newco_configd;
GRANT SELECT (gateway_id, cfg_version, ts_recv, n_rows) ON ingest_batch TO newco_configd;
GRANT UPDATE (desired_config_id, caps) ON gateway TO newco_configd;
GRANT SELECT ON gateway_config_push TO newco_configd;
GRANT UPDATE (clear_pending, resumes, issued_at, status, message, attempts, next_retry_at, reason, sent_at, received_at, ack_applied_at, finished_at, updated_at)
    ON gateway_config_push TO newco_configd;
GRANT SELECT, INSERT, UPDATE ON gateway_config_state, configd_heartbeat TO newco_configd;

-- api：建任务、顶掉旧任务、改期望版本；运行状态 / 心跳只读
GRANT SELECT, INSERT ON gateway_config_push TO newco_api;
GRANT UPDATE (status, finished_at, updated_at, reason) ON gateway_config_push TO newco_api;
GRANT USAGE ON SEQUENCE gateway_config_push_id_seq TO newco_api;
GRANT SELECT ON gateway_config_state, configd_heartbeat TO newco_api;
GRANT UPDATE (desired_config_id) ON gateway TO newco_api;

COMMIT;
