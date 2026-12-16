-- 网关远程升级（OTA）：发布版本 / 包文件 / 升级任务 / 任务里的每台网关 / 每网关指令序号，网关程序版本入库。
-- 可重复执行、整文件一个事务、lock_timeout。已有数据卷用 scripts/migrate.sh 补跑。
BEGIN;
SET LOCAL lock_timeout = '5s';

-- 网关自报的升级信息（status 消息的 ota 段：架构、Python 版本、基础布局、能退回的版本、最低允许版本）；configd 写，api 只读，表级权限 99w 已给
ALTER TABLE gateway_config_state ADD COLUMN IF NOT EXISTS sw_arch text
    CHECK (sw_arch IS NULL OR sw_arch IN ('aarch64', 'x86_64'));
ALTER TABLE gateway_config_state ADD COLUMN IF NOT EXISTS sw_python text
    CHECK (sw_python IS NULL OR sw_python ~ '^3\.[0-9]{1,2}$');
ALTER TABLE gateway_config_state ADD COLUMN IF NOT EXISTS ota jsonb
    CHECK (ota IS NULL OR (jsonb_typeof(ota) = 'object' AND pg_column_size(ota) <= 2048));

-- 一个可下发的程序版本。manifest = 发布私钥离线签的信封原文（公开内容），入库后不改
CREATE TABLE IF NOT EXISTS gateway_release (
    id             bigserial PRIMARY KEY,
    version        text NOT NULL UNIQUE CHECK (version ~ '^(0|[1-9][0-9]{0,3})(\.(0|[1-9][0-9]{0,3})){2}$'),
    manifest       text NOT NULL CHECK (length(manifest) BETWEEN 100 AND 16384),
    kid            text NOT NULL CHECK (kid ~ '^[0-9a-f]{16}$'),
    git_sha        text NOT NULL CHECK (git_sha ~ '^[0-9a-f]{40}$'),
    rollback_floor text NOT NULL CHECK (rollback_floor ~ '^(0|[1-9][0-9]{0,3})(\.(0|[1-9][0-9]{0,3})){2}$'),
    min_from       text NOT NULL CHECK (min_from ~ '^(0|[1-9][0-9]{0,3})(\.(0|[1-9][0-9]{0,3})){2}$'),
    base_layout    int NOT NULL CHECK (base_layout >= 1),
    buffer_writes  int NOT NULL CHECK (buffer_writes >= 1),
    buffer_reads   int[] NOT NULL CHECK (cardinality(buffer_reads) BETWEEN 1 AND 8),
    keys_seq       int NOT NULL CHECK (keys_seq >= 1),
    status         text NOT NULL DEFAULT 'uploading' CHECK (status IN ('uploading', 'ready', 'yanked')),
    notes          text NOT NULL DEFAULT '' CHECK (length(notes) <= 2000),
    created_by     bigint REFERENCES users(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    ready_at       timestamptz,
    yanked_at      timestamptz,
    yank_reason    text NOT NULL DEFAULT '' CHECK (length(yank_reason) <= 500)
);

-- 版本里的每个包文件（架构 + Python 小版本各一个）。文件本身在 otadata 卷里，名字 = <sha256>.tar.gz
CREATE TABLE IF NOT EXISTS gateway_release_artifact (
    sha256      text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    release_id  bigint NOT NULL REFERENCES gateway_release(id),
    arch        text NOT NULL CHECK (arch IN ('aarch64', 'x86_64')),
    python      text NOT NULL CHECK (python ~ '^3\.[0-9]{1,2}$'),
    glibc       text NOT NULL CHECK (glibc ~ '^[0-9]\.[0-9]{1,3}$'),
    size        bigint NOT NULL CHECK (size BETWEEN 1 AND 33554432),          -- ≤ 32 MB
    tar_sha256  text NOT NULL CHECK (tar_sha256 ~ '^[0-9a-f]{64}$'),
    file_name   text NOT NULL CHECK (file_name ~ '^[A-Za-z0-9._-]{1,120}$'),
    uploaded_at timestamptz,                                                   -- NULL = 文件还没传上来
    UNIQUE (release_id, arch, python)
);

-- 一次升级任务。同一时刻全平台最多一个在跑或暂停的任务
CREATE TABLE IF NOT EXISTS gateway_rollout (
    id               bigserial PRIMARY KEY,
    release_id       bigint NOT NULL REFERENCES gateway_release(id),
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'paused', 'done', 'cancelled')),
    stage            int NOT NULL DEFAULT 0 CHECK (stage BETWEEN 0 AND 4),     -- 已放行到第几批；0 = 还没开始
    stage_sizes      int[] NOT NULL CHECK (cardinality(stage_sizes) BETWEEN 1 AND 4),   -- 每批的累计台数，如 {1,3,15,30}
    scope            jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(scope) = 'object' AND pg_column_size(scope) <= 8192),
    allow_downgrade  boolean NOT NULL DEFAULT false,
    window_start     time NOT NULL DEFAULT '10:00',                            -- 只在这个时段发指令（Asia/Shanghai）
    window_end       time NOT NULL DEFAULT '16:00',
    pause_reason     text NOT NULL DEFAULT '' CHECK (length(pause_reason) <= 500),
    note             text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    created_by       bigint REFERENCES users(id),
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    stage_started_at timestamptz,
    stage_done_at    timestamptz,                                              -- 本批最后一台到终态的时刻（算观察期用）
    finished_at      timestamptz,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (window_start < window_end)
);
CREATE UNIQUE INDEX IF NOT EXISTS gateway_rollout_active_key ON gateway_rollout ((true)) WHERE status IN ('running', 'paused');

-- 任务里的每一台网关
CREATE TABLE IF NOT EXISTS gateway_rollout_target (
    id            bigserial PRIMARY KEY,
    rollout_id    bigint NOT NULL REFERENCES gateway_rollout(id),
    gateway_id    text NOT NULL REFERENCES gateway(id),
    stage         int NOT NULL CHECK (stage BETWEEN 1 AND 4),
    ord           int NOT NULL,                                                -- 批内顺序
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN (
                      'pending',        -- 还没轮到它这一批
                      'queued',         -- 轮到了，等发
                      'sent',           -- 指令已发布，等网关回执
                      'waiting',        -- 网关离线，等它上线
                      'accepted',       -- 网关已接受：下载 / 安装 / 量基线（细分看 phase）
                      'trial',          -- 已切换，试运行中
                      'confirmed',      -- 成功：网关确认 + 版本号对 + 之后有数据
                      'rolled_back',    -- 试运行失败，已退回旧版本
                      'failed',         -- 没切换就失败了（被拒、下载失败、自检失败），或确认后没数据
                      'inconclusive',   -- 回滚了，但对照表明不是新版本的问题
                      'timeout',        -- 平台等不到结果
                      'skipped',        -- 没处理：离线太久 / 任务结束时还没轮到
                      'cancelled')),
    from_version  text,
    to_version    text NOT NULL,
    cmd_seq       int CHECK (cmd_seq >= 1),
    message       text,                                                        -- 签好的指令信封（含下载令牌，不出管理接口）
    token_hash    text CHECK (token_hash ~ '^[0-9a-f]{64}$'),                  -- sha256(下载令牌)
    attempts      int NOT NULL DEFAULT 0,
    next_retry_at timestamptz,
    resumes       int NOT NULL DEFAULT 0,
    clear_pending boolean NOT NULL DEFAULT false,                              -- 待清保留消息
    last_n        bigint NOT NULL DEFAULT 0,                                   -- 已处理的最大回执编号
    phase         text NOT NULL DEFAULT '' CHECK (length(phase) <= 32),        -- 网关自报的最新阶段
    reason        text NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
    report        jsonb CHECK (report IS NULL OR pg_column_size(report) <= 16384),   -- 网关最后一份回执
    needs_review  boolean NOT NULL DEFAULT false,                              -- 成功了但数据质量明显变差，等人看
    reviewed_by   bigint REFERENCES users(id),
    reviewed_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz,
    accepted_at   timestamptz,
    switched_at   timestamptz,
    committed_at  timestamptz,
    finished_at   timestamptz,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rollout_id, gateway_id)
);
-- 每台网关最多一个没走完的升级
CREATE UNIQUE INDEX IF NOT EXISTS gateway_rollout_target_active_key ON gateway_rollout_target (gateway_id)
    WHERE status IN ('queued', 'sent', 'waiting', 'accepted', 'trial');
CREATE INDEX IF NOT EXISTS gateway_rollout_target_stage_idx ON gateway_rollout_target (rollout_id, stage, ord);
CREATE INDEX IF NOT EXISTS gateway_rollout_target_gw_idx ON gateway_rollout_target (gateway_id, id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS gateway_rollout_target_token_key ON gateway_rollout_target (token_hash) WHERE token_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS gateway_rollout_target_clear_idx ON gateway_rollout_target (id) WHERE clear_pending;

-- 每台网关的指令序号（只增）
CREATE TABLE IF NOT EXISTS gateway_ota_state (
    gateway_id text PRIMARY KEY REFERENCES gateway(id),
    cmd_seq    int NOT NULL DEFAULT 0 CHECK (cmd_seq >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- 平台告警 ota_failed：configd 没有 alarm 表权限，只能调这两个函数（和 config_push_failed 同样的做法）
CREATE OR REPLACE FUNCTION raise_ota_alarm(p_target_id bigint, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    SELECT t.gateway_id, g.tenant_id, g.station_id INTO r FROM gateway_rollout_target t JOIN gateway g ON g.id = t.gateway_id
    WHERE t.id = p_target_id AND t.status IN ('rolled_back', 'failed', 'timeout');
    IF NOT FOUND THEN
        RAISE EXCEPTION '升级目标 % 不在 rolled_back / failed / timeout', p_target_id USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, 'ota_failed', r.gateway_id, 'warning', '网关升级失败', left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;

CREATE OR REPLACE FUNCTION clear_ota_alarm(p_gateway_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    UPDATE alarm SET ended_at = now(), updated_at = now()
    WHERE rule = 'ota_failed' AND subject = p_gateway_id AND ended_at IS NULL;
END $$;
REVOKE ALL ON FUNCTION raise_ota_alarm(bigint, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION clear_ota_alarm(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION raise_ota_alarm(bigint, text), clear_ota_alarm(text) TO newco_configd;

-- configd：读版本和任务，推进每台网关的状态，自动暂停 / 结束任务，分配指令序号
GRANT SELECT ON gateway_release, gateway_release_artifact, gateway_rollout, gateway_rollout_target TO newco_configd;
GRANT UPDATE (status, pause_reason, stage_done_at, finished_at, updated_at) ON gateway_rollout TO newco_configd;
GRANT UPDATE (status, cmd_seq, message, token_hash, attempts, next_retry_at, resumes, clear_pending, last_n, phase, reason, report,
              needs_review, from_version, sent_at, accepted_at, switched_at, committed_at, finished_at, updated_at)
    ON gateway_rollout_target TO newco_configd;
GRANT SELECT, INSERT, UPDATE ON gateway_ota_state TO newco_configd;

-- api：传版本、建任务、放行 / 暂停 / 取消、标记已看；下载接口按令牌查
GRANT SELECT, INSERT ON gateway_release, gateway_release_artifact, gateway_rollout, gateway_rollout_target TO newco_api;
REVOKE SELECT ON gateway_rollout_target FROM newco_api;      -- 换成按列给：指令信封里有下载令牌，api 用不着也不该读到
GRANT SELECT (id, rollout_id, gateway_id, stage, ord, status, from_version, to_version, cmd_seq, token_hash, attempts, next_retry_at, resumes, clear_pending,
              last_n, phase, reason, report, needs_review, reviewed_by, reviewed_at, created_at, sent_at, accepted_at, switched_at, committed_at, finished_at,
              updated_at) ON gateway_rollout_target TO newco_api;
GRANT UPDATE (status, notes, ready_at, yanked_at, yank_reason) ON gateway_release TO newco_api;
GRANT UPDATE (uploaded_at) ON gateway_release_artifact TO newco_api;
GRANT UPDATE (status, stage, pause_reason, note, started_at, stage_started_at, stage_done_at, finished_at, updated_at) ON gateway_rollout TO newco_api;
GRANT UPDATE (status, reason, needs_review, reviewed_by, reviewed_at, finished_at, updated_at,
              cmd_seq, message, token_hash) ON gateway_rollout_target TO newco_api;   -- 后三列只在「重试」时清空，让 configd 重新签发
GRANT USAGE ON SEQUENCE gateway_release_id_seq, gateway_rollout_id_seq, gateway_rollout_target_id_seq TO newco_api;
GRANT SELECT ON gateway_ota_state TO newco_api;

COMMIT;
