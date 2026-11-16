-- 第 17 段：平台设置（一期只有「服务联系方式」四项可在界面上改）。可重复执行。
-- 键是代码里的白名单（newco/api_settings.py EDITABLE）；没有的键按空字符串处理，不预置行。
CREATE TABLE IF NOT EXISTS platform_setting (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by bigint REFERENCES users(id)
);
GRANT SELECT, INSERT, UPDATE ON platform_setting TO newco_api;   -- 不给 DELETE
