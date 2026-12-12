-- P2-32 自定义点（x_）：名称、单位归点表管，配入 / 换点表版本时由 api 写进 point（newco/api_admin_devcfg._precreate_points 的
-- INSERT … ON CONFLICT DO UPDATE SET name, unit）。只放开这两列；标准点照旧 DO NOTHING，不改。幂等。
GRANT UPDATE (name, unit) ON point TO newco_api;
