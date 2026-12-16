-- 2027 年法定节假日和调休（cn_calendar）。提醒类规则的「工作日 / 休息日」按它算。
-- 来源：国务院办公厅关于2027年部分节假日安排的通知（国办发明电〔2026〕10号，2026-11-05）
--   https://www.gov.cn/zhengce/content/202611/content_7085101.htm
-- 一年一份：明年的通知（一般 11 月发）出来后，照这份加一个新文件，日期逐条对原文，不要推算。元旦假期从上一年 12 月底放起的年份，那几天要写进上一年的那份。
-- 可重复执行：这一年的先清掉再写；国务院临时改了安排，直接改这份，部署时会重跑。只动这一年，项目例外日（auto_calendar_day）不碰。
-- 反向 SQL：deploy/db/rollback/99zzg-cn-calendar-2027.sql。
BEGIN;
SET LOCAL lock_timeout = '3s';
DELETE FROM cn_calendar WHERE day BETWEEN '2027-01-01' AND '2027-12-31';
INSERT INTO cn_calendar (day, kind, note)
SELECT d::date, v.kind, v.note FROM (VALUES
    ('2027-01-01', '2027-01-03', 'holiday', '元旦'),
    ('2027-02-05', '2027-02-13', 'holiday', '春节'),
    ('2027-04-03', '2027-04-05', 'holiday', '清明节'),
    ('2027-05-01', '2027-05-05', 'holiday', '劳动节'),
    ('2027-06-09', '2027-06-09', 'holiday', '端午节'),
    ('2027-09-15', '2027-09-15', 'holiday', '中秋节'),
    ('2027-10-01', '2027-10-07', 'holiday', '国庆节'),
    ('2027-01-31', '2027-01-31', 'workday', '春节调休'),
    ('2027-02-14', '2027-02-14', 'workday', '春节调休'),
    ('2027-05-08', '2027-05-08', 'workday', '劳动节调休'),
    ('2027-09-26', '2027-09-26', 'workday', '国庆节调休'),
    ('2027-10-09', '2027-10-09', 'workday', '国庆节调休')
) AS v(d0, d1, kind, note), generate_series(v.d0::date, v.d1::date, interval '1 day') AS d;
COMMIT;
