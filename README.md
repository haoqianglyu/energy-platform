# newco-platform：空压站 AI 节能实验平台

方案见 [docs-plan-v2.md](docs-plan-v2.md)。当前进度：**第 1 周最细竖切**。

```
simulator (Modbus TCP :5020, 3 台定频机 + 3 块三相表 + 8CH 压力)
   │ FC3/FC4 只读
collector (轮询 → 换算 → ts + session_uuid + seq → JSON)
   │ MQTT QoS1  v1/{tenant}/{site}/{gateway}/telemetry
mosquitto (只在 compose 内网，1883，密码 + ACL)
   │
ingest (同一事务：ingest_batch 去重 + COPY telemetry → 提交后才回 PUBACK)
   │
timescaledb (PG16，hypertable，不暴露端口)
   │
api (FastAPI，只读账号) ── caddy :80 ── 浏览器（前端 web/dist + 验证页 /verify.html）
```

## 怎么起

服务器：`ssh newco-hk`，代码在 `/opt/newco`（由开发机 rsync 过去，服务器上不放 .git）。

```bash
# 开发机上，一键同步 + 构建 + 启动（首次会自动生成 /opt/newco/.env，随机密码，权限 600）
sh scripts/deploy.sh

# 或者在服务器上手动
cd /opt/newco
sh scripts/init-secrets.sh                      # 只在 .env 不存在时生成
docker compose --profile sim up -d --build      # 含模拟器 + collector
docker compose up -d                            # 不带 profile：只起云端部分（collector 搬到树莓派后用这个）
```

- `.env` 只在服务器上，不进 git；字段见 `.env.example`。改密码后要 `docker compose up -d --force-recreate`；
  数据库账号密码只在**首次初始化数据卷**时写入，之后改需要 `ALTER ROLE`。
- 前端在 caddy 镜像构建时编译（`deploy/caddy/Dockerfile`：node 构建阶段 `npm ci && npm run build`），服务器不需要装 Node。
- 重建数据库（会丢数据）：`docker compose --profile sim down && docker volume rm newco_pgdata && docker compose --profile sim up -d`。
- 模拟器加速：`.env` 里 `SIM_SPEED=10`。

## 怎么看

| 地址 | 内容 |
|---|---|
| http://47.82.96.199/ | 看板前端 v1（web/，总览页） |
| http://47.82.96.199/verify.html | 第 1 周链路验证页（纯 HTML + ECharts CDN，每 2 s 刷新） |
| `POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me` | 登录（会话 cookie）/ 退出 / 当前用户、角色、管辖范围。**除 login 和 `/api/health` 外所有 `/api/*` 未登录返回 401**；同一 IP 或用户名 5 min 内失败 10 次 → 429 |
| `/api/overview` | 总览（前端用，格式见 web/README.md）；含 `diag`（近 1 h / 今日指标）、`waste`（每年浪费估算）、今日 `alarms` |
| `POST /api/alarms/{id}/ack` | 告警确认（记确认时间和确认人） |
| `/api/points/{device:key}/series?minutes=60[&since=ms]` | 单测点时序，自动降采样；`site:p_total` = 全站总功率（虚拟点） |
| `/api/series?points=meter-c1:p_total,ai8-01:p_tank&minutes=10` | 多测点原始时序（验证页用） |
| `/api/stations` | 当前用户可见的站点树（集团 → 分厂 → 站）+ 扁平列表（path / roles / status） |
| `/api/latest`、`/api/points`、`/api/health` | 最新值 / 测点清单（含 name、status）/ 健康检查 |

**管辖范围**：所有数据接口（overview / points / series / latest / 告警确认）按当前用户 `user_scopes` 过滤，参数 `?station_id=<站 id 或 code>`（旧 `?station=<code>` 仍可用），缺省 = 可见的第一个站；越权 → 403。platform_admin 看全部；tenant_admin 看本租户；site_manager / operator / viewer 只看授予的 org_unit（含下级）或站。viewer 不能确认告警（403）。站级虚拟点 `site:p_total` / `site:p_tank` / `site:p_outlet` 按所选站解析。

常用排查：

```bash
docker compose --profile sim ps
docker compose logs -f collector ingest simulator
docker compose exec db psql -U postgres -d newco
#   去重核对：(point,time) 无重复、seq 无空洞
#   SELECT count(*) FROM (SELECT point_id, time FROM telemetry GROUP BY 1,2 HAVING count(*)>1) x;
#   SELECT session_uuid, min(seq_from), max(seq_to), count(*), max(seq_to)-min(seq_from)+1-count(*) AS gaps
#     FROM ingest_batch GROUP BY 1;
docker run --rm newco-app:dev python -m unittest discover -s tests   # 单元测试
sh scripts/migrate.sh             # 已有数据卷补跑 40 以后的表结构脚本（deploy.sh 会自动跑）
```

## 登录（1b）

- 初始账号 `admin`（platform_admin，管辖范围 = 整个平台）。密码来自服务器 `.env` 的 `ADMIN_INITIAL_PASSWORD`，
  `scripts/seed-admin.sh`（deploy.sh 自动跑）在 api 镜像里算 argon2id 哈希后写库；只在 admin 尚无密码时写，明文不进 git。
- 会话 cookie `newco_session`：HttpOnly、Secure、SameSite=Lax，12 h（`SESSION_HOURS`）。代码在 `newco/auth.py` + `newco/api.py`。
- 失败限流计数在 api 进程内存（单副本；重启清零）；登录成功清该用户名的计数。
- 测试账号 `lab_manager`（site_manager @ 无锡实验室）、`sim_viewer`（viewer @ 华东一厂（模拟））、`east_manager`（site_manager @ 华东一厂 + 华东二厂（模拟））：账号和管辖范围在 `60-lab-station.sql` / `70-org-tree.sql`，密码取 `.env` 的 `LAB_MANAGER_PASSWORD` / `SIM_VIEWER_PASSWORD` / `EAST_MANAGER_PASSWORD`（缺省时 `scripts/seed-test-users.sh` 生成随机值追加进 .env），只在账号无密码时写哈希。
- 其他演示账号（platform-admin / demo-admin / demo-operator）仍无密码，不能登录。

## 诊断与告警（1a）

api 进程里有一个后台线程（`newco/diag_task.py`；`DIAG_WORKER=0` 关闭）：

| 任务 | 周期 | 写入 | 内容 |
|---|---|---|---|
| 诊断 | 60 s（`config/diag.yaml`） | `diag_hourly`、`diag_result` | 近 1 h（原始 1 s 数据）和今日（小时聚合之和）的加载率、空载电耗、比功率（估算）、压力带 P95−P5、加卸载次数；每年浪费估算（近 14 天小时聚合外推，空载 / 泄漏 / 压力带过宽三项，电量和金额区间 + 假设） |
| 告警 | 10 s（`config/alarm-rules.yaml`） | `alarm` | 加卸载频繁 > 12 次/h、压力带 > 0.08 MPa、出口压力 < 0.50 MPa、设备测点 > 60 s 无有效数据（按设备合并）、网关 > 30 s 无上报（离线时不再报测点无数据）；条件连续 30 s 不成立才写恢复 |

公式全部在 `newco/diag.py`（纯函数，`tests/test_diag.py` 覆盖），口径见方案第 5 节：

- 状态：P ≥ 60% 额定为加载、5–60% 卸载、< 5% 停机（第 3 周换正式状态判定）；1 个 GOOD 样本 = 1 s。
- 加载率 `t_load/(t_load+t_unload)`（另给 `t_load/总时间`）；比功率 `SP = 60·E/V`，`V = 标定 FAD × 加载分钟`，变频机不估。
- 空载：卸载区间功率积分，按各机有效时长外推到 6000 h/年。
- 泄漏：**无用气时段法**（方案「泄漏 B」）。`diag.yaml` 里配无用气时段（模拟站 00:30–05:30），按 30 min 分槽，
  只用「只有一台机在加载」且覆盖率 ≥ 90% 的槽，`Q_leak = Σ Q_load × t_load / T_槽`，取最低槽；
  年电量 = `Q_leak × 加载比功率 × 6000 h`，区间 ±20%。模拟站会附上模拟器真值和误差（`waste.items[leak].detail`）。
- 压力带过宽：带宽收窄到 0.05 MPa，平均压力降 Δ/2，每 0.1 MPa 节能 6–8%，乘全年电量。
- 金额 = 电量 × 0.75 元/kWh（单一电价）；外推区间 ±15%；三项直接相加，未扣重叠。

模拟器夜间 00:00–06:00（站时区墙钟）用气降到接近 0，只剩泄漏，用来验证泄漏估算；`SIM_LEAK_M3MIN` 可改泄漏量
（api 侧的真值读 `config/site-sim.yaml`，改环境变量后真值对比不准）。

## 目录结构

```
compose.yaml                 所有服务；simulator/collector 在 profile "sim"
Dockerfile                   Python 镜像（simulator / collector / ingest / api 共用，靠 command 区分）
requirements.txt             固定版本
.env.example                 密码字段模板（真 .env 只在服务器）
config/
  pointmap.yaml              设备模板 / 点表（DTSU666 三相表、8CH 压力）—— 模拟器和 collector 共用
  site-sim.yaml              模拟站：网关、总线、设备实例、模拟器物理参数（含夜间低用气时段、泄漏）
  site-sim-02.yaml           2 号模拟站（gw-sim-02）：2 台 75 kW 定频 + 1 台 55 kW 变频，压力带 0.62–0.72 MPa
  diag.yaml                  诊断参数和假设（电价、年运行小时、外推、泄漏时段、压力带目标）
  alarm-rules.yaml           告警规则（1a 写死）
newco/
  pointmap.py                点表加载、寄存器编解码、µA→mA→MPa 换算、质量码
  modbus_ro.py               只读 Modbus 驱动：功能码白名单写死 FC3/FC4
  simulator.py               模拟器（pymodbus server + 储气罐质量平衡模型）
  collector.py               网关采集：轮询 → JSON → MQTT；session/seq 持久化
  ingest.py                  MQTT → TimescaleDB，按批次去重
  api.py                     FastAPI
  diag.py                    诊断公式 / 浪费估算 / 告警条件（纯函数）
  diag_task.py               诊断 + 告警后台线程（取数、写 diag_hourly / diag_result / alarm）
deploy/
  db/init/10-schema.sql      表结构（组织层级、用户、时序、去重）
  db/init/20-roles.sh        业务账号（非 owner）：newco_ingest 读写、newco_api 只读
  db/init/30-seed.sql        演示数据
  db/init/40-diag-alarm.sql  诊断/告警表（幂等；api 账号只对这三张表有写权限）
  db/init/50-auth.sql        登录会话表 + api 读用户/权限表的授权（幂等）
  mosquitto/                 mosquitto.conf、acl、entrypoint.sh（启动时由环境变量生成密码文件）
  caddy/                     Caddyfile、Dockerfile（含前端构建）
web/                         前端（Vue 3 + Vite，另见 web/README.md）；web/public/verify.html 为验证页
scripts/                     deploy.sh（开发机）、init-secrets.sh / migrate.sh / seed-admin.sh（服务器）
tests/                       单元测试：编解码往返、4/12/20 mA 验收点、FC 白名单
```

## 数据契约（第 1 周）

collector 每秒发一条，主题 `v1/t-demo/st-demo-01/gw-sim-01/telemetry`，QoS1：

```json
{"v":1,"gateway":"gw-sim-01","session":"<uuid>","seq_from":487,"seq_to":487,"cfg_version":"58cb81159f79",
 "samples":[{"seq":487,"ts":"2026-11-11T17:11:52.000Z","mono_ns":...,"boot_id":"...","time_quality":"SYNCED",
             "points":[{"d":"meter-c1","k":"p_total","v":37.26,"q":"GOOD","u":"kW"}, ...]}]}
```

- `session` 首次启动生成，和 `next_seq` 一起存在 collector 卷 `/data/collector-state.json`；**seq 先落盘再发送**，崩溃最多留空洞、不会一个 seq 对应两份数据。
- 批次格式已按第 2 周的缓存补传设计（`seq_from/seq_to` + `samples[]`），现在每批 1 个采样。
- ingest 用 `ingest_batch (gateway, session, seq_from)` 主键去重，和 telemetry 写入同一事务；`manual_ack`：提交后才回 PUBACK。
- 收到主题里的 `{tenant}/{site}/{gateway}` 和数据库登记不一致的消息直接拒收；未登记设备的测点丢弃并告警（测点本身首次出现时自动登记）。

## 数据模型

组织层级是一棵树，所有业务表带 `tenant_id`，跨表外键都是 `(tenant_id, id)` 复合外键，子对象不可能挂到别的租户下。

```
tenant（客户/集团）
 └─ org_unit（分公司/分厂/厂区；parent_id 自引用，层数不固定）
     └─ org_unit …
         └─ station（空压站；code = MQTT 主题里的 {site}）
             ├─ gateway（网关；id = MQTT 账号）
             └─ device（compressor / meter / ai_module / sensor）
                 └─ point（测点；ingest 首次见到时自动登记）
                     └─ telemetry（hypertable：time, tenant_id, point_id, value, quality, time_quality）
```

| 表 | 要点 |
|---|---|
| `tenant` | `id` 文本（`t-demo`），即 MQTT 主题的 `{tenant}` |
| `org_unit` | `parent_id` 为空 = 租户下顶层节点；`kind` 仅作显示（branch/factory/area/unit） |
| `station` | 挂在 org_unit 下；`(tenant_id, code)` 唯一；带时区（今日电量按站时区算） |
| `gateway` | 挂在站下；ingest 用它核对主题合法性 |
| `device` | `kind`；`measures_device_id` = 计量关联（电表量的是哪台机）；`rated` jsonb 放额定参数（rated_kw、drive、fad_m3min、加/卸载压力） |
| `point` | `(device_id, key)` 唯一；`name` 显示名；`status` = `pending`（未接入，预建）/ `active`（ingest 收到第一条数据时改） |
| `telemetry` | 1 天分块；8 天后压缩（segmentby tenant_id, point_id）；保留 90 天 |
| `ingest_batch` | 去重表（普通表），主键 `(gateway_id, session_uuid, seq_from)` |
| `roles` | `platform_admin` / `tenant_admin` / `site_manager` / `operator` / `viewer` |
| `users` | `tenant_id` 为空 = 平台侧账号；`password_hash` 为 argon2id，为空则不能登录 |
| `auth_session` | 登录会话：cookie 里是随机 token，表里只存 SHA-256；12 h 过期，退出登录删行 |
| `user_scopes` | `(user_id, role, org_unit_id 或 station_id)`，一人可多条。`org_unit_id` 表示该节点及其所有下级；两者都空 = 整个租户（platform_admin 则为整个平台，且 tenant_id 必须为空） |

演示数据（`30-seed.sql` + `60-lab-station.sql` + `70-org-tree.sql`；60/70 只改名，原「一号厂 / 1 号空压站」的 id、code、数据不变）。
11-12 业主确认：整个项目作为一个集团，实验室是真分厂，其余分厂用带「（模拟）」的名称测多站点和权限：

```
AI 节能示范项目 (t-demo，原「演示集团」)
 ├─ 华东一厂（模拟）(factory，原「模拟厂」)
 │   └─ 1 号空压站（模拟）(st-demo-01) ── 网关 gw-sim-01（config/site-sim.yaml）
 │       ├─ c1 / c2 / c3     3 台 37 kW 定频空压机
 │       ├─ meter-c1/c2/c3   DTSU666 三相表，分别计量 c1/c2/c3
 │       └─ ai8-01           8CH 模块：p_tank 储气罐压力、p_outlet 出口压力
 ├─ 华东二厂（模拟）(factory)
 │   └─ 2 号空压站（模拟）(st-demo-02) ── 网关 gw-sim-02（config/site-sim-02.yaml，simulator-02 / collector-02）
 │       ├─ c1 / c2          2 台 75 kW 定频；c3 55 kW 变频（恒压 0.67 MPa），压力带 0.62–0.72 MPa
 │       ├─ meter-c1/c2/c3   DTSU666 三相表
 │       └─ ai8-01           8CH 模块：p_tank、p_outlet
 ├─ 华南分厂（模拟）(factory)
 │   └─ 3 号空压站（模拟）(st-demo-03) ── 网关 gw-sim-03（未部署）   只有结构和设备，测点 pending，不接数据
 │       └─ c1 90 kW 变频、c2 90 kW 定频、meter-c1/c2、ai8-01
 └─ 无锡实验室 (factory)
     └─ 实验台空压站 (st-lab-01) ── 网关 gw-lab-01「树莓派 5（实验台）」     测点全部 pending（未接入）
         ├─ dlx-c1     德力西 DLX-ACC6024 无油空压机（0.6 kW，12 L，单相，启停式 0.5 / 0.8 MPa）
         ├─ meter-c1   正泰 DDSU666 单相电表（Modbus RTU）：u、i、p_total、pf_total、freq、energy_imp_kwh
         ├─ ai8-lab    微雪 8CH 模块：CH1 p_tank、CH2 p_outlet（各接一台 PM300）
         ├─ pt-1/pt-2  建大仁科 PM300 压力变送器（4–20 mA，0–1.6 MPa；无自身测点）
         └─ env-1      建大仁科温湿度 + 大气压变送器（RS485）：temp_c、rh_pct、p_atm_kpa
用户：platform-admin（platform_admin）、demo-admin（tenant_admin @ AI 节能示范项目）、
      demo-operator（operator @ 华东一厂（模拟）；viewer @ 1 号空压站（模拟））、
      lab_manager（site_manager @ 无锡实验室）、sim_viewer（viewer @ 华东一厂（模拟））、
      east_manager（site_manager @ 华东一厂（模拟）+ 华东二厂（模拟））、admin（platform_admin）
诊断 / 告警后台任务覆盖所有「有数据的站」（至少一个测点 active），每轮重新查，新站接入后自动纳入。
```

查某用户能看到的站（api 里的实现见 `newco/api.py` 的 `SCOPE_SQL`，同时带出授予的角色）：

```sql
WITH RECURSIVE scope_ou AS (
  SELECT us.org_unit_id AS id FROM user_scopes us WHERE us.user_id = $1 AND us.org_unit_id IS NOT NULL
  UNION SELECT o.id FROM org_unit o JOIN scope_ou s ON o.parent_id = s.id)
SELECT st.* FROM station st
WHERE st.org_unit_id IN (SELECT id FROM scope_ou)
   OR st.id IN (SELECT station_id FROM user_scopes WHERE user_id = $1)
   OR st.tenant_id IN (SELECT tenant_id FROM user_scopes WHERE user_id = $1 AND org_unit_id IS NULL AND station_id IS NULL)
   OR EXISTS (SELECT 1 FROM user_scopes WHERE user_id = $1 AND role = 'platform_admin');
```

## 已知限制（第 1 周有意不做）

- 无本地缓存补传、无发往网关的应用层 ACK（第 2 周）；collector 断网时只在内存排队 1 小时。
- 首次部署时，ingest 订阅建立之前 collector 发出的几条消息会丢（持久会话从 ingest 第一次连接后才开始排队）。
- `/api/overview` 的机组状态暂按电表功率阈值判定（≥60% 额定为加载，<5% 为停机），角色（主机/调节/备用）按近 1 h 行为推断。
- 诊断：补传超过 2 h 的历史数据不会触发 `diag_hourly` 重算；告警规则写死在配置文件；诊断 / 告警后台任务目前只跑模拟站（实验台接入后再加）；企业微信推送未接。
- 只有 HTTP + IP；域名、TLS、MQTT 8883 对外、dynamic-security 之后配。
- 模拟器每次重启物理状态和电能表读数都会复位（电能计数按分段求差，不会算出负电量）。
