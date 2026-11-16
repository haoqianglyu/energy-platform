-- 站房类型字典（列表分页规范 §8.1 P7）。整文件事务，可重复执行。
-- 锁定规则同设备类别：被项目（station）或报备单引用后不能改编码、不能删，只能改名称 / 排序 / 停用。锁定状态由接口实时算（EXISTS），外键兜底。
BEGIN;
SET LOCAL lock_timeout = '5s';   -- 加外键要锁 station / project_application：拿不到锁就失败重跑，不排队堵住线上读写
CREATE TABLE IF NOT EXISTS station_type (
    code       text PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]{1,39}$'),
    name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 40),
    sort       int  NOT NULL DEFAULT 0,
    status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE station_type IS '站房类型字典（只是显示用的分类，不决定工艺图 / 场景）';

-- 种子 = 原 STATION_TYPES 三行，只在字典为空（首次建表）时写入：重跑不覆盖界面上改过的名称 / 排序，也不会把改过编码的种子按旧编码补回来
INSERT INTO station_type (code, name, sort)
SELECT * FROM (VALUES ('air_compressor', '空压站', 10), ('chiller', '冷站', 20), ('other', '其他', 30)) v(code, name, sort)
WHERE NOT EXISTS (SELECT 1 FROM station_type);

-- 加外键前先查有没有字典以外的值：有就中止并列出（人工决定归到 other 还是新增类型，不自动造脏字典项）
DO $$
DECLARE bad text;
BEGIN
    SELECT string_agg(DISTINCT v, ', ') INTO bad FROM (
        SELECT station_type AS v FROM station WHERE station_type IS NOT NULL
        UNION ALL SELECT station_type FROM project_application) x
    WHERE NOT EXISTS (SELECT 1 FROM station_type t WHERE t.code = x.v);
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION '99s: station / project_application 里有站房类型字典以外的值：%（先补字典或改数据再跑）', bad;
    END IF;
END $$;

ALTER TABLE project_application DROP CONSTRAINT IF EXISTS project_application_type_chk;   -- 外键取代写死的 CHECK
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'station_station_type_fk' AND conrelid = 'station'::regclass) THEN
        ALTER TABLE station ADD CONSTRAINT station_station_type_fk FOREIGN KEY (station_type)
            REFERENCES station_type (code) ON UPDATE RESTRICT ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'project_application_station_type_fk' AND conrelid = 'project_application'::regclass) THEN
        ALTER TABLE project_application ADD CONSTRAINT project_application_station_type_fk FOREIGN KEY (station_type)
            REFERENCES station_type (code) ON UPDATE RESTRICT ON DELETE RESTRICT;
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS station_station_type_idx ON station (station_type);
CREATE INDEX IF NOT EXISTS project_application_station_type_idx ON project_application (station_type);
COMMENT ON COLUMN station.station_type IS '站房类型编码，外键 station_type(code)';

GRANT SELECT, INSERT, UPDATE ON station_type TO newco_api;   -- 不给 DELETE：只停用不删
REVOKE DELETE ON station_type FROM newco_api;
COMMIT;
