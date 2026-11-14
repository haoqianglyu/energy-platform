-- 大模型中转（薄版）：网关令牌 + 调用记录 + 中转专用库账号 newco_llm。
-- 幂等：新数据卷由 initdb 执行；已有数据卷由 scripts/migrate.sh 补跑。newco_llm 的密码由 migrate.sh 从 .env 的
-- LLM_DB_PASSWORD 设置（这里只建无密码角色，密码不进 git）。
BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_llm') THEN
    CREATE ROLE newco_llm LOGIN;
  END IF;
END $$;

-- 网关令牌：明文只在签发时打印一次（scripts/llm-token.sh），库里只存整串令牌的 SHA-256
CREATE TABLE IF NOT EXISTS gateway_token (
    token_id      text PRIMARY KEY,                    -- gwt_<12 位 hex>，令牌明文的前缀，展示 / 吊销用
    secret_hash   bytea NOT NULL,                      -- sha256(完整令牌)
    gateway_id    text NOT NULL REFERENCES gateway(id),
    tenant_id     text NOT NULL,
    station_id    bigint NOT NULL,                     -- 签发时绑定；网关转站后令牌失效
    created_at    timestamptz NOT NULL DEFAULT now(),
    revoked_at    timestamptz,
    last_used_at  timestamptz,
    last_ip       text,
    note          text NOT NULL DEFAULT '',
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS gateway_token_gw_idx ON gateway_token (gateway_id);

-- 每次上游调用一行（也记被限额 / 并发拒绝的请求，cost 0）。不存提示词和回复。
CREATE TABLE IF NOT EXISTS llm_call (
    id                  bigserial PRIMARY KEY,
    ts                  timestamptz NOT NULL DEFAULT now(),
    request_id          uuid NOT NULL,
    tenant_id           text NOT NULL,
    station_id          bigint NOT NULL,
    gateway_id          text NOT NULL,
    token_id            text,
    run_id              text,                          -- X-Newco-Run：agent 一次任务的多轮调用串起来
    model               text NOT NULL,
    stream              boolean NOT NULL,
    has_tools           boolean NOT NULL,
    prompt_tokens       integer,
    completion_tokens   integer,
    usage_known         boolean NOT NULL DEFAULT false, -- 断流 / 超时拿不到 usage 时 false，费用按预占（最坏）记
    cost_cny            numeric(12, 6) NOT NULL DEFAULT 0,   -- 估算，以阿里云账单为准
    latency_ms          integer,
    first_event_ms      integer,
    finish_reason       text,
    status              text NOT NULL,                 -- ok / client_abort / upstream_error / timeout / rate_limited / quota_exceeded / bad_request
    http_status         integer,
    error_code          text,
    client_ip           text,
    upstream_request_id text
);
CREATE INDEX IF NOT EXISTS llm_call_station_ts_idx ON llm_call (station_id, ts);
CREATE INDEX IF NOT EXISTS llm_call_gw_ts_idx ON llm_call (gateway_id, ts);

-- newco_llm：只读组织 / 令牌，只写调用记录和令牌的最近使用
GRANT USAGE ON SCHEMA public TO newco_llm;
GRANT SELECT ON gateway, station, gateway_token TO newco_llm;
GRANT UPDATE (last_used_at, last_ip) ON gateway_token TO newco_llm;
GRANT SELECT, INSERT ON llm_call TO newco_llm;
GRANT USAGE ON SEQUENCE llm_call_id_seq TO newco_llm;

COMMIT;
