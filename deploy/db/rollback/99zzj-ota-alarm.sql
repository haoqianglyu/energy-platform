-- 99zzj-ota-alarm.sql 的反向 SQL：raise_ota_alarm 换回 99zzi 里的样子。先回退代码并部署（SERVICES 要带 configd），再执行：
--   docker compose exec -T db psql -X -v ON_ERROR_STOP=1 -U postgres -d newco < 99zzj-ota-alarm.sql
-- 要把整个远程升级的表也去掉的，接着执行 99zzi 的那份；只执行 99zzi 的也行，它会连这个函数一起删。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE OR REPLACE FUNCTION raise_ota_alarm(p_target_id bigint, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    SELECT t.gateway_id, g.tenant_id, g.station_id INTO r FROM gateway_rollout_target t JOIN gateway g ON g.id = t.gateway_id
    WHERE t.id = p_target_id AND t.status IN ('rolled_back', 'failed', 'timeout');
    IF NOT FOUND THEN
        RAISE EXCEPTION '升级目标 % 不在 rolled_back / failed / timeout', p_target_id USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, 'ota_failed', r.gateway_id, 'warning', '网关升级失败', left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;
DELETE FROM schema_migrations WHERE filename = '99zzj-ota-alarm.sql';
COMMIT;
