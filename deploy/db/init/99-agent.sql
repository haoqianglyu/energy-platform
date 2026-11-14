-- 云端 AI 巡检 + 日报（compose 服务 agent，newco/agent/insight.py）：结果表、反馈表、agent 专用库账号 newco_agent、
-- 只读平台账号 ai-agent（viewer，只授权启用巡检的站）。
-- 幂等：新数据卷由 initdb 执行；已有数据卷由 scripts/migrate.sh 补跑。newco_agent 的库密码由 migrate.sh 从 .env 的
-- AGENT_DB_PASSWORD 设置；ai-agent 的登录密码由 scripts/seed-test-users.sh 从 .env 的 AGENT_API_PASSWORD 写哈希（都不进 git）。
BEGIN;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_agent') THEN
    CREATE ROLE newco_agent LOGIN;
  END IF;
END $$;

-- 一次巡检 / 一份日报一行。payload = 结构化结果（字段见 newco/agent/insight.py 模块说明）；数字由代码从工具结果填。
CREATE TABLE IF NOT EXISTS agent_insight (
    id            bigserial PRIMARY KEY,
    tenant_id     text NOT NULL,
    station_id    bigint NOT NULL,
    site          text NOT NULL,                       -- 站 code（冗余，查询 / 排查方便）
    kind          text NOT NULL CHECK (kind IN ('patrol', 'daily_report')),
    trigger       text NOT NULL DEFAULT 'schedule' CHECK (trigger IN ('schedule', 'manual')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    period_start  timestamptz NOT NULL,                -- 巡检：调度时刻前 1 h；日报：当天 00:00（站时区）
    period_end    timestamptz NOT NULL,
    status        text NOT NULL CHECK (status IN ('running', 'ok', 'failed', 'stale_data', 'skipped')),   -- running = 已占位、正在跑
    payload       jsonb NOT NULL,
    tokens        integer NOT NULL DEFAULT 0,          -- 输入 + 输出（明细在 payload.usage）
    cost_cny_est  numeric(10, 5) NOT NULL DEFAULT 0,   -- 按 config/agent.yaml 单价估算，以阿里云账单为准
    model         text,
    duration_s    real,
    error         text,                                -- 失败原因（已脱敏）
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);
-- 已有表（第一版没有 running）：放宽 status 约束（幂等）
ALTER TABLE agent_insight DROP CONSTRAINT IF EXISTS agent_insight_status_check;
ALTER TABLE agent_insight ADD CONSTRAINT agent_insight_status_check
    CHECK (status IN ('running', 'ok', 'failed', 'stale_data', 'skipped'));
CREATE INDEX IF NOT EXISTS agent_insight_st_kind_idx ON agent_insight (station_id, kind, created_at DESC);
-- 调度产出每个时段只有一条：开始前先插 running 占位（失败也占位 → 不重试风暴；多进程误起两个也不会重复跑、重复花钱）；手动触发不受限
CREATE UNIQUE INDEX IF NOT EXISTS agent_insight_sched_uniq ON agent_insight (station_id, kind, period_start)
    WHERE trigger = 'schedule';

-- 「有用 / 没用」反馈：finding_key = '' 表示对整条巡检 / 整份日报；同一人对同一条可改主意（覆盖）
CREATE TABLE IF NOT EXISTS agent_feedback (
    id           bigserial PRIMARY KEY,
    insight_id   bigint NOT NULL REFERENCES agent_insight(id) ON DELETE CASCADE,
    finding_key  text NOT NULL DEFAULT '',
    user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_login   text NOT NULL,
    useful       boolean NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (insight_id, finding_key, user_id)
);

-- newco_agent：只写自己的结果表；读站点（tenant + code → id）、读告警（日报按 SQL 汇总当天告警，裁剪到 00:00–24:00）
GRANT USAGE ON SCHEMA public TO newco_agent;
GRANT SELECT ON station TO newco_agent;
GRANT SELECT ON alarm TO newco_agent;
GRANT SELECT, INSERT, UPDATE ON agent_insight TO newco_agent;
GRANT USAGE ON SEQUENCE agent_insight_id_seq TO newco_agent;
-- api：结果只读；反馈可写
GRANT SELECT ON agent_insight TO newco_api;
GRANT SELECT, INSERT, UPDATE ON agent_feedback TO newco_api;
GRANT USAGE ON SEQUENCE agent_feedback_id_seq TO newco_api;

-- 只读平台账号：viewer，只授权一期启用巡检的站（config/agent.yaml:insight.sites）。以后启用别的站要在这里加授权。
INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', 'ai-agent', 'AI 巡检（只读）')
ON CONFLICT (login) DO NOTHING;
INSERT INTO user_scopes (user_id, tenant_id, role, station_id)
SELECT u.id, 't-demo', 'viewer', s.id FROM users u, station s
WHERE u.login = 'ai-agent' AND s.tenant_id = 't-demo' AND s.code = 'st-lab-01'
ON CONFLICT DO NOTHING;

COMMIT;
