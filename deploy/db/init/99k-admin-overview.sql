-- 管理平台「运营概览」：每日快照（每站每天一行项目状态 + 年费许可状态）。可重复执行。
-- 由 api 进程里的 diag_task.Worker 每天写一次（newco/overview.py write_snapshot，ON CONFLICT 覆盖当天）。
-- 一期概览页不画它，只为后续阶段积累历史；项目删掉时快照跟着删。
CREATE TABLE IF NOT EXISTS admin_daily_snapshot (
    day            date NOT NULL,
    station_id     bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    agent_id       bigint,
    project_status text NOT NULL CHECK (project_status IN ('pending', 'online', 'offline')),
    license_state  text NOT NULL CHECK (license_state IN ('active', 'expiring', 'grace', 'suspended', 'archive_due')),
    taken_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, station_id)
);
GRANT SELECT, INSERT, UPDATE ON admin_daily_snapshot TO newco_api;   -- 不给 DELETE

-- 运营概览按开始时间聚合 30 天告警（平台管理员不带站条件），原有索引只有 (station_id, started_at)
-- 该用途已由 99t-list-indexes.sql 的 alarm_start_id_idx (started_at DESC, id DESC) 覆盖；不要在这里再建旧索引 alarm_started_at_idx
