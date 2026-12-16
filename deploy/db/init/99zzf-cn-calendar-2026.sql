-- 2026 年法定节假日和调休（cn_calendar）。提醒类规则的「工作日 / 休息日」按它算。
-- 来源：国务院办公厅关于2026年部分节假日安排的通知（国办发明电〔2025〕7号，2025-11-04）
--   https://www.gov.cn/zhengce/content/202511/content_7047090.htm
-- 一年一份：明年的通知（一般 11 月发）出来后，照这份加一个新文件，日期逐条对原文，不要推算。元旦假期从上一年 12 月底放起的年份，那几天要写进上一年的那份。
-- 可重复执行：这一年的先清掉再写；国务院临时改了安排，直接改这份，部署时会重跑。只动这一年，项目例外日（auto_calendar_day）不碰。
-- 反向 SQL：deploy/db/rollback/99zzf-cn-calendar-2026.sql。
BEGIN;
SET LOCAL lock_timeout = '3s';
DELETE FROM cn_calendar WHERE day BETWEEN '2026-01-01' AND '2026-12-31';
INSERT INTO cn_calendar (day, kind, note)
SELECT d::date, v.kind, v.note FROM (VALUES
    ('2026-01-01', '2026-01-03', 'holiday', '元旦'),
    ('2026-02-15', '2026-02-23', 'holiday', '春节'),
    ('2026-04-04', '2026-04-06', 'holiday', '清明节'),
    ('2026-05-01', '2026-05-05', 'holiday', '劳动节'),
    ('2026-06-19', '2026-06-21', 'holiday', '端午节'),
    ('2026-09-25', '2026-09-27', 'holiday', '中秋节'),
    ('2026-10-01', '2026-10-07', 'holiday', '国庆节'),
    ('2026-01-04', '2026-01-04', 'workday', '元旦调休'),
    ('2026-02-14', '2026-02-14', 'workday', '春节调休'),
    ('2026-02-28', '2026-02-28', 'workday', '春节调休'),
    ('2026-05-09', '2026-05-09', 'workday', '劳动节调休'),
    ('2026-09-20', '2026-09-20', 'workday', '国庆节调休'),
    ('2026-10-10', '2026-10-10', 'workday', '国庆节调休')
) AS v(d0, d1, kind, note), generate_series(v.d0::date, v.d1::date, interval '1 day') AS d;
COMMIT;
