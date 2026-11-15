-- 第 13 段：年费许可（计划 §3 99g、G10–G13、第 13 段）。可重复执行、只增不减。
-- station_license：每站许可，续费 / 改到期日 = 追加一行，不改旧行（api 账号只有 SELECT / INSERT）。一期不记金额（C6）。
-- 类型 internal（内部 / 演示站，无止期，永远 active）/ paid（有起止日期）。备注只给平台和代理商看（§1.3 细则 4）。
-- 视图 station_license_state：每站取最新一行（按 id）算状态，口径同 newco/license.py state()，日期按北京时间：
--   active → expiring（到期前 ≤ 30 天）→ grace（过期 1–15 天）→ suspended（过期 > 15 天）→ archive_due（过期 > 6 个月，只标记不删数据）；
--   没有任何许可行 = suspended。
-- 是否真的拦由环境变量 LICENSE_ENFORCE 决定（默认 0 = 只显示）。审核通过改走 5 参数的 approve_project_application（必须带许可起止日期）。
BEGIN;

CREATE TABLE IF NOT EXISTS station_license (
    id          bigserial PRIMARY KEY,
    station_id  bigint NOT NULL REFERENCES station(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('internal', 'paid')),
    starts_on   date NOT NULL,
    ends_on     date,
    note        text CHECK (note IS NULL OR length(note) <= 500),
    created_by  bigint REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT station_license_dates_chk CHECK (
        (kind = 'internal' AND ends_on IS NULL) OR (kind = 'paid' AND ends_on IS NOT NULL AND ends_on >= starts_on))
);
CREATE INDEX IF NOT EXISTS station_license_station_idx ON station_license (station_id, id DESC);

-- 首次建表时给现有站各补一条 internal（G12：演示站不能一上线就被停）。只在表为空时补，之后新站必须走审核建许可。
INSERT INTO station_license (station_id, kind, starts_on, note)
SELECT s.id, 'internal', coalesce(s.created_at, now())::date, '迁移补录：上线前已有的站（内部 / 演示）'
FROM station s WHERE NOT EXISTS (SELECT 1 FROM station_license);

CREATE OR REPLACE VIEW station_license_state AS
SELECT s.id AS station_id, l.id AS license_id, l.kind, l.starts_on, l.ends_on, l.note, l.created_by, l.created_at,
       CASE WHEN l.id IS NULL THEN 'suspended'
            WHEN l.kind = 'internal' THEN 'active'
            WHEN l.ends_on - d.today > 30 THEN 'active'
            WHEN l.ends_on >= d.today THEN 'expiring'
            WHEN d.today - l.ends_on <= 15 THEN 'grace'
            WHEN (l.ends_on + interval '6 months')::date < d.today THEN 'archive_due'
            ELSE 'suspended' END AS state
FROM station s
CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS today) d
LEFT JOIN LATERAL (SELECT * FROM station_license x WHERE x.station_id = s.id ORDER BY x.id DESC LIMIT 1) l ON true;

GRANT SELECT, INSERT ON station_license TO newco_api;
GRANT USAGE ON SEQUENCE station_license_id_seq TO newco_api;
GRANT SELECT ON station_license_state TO newco_api;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_agent') THEN
    GRANT SELECT ON station_license_state TO newco_agent;   -- AI 巡检选站时跳过已停的站
  END IF;
END $$;

-- 审核通过 + 建许可（第 10 段遗留：G9「一条许可」）：同一事务里调 99f 的 3 参数函数，再追加一条 paid 许可。
CREATE OR REPLACE FUNCTION approve_project_application(p_id bigint, p_reviewer bigint, p_comment text,
                                                       p_starts_on date, p_ends_on date)
RETURNS TABLE (o_tenant_id text, o_station_id bigint, o_station_code text, o_tenant_reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    r record;
BEGIN
    IF p_starts_on IS NULL OR p_ends_on IS NULL OR p_ends_on < p_starts_on THEN
        RAISE EXCEPTION 'license dates required and ends_on >= starts_on' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    SELECT * INTO r FROM approve_project_application(p_id, p_reviewer, p_comment);
    INSERT INTO station_license (station_id, kind, starts_on, ends_on, created_by)
    VALUES (r.o_station_id, 'paid', p_starts_on, p_ends_on, p_reviewer);
    RETURN QUERY SELECT r.o_tenant_id, r.o_station_id, r.o_station_code, r.o_tenant_reused;
END $$;
REVOKE ALL ON FUNCTION approve_project_application(bigint, bigint, text, date, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approve_project_application(bigint, bigint, text, date, date) TO newco_api;
-- 3 参数版（99f，每次部署会重建并重新授权）不再给 api：审核通过必须带许可日期。5 参数版以定义者身份调用它。
REVOKE EXECUTE ON FUNCTION approve_project_application(bigint, bigint, text) FROM newco_api;

COMMIT;
