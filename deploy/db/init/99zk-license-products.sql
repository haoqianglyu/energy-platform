-- P1-11：许可记产品模块（规划 3.4 条目 1 最小版）。可重复执行；整文件一个事务。
-- 产品决策：一条许可、一个到期日、勾选模块；加购模块 = 追加一行，起止日期对齐当前许可。模块只有两个：energy 能源管理 / ops 设备运维。
-- 和 station.module（场景：空压站 / 冷站）不是一回事，所以字段叫 products。
--
-- 内容：
--   station_license 加 products text[]（非空，缺省 {energy,ops}，CHECK 只许 energy / ops、一维、非空）。
--     现有许可行全部按缺省值成为两个都开（内部 / 演示、付费都一样），看板页面一个不少。
--   视图 station_license_products(station_id, license_id, products)：每站当前生效那一行（= station_license_state 选中的那行）的 products；
--     没有许可行（跟进阶段未开通、或已交付却没有许可）时 license_id、products 都是 NULL。
--     为什么不直接给 station_license_state 加列：CREATE OR REPLACE VIEW 只能在末尾加列、不能少列；99g / 99zj 里那条
--     station_license_state 定义（9 列）在 scripts/migrate.sh 级联重跑时会把 10 列的视图「换回」9 列而报错
--     （cannot drop columns from view），整次部署卡住。另建一个依赖它的小视图，99g / 99zj 重跑照常（列不变的替换允许有依赖视图）。
--   sign_project 新增 7 参数版（多一个 p_products text[]，必填），6 参数版（99zj）原样保留：同 99f / 99g 的 approve_project_application
--     3 参数 / 5 参数并存的写法。不用「6 参数版加带缺省的第 7 个参数」：99zj 重跑会再建出 6 参数版，两个签名一起在时 6 个实参的调用有歧义。
--     旧代码（回退后）调 6 参数版，许可行拿列缺省值 = 两个都开。7 参数版校验、去重排序后调 6 参数版，再给刚建的那行写 products（同一事务）。
--
-- 锁和耗时：station_license 是小表（每站每次续费 / 改期一行）。ADD COLUMN 带常量缺省值只改目录、不重写表（PG 11+）；
--   加 CHECK 在 ACCESS EXCLUSIVE 锁下扫一遍全表，行数小，毫秒级。期间 api 读许可（选站、项目列表、AI 闸）会等这几毫秒。
--   拿锁最多等 5 秒（55P03，scripts/migrate.sh 按 2/4/8/15 秒重试），不无限排队挡住读。
--   scripts/migrate.sh 级联：排在本文件前面的文件重跑时本文件跟着重跑，结果不变。
--
-- 回滚顺序：先把 PRODUCT_ENFORCE 关掉（=0，重启 api）→ 回退代码 → 需要时再执行下面的回滚 SQL。
--   旧代码配新库可以照常跑（新列有缺省值、新视图 / 新函数旧代码不用），所以回滚 SQL 不是必须的，执行前要把关人确认。
--   回滚 SQL 先把每行许可的 id、station_id、products 存进备份表 license_products_backup_99zk，再删新视图、7 参数函数，
--   然后删掉并按旧定义（99zj 那版）重建 station_license_state、重新授权，再删约束和列，最后删 schema_migrations 那一行。
--   要重建 station_license_state 的原因：它的 LATERAL 里是 SELECT * FROM station_license，99g / 99zj 在本迁移之后重跑过的库里，
--   * 展开时已包含 products，视图依赖这一列，不先删视图就删不掉列。重建期间（同一事务内）别的会话看不到中间状态。
--   6 参数 sign_project 本迁移没有改过，不用恢复。
--   备份表已存在（上一次回滚还没恢复）时 CREATE TABLE 报错、整段不生效：先处理掉旧备份再回滚，不会覆盖。
--   数据影响：回滚期间所有项目当作两个模块都开（旧代码不认模块）；回滚期间新追加的许可行没有 products。
--   之后重新上本迁移（列全是缺省 {energy,ops}）再执行下面的「恢复 SQL」，按 id + station_id 把 products 写回并删掉备份表；
--   回滚期间追加的行不在备份里，保持两个都开——只开了一个模块的项目若在回滚期间续过费，当前生效那行会变成两个都开，要平台核对后改回。
-- 回滚开始（去掉每行开头的「-- 」，整段在一个事务里执行；tests/test_license_products_db.py 去掉 BEGIN / COMMIT 两行后在不提交的事务里执行这一段）
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- CREATE TABLE license_products_backup_99zk AS SELECT id, station_id, products FROM station_license;
-- DROP VIEW IF EXISTS station_license_products;
-- DROP FUNCTION IF EXISTS sign_project(bigint, bigint, text, date, date, date, text[]);
-- DROP VIEW IF EXISTS station_license_state;
-- ALTER TABLE station_license DROP CONSTRAINT IF EXISTS station_license_products_chk;
-- ALTER TABLE station_license DROP COLUMN IF EXISTS products;
-- CREATE VIEW station_license_state AS
-- SELECT s.id AS station_id, l.id AS license_id, l.kind, l.starts_on, l.ends_on, l.note, l.created_by, l.created_at,
--        CASE WHEN l.id IS NULL THEN (CASE WHEN s.stage = 'lead' THEN 'not_activated' ELSE 'suspended' END)
--             WHEN l.kind = 'internal' THEN 'active'
--             WHEN l.ends_on - d.today > 30 THEN 'active'
--             WHEN l.ends_on >= d.today THEN 'expiring'
--             WHEN d.today - l.ends_on <= 15 THEN 'grace'
--             WHEN (l.ends_on + interval '6 months')::date < d.today THEN 'archive_due'
--             ELSE 'suspended' END AS state
-- FROM station s
-- CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS today) d
-- LEFT JOIN LATERAL (SELECT * FROM station_license x WHERE x.station_id = s.id ORDER BY x.id DESC LIMIT 1) l ON true;
-- GRANT SELECT ON station_license_state TO newco_api;
-- DO $$ BEGIN
--   IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_agent') THEN GRANT SELECT ON station_license_state TO newco_agent; END IF;
-- END $$;
-- DELETE FROM schema_migrations WHERE filename = '99zk-license-products.sql';
-- COMMIT;
-- 回滚结束（schema_migrations 表只在用过 scripts/migrate.sh 的库里有；没有这张表的库去掉最后的 DELETE 那一行）
-- 恢复开始（重新上本迁移之后执行；同样去掉每行开头的「-- 」，整段一个事务）
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- UPDATE station_license l SET products = b.products
-- FROM license_products_backup_99zk b WHERE b.id = l.id AND b.station_id = l.station_id;
-- DROP TABLE license_products_backup_99zk;
-- COMMIT;
-- 恢复结束
BEGIN;
SET LOCAL lock_timeout = '5s';

-- ---------- station_license 加列（常量缺省值只改目录，不重写表；现有行即两个都开） ----------
ALTER TABLE station_license ADD COLUMN IF NOT EXISTS products text[] NOT NULL DEFAULT '{energy,ops}';
COMMENT ON COLUMN station_license.products IS '这条许可包含的产品模块：energy 能源管理 / ops 设备运维（P1-11）。当前生效那一行的 products = 项目开通的模块';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'station_license_products_chk' AND conrelid = 'station_license'::regclass) THEN
        ALTER TABLE station_license ADD CONSTRAINT station_license_products_chk
            CHECK (array_ndims(products) = 1 AND cardinality(products) >= 1 AND products <@ ARRAY['energy', 'ops']::text[]);
    END IF;
END $$;

-- ---------- 当前生效许可的 products（依赖 station_license_state 选中的那一行） ----------
CREATE OR REPLACE VIEW station_license_products AS
SELECT v.station_id, v.license_id, l.products
FROM station_license_state v LEFT JOIN station_license l ON l.id = v.license_id;
COMMENT ON VIEW station_license_products IS '每站当前生效许可的产品模块（P1-11）；没有许可行时 license_id / products 为 NULL';
GRANT SELECT ON station_license_products TO newco_api;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'newco_agent') THEN
    GRANT SELECT ON station_license_products TO newco_agent;   -- 同 99g：AI 巡检读许可状态时一起读
  END IF;
END $$;

-- ---------- 标记已签合同（带模块）：7 参数版 ----------
-- 模块为空、有 energy / ops 以外的值 → invalid_parameter_value；其余错误同 6 参数版（99zj）。重复的值去掉，按 energy、ops 排序。
CREATE OR REPLACE FUNCTION sign_project(p_station bigint, p_actor bigint, p_contract_no text, p_signed_on date,
                                        p_starts_on date, p_ends_on date, p_products text[])
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    prods text[];
    lid bigint;
BEGIN
    prods := ARRAY(SELECT DISTINCT x FROM unnest(p_products) x ORDER BY x);
    IF p_products IS NULL OR array_ndims(p_products) <> 1 OR cardinality(prods) = 0
       OR NOT prods <@ ARRAY['energy', 'ops']::text[] THEN
        RAISE EXCEPTION 'products must be a non-empty subset of {energy,ops}' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    lid := sign_project(p_station, p_actor, p_contract_no, p_signed_on, p_starts_on, p_ends_on);
    UPDATE station_license SET products = prods WHERE id = lid;
    RETURN lid;
END $$;
REVOKE ALL ON FUNCTION sign_project(bigint, bigint, text, date, date, date, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sign_project(bigint, bigint, text, date, date, date, text[]) TO newco_api;

COMMIT;
