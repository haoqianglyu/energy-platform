-- 孪生图编辑器「AI 建议」的任务通道（规划 G4）。
-- 内容：新表 twin_suggest。点一次「让 AI 看看」= 一行：api 插入（queued）并 NOTIFY twin_suggest，agent 容器领走（running），
--   调一次模型，把核对过的建议写回（done / failed）。模型密钥只在 agent 容器。
--   只建新表、索引和授权，不动现有表和数据；默认没有任何行。接口和领取线程都由 TWIN_AI_SUGGEST 开关管（关时接口 404、线程不起）。
-- input：发给模型的内容（设备名、型号、测点名和单位；去掉了客户名和站名，没有读数），留着核对用；7 天后由 agent 清空。
-- 超时同 agent_chat：从 created_at 算，数字在 newco/twin_suggest.py。
-- 幂等：CREATE … IF NOT EXISTS；GRANT 重复执行结果不变。整文件一个事务，lock_timeout 5 s，拿不到锁由 scripts/migrate.sh 重试。
--   建表时外键对 station、users 各拿一次 SHARE ROW EXCLUSIVE 锁（挡写不挡读，瞬间完成）。
-- 库账号：newco_api 查询、按列插入，不给 UPDATE / DELETE；newco_agent 查询、按列更新，不给 INSERT / DELETE。
-- 反向 SQL：deploy/db/rollback/99zzo-twin-suggest.sql。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS twin_suggest (
    id            bigserial PRIMARY KEY,
    station_id    bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    user_id       bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status        text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    input         jsonb CHECK (input IS NULL OR (jsonb_typeof(input) = 'object' AND pg_column_size(input) <= 262144)),
    result        jsonb,
    steps         jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(steps) = 'array'),
    tokens        integer NOT NULL DEFAULT 0,
    cost_cny_est  numeric(10, 5) NOT NULL DEFAULT 0,
    fail_reason   text CHECK (fail_reason IN ('queue_timeout', 'timeout', 'internal', 'model', 'cap')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz
);
COMMENT ON TABLE twin_suggest IS '孪生图编辑器 AI 建议的任务：api 插入 queued，agent 领走写结果；超时从 created_at 起算';
COMMENT ON COLUMN twin_suggest.input IS '发给模型的设备名、型号、测点名、单位（已去掉客户名和站名，没有读数）；7 天后清空';
COMMENT ON COLUMN twin_suggest.result IS '核对过的建议（不在候选里的已丢掉），格式见 newco/twin_suggest.py';

CREATE INDEX IF NOT EXISTS twin_suggest_open_idx ON twin_suggest (created_at) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS twin_suggest_station_idx ON twin_suggest (station_id, created_at);

GRANT SELECT ON twin_suggest TO newco_api;
GRANT INSERT (station_id, user_id, input) ON twin_suggest TO newco_api;
GRANT USAGE ON SEQUENCE twin_suggest_id_seq TO newco_api;
GRANT SELECT ON twin_suggest TO newco_agent;
GRANT UPDATE (status, input, result, steps, tokens, cost_cny_est, fail_reason, started_at, finished_at) ON twin_suggest TO newco_agent;

COMMIT;
