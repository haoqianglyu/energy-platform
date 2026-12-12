-- P2-11a：设备别名（第二期 AI 问询，规划 phase2-model-ai.md 2.4 节；原始规划 4.5）。
-- 内容：新表 device_alias（一台设备可有多个别名：手工加的 manual、问答里用户点选候选后学来的 learned）和归一函数 device_alias_norm。
--   只建新表、新函数和授权，不动现有表和数据；默认没有任何行，现有页面和接口不变。接口由 AI_CHAT 开关管（关时 404，newco/api_admin_alias.py）。
-- 归一规则（同一台设备下按归一后的值唯一；Python 一侧 newco/devalias.py 的 norm() 逐字相同，tests/test_device_alias_db.py 拿同一批样例对拍）：
--   1. 全角转半角：U+FF01–U+FF5E 减 0xFEE0，全角空格 U+3000 → 半角空格；
--   2. 小写：只把 ASCII A–Z 转成 a–z（不用 lower()：它跟库的排序规则走，库和 Python 对非 ASCII 字母的大小写可能不一样）；
--   3. 去掉首尾半角空格。中间的空格、中文数字（「二号」）、拼音不在这里处理，留给 P2-11b 找设备打分。
--   alias_norm 是 STORED 生成列：以后改规则（函数体）时存量行不会自动重算，必须另写迁移 UPDATE device_alias SET alias = alias 重算，
--   并先处理按新规则会撞唯一约束的行。
-- 长度：alias 1–40 个字符（接口另外去首尾空白、拒控制字符）；归一后不能为空。
-- 幂等：CREATE OR REPLACE FUNCTION / CREATE TABLE IF NOT EXISTS（约束和唯一索引随建表一起建）；COMMENT / GRANT 重复执行结果不变。整文件一个事务。
-- 锁：建表时外键对 device（ON DELETE CASCADE）、users 各拿一次 SHARE ROW EXCLUSIVE 锁（挡写不挡读，瞬间完成）；
--   SET LOCAL lock_timeout = '5s'，拿不到锁放弃、整个事务中止，scripts/migrate.sh 按 55P03 重试。排在最后，不会让别的文件级联重跑。
--   新表是空的，外键随建表一起加（没有存量行要校验，不用 NOT VALID 再 VALIDATE）。
-- 库账号：newco_api 查询、按列插入（device_id、alias、source、created_by）、删除；不给 UPDATE（改别名 = 删了重加）。
--   learned 以后也由 api 写（P2-12b：用户点了候选，api 写一行），所以这里一并给了。newco_agent（AI 容器）暂不授权（P2-11b / 12a 再按需加）。
-- 反向 SQL：deploy/db/rollback/99zq-device-alias.sql（先备份再删表）。
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE OR REPLACE FUNCTION device_alias_norm(s text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
    SELECT btrim(translate(coalesce(string_agg(
               CASE WHEN ascii(ch) BETWEEN 65281 AND 65374 THEN chr(ascii(ch) - 65248)
                    WHEN ascii(ch) = 12288 THEN ' '
                    ELSE ch END, '' ORDER BY i), ''),
           'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), ' ')
    FROM regexp_split_to_table(s, '') WITH ORDINALITY AS t(ch, i)
$$;
COMMENT ON FUNCTION device_alias_norm(text) IS '设备别名归一（P2-11a）：全角转半角、ASCII 小写、去首尾空格；和 newco/devalias.py 的 norm() 逐字相同';

CREATE TABLE IF NOT EXISTS device_alias (
    id          bigserial PRIMARY KEY,
    device_id   bigint NOT NULL REFERENCES device(id) ON DELETE CASCADE,
    alias       text NOT NULL CHECK (char_length(alias) BETWEEN 1 AND 40),
    alias_norm  text GENERATED ALWAYS AS (device_alias_norm(alias)) STORED,
    source      text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'learned')),
    created_by  bigint REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT device_alias_norm_chk CHECK (alias_norm <> ''),
    CONSTRAINT device_alias_device_norm_key UNIQUE (device_id, alias_norm)
);
COMMENT ON TABLE device_alias IS '设备别名（P2-11a）：AI 问询找设备时和名称、位号一起比对；同一台设备下按 alias_norm 唯一';
COMMENT ON COLUMN device_alias.alias IS '别名原文（去了首尾空白），界面显示用';
COMMENT ON COLUMN device_alias.alias_norm IS '归一后的别名（device_alias_norm），查重和匹配用';
COMMENT ON COLUMN device_alias.source IS 'manual = 管理平台手工加；learned = 问答里用户点选候选后学来的（不用确认，立即生效，可删）';
COMMENT ON COLUMN device_alias.created_by IS '谁加的（learned 时是点选候选的用户）';

GRANT SELECT, DELETE ON device_alias TO newco_api;
GRANT INSERT (device_id, alias, source, created_by) ON device_alias TO newco_api;
GRANT USAGE ON SEQUENCE device_alias_id_seq TO newco_api;

COMMIT;
