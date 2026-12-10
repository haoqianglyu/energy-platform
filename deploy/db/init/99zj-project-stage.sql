-- P1-07：项目阶段（跟进 lead → 已签合同 signed → 已交付 delivered）。可重复执行；整文件一个事务。
-- 产品决策：审核通过 = 跟进（建项目、不建许可）；「标记已签合同」另外点，那时才建付费许可；只有平台管理员能点「已签合同」「已交付」。
-- 审核通过走哪条路由接口开关 PROJECT_STAGE_FLOW 决定（缺省关 = 仍走 5 参数版：必须带许可日期、通过时建许可、站为 delivered）。
--
-- 内容：
--   station 加 stage（非空，缺省 delivered，CHECK 三选一）/ contract_no / signed_on / delivered_on / stage_since（进入当前阶段的时间）。
--     现有的站全部按缺省值成为 delivered，不受「跟进阶段拦配置」影响；stage_since 留空（上线前的站不知道何时交付）。
--   库函数（定义者权限，api 账号对 station 没有这些列的写权限，只能经函数改）：
--     approve_project_lead(报备单, 审核人, 意见)  审核通过：调 99f 的 3 参数版建客户 / 组织节点 / 站，再把站置为 lead；不建许可。
--     sign_project(站, 操作人, 合同编号, 签约日期, 许可起, 许可止)  lead → signed，同一事务追加一条 paid 许可。模块参数留给 P1-11。
--     mark_project_delivered(站, 交付日期)  signed → delivered。是否有网关在线只由接口提示，不拦。
--     阶段流转的操作日志（谁、何时、从哪到哪）由接口在同一事务里写 audit_log（newco/audit.py，和审核通过、续费同一写法）。
--   许可状态加「未开通」not_activated：视图 station_license_state 里「跟进阶段且没有任何许可行」为 not_activated；
--     已签合同 / 已交付（含上线前的站）没有许可行仍是 suspended（产品决策：原有的闸不放松）。
--     运营概览每日快照 admin_daily_snapshot 的状态 CHECK 同步放开。口径同 newco/license.py state()。
--   原来的 5 参数 approve_project_application（必须带许可日期）不删，PROJECT_STAGE_FLOW 关时接口仍用它。
--
-- 锁和耗时：station 是小表（每个项目一行）。ADD COLUMN 带常量缺省值只改目录、不重写表；加 CHECK 要在 ACCESS EXCLUSIVE 锁下扫一遍全表，
--   行数小，毫秒级。admin_daily_snapshot（每站每天一行）换 CHECK 同样扫一遍，量级为 站数 × 天数，秒级以内。
--   拿锁最多等 5 秒（55P03，scripts/migrate.sh 按 2/4/8/15 秒重试），不无限排队挡住 api / ingest 对 station 的读。
--   scripts/migrate.sh 级联：排在本文件前面的任一文件重跑时本文件跟着重跑。99g 重跑会把视图换回旧口径，随后本文件再换回来（同一次部署内）。
--
-- 回滚顺序：先把 PROJECT_STAGE_ENFORCE、PROJECT_STAGE_FLOW 关掉（=0，重启 api）→ 回退代码 → 需要时再执行下面的回滚 SQL。
--   旧代码配新库可以照常跑（新列 / 新函数旧代码不用；视图多出的 not_activated 只影响显示），所以回滚 SQL 不是必须的，执行前要把关人同意。
--   回滚 SQL 先把每个站的 id、code 和阶段五列存进备份表 station_stage_backup_99zj，再删列，最后删 schema_migrations 那一行。
--   备份表已存在（上一次回滚还没恢复）时 CREATE TABLE 报错、整段不生效：先处理掉旧备份再回滚，不会覆盖。
--   数据影响：还在跟进阶段的站没有许可，回滚期间显示为 suspended（已停用）；快照里的 not_activated 改记为 suspended；签合同建的许可保留。
--   之后重新上本迁移（新列全是缺省 delivered）再执行下面的「恢复 SQL」，按 id + code 把阶段五列写回并删掉备份表；回滚期间新建的站不在备份里，保持 delivered。
-- 回滚开始（去掉每行开头的「-- 」，整段在一个事务里执行；tests/test_project_stage_db.py 去掉 BEGIN / COMMIT 两行后在不提交的事务里执行这一段）
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- CREATE TABLE station_stage_backup_99zj AS
--     SELECT id, code, stage, contract_no, signed_on, delivered_on, stage_since FROM station;
-- DROP FUNCTION IF EXISTS approve_project_lead(bigint, bigint, text);
-- DROP FUNCTION IF EXISTS sign_project(bigint, bigint, text, date, date, date);
-- DROP FUNCTION IF EXISTS mark_project_delivered(bigint, date);
-- CREATE OR REPLACE VIEW station_license_state AS
-- SELECT s.id AS station_id, l.id AS license_id, l.kind, l.starts_on, l.ends_on, l.note, l.created_by, l.created_at,
--        CASE WHEN l.id IS NULL THEN 'suspended'
--             WHEN l.kind = 'internal' THEN 'active'
--             WHEN l.ends_on - d.today > 30 THEN 'active'
--             WHEN l.ends_on >= d.today THEN 'expiring'
--             WHEN d.today - l.ends_on <= 15 THEN 'grace'
--             WHEN (l.ends_on + interval '6 months')::date < d.today THEN 'archive_due'
--             ELSE 'suspended' END AS state
-- FROM station s
-- CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS today) d
-- LEFT JOIN LATERAL (SELECT * FROM station_license x WHERE x.station_id = s.id ORDER BY x.id DESC LIMIT 1) l ON true;
-- UPDATE admin_daily_snapshot SET license_state = 'suspended' WHERE license_state = 'not_activated';
-- ALTER TABLE admin_daily_snapshot DROP CONSTRAINT IF EXISTS admin_daily_snapshot_license_state_check;
-- ALTER TABLE admin_daily_snapshot ADD CONSTRAINT admin_daily_snapshot_license_state_check
--     CHECK (license_state IN ('active', 'expiring', 'grace', 'suspended', 'archive_due'));
-- ALTER TABLE station DROP CONSTRAINT IF EXISTS station_stage_chk;
-- ALTER TABLE station DROP COLUMN IF EXISTS stage, DROP COLUMN IF EXISTS contract_no, DROP COLUMN IF EXISTS signed_on,
--     DROP COLUMN IF EXISTS delivered_on, DROP COLUMN IF EXISTS stage_since;
-- DELETE FROM schema_migrations WHERE filename = '99zj-project-stage.sql';
-- COMMIT;
-- 回滚结束（schema_migrations 表只在用过 scripts/migrate.sh 的库里有；没有这张表的库去掉最后的 DELETE 那一行）
-- 恢复开始（重新上本迁移之后执行；同样去掉每行开头的「-- 」，整段一个事务）
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- UPDATE station s SET stage = b.stage, contract_no = b.contract_no, signed_on = b.signed_on, delivered_on = b.delivered_on,
--        stage_since = b.stage_since
-- FROM station_stage_backup_99zj b WHERE b.id = s.id AND b.code = s.code;
-- DROP TABLE station_stage_backup_99zj;
-- COMMIT;
-- 恢复结束
BEGIN;
SET LOCAL lock_timeout = '5s';

-- ---------- station 加列（常量缺省值只改目录，不重写表） ----------
ALTER TABLE station ADD COLUMN IF NOT EXISTS stage        text NOT NULL DEFAULT 'delivered';
ALTER TABLE station ADD COLUMN IF NOT EXISTS contract_no  text;
ALTER TABLE station ADD COLUMN IF NOT EXISTS signed_on    date;
ALTER TABLE station ADD COLUMN IF NOT EXISTS delivered_on date;
ALTER TABLE station ADD COLUMN IF NOT EXISTS stage_since  timestamptz;
COMMENT ON COLUMN station.stage IS '项目阶段：lead 跟进 / signed 已签合同 / delivered 已交付。上线前的站全部是 delivered';
COMMENT ON COLUMN station.contract_no IS '合同编号（标记已签合同时填）';
COMMENT ON COLUMN station.signed_on IS '签约日期';
COMMENT ON COLUMN station.delivered_on IS '交付日期';
COMMENT ON COLUMN station.stage_since IS '进入当前阶段的时间；上线前的站为空';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'station_stage_chk' AND conrelid = 'station'::regclass) THEN
        ALTER TABLE station ADD CONSTRAINT station_stage_chk CHECK (stage IN ('lead', 'signed', 'delivered'));
    END IF;
END $$;

-- ---------- 许可状态加「未开通」 ----------
CREATE OR REPLACE VIEW station_license_state AS
SELECT s.id AS station_id, l.id AS license_id, l.kind, l.starts_on, l.ends_on, l.note, l.created_by, l.created_at,
       CASE WHEN l.id IS NULL THEN (CASE WHEN s.stage = 'lead' THEN 'not_activated' ELSE 'suspended' END)
            WHEN l.kind = 'internal' THEN 'active'
            WHEN l.ends_on - d.today > 30 THEN 'active'
            WHEN l.ends_on >= d.today THEN 'expiring'
            WHEN d.today - l.ends_on <= 15 THEN 'grace'
            WHEN (l.ends_on + interval '6 months')::date < d.today THEN 'archive_due'
            ELSE 'suspended' END AS state
FROM station s
CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS today) d
LEFT JOIN LATERAL (SELECT * FROM station_license x WHERE x.station_id = s.id ORDER BY x.id DESC LIMIT 1) l ON true;

-- 99k 建表时的列内 CHECK（系统命名 admin_daily_snapshot_license_state_check）：定义里还没有 not_activated 才换
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'admin_daily_snapshot_license_state_check'
                   AND conrelid = 'admin_daily_snapshot'::regclass AND pg_get_constraintdef(oid) LIKE '%not_activated%') THEN
        ALTER TABLE admin_daily_snapshot DROP CONSTRAINT IF EXISTS admin_daily_snapshot_license_state_check;
        ALTER TABLE admin_daily_snapshot ADD CONSTRAINT admin_daily_snapshot_license_state_check
            CHECK (license_state IN ('active', 'expiring', 'grace', 'suspended', 'archive_due', 'not_activated'));
    END IF;
END $$;

-- ---------- 审核通过 = 跟进 ----------
-- 错误同 99f：单子不存在 → no_data_found；不是 pending → object_not_in_prerequisite_state。
CREATE OR REPLACE FUNCTION approve_project_lead(p_id bigint, p_reviewer bigint, p_comment text)
RETURNS TABLE (o_tenant_id text, o_station_id bigint, o_station_code text, o_tenant_reused boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    r record;
BEGIN
    SELECT * INTO r FROM approve_project_application(p_id, p_reviewer, p_comment);
    UPDATE station SET stage = 'lead', stage_since = now() WHERE id = r.o_station_id;
    RETURN QUERY SELECT r.o_tenant_id, r.o_station_id, r.o_station_code, r.o_tenant_reused;
END $$;
REVOKE ALL ON FUNCTION approve_project_lead(bigint, bigint, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approve_project_lead(bigint, bigint, text) TO newco_api;

-- ---------- 标记已签合同：lead → signed，并建一条 paid 许可 ----------
-- 站不存在 → no_data_found；不是 lead（已签 / 已交付，含并发下第二个人）→ object_not_in_prerequisite_state；
-- 合同编号空、日期缺或许可止早于起 → invalid_parameter_value；
-- 跟进阶段却已有 paid 许可（正常走不到：接口不许跟进阶段续费；只可能是手工补的或旧代码建的）→ duplicate_object，拒签，
--   不再建第二条，也不默默沿用那条（起止日期可能和合同不符），由平台核对后处理。返回新许可 id。
CREATE OR REPLACE FUNCTION sign_project(p_station bigint, p_actor bigint, p_contract_no text, p_signed_on date,
                                        p_starts_on date, p_ends_on date)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    cur text;
    lid bigint;
BEGIN
    SELECT stage INTO cur FROM station WHERE id = p_station FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'station % not found', p_station USING ERRCODE = 'no_data_found';
    END IF;
    IF cur <> 'lead' THEN
        RAISE EXCEPTION 'station % is %', p_station, cur USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    IF EXISTS (SELECT 1 FROM station_license WHERE station_id = p_station AND kind = 'paid') THEN
        RAISE EXCEPTION 'station % already has a paid license', p_station USING ERRCODE = 'duplicate_object';
    END IF;
    IF nullif(btrim(coalesce(p_contract_no, '')), '') IS NULL OR p_signed_on IS NULL
       OR p_starts_on IS NULL OR p_ends_on IS NULL OR p_ends_on < p_starts_on THEN
        RAISE EXCEPTION 'contract_no / signed_on / license dates required and ends_on >= starts_on'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;
    UPDATE station SET stage = 'signed', contract_no = btrim(p_contract_no), signed_on = p_signed_on, stage_since = now()
    WHERE id = p_station;
    INSERT INTO station_license (station_id, kind, starts_on, ends_on, created_by)
    VALUES (p_station, 'paid', p_starts_on, p_ends_on, p_actor) RETURNING id INTO lid;
    RETURN lid;
END $$;
REVOKE ALL ON FUNCTION sign_project(bigint, bigint, text, date, date, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sign_project(bigint, bigint, text, date, date, date) TO newco_api;

-- ---------- 标记已交付：signed → delivered ----------
-- 站不存在 → no_data_found；不是 signed → object_not_in_prerequisite_state；交付日期空或早于签约日期 → invalid_parameter_value。
CREATE OR REPLACE FUNCTION mark_project_delivered(p_station bigint, p_delivered_on date)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    cur text;
    signed date;
BEGIN
    SELECT stage, signed_on INTO cur, signed FROM station WHERE id = p_station FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'station % not found', p_station USING ERRCODE = 'no_data_found';
    END IF;
    IF cur <> 'signed' THEN
        RAISE EXCEPTION 'station % is %', p_station, cur USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;
    IF p_delivered_on IS NULL OR (signed IS NOT NULL AND p_delivered_on < signed) THEN
        RAISE EXCEPTION 'delivered_on required and not before signed_on' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    UPDATE station SET stage = 'delivered', delivered_on = p_delivered_on, stage_since = now() WHERE id = p_station;
END $$;
REVOKE ALL ON FUNCTION mark_project_delivered(bigint, date) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION mark_project_delivered(bigint, date) TO newco_api;

COMMIT;
