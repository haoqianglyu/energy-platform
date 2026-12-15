# 型号与点表规范

型号库里的每个型号、每份点表（`model_profile.content`，结构同 `config/pointmap.yaml` 的一个模板）都按这份规范写。
它也是自动检查 `newco/profile_lint.py` 的规则来源：改规则时，这份文档、`newco/device_types.py` 的字典和 lint 快照
`tests/fixtures/profile_lint_pointmap.json` 在同一个 PR 里一起改。

来源：会后需求规划 4.4（条目 6）；拆分见第二期规划 P2-08a。

## 检查结果的两级

- **错误（error）**：不合规范。提交公共库、AI 导入时拦（P2-09a / P2-28 起）；发布时默认不拦，开关 `PROFILE_LINT_ENFORCE=1` 才拦。
- **提醒（warn）**：给审核人和录入人看，不拦。

检查结果每条是 `{rule, level, where, msg}`：`rule` 是下面各项里的规则名，`where` 指出位置（`content` 整份、`points` 测点清单、
`points[i]` 第 i 个测点、`manual` 出处）。开关 `PROFILE_LINT=1` 时型号详情接口的每个点表版本带 `lint` 字段。

## 规范（八项）

| # | 项 | 规则 | 怎么检查 |
|---|---|---|---|
| 1 | 命名 | 型号按铭牌写（真实厂家型号，用法放 variant，不写进型号号）；品牌从品牌字典里选；系列和规格分开 | 人工审核；型号号归一后同品牌唯一由库约束兜底 |
| 2 | 标准点名 | 测点 key 必须在标准字典里（`device_types.keys()`：`KEYS` 加上已打开开关的 `GATED_KEYS`），同一份点表不重复；要新增 key 先在字典登记 | 发布校验（`validate`，错误） |
| 3 | 必填点 | 每个类别必须有的标准测点，见下表 | `required_key`，错误 |
| 4 | 单位 | 和标准字典里的单位完全一致 | 发布校验（`validate`，错误） |
| 5 | 量程 | 每个模拟量测点写量程 `range: [下限, 上限]`，下限小于上限；带换算 `convert.out: [下限, 上限]`（如 4–20 mA 变送器）的算已写。开关量、状态 / 故障码、累计计数器、模式 / 档位不要求（`device_types.NO_RANGE_KEYS`） | 没写：`range_missing`，提醒；写了但形状不对：发布校验（`validate`，错误） |
| 6 | 寄存器 | 地址落在轮询块（`polls`）范围内；同一功能码下不重叠；每块不超过 125 个寄存器；轮询块和测点数不超过网关上限；倍率不为 0 | 发布校验（`validate`，错误） |
| 7 | 出处 | `manual` 写手册名称和版本（例如「××变频器用户手册 V1.0 附录 Modbus 通讯协议」） | 没写：`manual_missing`，提醒；看不出版本（没有 V1 / Rev.2 / 版本 / 第 N 版 / 年份）：`manual_version`，提醒 |
| 8 | 默认告警 | 告警引用的测点在本点表里；比较符是 `>` `>=` `<` `<=`；默认阈值在可调范围 `bounds` 内 | 发布校验（`validate`，错误） |

**量程、出处平时是提醒，提交公共库时是错误**（P2-09a，`newco/model_review.py`）：没写量程（`range_missing`）、没写出处（`manual_missing`）的提交不了；
看不出手册版本（`manual_version`）仍只提醒。`lint()` 本身的级别不变：现有点表几乎都没写量程、多数没写出处（见下面的快照），
定成错误的话 `PROFILE_LINT_ENFORCE` 一开就全拦。

发布校验（`newco/registry.py` 的 `validate_profile`）报的每一条问题都归为错误，规则名 `validate`，原文照搬。这份规范不改发布校验本身。

## 必填点（第 3 项）

字典在 `newco/device_types.py` 的 `REQUIRED_KEYS`，按型号类别（`device_model.category_code`；`pointmap.yaml` 模板头的
`category`，缺省取 `type`）。

| 类别 | 必填测点 |
|---|---|
| 电表 `power_meter` | `p_total` 总有功功率、`energy_imp_kwh` 正向有功总电能 |
| 温湿度传感器 `th_sensor` | `temp_c` 温度、`rh_pct` 相对湿度 |
| 流量计 `flow_meter` | `flow_m3h` 瞬时流量 |
| 智能插座 `smart_plug` | `power_on` 通断 |
| 变频器 `vfd` | `run` 运行、`freq_hz` 输出频率 |
| 冷机 `chiller` | `run` 运行、`chw_supply_c` 冷冻水供水温度、`chw_return_c` 冷冻水回水温度 |
| 房间温控器 `room_thermostat` | `temp_c` 室温、`room_sp_c` 设定温度、`on_off` 开关、`hvac_mode` 运行模式、`fan_speed` 风速（`device_types.THERMOSTAT_KEYS`）|

电表的反向有功电能用 `energy_exp_kwh`（累计量，选填）；用能分析只按正向 `energy_imp_kwh` 算。手册里的「总 / 组合有功电能」
各厂算法不同（正加反或正减反），没有标准测点，不要填到这两个点上。

其余类别暂不查必填点：采集模块、LoRa 采集节点是通用采集件，测什么看现场接线；压力变送器测的是储气罐还是出口压力因站而异；
空压机、水泵、冷却塔、电源暂时没有点表；网关不挂点表。

房间温控器的 4 个新点（`room_sp_c` 等）在开关 `CATEGORY_FORMS` 后面（`device_types.GATED_KEYS`）。开关关着时它们不在标准 key 字典里，
发布校验照旧报「不在标准 key 字典」，所以必填点只查当前字典里有的：关时温控器只要求 `temp_c`，开时 5 个都要求。
`on_off`、`hvac_mode`、`fan_speed` 是开关量 / 档位，不要求量程；`room_sp_c` 要写量程。

## 现有点表的检查结果

`config/pointmap.yaml` 每个模板的检查结果是快照 `tests/fixtures/profile_lint_pointmap.json`，测试逐条对照。
重生成：`python -m newco.profile_lint > tests/fixtures/profile_lint_pointmap.json`，diff 里就能看出规则变动影响了哪些现有点表。
现有点表没有错误级，只有量程和出处两类提醒。

## 不在这份规范里

- 默认告警字段名前后端不一致（前端读 `clear` / `severity`，后端认 `hysteresis` / `level`）：单独的小 PR（P2-08b）。
- 实测取证的门槛（有效数据占比、量程内比例）：P2-09a 做成配置。
