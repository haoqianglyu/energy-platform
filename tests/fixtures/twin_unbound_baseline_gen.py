"""过滤器、车间没绑测点的站：完整布局 + 完整实时响应的基线（F4a，#232 Codex 第 1 轮必须修 1）。

基线 twin_unbound_baseline.json 是在合并前的 fe8aa47c 上算出来冻结的；tests/test_twin_site.py 用当前代码按同样的输入再算一遍，
要求逐字段相同。重新生成（只在有意改变基线时）：

    git worktree add /tmp/twin-base fe8aa47c
    cd /tmp/twin-base && <venv>/bin/python <本仓库>/tests/fixtures/twin_unbound_baseline_gen.py > <本仓库>/tests/fixtures/twin_unbound_baseline.json

只依赖 fe8aa47c 上就有的纯函数，newco 从当前目录导入，不连库。两个站：手写旧格式（twin_demo_site.json）、新格式（下面的 V2）；
五种数据：正常、超时、断线、质量差、有告警。
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
V2 = {"schema": "newco.twin.site/2", "station": "st-v2", "assets": [
    {"id": "c1", "template": "compressor.screw", "name": "1# 空压机", "tag": "C-01", "device": "c1"},
    {"id": "v1", "template": "tank.vertical", "name": "储气罐", "tag": "V-01"},
    {"id": "f1", "template": "filter.line", "name": "精密过滤器", "tag": "F-01"},
    {"id": "ws", "template": "zone.workshop", "name": "车间"}],
    "bindings": {"c1": {"p_kw": "m1:p_total"}, "v1": {"p": "ai:p_tank"}}}
FILTER = {"id": "f-x", "type": "filter", "name": "前置过滤器", "tag": "F-09"}   # 手写旧格式的没绑点过滤器（演示站文件里没有）
DB = [{"code": "c1", "name": "1# 空压机", "kind": "compressor", "model": "SIM", "measures": None, "rated": {"rated_kw": 37, "drive": "fixed", "fad_m3min": 6.0}}]
CASES = {"normal": ("GOOD", 1.0), "stale": ("GOOD", 999.0), "open": ("BAD_OPEN", 1.0), "uncertain": ("UNCERTAIN", 1.0), "alarm": ("GOOD", 1.0)}


def compute() -> dict:
    sys.path.insert(0, os.getcwd())
    from newco import twin, twin_site
    old = json.loads((HERE / "twin_demo_site.json").read_text(encoding="utf-8"))
    old.pop("_source", None)
    old["devices"].append(FILTER)
    out = {}
    for name, raw in (("old", old), ("v2", twin_site.compile_site(V2, twin_site.load_templates()))):
        def refs(raw=raw):
            for d in raw["devices"]:
                for p in (d.get("points") or {}).values():
                    yield p["point"] if isinstance(p, dict) else p
        pts = sorted(set(refs()))
        lay = twin.resolve_layout(raw, DB, dict.fromkeys(pts, "active"))
        out[name] = {"layout": lay, "live": {}}
        for case, (q, age) in CASES.items():
            latest = {p: (0.6 if ":p_" in p and "total" not in p else 30.0, q, age, "active", 1) for p in pts}
            alarms = [] if case != "alarm" else [
                {"id": i, "active": True, "severity": sev, "title": f"告警 {s}", "desc": "说明", "time": "2026-12-15T00:00:00Z", "acked": False, "subject": s}
                for i, (s, sev) in enumerate((s, "critical" if n % 2 else "warning") for n, s in enumerate(
                    sorted({s for d in lay["devices"] for s in d.get("alarm_subjects", [])})))]
            out[name]["live"][case] = twin.build_live(lay, latest, gateway_online=case != "stale", gateway_age_s=age, diag_1h=None, alarms=alarms)
    return json.loads(json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    print(json.dumps({"_note": "fe8aa47c 上算出的基线，见 twin_unbound_baseline_gen.py", **compute()}, ensure_ascii=False, sort_keys=True, indent=1))
