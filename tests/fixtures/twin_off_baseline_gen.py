"""孪生布局「开关关」基线（组态孪生图 PR-2 评审第 1 轮必须修 2）：一份手写旧格式布局走 api._twin_layout + build_live 的完整输出。

基线 twin_off_baseline.json 是在合并前的 96cf2e0 上算出来冻结的；tests/test_twin_reconcile.py 用当前代码按同样的输入再算一遍，
要求逐字段相同。重新生成（只在有意改变基线时）：

    git worktree add /tmp/twin-base 96cf2e0
    cd /tmp/twin-base && <venv>/bin/python <本仓库>/tests/fixtures/twin_off_baseline_gen.py > <本仓库>/tests/fixtures/twin_off_baseline.json

本文件只依赖 96cf2e0 上就有的接口（api._twin_layout、twin.build_live、cfglocal.twin_file），newco 从当前目录导入。
输入：演示工厂 B 的手写布局（twin_demo_site.json）再加 4 个没绑测点的 sensor / panel / module / lora_gw 节点、一个引用
已移出设备和测点的节点；不连库（假连接只回这三句 SQL 要的行）。
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ST = {"id": 7, "code": "st-demo-b", "name": "演示工厂 B", "tenant_id": "t-demo"}
EXTRA = [{"id": "s-x", "type": "sensor", "name": "未接温度"}, {"id": "pb-x", "type": "panel", "name": "未接配电箱", "tag": "AP-9"},
         {"id": "ai-x", "type": "module", "name": "未接模块"}, {"id": "lg-x", "type": "lora_gw", "name": "未接 LoRa 网关"},
         {"id": "old", "type": "sensor", "device": "old-1", "name": "已移出的传感器", "points": {"t": "old-1:temp_c"}}]
# 设备行：code, name, kind, model, rated, measures, retired（96cf2e0 读前 7 列，当前代码另读 device_type / twin_template / role）
DEVS = [("c1", "1# 空压机", "compressor", "SIM", {"rated_kw": 37, "drive": "fixed", "fad_m3min": 6.0}, None, False, "compressor", None, "asset"),
        ("meter-c1", "1# 电表", "meter", None, {}, "c1", False, "power_meter", None, "acq"),
        ("ai8-01", "采集模块", "ai_module", None, {}, None, False, "ai_module", None, "acq"),
        ("pt-1", "罐压变送器", "sensor", None, {}, None, False, "pressure_sensor", None, "acq"),
        ("pt-2", "总管变送器", "sensor", None, {}, None, False, "pressure_sensor", None, "acq"),
        ("pump-1", "冷却水泵", "other", None, {}, None, False, "pump", None, "asset"),
        ("old-1", "旧传感器", "sensor", None, {}, None, True, "th_sensor", None, "acq")]
PTS = [("meter-c1", "p_total", "active", False), ("meter-c1", "energy_imp_kwh", "active", False), ("ai8-01", "p_tank", "active", False),
       ("ai8-01", "p_outlet", "active", False), ("pump-1", "run", "active", False), ("pump-1", "freq_hz", "active", False),
       ("pump-1", "p_total", "active", False), ("pump-1", "p_discharge", "pending", False), ("old-1", "temp_c", "active", True)]
LATEST = {"meter-c1:p_total": (30.0, "GOOD", 1.0, "active"), "ai8-01:p_tank": (0.62, "GOOD", 1.0, "active"),
          "ai8-01:p_outlet": (0.58, "GOOD", 2.0, "active"), "pump-1:run": (1.0, "GOOD", 1.0, "active"),
          "pump-1:freq_hz": (42.5, "GOOD", 1.0, "active")}


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        rows = PTS if "FROM point" in sql else DEVS if "FROM device" in sql else [(None,)]
        return mock.Mock(fetchall=lambda: rows, fetchone=lambda: rows[0])


def layout_doc() -> dict:
    raw = json.loads((HERE / "twin_demo_site.json").read_text(encoding="utf-8"))
    raw.pop("_source", None)
    raw["devices"] += EXTRA
    return raw


def compute() -> dict:
    sys.path.insert(0, os.getcwd())
    from newco import api, cfglocal, twin
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / f"{ST['code']}.json"
        f.write_text(json.dumps(layout_doc(), ensure_ascii=False), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(cfglocal, "twin_file", return_value=f), \
                mock.patch.object(api, "pool", mock.Mock(connection=lambda *a, **k: _Conn())), \
                mock.patch.object(api, "station_simulated", return_value=False):
            lay = api._twin_layout(ST)
    live = twin.build_live(lay, LATEST, gateway_online=True, gateway_age_s=1.5, diag_1h=None, alarms=[])
    return json.loads(json.dumps({"layout": lay, "live": live}, ensure_ascii=False, default=str))


if __name__ == "__main__":
    print(json.dumps({"_note": "96cf2e0 上算出的基线，见 twin_off_baseline_gen.py", **compute()}, ensure_ascii=False, indent=1, sort_keys=True))
