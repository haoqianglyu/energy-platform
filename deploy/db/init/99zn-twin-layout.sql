-- 组态孪生图 PR-3（计划 §4.2、§4.5）：孪生图版本表 twin_layout_version（不可变）+ 每站当前发布版本和草稿 twin_layout。
-- 整文件一个事务，可重复执行（scripts/migrate.sh 级联时会重跑）：建表 IF NOT EXISTS、触发器先 DROP IF EXISTS 再建、GRANT 重复执行不变；
-- 不动已有表的数据。
--
-- 约束：
--   版本行只增不改（触发器拒 UPDATE / DELETE，同 gateway_config_guard）；回滚 = 用旧内容发一个新版本（rollback_of 指向它）。
--   版本 / 每站一行的 (tenant_id, station_id) 必须是 station 里的同一对（复合外键）；published_id、draft_base_id、rollback_of 指向的
--   版本必须是本站的（复合外键 (station_id, *) → twin_layout_version (station_id, id)，别站的版本挂不上来）。
--   content / draft 是 JSON 对象，各 512 KB 上限；有草稿就要有 draft_mode，反之亦然。
-- 读：api._twin_layout 按「数据库已发布 > 仓库文件 > config-local > 自动底图」读（newco/twin_store.py）；表不存在 / 读失败按没有处理。
-- 锁：新外键要 station、users 的 SHARE ROW EXCLUSIVE 锁（挡写不挡读，毫秒级）；开头一次拿齐、不升级。拿不到 5 秒放弃，
--   migrate.sh 按 55P03 重试。不碰 telemetry / device / point，不挡 ingest。
-- 授权：只给 newco_api（读写接口在 PR-4 用：版本只 SELECT / INSERT；每站一行 SELECT / INSERT，UPDATE 只给发布 / 草稿那几列，
--   改不了 station_id / tenant_id；都不给 DELETE）。
--   newco_agent 不授权（AI 巡检不读孪生布局，计划 §9.2 第 3 条）。
-- 回滚：反向 SQL 在 deploy/db/rollback/99zn-twin-layout.sql（不放 deploy/db/init/，否则会被当正向迁移执行）；先按 DEPLOYED 回退
--   代码，再用 psql -v ON_ERROR_STOP=1 执行。没有别的表引用这两张表。
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE station, users IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS twin_layout_version (
    id          bigserial PRIMARY KEY,
    tenant_id   text   NOT NULL,
    station_id  bigint NOT NULL,
    seq         int    NOT NULL CHECK (seq >= 1),
    mode        text   NOT NULL CHECK (mode IN ('overlay', 'full')),
    content     jsonb  NOT NULL CHECK (jsonb_typeof(content) = 'object' AND pg_column_size(content) <= 524288),
    rollback_of bigint,                                         -- 回滚：用这个旧版本（本站的）的内容发的新版本
    note        text   NOT NULL DEFAULT '' CHECK (length(note) <= 200),
    created_by  bigint REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (station_id, seq),
    UNIQUE (station_id, id),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    FOREIGN KEY (station_id, rollback_of) REFERENCES twin_layout_version (station_id, id)
);

CREATE TABLE IF NOT EXISTS twin_layout (
    station_id    bigint PRIMARY KEY,
    tenant_id     text   NOT NULL,
    published_id  bigint,                                       -- NULL = 没发布过（或已撤回）→ 走文件 / 自动图
    draft         jsonb  CHECK (draft IS NULL OR (jsonb_typeof(draft) = 'object' AND pg_column_size(draft) <= 524288)),
    draft_mode    text   CHECK (draft_mode IN ('overlay', 'full')),
    draft_base_id bigint,                                       -- 草稿是从哪个版本改出来的
    draft_rev     int    NOT NULL DEFAULT 0 CHECK (draft_rev >= 0),   -- 乐观锁：保存时带上，不一致 → 409（PR-4）
    draft_by      bigint REFERENCES users(id),
    draft_at      timestamptz,
    CHECK ((draft IS NULL) = (draft_mode IS NULL)),
    FOREIGN KEY (tenant_id, station_id) REFERENCES station (tenant_id, id),
    FOREIGN KEY (station_id, published_id) REFERENCES twin_layout_version (station_id, id),
    FOREIGN KEY (station_id, draft_base_id) REFERENCES twin_layout_version (station_id, id)
);

-- 版本不可变：改、删一律拒
CREATE OR REPLACE FUNCTION twin_layout_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '孪生图版本发布后不可修改或删除' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS twin_layout_version_guard ON twin_layout_version;
CREATE TRIGGER twin_layout_version_guard BEFORE UPDATE OR DELETE ON twin_layout_version
    FOR EACH ROW EXECUTE FUNCTION twin_layout_version_guard();

GRANT SELECT, INSERT ON twin_layout_version TO newco_api;
GRANT USAGE ON SEQUENCE twin_layout_version_id_seq TO newco_api;
GRANT SELECT, INSERT ON twin_layout TO newco_api;
-- UPDATE 按列给（不含 station_id / tenant_id）。先撤整表 UPDATE（PG 撤表级权限时连同各列权限一起撤）再按列授，重跑结果相同
REVOKE UPDATE ON twin_layout FROM newco_api;
GRANT UPDATE (published_id, draft, draft_mode, draft_base_id, draft_rev, draft_by, draft_at) ON twin_layout TO newco_api;
COMMIT;
