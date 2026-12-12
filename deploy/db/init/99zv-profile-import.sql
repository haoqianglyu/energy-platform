-- P2-28a：点表 AI 导入的任务表和原始文件（第二期点表线，规划 phase2-model-ai.md 2.3 节、规划 4.11、问题 N6）。
-- 内容：新表 profile_import（一次导入 = 一行）和 profile_import_file（原始文件字节，bytea，单独一张表：列表、详情、
--   agent 领任务都不碰大字段；以后定了保留期，只删文件行、任务行留痕）；model_profile 加 source / import_id / verified_at。
--   接口由 PROFILE_AI_IMPORT 开关管（关时 404，newco/api_admin_import.py）；默认没有任何行。字段按规划 4.11，去掉 storage_path。
-- model_profile 三列：source 用常量默认值 'manual' 直接加（PG 11 起只改目录、不重写表、不触发行触发器），现有版本即为 manual，
--   不跑回填 UPDATE，content_hash 不变。model_profile_guard（99p）对非草稿只拦 content / transport / version / model_id /
--   variant_id 和状态迁移，这三列以后可以直接更新，不用改触发器。newco_api 已有 model_profile 的表级 SELECT / INSERT / UPDATE（99p）。
-- agent_id：空 = 平台自己传的（现阶段只有平台管理员能用，问题 26）；每天的费用上限按 agent_id 为空的行合计（全平台每天合计）。
-- 幂等：CREATE TABLE / INDEX IF NOT EXISTS、ADD COLUMN IF NOT EXISTS（约束随建表 / 加列一起建）；COMMENT / GRANT 重复执行结果不变。整文件一个事务。
-- 锁：model_profile 加列拿 ACCESS EXCLUSIVE（只改目录，毫秒级）；新表外键对 device_model、model_variant、agent、users、
--   model_profile 各拿一次 SHARE ROW EXCLUSIVE。SET LOCAL lock_timeout = '5s'，拿不到锁放弃、整个事务中止，
--   scripts/migrate.sh 按 55P03 重试。排在最后，不会让别的文件级联重跑。
-- 库账号：newco_api 查询、按列插入（任务的来源字段；status 等由默认值给）、按列更新（status、review、profile_id、finished_at：
--   取消、人工确认、存草稿），文件只插入（不给 SELECT：详情不带原件，以后做「下载原件」的 PR 再加），不给 DELETE；
--   newco_agent 查询任务和文件、按列更新任务的状态和结果列（P2-28b 起领任务），不给 INSERT / DELETE，改不了文件、型号、上传人。
-- 反向 SQL：deploy/db/rollback/99zv-profile-import.sql（先备份再删）。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS profile_import (
    id          bigserial PRIMARY KEY,
    model_id    bigint NOT NULL REFERENCES device_model(id) ON DELETE RESTRICT,
    variant_id  bigint NOT NULL,
    agent_id    bigint REFERENCES agent(id) ON DELETE RESTRICT,
    created_by  bigint REFERENCES users(id),
    filename    text NOT NULL CHECK (char_length(filename) BETWEEN 1 AND 200),
    mime        text NOT NULL CHECK (mime IN ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'text/csv',
                                              'application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'application/pdf')),
    size        integer NOT NULL CHECK (size BETWEEN 1 AND 8388608),
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    scope       text CHECK (char_length(scope) BETWEEN 1 AND 200),
    status      text NOT NULL DEFAULT 'uploaded'
                CHECK (status IN ('uploaded', 'running', 'need_review', 'saved', 'failed', 'cancelled')),
    extracted   jsonb,
    result      jsonb,
    review      jsonb,
    profile_id  bigint REFERENCES model_profile(id) ON DELETE RESTRICT,
    tokens      integer NOT NULL DEFAULT 0,
    cost_cny    numeric(10, 5) NOT NULL DEFAULT 0,
    duration_s  numeric(10, 3),
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz,
    FOREIGN KEY (variant_id, model_id) REFERENCES model_variant (id, model_id) ON DELETE RESTRICT
);
COMMENT ON TABLE profile_import IS '点表 AI 导入任务（P2-28a）：api 收文件建 uploaded，agent 抽取、整理后 need_review，人确认后存草稿 saved';
COMMENT ON COLUMN profile_import.agent_id IS '空 = 平台自己传的；每天的费用上限按 agent_id 为空的行合计（全平台）';
COMMENT ON COLUMN profile_import.scope IS '用户圈的页码范围或工作表（原样保存，由 agent 解释）';
COMMENT ON COLUMN profile_import.extracted IS '抽出来的文字块，带位置（P2-28b）';
COMMENT ON COLUMN profile_import.result IS 'AI 整理出的点表，每格带把握程度和出处（P2-29a）';
COMMENT ON COLUMN profile_import.review IS '人确认和修改了哪些格（P2-30a）';
COMMENT ON COLUMN profile_import.cost_cny IS '估算费用（元）；每天的上限按这一列合计（没结束的任务按单次上限预占）';
COMMENT ON COLUMN profile_import.error IS 'failed 时给人看的原因（固定说明，不放原始异常文本）';

CREATE TABLE IF NOT EXISTS profile_import_file (
    import_id bigint PRIMARY KEY REFERENCES profile_import(id) ON DELETE CASCADE,
    content   bytea NOT NULL CHECK (octet_length(content) BETWEEN 1 AND 8388608)
);
ALTER TABLE profile_import_file ALTER COLUMN content SET STORAGE EXTERNAL;   -- xlsx / docx / pdf 本身已压缩，不再试压
COMMENT ON TABLE profile_import_file IS '点表 AI 导入的原始文件（≤ 8 MB，问题 N6：存库，跟每日备份走，不建数据卷）';

-- 列表按时间倒序、每天费用合计
CREATE INDEX IF NOT EXISTS profile_import_created_idx ON profile_import (created_at);
-- agent 领任务：只扫没结束的行
CREATE INDEX IF NOT EXISTS profile_import_open_idx ON profile_import (created_at) WHERE status IN ('uploaded', 'running');

ALTER TABLE model_profile
    ADD COLUMN IF NOT EXISTS source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'file', 'ai_import')),
    ADD COLUMN IF NOT EXISTS import_id   bigint REFERENCES profile_import(id) ON DELETE RESTRICT,
    ADD COLUMN IF NOT EXISTS verified_at timestamptz;
COMMENT ON COLUMN model_profile.source IS '来源：manual 手写 / file 模板上传 / ai_import AI 导入（P2-28a；现有版本都是 manual）';
COMMENT ON COLUMN model_profile.import_id IS 'AI 导入任务（source = ai_import 时）';
COMMENT ON COLUMN model_profile.verified_at IS '第一次在真网关上试读通过的时间；空 = 未实测（P2-30a 写）';

GRANT SELECT ON profile_import TO newco_api;
GRANT INSERT (model_id, variant_id, agent_id, created_by, filename, mime, size, sha256, scope) ON profile_import TO newco_api;
GRANT UPDATE (status, review, profile_id, finished_at) ON profile_import TO newco_api;
GRANT INSERT ON profile_import_file TO newco_api;
GRANT USAGE ON SEQUENCE profile_import_id_seq TO newco_api;

GRANT SELECT ON profile_import, profile_import_file TO newco_agent;   -- newco_agent 由 99-agent.sql 建
GRANT UPDATE (status, extracted, result, tokens, cost_cny, duration_s, error, started_at, finished_at)
    ON profile_import TO newco_agent;

COMMIT;
