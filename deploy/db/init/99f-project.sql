-- 项目报备与审核（管理平台计划第 10 段，§3 99f / §1.2 G1、G7–G9、G16）。可重复执行，只增不减。项目 = station。
-- api 库账号对 tenant / org_unit / station 没有 INSERT：审核通过统一走定义者权限函数 approve_project_application。
-- 许可占位（G9「一条许可」）等第 13 段建 station_license 后在函数里补。
BEGIN;

ALTER TABLE tenant ADD COLUMN IF NOT EXISTS credit_code text;
ALTER TABLE tenant ADD COLUMN IF NOT EXISTS address text;
CREATE UNIQUE INDEX IF NOT EXISTS tenant_credit_code_uniq ON tenant (credit_code) WHERE credit_code IS NOT NULL;
COMMENT ON COLUMN tenant.credit_code IS '统一社会信用代码；非空时全表唯一，审核通过时按它复用客户';

ALTER TABLE station ADD COLUMN IF NOT EXISTS address text;
ALTER TABLE station ADD COLUMN IF NOT EXISTS city_code text;
ALTER TABLE station ADD COLUMN IF NOT EXISTS station_type text;
COMMENT ON COLUMN station.city_code IS '市级区划码（报备时解析或提交人选），跨区判断用';
COMMENT ON COLUMN station.station_type IS '站房类型：air_compressor / chiller / other';

CREATE TABLE IF NOT EXISTS project_application (
    id              bigserial PRIMARY KEY,
    agent_id        bigint NOT NULL REFERENCES agent(id),
    submitted_by    bigint REFERENCES users(id),
    customer_name   text NOT NULL,
    credit_code     text,
    address         text NOT NULL,
    city_code       text NOT NULL,
    project_name    text NOT NULL,
    station_type    text NOT NULL,
    contact_name    text,
    contact_phone   text,
    note            text,
    status          text NOT NULL DEFAULT 'pending',
    flags           jsonb NOT NULL DEFAULT '{}'::jsonb,     -- {cross_region, city_source, dup_level, duplicates: [...]}
    reviewed_by     bigint REFERENCES users(id),
    reviewed_at     timestamptz,
    review_comment  text,
    tenant_id       text REFERENCES tenant(id),
    station_id      bigint REFERENCES station(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT project_application_status_chk CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn')),
    CONSTRAINT project_application_type_chk CHECK (station_type IN ('air_compressor', 'chiller', 'other')),
    -- 只有函数能把单子置为 approved（api 账号不能写 station_id）；兜住「直接 UPDATE status = approved」
    CONSTRAINT project_application_approved_chk CHECK ((status = 'approved') = (station_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS project_application_agent_idx ON project_application (agent_id, status);
CREATE INDEX IF NOT EXISTS project_application_credit_idx ON project_application (credit_code) WHERE status = 'pending';

GRANT SELECT ON project_application TO newco_api;
GRANT INSERT (agent_id, submitted_by, customer_name, credit_code, address, city_code, project_name, station_type,
              contact_name, contact_phone, note, flags) ON project_application TO newco_api;
GRANT UPDATE (agent_id, status, reviewed_by, reviewed_at, review_comment, updated_at) ON project_application TO newco_api;
GRANT USAGE ON SEQUENCE project_application_id_seq TO newco_api;

-- 审核通过：一次事务里 建或复用 tenant（按信用代码）→ 建「工厂」组织节点 → 建 station（站码系统生成、全局唯一、挂该代理商）→ 回写报备单。
-- 单子不存在 → no_data_found；不是 pending（已审过 / 撤回，含并发下第二个人）→ object_not_in_prerequisite_state。
CREATE OR REPLACE FUNCTION approve_project_application(p_id bigint, p_reviewer bigint, p_comment text)
RETURNS TABLE (o_tenant_id text, o_station_id bigint, o_station_code text, o_tenant_reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    a project_application%ROWTYPE;
    tid text;
    reused boolean := false;
    ouid bigint;
    sid bigint;
    scode text;
BEGIN
    SELECT * INTO a FROM project_application WHERE id = p_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'project_application % not found', p_id USING ERRCODE = 'no_data_found';
    END IF;
    IF a.status <> 'pending' THEN
        RAISE EXCEPTION 'project_application % is %', p_id, a.status USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    IF a.credit_code IS NOT NULL THEN
        SELECT id INTO tid FROM tenant WHERE credit_code = a.credit_code;
        reused := FOUND;
    END IF;
    IF tid IS NULL THEN
        LOOP
            tid := 't-' || substr(md5(random()::text || clock_timestamp()::text), 1, 8);
            EXIT WHEN NOT EXISTS (SELECT 1 FROM tenant WHERE id = tid);
        END LOOP;
        INSERT INTO tenant (id, name, credit_code, address) VALUES (tid, a.customer_name, a.credit_code, a.address);
    END IF;
    INSERT INTO org_unit (tenant_id, name, kind) VALUES (tid, a.project_name, 'factory') RETURNING id INTO ouid;
    LOOP
        scode := 'st-' || substr(md5(random()::text || clock_timestamp()::text), 1, 8);
        EXIT WHEN NOT EXISTS (SELECT 1 FROM station WHERE code = scode);
    END LOOP;
    INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id, address, city_code, station_type)
    VALUES (tid, ouid, scode, a.project_name, a.agent_id, a.address, a.city_code, a.station_type) RETURNING id INTO sid;
    UPDATE project_application SET status = 'approved', reviewed_by = p_reviewer, reviewed_at = now(),
           review_comment = p_comment, tenant_id = tid, station_id = sid, updated_at = now() WHERE id = p_id;
    RETURN QUERY SELECT tid, sid, scode, reused;
END $$;
REVOKE ALL ON FUNCTION approve_project_application(bigint, bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approve_project_application(bigint, bigint, text) TO newco_api;

COMMIT;
