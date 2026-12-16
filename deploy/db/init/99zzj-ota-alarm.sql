-- 网关远程升级：「已经确认成功、后来又反复崩溃自动换回旧版本」的也能开告警 ota_failed。可重复执行。
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE OR REPLACE FUNCTION raise_ota_alarm(p_target_id bigint, p_descr text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE r record;
BEGIN
    SELECT t.gateway_id, g.tenant_id, g.station_id INTO r FROM gateway_rollout_target t JOIN gateway g ON g.id = t.gateway_id
    WHERE t.id = p_target_id AND (t.status IN ('rolled_back', 'failed', 'timeout')
                                  OR (t.status = 'confirmed' AND t.report->>'result' = 'emergency_fallback'));
    IF NOT FOUND THEN
        RAISE EXCEPTION '升级目标 % 没有失败，不能开告警', p_target_id USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, descr, started_at, module)
    VALUES (r.tenant_id, r.station_id, 'ota_failed', r.gateway_id, 'warning', '网关升级失败', left(coalesce(p_descr, ''), 500), now(), 'platform')
    ON CONFLICT (station_id, rule, subject) WHERE ended_at IS NULL
    DO UPDATE SET descr = EXCLUDED.descr, updated_at = now();
END $$;
COMMIT;
