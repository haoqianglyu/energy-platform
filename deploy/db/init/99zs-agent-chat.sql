-- P2-12a：问答任务通道（第二期 AI 问询，规划 phase2-model-ai.md 2.4 节、问题 N2）。
-- 内容：新表 agent_chat。看板问一句 = 一行：api 插入（status = queued）并 NOTIFY agent_chat，agent 容器 LISTEN 到后
--   FOR UPDATE SKIP LOCKED 领走（running），逐步往 steps 追加简短中文状态，最后写回答（done / need_pick / failed / refused）。
--   百炼密钥仍只在 agent 容器；api 对这张表只插入和查询，agent 只查询和更新。
--   只建新表、索引和授权，不动现有表和数据；默认没有任何行。接口由 AI_CHAT 开关管（关时 404，newco/api_ai.py）。
-- 超时只有一个起点：created_at（建任务时刻）。queued 超过 60 秒没被领走、或建任务起超过 240 秒仍是 queued / running，
--   由 agent 的领取线程置 failed（fail_reason = queue_timeout / timeout）；agent 挂了没人清时取结果接口按 failed 返回（只算不写库）。
--   数字在 newco/agent_chat.py。
-- steps：jsonb 数组，每条 {"at": ISO 时间, "text": 固定模板生成的中文状态}，不放模型原文、别站编码、原始错误文本。
-- fail_reason：只存固定的几个码（不存原始错误文本），接口按码给固定的中文说明。
-- 幂等：CREATE TABLE / INDEX IF NOT EXISTS（约束随建表一起建）；COMMENT / GRANT 重复执行结果不变。整文件一个事务。
-- 锁：建表时外键对 station、users、device 各拿一次 SHARE ROW EXCLUSIVE 锁（挡写不挡读，瞬间完成）；
--   SET LOCAL lock_timeout = '5s'，拿不到锁放弃、整个事务中止，scripts/migrate.sh 按 55P03 重试。排在最后，不会让别的文件级联重跑。
--   新表是空的，外键随建表一起加（没有存量行要校验）。
-- 库账号：newco_api 查询、按列插入（station_id、user_id、session_id、question、picked_device_id；status 等由默认值给，
--   api 造不出已完成的任务），不给 UPDATE / DELETE（清理超时由 agent 做）；
--   newco_agent 查询、按列更新（状态、回答、步骤、来源、用量、时间），不给 INSERT / DELETE，改不了提问人、站和问题。
-- 反向 SQL：deploy/db/rollback/99zs-agent-chat.sql（先备份再删表）。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS agent_chat (
    id                bigserial PRIMARY KEY,
    station_id        bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    user_id           bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id        text CHECK (session_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    question          text NOT NULL CHECK (char_length(question) BETWEEN 1 AND 500),
    picked_device_id  bigint REFERENCES device(id) ON DELETE SET NULL,
    status            text NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued', 'running', 'done', 'need_pick', 'failed', 'refused')),
    answer            text,
    candidates        jsonb,
    tools             jsonb,
    steps             jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(steps) = 'array'),
    sources           jsonb,
    tokens            integer NOT NULL DEFAULT 0,
    cost_cny_est      numeric(10, 5) NOT NULL DEFAULT 0,
    fail_reason       text CHECK (fail_reason IN ('queue_timeout', 'timeout', 'internal')),
    created_at        timestamptz NOT NULL DEFAULT now(),
    started_at        timestamptz,
    finished_at       timestamptz
);
COMMENT ON TABLE agent_chat IS '看板 AI 问答任务（P2-12a）：api 插入 queued，agent 领走写回答；超时从 created_at 起算';
COMMENT ON COLUMN agent_chat.session_id IS '前端的会话标识（同一个对话抽屉里的连续提问），可空';
COMMENT ON COLUMN agent_chat.picked_device_id IS '用户在候选里点选的设备（need_pick 之后带着它重新建任务）';
COMMENT ON COLUMN agent_chat.steps IS '步骤进度：[{at, text}]，text 由程序按固定模板生成，不含模型原文、别站编码、原始错误';
COMMENT ON COLUMN agent_chat.sources IS '数据来源（本轮实际调用过的设备 / 测点、时间范围），由程序汇总，不拼进 answer';
COMMENT ON COLUMN agent_chat.tools IS '本轮调用过的工具（审计用，接口不返回）';
COMMENT ON COLUMN agent_chat.cost_cny_est IS '估算费用（元）；每站每天的问答上限按这一列合计，不和巡检（agent_insight）共用';
COMMENT ON COLUMN agent_chat.fail_reason IS 'failed 的原因码：queue_timeout 排队超时 / timeout 总时长超时 / internal 内部错误';

-- 领取和清理：只扫没结束的行
CREATE INDEX IF NOT EXISTS agent_chat_open_idx ON agent_chat (created_at) WHERE status IN ('queued', 'running');
-- 每站每天费用合计
CREATE INDEX IF NOT EXISTS agent_chat_station_idx ON agent_chat (station_id, created_at);
-- 每人每分钟次数
CREATE INDEX IF NOT EXISTS agent_chat_user_idx ON agent_chat (user_id, created_at);

GRANT SELECT ON agent_chat TO newco_api;
GRANT INSERT (station_id, user_id, session_id, question, picked_device_id) ON agent_chat TO newco_api;
GRANT USAGE ON SEQUENCE agent_chat_id_seq TO newco_api;

GRANT SELECT ON agent_chat TO newco_agent;   -- newco_agent 由 99-agent.sql 建
GRANT UPDATE (status, answer, candidates, tools, steps, sources, tokens, cost_cny_est, fail_reason, started_at, finished_at)
    ON agent_chat TO newco_agent;

COMMIT;
