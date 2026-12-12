"""演示用的固定数据：报备单、型号、网关、总线、设备编码 / 名称 / 地址。README 的「照着填」表格和自测脚本都以这里为准。"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
PUMP_PROFILE = HERE / "水泵点表.json"

# 报备单的 city_code（市级区划码）：平台 P1-04 起必填，杭州 330100、宁波 330200
LICENSE = ("2026-12-05", "2027-12-04")   # 审核通过时的服务期

# 型号库（准备阶段建好、永久保留；重置不删）
BRANDS = [  # code, name, aliases
    ("keduyun", "刻度云", ["Keduyun"]),
    ("atlas_copco", "阿特拉斯·科普柯", ["Atlas Copco", "阿特拉斯"]),
    ("inovance", "汇川", ["Inovance", "汇川技术"]),
]
PREP_MODELS = [  # key, category, brand, model_no, name, rated, twin_template
    ("gw", "edge_gateway", "keduyun", "KD-EG100", "刻度云边缘网关 KD-EG100", {}, "gateway.sbc"),
    ("comp", "compressor", "atlas_copco", "GA37", "螺杆空压机 GA37（37 kW 定频）",
     {"rated_kw": 37, "fad_m3min": 7.0, "drive": "fixed", "load_mpa": 0.63, "unload_mpa": 0.70}, None),
    ("pt", "pressure_sensor", "rika", "RS-PM300", "压力变送器 PM300（0–1.6 MPa，4–20 mA）", {}, None),
    ("pump_b", "pump", "inovance", "MD500-4T7.5B", "变频冷却水泵 7.5 kW（汇川 MD500）", {"rated_kw": 7.5}, "pump.vsd"),
    # C 站（组态编辑器演示）：不接网关、没有点表的被测设备，只为让自动底图画出 空压机 → 储气罐 → 冷干机 → 过滤器 → 总管 → 车间
    ("dryer", "dryer", "atlas_copco", "FX6", "冷干机 FX6", {}, "dryer.refrigerated"),
    ("filter", "filter", "atlas_copco", "PD32", "精密过滤器 PD32", {}, "filter.line"),
]
# 上面两个型号要的设备类别（平台原来没有）：code, name；分组 空压站、角色 asset（被测设备）。已有就跳过
PREP_CATEGORIES = [("dryer", "冷干机"), ("filter", "过滤器")]
# 已有：正泰 DTSU666（全点表 v1 = 点表版本 1）、微雪 8CH（压力 0–1.6 MPa v1 = 点表版本 2）。
# 本地自测库里的 id 不一样：用环境变量 DEMO_METER_MODEL / DEMO_AI8_MODEL / DEMO_METER_PROFILE / DEMO_AI8_PROFILE 换掉，生产不用设
METER_MODEL, AI8_MODEL = int(os.environ.get("DEMO_METER_MODEL", 1)), int(os.environ.get("DEMO_AI8_MODEL", 2))
METER_PROFILE, AI8_PROFILE = int(os.environ.get("DEMO_METER_PROFILE", 1)), int(os.environ.get("DEMO_AI8_PROFILE", 2))

# 现场演示第 2 步新建的型号（重置会删）
LIVE_PUMP = {"category_code": "pump", "brand": "inovance", "model_no": "MD520-4T7.5B",
             "name": "变频冷却水泵 7.5 kW（汇川 MD520）", "rated": {"rated_kw": 7.5}, "twin_template": "pump.vsd",
             "variant": {"code": "modbus", "name": "Modbus-RTU 全点表"}}

SITES = {
    "live": {
        "agent": "demo-hz", "agent_login": ("demo-agent", "keduyun-demo-agent"),
        "app": {"customer_name": "杭州恒拓精密机械有限公司", "address": "浙江省杭州市余杭区仓前街道文一西路 1500 号", "city_code": "330100",
                "project_name": "恒拓精密 1 号空压站", "station_type": "air_compressor",
                "contact_name": "王工", "contact_phone": "13800138000", "note": "37 kW 螺杆机一台，带变频冷却水泵"},
        "dup": {"agent": "demo-hz2", "login": ("demo-agent2", "keduyun-demo-agent2"),
                "app": {"customer_name": "恒拓精密机械（杭州）有限公司", "address": "杭州市余杭区仓前街道文一西路1500号", "city_code": "330100",
                        "project_name": "恒拓空压站节能改造", "station_type": "air_compressor",
                        "contact_name": "李经理", "contact_phone": "13900139000"}},
        "asset_sn": {"gw": "VGW-A-0001", "comp": "GA37-A-0001", "pt": "PM300-A-0001", "pt2": "PM300-A-0002",
                     "meter": "DTSU-A-0001", "ai8": "AI8-A-0001"},
        "gateway_name": "1 号空压站网关", "sim_host": "192.168.77.10", "dir": "live",
        "pump_model": "MD520-4T7.5B", "twin_file": True,
    },
    "b": {
        "agent": "demo-hz", "agent_login": ("demo-agent", "keduyun-demo-agent"),
        "app": {"customer_name": "杭州东海汽车零部件有限公司", "address": "浙江省杭州市萧山区经济技术开发区建设一路 66 号", "city_code": "330100",
                "project_name": "演示工厂 B 空压站", "station_type": "air_compressor",
                "contact_name": "赵工", "contact_phone": "13700137000", "note": "备用演示站（演示工厂 B）"},
        "asset_sn": {"gw": "VGW-B-0001", "comp": "GA37-B-0001", "pt": "PM300-B-0001", "pt2": "PM300-B-0002",
                     "meter": "DTSU-B-0001", "ai8": "AI8-B-0001"},
        "gateway_name": "演示工厂 B 网关", "sim_host": "192.168.77.11", "dir": "b",
        "pump_model": "MD500-4T7.5B", "twin_file": True,
        "retired": True,   # 12-11 删站（delete-b.sh），由 C 站替代：prep 不再放它的设备库资产
    },
    # C = 组态编辑器演示站（12-11 起替代 B）。不装孪生图文件（编辑器不让编辑「由文件管」的站，C 要从自动底图开始编）；
    # 没有水泵（自动底图里水泵是一张通用卡片，不好看）；多一台冷干机、一个精密过滤器（不接网关、没有测点，只为把流程画完整）
    "c": {
        "agent": "demo-hz", "agent_login": ("demo-agent", "keduyun-demo-agent"),
        "app": {"customer_name": "宁波华晟机械有限公司", "address": "浙江省宁波市北仑区小港街道纬五路 88 号", "city_code": "330200",
                "project_name": "华晟机械 1 号空压站", "station_type": "air_compressor",
                "contact_name": "陈工", "contact_phone": "13600136000", "note": "组态编辑器演示站"},
        "asset_sn": {"gw": "VGW-C-0001", "comp": "GA37-C-0001", "pt": "PM300-C-0001", "pt2": "PM300-C-0002",
                     "meter": "DTSU-C-0001", "ai8": "AI8-C-0001"},
        "gateway_name": "华晟机械 1 号空压站网关", "sim_host": "192.168.77.12", "dir": "c",
        "pump_model": None, "twin_file": False,
        "extra_devices": [   # 按型号登记成客户自有设备（不接网关）；model = PREP_MODELS 的 key
            {"code": "d-01", "name": "1# 冷干机", "model": "dryer"},
            {"code": "f-01", "name": "精密过滤器", "model": "filter"},
        ],
    },
}

BUS = {"code": "com1", "driver": "modbus_tcp", "port": 502, "timeout_s": 1.0}   # params.host = 站的 sim_host

# 设备清单（顺序 = 现场添加顺序）。asset = 设备库里预先分配好的 SN 键；pump = 现场按型号登记客户设备（站的 pump_model 为空就不配）
DEVICES = [
    {"code": "c1", "name": "1# 空压机（GA37）", "asset": "comp"},
    {"code": "meter-c1", "name": "1# 空压机电表", "asset": "meter", "unit_id": 1, "profile_id": METER_PROFILE},   # 全点表 v1
    {"code": "ai8-01", "name": "压力采集模块（8CH）", "asset": "ai8", "unit_id": 2, "profile_id": AI8_PROFILE},   # 压力 0–1.6 MPa v1（罐压 + 出口）
    {"code": "pt-1", "name": "储气罐压力变送器", "asset": "pt"},
    {"code": "pt-2", "name": "出口总管压力变送器", "asset": "pt2"},
    {"code": "pump-1", "name": "1# 冷却水泵（变频）", "pump": True, "unit_id": 3},
]
# 后台补齐（界面填不了）：电表计量哪台、压变接在哪个采集模块、空压机额定参数
MEASURES = {"meter-c1": "c1"}
COMP_RATED = {"c1": {"rated_kw": 37, "fad_m3min": 7.0, "drive": "fixed", "load_mpa": 0.63, "unload_mpa": 0.70}}
