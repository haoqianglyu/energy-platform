-- 诊断结果 + 告警（方案 4.1 的 alarm / diag 结果，1a 简化版）。
-- 幂等：新数据卷由 docker-entrypoint-initdb.d 执行；已有数据卷由 scripts/deploy.sh 用 postgres 账号补跑
-- （scripts/migrate.sh）。api 进程里的后台任务负责写这三张表，所以给 newco_api 开这三张表的写权限
-- （其余表仍只读）。

-- 每小时、每台机（subject = 空压机 code）或站级压力（subject = '_pressure'）的聚合，诊断后台任务每分钟重算最近两小时
CREATE TABLE IF NOT EXISTS diag_hourly (
    tenant_id    text NOT NULL,
    station_id   bigint NOT NULL,
    subject      text NOT NULL,
    hour         timestamptz NOT NULL,
    good_s       integer NOT NULL DEFAULT 0,       -- 有效样本秒数（1 s 采样）
    load_s       integer NOT NULL DEFAULT 0,
    unload_s     integer NOT NULL DEFAULT 0,
    stop_s       integer NOT NULL DEFAULT 0,
    kwh          double precision NOT NULL DEFAULT 0,   -- 功率积分
    unload_kwh   double precision NOT NULL DEFAULT 0,
    cycles       integer NOT NULL DEFAULT 0,       -- 加载 → 卸载 次数
    p5 double precision, p50 double precision, p95 double precision,
    pmin double precision, pmax double precision, pavg double precision,
    computed_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station_id, subject, hour),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);

-- 每次诊断计算的完整结果（近 1 h、今日、每年浪费估算 + 假设），总览读最新一条；保留 7 天
CREATE TABLE IF NOT EXISTS diag_result (
    id           bigserial PRIMARY KEY,
    tenant_id    text NOT NULL,
    station_id   bigint NOT NULL,
    computed_at  timestamptz NOT NULL DEFAULT now(),
    version      integer NOT NULL DEFAULT 1,       -- 算法版本（公式改了就加 1）
    result       jsonb NOT NULL,
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS diag_result_station_time_idx ON diag_result (station_id, computed_at DESC);

-- 告警：同一 (站, 规则, 对象) 同时只能有一条未恢复的告警
CREATE TABLE IF NOT EXISTS alarm (
    id           bigserial PRIMARY KEY,
    tenant_id    text NOT NULL,
    station_id   bigint NOT NULL,
    rule         text NOT NULL,                    -- config/alarm-rules.yaml 里的规则名
    subject      text NOT NULL DEFAULT '',         -- 设备 code / 网关 id / 空
    severity     text NOT NULL CHECK (severity IN ('critical', 'warning', 'info')),
    title        text NOT NULL,
    descr        text NOT NULL DEFAULT '',
    value        double precision,                 -- 触发值（最近一次评估）
    threshold    double precision,
    started_at   timestamptz NOT NULL,
    ended_at     timestamptz,                      -- NULL = 仍在告警
    acked_at     timestamptz,
    acked_by     text,                             -- 1b 鉴权后填用户
    updated_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS alarm_open_uniq ON alarm (station_id, rule, subject) WHERE ended_at IS NULL;
-- (station_id, started_at) 索引已由 99t-list-indexes.sql 的 alarm_station_start_id_idx 取代；不要在这里再建（每次部署会锁表重建、再被 99t 删掉）

GRANT SELECT, INSERT, UPDATE, DELETE ON diag_hourly, diag_result TO newco_api;
GRANT SELECT, INSERT, UPDATE ON alarm TO newco_api;
GRANT USAGE ON SEQUENCE diag_result_id_seq, alarm_id_seq TO newco_api;
