-- P2-09a：型号提交公共库的提交单（第二期型号线，规划 phase2-model-ai.md P2-09a、原始规划 4.4）。接口由 MODEL_REVIEW 开关管（关时 404）。
-- 内容：新表 model_submission，一次提交 = 一行。提交的是整个型号（通过 = 整个型号转公共，不是某一版点表），所以没有规划 4.4 的 profile_id，
--   换成 snapshot：提交那一刻的型号字段、规格、用法、已发布点表版本和内容哈希；P2-09b 通过前重算一遍，不一样就不让过。
-- 状态：need_fix 检查或实测没过（留痕，改好重新提交 = 新的一行）/ pending 待审核 / approved / rejected / withdrawn。
--   插入只能是 need_fix、pending；之后只能 pending → 另外三种（触发器兜底）。检查在接口里同步做完，不用规划里的 checking。
--   同一型号最多一张 pending（部分唯一索引）。
-- 幂等：CREATE TABLE / INDEX IF NOT EXISTS，触发器 DROP + CREATE。锁：外键对 device_model、agent、users 各拿一次 SHARE ROW EXCLUSIVE，
--   拿不到 5 秒放弃、整个事务中止，scripts/migrate.sh 按 55P03 重试。
-- 库账号：newco_api 查询、按列插入、按列更新（状态和审核记录）；不给 DELETE。
-- 反向 SQL：deploy/db/rollback/99zzc-model-submission.sql（先备份再删）。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS model_submission (
    id             bigserial PRIMARY KEY,
    model_id       bigint NOT NULL REFERENCES device_model(id) ON DELETE RESTRICT,
    agent_id       bigint NOT NULL REFERENCES agent(id) ON DELETE RESTRICT,
    submitted_by   bigint REFERENCES users(id),
    submitted_at   timestamptz NOT NULL DEFAULT now(),
    status         text NOT NULL CHECK (status IN ('need_fix', 'pending', 'approved', 'rejected', 'withdrawn')),
    snapshot       jsonb NOT NULL,
    lint_report    jsonb NOT NULL,
    evidence       jsonb,
    reviewed_by    bigint REFERENCES users(id),
    reviewed_at    timestamptz,
    review_comment text NOT NULL DEFAULT '' CHECK (char_length(review_comment) <= 1000),
    CHECK (status NOT IN ('approved', 'rejected') OR reviewed_at IS NOT NULL)
);
COMMENT ON TABLE model_submission IS '型号提交公共库的审核单（P2-09a）：提交时自动检查、取实测证据，平台审核（P2-09b）';
COMMENT ON COLUMN model_submission.snapshot IS '提交时的型号、规格、用法、已发布点表版本（带内容哈希）；通过前重算比对';
COMMENT ON COLUMN model_submission.lint_report IS '每个已发布点表版本的规范检查结果';
COMMENT ON COLUMN model_submission.evidence IS '实测证据：门槛、时间段、每个版本的设备和测点有效率；规范没过时不取，为空';
CREATE UNIQUE INDEX IF NOT EXISTS model_submission_open_key ON model_submission (model_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS model_submission_model_idx ON model_submission (model_id, id DESC);
CREATE INDEX IF NOT EXISTS model_submission_agent_idx ON model_submission (agent_id, id DESC);

CREATE OR REPLACE FUNCTION model_submission_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status NOT IN ('need_fix', 'pending') THEN
            RAISE EXCEPTION '提交单不能直接建成 %', NEW.status USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.status <> OLD.status AND NOT (OLD.status = 'pending' AND NEW.status IN ('approved', 'rejected', 'withdrawn')) THEN
        RAISE EXCEPTION '提交单状态不能从 % 改成 %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS model_submission_guard ON model_submission;
CREATE TRIGGER model_submission_guard BEFORE INSERT OR UPDATE ON model_submission
    FOR EACH ROW EXECUTE FUNCTION model_submission_guard();

GRANT SELECT ON model_submission TO newco_api;
GRANT INSERT (model_id, agent_id, submitted_by, status, snapshot, lint_report, evidence) ON model_submission TO newco_api;
GRANT UPDATE (status, reviewed_by, reviewed_at, review_comment) ON model_submission TO newco_api;
GRANT USAGE ON SEQUENCE model_submission_id_seq TO newco_api;
COMMIT;
