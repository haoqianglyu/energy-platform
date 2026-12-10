-- P1-17：经销商贴牌（规划 3.7 第一步：登录后换牌）。产品决策：经销商 = 代理商（agent 表）；由平台开通；默认保留「技术支持：刻度云」，可按经销商关掉。
-- 内容：新表 agent_brand（和 agent 一对一，没有行 = 没开通）。只建表和授权，不动现有表和数据；默认没有任何行，现有页面不变。
--   logo_light / logo_dark / icon 直接存 bytea（图很小，不引入文件存储），只收 PNG：格式、字节数、像素尺寸由接口校验（newco/brand.py），
--   库里的 CHECK 只兜底字节数和文字长度。subdomain 第二期（按网址换登录页）才用，这一步接口不读不写。
-- 幂等：CREATE TABLE IF NOT EXISTS（约束随建表一起建，重跑不重复加）；COMMENT / GRANT 重复执行结果不变。整文件一个事务。
-- 锁：只建新表、给新表授权，不碰已有表（外键引用 agent / users 只在建表那一次对它们拿 SHARE ROW EXCLUSIVE 锁，瞬间完成）；
--   SET LOCAL lock_timeout = '5s'，拿不到锁放弃，scripts/migrate.sh 按 55P03 重试。排在最后，不会让别的文件级联重跑。
-- 库账号：newco_api 读全部列；写只给接口用到的列（不给 subdomain、不给 DELETE：删图 = 把列置空，关掉 = enabled = false）。
--   newco_agent（AI 巡检）不授权：提示词还没读品牌名（见 PR 说明）。
--
-- 注意：回滚会丢掉各代理商填的品牌设置和图片，先备份：pg_dump -t agent_brand --data-only > agent_brand-<日期>.sql（重新上线后可原样导回）。
-- 操作日志 audit_log 里的 brand.* 记录只追加、不删。旧代码配新库照常跑（旧代码不读这张表），所以回滚 SQL 不是必须的，执行前要把关人确认。
-- 回滚（不放在 deploy/db/init/ 里；先按 DEPLOYED 回退代码，再用 psql -v ON_ERROR_STOP=1 执行）：
--   BEGIN;
--   SET LOCAL lock_timeout = '5s';
--   DROP TABLE IF EXISTS agent_brand;
--   DELETE FROM schema_migrations WHERE filename = '99zp-agent-brand.sql';
--   COMMIT;
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS agent_brand (
    agent_id        bigint PRIMARY KEY REFERENCES agent(id) ON DELETE CASCADE,
    enabled         boolean NOT NULL DEFAULT false,
    brand_name      text NOT NULL DEFAULT '' CHECK (char_length(brand_name) <= 20),
    tagline         text CHECK (char_length(tagline) <= 40),
    logo_light      bytea CHECK (octet_length(logo_light) <= 262144),
    logo_dark       bytea CHECK (octet_length(logo_dark) <= 262144),
    icon            bytea CHECK (octet_length(icon) <= 262144),
    support_name    text CHECK (char_length(support_name) <= 40),
    support_phone   text CHECK (char_length(support_phone) <= 20),
    support_email   text CHECK (char_length(support_email) <= 100),
    support_hours   text CHECK (char_length(support_hours) <= 40),
    show_powered_by boolean NOT NULL DEFAULT true,
    subdomain       text UNIQUE,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      bigint REFERENCES users(id),
    CONSTRAINT agent_brand_enabled_name_chk CHECK (NOT enabled OR brand_name <> '')
);
COMMENT ON TABLE agent_brand IS '经销商（代理商）贴牌设置（P1-17）：开通后，该代理商名下项目的账号登录后看到这里的名称 / logo / 客服；没有行 = 没开通';
COMMENT ON COLUMN agent_brand.enabled IS '是否开通贴牌，只有平台管理员能改';
COMMENT ON COLUMN agent_brand.logo_light IS '浅色底 logo，PNG（格式 / 大小 / 尺寸由接口校验）';
COMMENT ON COLUMN agent_brand.logo_dark IS '深色底 logo，PNG';
COMMENT ON COLUMN agent_brand.icon IS '方形小图标，PNG';
COMMENT ON COLUMN agent_brand.show_powered_by IS '是否显示「技术支持：刻度云」（缺省显示）';
COMMENT ON COLUMN agent_brand.subdomain IS '第二期按网址换登录页用，现在不读不写';

GRANT SELECT ON agent_brand TO newco_api;
GRANT INSERT (agent_id, enabled, brand_name, tagline, logo_light, logo_dark, icon, support_name, support_phone, support_email,
              support_hours, show_powered_by, updated_at, updated_by),
      UPDATE (enabled, brand_name, tagline, logo_light, logo_dark, icon, support_name, support_phone, support_email,
              support_hours, show_powered_by, updated_at, updated_by) ON agent_brand TO newco_api;

COMMIT;
