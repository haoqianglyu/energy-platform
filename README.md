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

服务器（12 月起杭州 ECS keduyun-prod 为主，代码都在 `/opt/newco`，由开发机 rsync 过去，服务器上不放 .git）：

| 目标 | ssh | 地址 | 说明 |
|---|---|---|---|
| `prod`（默认，主） | `keduyun-prod`（47.114.96.183，阿里云 ECS 杭州 2C4G + 4G swap，keduyun 账号） | 看板 https://data.keducloud.com.cn、管理平台 https://control.keducloud.com.cn（2026-12-08 起，苏ICP备2026097813号-1）；https://data.keduyun.cn、https://control.keduyun.cn（2026-12-04 起，苏ICP备2026097813号-2）；老域名 https://iot.cosyhome.com.cn、https://controliot.cosyhome.com.cn 照常可用（并行，不跳转） | 已备案；阿里云解析 A 记录；Caddy 自动签 Let's Encrypt |
| `cn`（已退役） | `newco-cn`（121.196.41.234，阿里云轻量杭州，科希家账号） | — | 迁到 prod 后写入服务已停，只留作回退，2026-12-13 到期；deploy.sh 拒绝部署 |
| `hk`（备用） | `newco-hk`（47.82.96.199，阿里云轻量香港，个人账号） | https://iot.haoqianglyu.com | Cloudflare 仅 DNS；2026-12-12 到期不续 |

```bash
# 开发机上，一键同步 + 构建 + 启动（首次会自动生成 /opt/newco/.env，随机密码，权限 600）
sh scripts/deploy.sh            # 杭州 prod（默认）
sh scripts/deploy.sh hk         # 香港备用
# 只部署已提交的代码（工作区有别人未提交的改动时）：
git worktree add /tmp/newco-head HEAD && sh /tmp/newco-head/scripts/deploy.sh; git worktree remove /tmp/newco-head

# 或者在服务器上手动
cd /opt/newco
sh scripts/init-secrets.sh                      # 只在 .env 不存在时生成
docker compose up -d --build                    # 起哪些模拟由 .env 的 COMPOSE_PROFILES 决定（见下）
```

- deploy.sh 按目标机往 `.env` 写 `SITE_DOMAIN` / `SERVER_IP` / `ADMIN_DOMAIN` / `SITE_DOMAIN_ALT` / `ADMIN_DOMAIN_ALT` / `SITE_DOMAIN_ALT2` / `ADMIN_DOMAIN_ALT2`（Caddyfile 用；三套域名同一套后端，
  互跳只在同一套之间：data ↔ control、iot ↔ controliot；IP 访问 302 跳 `SITE_DOMAIN`）；页脚备案号按域名显示（`web/src/icp.js`）；prod 另写
  `PIP_INDEX_URL`（阿里云 PyPI）/ `NPM_REGISTRY`（npmmirror），镜像构建走国内源。
- 国内机 Docker Hub 直连不通：`/etc/docker/daemon.json` 配了 registry-mirrors（docker.1ms.run、docker.m.daocloud.io）；
  node 镜像拉不动，所以 prod 用 `Dockerfile.prebuilt`（前端在开发机 build）。升级基础镜像版本时先在服务器上 `docker pull` 试，不行再从别的机器 `docker save` 传。
- prod（keduyun-prod，2026-12 起）初始化：TZ Asia/Shanghai、Docker CE 29.9.3 / compose 5.7.1（阿里云源，apt-mark hold）、
  同上 registry-mirrors、ufw 22/80/443/8883、fail2ban（sshd，nftables）、unattended-upgrades、只允许密钥登录、4G swap；系统盘每天 03:00 自动快照保留 7 天。
- prod 的数据是从旧机 newco-cn 用 PostgreSQL 流复制整库搬过来的（TimescaleDB 2.31.0 同版本、同镜像），`.env`、`secrets/`（含 configd 签名私钥）、
  Caddy 证书卷、mosquitto 持久化 / 网关账号卷原样拷贝。旧机 newco-cn（11-12 初始化，数据是 14 天模拟历史预灌起步）切换后停写，2026-12-13 到期。
- `.env` 只在服务器上，不进 git；字段见 `.env.example`。改密码后要 `docker compose up -d --force-recreate`；
  数据库账号密码只在**首次初始化数据卷**时写入，之后改需要 `ALTER ROLE`。
- 前端在 caddy 镜像构建时编译（`deploy/caddy/Dockerfile`：node 构建阶段 `npm ci && npm run build`），服务器不需要装 Node。
- 重建数据库（会丢数据）：`docker compose --profile sim down && docker volume rm newco_pgdata && docker compose --profile sim up -d`。
- 模拟器加速：`.env` 里 `SIM_SPEED=10`。
- **模拟服务开关（11-12，审查 E9）**：服务器 `.env` 的 `COMPOSE_PROFILES`（deploy.sh 首次自动写 `sim,lab-sim`）。
  `sim` = 1、2 号模拟站；`lab-sim` = 实验台模拟（simulator-lab / collector-lab）。**部署默认不重启正在跑的模拟器 / 模拟网关**
  （`--no-recreate`），模拟器代码改了才用 `RESTART_SIM=1 sh scripts/deploy.sh`。`site-lab.yaml` 切到 `data_source: field`
  而 `COMPOSE_PROFILES` 还含 `lab-sim` 时 deploy.sh 直接中止（防止模拟网关和真网关抢同一个 MQTT 身份）。
- **自动化服务 `automation`（群通知、提醒类规则，默认不起）**：照 `sim` 的做法，由服务器 `.env` 的 `COMPOSE_PROFILES` 决定。第一次打开：
  ① 核实内存够再加 200 MB（`free -m`，加上 `compose.yaml` 各容器 `mem_limit` 的合计）；② 给库账号设密码：`docker compose exec db psql -U postgres -d newco` 里 `\password newco_auto`，
  再 `ALTER ROLE newco_auto LOGIN`，同一个密码写进 `.env` 的 `AUTO_DB_PASSWORD`；③ `COMPOSE_PROFILES` 末尾加 `,automation`，
  `ALARM_NOTIFY` 保持 0（只把到点的通知任务标成 `skipped / disabled`，不外发；已有结果、告警也恢复满 90 天的旧发送记录每天清一批）；
  ④ 首次启动前记下积压作基线：`SELECT count(*), min(created_at), max(created_at) FROM notify_task WHERE status = 'pending'`，
  启动后应降到 0（到点时间还没到的除外）。
  **打开 `ALARM_NOTIFY=1` 之前**：先以 0 跑至少一天、日志没有报错；配好两把钥匙和 `ADMIN_DOMAIN`（缺了拒绝启动）；兜底群已登记并测通；
  并先定两件事——**级别升高不去重**：同一告警先按重要级发过，30 分钟内以严重级重开，现在会被去重、不 @ 值班手机；
  **重要升严重不入队**：未恢复的告警从重要升到严重，现在不产生通知任务，只收严重级的群收不到。
  渠道连续 5 条投递最终失败会自动停用（只算对方有响应的失败；限频、连不上、本机侧失败不算），记操作日志并告诉兜底群；没有兜底群时只有 error 日志。
  部署脚本缺省的 `SERVICES` 不含它，缺省部署只补起、不换新代码；要随代码更新就写全：
  `SERVICES="mosquitto ingest api agent caddy automation" sh scripts/deploy.sh`（`SERVICES` 是整体替换，不是追加）。
  **提醒类规则 `AUTOMATION_RULES`（默认 0）**：api 和 automation 读同一个开关。0 = 规则接口 404、判定线程不起；1 = 能搭规则，automation 每 10 秒判一轮，
  成立就在平台里产生告警（不发群，和 `ALARM_NOTIFY` 无关）。打开前：迁移 `99zzd`、`99zze` 已跑；automation 已在跑（只开 api 那半边，规则发布了也没人判）。
  「工作日」按 `cn_calendar` 里的法定节假日和调休算，一年一份迁移（`99zzf-cn-calendar-2026`、`99zzg-cn-calendar-2027`）；每年 11 月国务院办公厅发了通知就照着加下一年的，没加的年份按周一到周五算。
  看有没有在判：`SELECT at FROM auto_heartbeat WHERE thread = 'rules'` 应在一分钟以内（一条都没判成时不更新）；个别站、个别规则出错看日志里的「这一轮没判成」。关掉后已开的规则告警保持原样，不会自动恢复；要收掉就先在界面停用规则再关。
  停掉：`docker compose stop automation`，并从 `COMPOSE_PROFILES` 去掉。

## 怎么看

| 地址 | 内容 |
|---|---|
| https://data.keduyun.cn/（老域名 https://iot.cosyhome.com.cn/ 并行） | 看板前端（web/，总览页）；管理平台 https://control.keduyun.cn/（老域名 https://controliot.cosyhome.com.cn/）；香港备用 https://iot.haoqianglyu.com/ |
| https://iot.cosyhome.com.cn/verify.html | 第 1 周链路验证页（纯 HTML + ECharts CDN，每 2 s 刷新） |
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
- 测试账号 `lab`（site_manager @ 无锡实验室）、`viewer`（viewer @ 华东一厂（模拟））、`east`（site_manager @ 华东一厂 + 华东二厂（模拟））：账号和管辖范围在 `60-lab-station.sql` / `70-org-tree.sql`，密码取 `.env` 的 `LAB_MANAGER_PASSWORD` / `SIM_VIEWER_PASSWORD` / `EAST_MANAGER_PASSWORD`（缺省时 `scripts/seed-test-users.sh` 生成随机值追加进 .env），只在账号无密码时写哈希。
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

## 实验台模拟（无锡实验室 st-lab-01，11-12）

按实际采购的设备（`lab/purchase/实验采购清单_详细参数.xlsx`「下单汇总」）和真实协议模拟，数据走和真机完全相同的链路：
`simulator-lab`（RS485 从站 + 插座 + UG65）→ `collector-lab`（gw-lab-01，驱动注册表）→ mosquitto → ingest → db → api。
所有设备 / 测点为「已接入（模拟）」，页头和工艺图常驻「模拟数据」。真机到货后只换数据源（见下文「模拟 → 真机」）。

| 设备 | 协议 / 地址 | 寄存器 / 字段 | 周期 | 测点 |
|---|---|---|---|---|
| 正泰 DDSU666.004 单相表 `meter-c1` | RS485 Modbus-RTU 9600 8N1，**地址 3**（可配；真表出厂可能 1 或 3） | FC3 float32：0x2000 U、0x2002 I、0x2004 P kW、0x2006 Q、0x200A PF、0x200E F、0x4000 有功总电能；0x2008 保留不读；字节序 ABCD（站点 YAML `byte_order: CDAB` 可改） | 1 s / 电能 60 s | u i p_total q_total pf_total freq energy_imp_kwh |
| 微雪 8CH 模拟量 `ai8-lab` | 同总线，地址 1 | FC4 0x0000–0x0007 电流 µA（mA = raw/1000）；CH1 = PM300 #1、CH2 = PM300 #2（0–1.6 MPa）；< 3.8 mA → BAD_OPEN | 1 s | p_tank p_outlet |
| 建大仁科温湿度大气压 `env-1` | 同总线，**模拟为地址 2 / 9600**（真机出厂 1 / 4800，到货先改） | FC3 0x0000 湿度×10、0x0001 温度×10（有符号）、0x0002 大气压 kPa×10（**待核对**） | 10 s | rh_pct temp_c p_atm_kpa |
| 星纵 EM300-TH `em300-1` | LoRaWAN CN470 → UG65 内置 NS → MQTT | 解码字段 temperature / humidity / battery（缺省按 TLV 自己解），rssi / snr 取 rxInfo | 60 s | temp_c rh_pct battery_pct rssi_dbm snr_db |
| 星纵 UC100 `uc100-1` + 建大仁科 #2 `env-2` | LoRaWAN（UC100 作 Modbus 主站只读 FC3） | modbus_chn_1..3 原始值 ×0.1（**待核对**） | 30 s | temp_c rh_pct p_atm_kpa rssi_dbm snr_db（measures → env-2） |
| 小米智能插座 4 `plug-c1` | Wi-Fi 局域网 MIoT（模拟：HTTP） | switch_on（siid 2 / piid 1，**待核对**）；一期只读、不控制 | 10 s | power_on |
| 德力西 DLX-ACC6024 `dlx-c1` | 无通信，功率由电表看 | 启停式 0.5 / 0.8 MPa，0.55–0.6 kW + 启动冲击，12 L + 0.4 L 管路；电表后还有 24 V 电源约 14 W 常驻 | — | — |

模拟物理（`newco/sim_lab.py`，参数在 `config/site-lab.yaml:simulator`）：压力开关启停、排气量随压力下降（46 L/min × (1 − 0.45 p)，**假设**）、
球阀 + 消音器随机放气（白天，偶尔开大使压力跌破 0.45）、夜间不用气（保压段）、泄漏真值 0.35 L/min @ 0.7 MPa、LoRa 丢包 3.5%、RSSI 随机游走。

### 故障注入

```bash
docker compose exec simulator-lab python -m newco.sim_lab fault ai8_ch1_open=1   # 8CH CH1 断线（→「压力变送器 #1 断线」严重）
docker compose exec simulator-lab python -m newco.sim_lab fault plug_off=1       # 插座断电（→「空压机插座断电」）
docker compose exec simulator-lab python -m newco.sim_lab fault lora_offline=em300-1   # EM300 停发，180 s 后「LoRa 设备离线」
docker compose exec simulator-lab python -m newco.sim_lab fault lora_loss_pct=30 valve_pct=80 meter_silent=1   # 丢包率 / 球阀开度 / 电表不应答
docker compose exec simulator-lab python -m newco.sim_lab fault clear            # 全部恢复；fault show 查看
```

### 网关（collector）：驱动注册表 + RTU

- `newco/drivers.py`：`DRIVERS = {modbus_tcp, modbus_rtu, miot_plug, lorawan_ug65}`；总线写 `driver:`（旧写法 `transport: tcp` 仍兼容）。
  `modbus_rtu` 的 `link: serial`（`/dev/rs485-a`，或 socat 伪串口）/ `link: tcp`（RTU 帧走 TCP，模拟器和透传串口服务器用）。
  FC3/FC4 白名单在发送入口，拒绝时不建连接、不发报文（有单测）。单条总线配置错只让该总线测点报 `BAD_CONFIG`。
- 每条轮询总线一个线程；按 `polls[].interval_s` 只读到期的 poll（压力 / 电表 1 s、温湿度 10 s、电能 60 s）；每拍只发本拍新完成的读数，
  迟到结果丢弃不补旧值；从站连续失败 3 次降频到 30 s。seq 只由核心线程分配，一条消息 = 一个批次。
- LoRa（推送型）：订阅 UG65 上行，按 `(DevEUI, fCnt)` 去重、fCnt 回退视为重新入网；每条上行自成一个 sample（时间 = UG65 接收时间，
  `time_source: ns`），不会把旧值当新观测重发；ingest 另按「测点 + 样本时间」去重（推送型比已写入还旧的直接丢）并校验批次 seq 边界。
- 伪串口联调：`socat -d -d pty,raw,echo=0,link=/tmp/ttyV0 pty,raw,echo=0,link=/tmp/ttyV1`，模拟器 `listen: {link: serial, port: /tmp/ttyV1}`，
  collector `link: serial, port: /tmp/ttyV0`。

### 平台侧

- 表结构只按方案 v3 修订加 6 列（`90-generic.sql`）：`point.expected_interval_s / measures_device_id`、`device.device_type / template`、
  `diag_result.module`、`alarm.module`（平台级规则写 `platform`）。key 字典冻结在 `newco/device_types.py`（新增 rssi_dbm、snr_db、power_on）。
- 测点超时：阈值 = `max(60, 3 × expected_interval_s)`（方案 v3 修订；任务原文写 3×，1 s 测点按 60 s 下限不变）；候选改为 status = active。
  孪生 / latest 的离线判定也按测点周期（`max(15, 3 × 周期)`）。
- 告警：实验台 `pressure_low` 0.45 MPa（PT-2，站级覆盖 `alarm-rules.yaml:stations`）、`sensor_open`（BAD_OPEN / BAD_OVER）、`point_stale`、
  `lora_offline`（LoRa 设备 3 × 上报周期无上行；零星丢包不触发）、`plug_off`、`gateway_offline`。
- 诊断（启停机口径，`diag_result.start_stop`，总览「启停机诊断」卡）：运行率、启停次数、平均充气时间、12 L 充气法排气量（下限）、
  比功率估算、停机保压段压降法泄漏（5 min 滑动窗口取最平缓，上限），附假设和模拟真值。
- 站点顺序 / 默认站 / 模拟标记在 `config/stations.yaml`（修订版不允许再加列，所以不用 sort_order 列）：实验台排第一、为默认站；
  分厂 / 站名不再带「（模拟）」，选择器上用「模拟」徽标。实验台是否模拟看 `site-lab.yaml:data_source`。
- 2D / 3D：`config/twin/st-lab-01.json`（`models3d: lab`）；新图元在 `web/src/twin/labModels3d.js`（通用低模，坐标约 2.5 : 1 放大）。

### 模拟 → 真机（到货后）

1. **温湿度变送器先改地址 / 波特率**（出厂地址 1、4800，和 8CH 地址 1 冲突）：总线上**只接这一只**，用厂家调试软件或 `mbpoll`：
   `mbpoll -m rtu -b 4800 -P none -a 1 -t 4 -r 2001 /dev/rs485-a 2`（地址寄存器 0x07D0 → 2），再
   `mbpoll -m rtu -b 4800 -P none -a 2 -t 4 -r 2002 /dev/rs485-a 2`（波特率寄存器 0x07D1，2 = 9600），断电重启后用 9600 / 地址 2 读一次确认。
   寄存器地址按说明书核对（这是仅有的一次写操作，在平台之外做；平台驱动只读）。
2. 电表从 DL/T645 切到 Modbus-RTU，设地址 3、9600 8N1；抓报文对照屏显确定字节序（ABCD / CDAB），不对就改 `byte_order`。
3. 8CH：确认 CH1/CH2 为 4–20 mA 模式；信号发生器打 4 / 12 / 20 mA 看原始值；拔线看读数（< 3.8 mA 判断线的阈值按实测改）。
4. `config/site-lab.yaml`：`data_source: field`；`rs485-a` 改 `link: serial, port: /dev/rs485-a`；`lora` 的 host 改树莓派本地 mosquitto、
   账号改 UG65 专用；`miot` 改 `link: miio` 并配 token（`pip install python-miio`）；UG65 对时确认后保留 `ns_time_synced: true`。
5. 云端关掉实验台模拟：服务器 `.env` 的 `COMPOSE_PROFILES` 改成 `sim`（去掉 `lab-sim`），
   `docker compose stop simulator-lab collector-lab && docker compose rm -f simulator-lab collector-lab`。
6. **清掉实验台全部模拟数据**（预灌的 14 天 + 实时模拟跑出来的，不能混进实测基线）：记下切换时刻，在服务器上
   `sh scripts/sim-history.sh purge st-lab-01 --before 2026-11-20T09:00+08:00 --yes`（删该时刻之前本站全部时序、诊断小时聚合 / 结果、告警，
   并补算 1 min 聚合）。只想删预灌部分：`sh scripts/sim-history.sh purge st-lab-01 --backfill-only --yes`。
7. 树莓派上跑边缘网关（`install.sh --driver rtu --reconfigure`，见「边缘网关」），重新部署 api（读到 `data_source: field` 后
   「模拟数据」标识自动消失；deploy.sh 会检查 COMPOSE_PROFILES 里已没有 lab-sim）。

## 边缘网关（树莓派 5，gw-lab-01，11-14）

`newco/gateway.py`（采集复用 collector 的驱动注册表 / 每总线线程 / `poll_loop`）+ `newco/buffer.py`（SQLite 缓存）+ `newco/timesync.py`。

```
点表 site-lab.yaml ─ 驱动（sim：本机 newco-sim-lab 127.0.0.1:5021/5022 + 本机 mosquitto 收模拟 UG65；rtu：/dev/rs485-a）
  → 核心线程：seq 与采样同一事务写 buffer.db（WAL，synchronous=FULL）
  → Uplink：实时 1 条 1 批走 .../telemetry；积压（断网期间）按 seq 连续 ≤ 60 条一批、200 条/s 走 .../telemetry/backfill
  → MQTT over TLS（iot.cosyhome.com.cn:8883，账号 gw-lab-01，client_id gw-lab-01-edge）
  → ingest 入库提交后发 .../ack {"session","acked":[[seq_from,seq_to]],"status"} → 网关删缓存；30 s 未确认原样重发
```

- **去重**：批次封好不再改，重发原样 → `ingest_batch (gateway, session, seq_from)`；补传主题另按 `(point, time)` 查库去重。
- **容量**：7 天 / 1 GB / 磁盘剩余 < 500 MB 先到为准，丢最旧并记 `gap` 表（健康上报 `.../health` 每 30 s 带出积压、丢失区间、对时状态）。
- **对时**：NTP 未同步（树莓派无 RTC 电池，开机用 fake-hwclock 的上次关机时间）时采样标 `UNSYNCED`、先不发；同步后按单调时钟校正本次开机的采样（`time_quality = CORRECTED`）再补传；
  上一次开机的未同步采样无法校正，带 `UNSYNCED` 发；连上云端 15 min 仍未同步也带标记发。ingest 丢弃比服务器时间超前 5 min 以上的样本。
- **ingest 新校验**（管理平台架构设计 §2.6 缺口 ③）：设备必须 `device.gateway_id = 该网关`（否则该设备测点丢弃并告警）；网关 / 设备校验缓存 120 s 过期重查；
  同一网关只认一个正在发实时数据的会话（混跑保护，另一会话不写不回 ACK，旧会话静默 30 s 后接管）。网关未登记 / 挂错站不回 ACK（网关继续缓存）。
- **服务器 MQTT 8883**：`deploy/mosquitto/entrypoint.sh` 从 caddydata 卷（只读）拷 `SITE_DOMAIN` 的 Let's Encrypt 证书，生成 `conf.d/tls.conf`（TLS ≥ 1.2，最多 200 连接）；
  每小时比一次源证书，Caddy 续期（到期前约 30 天）后让 broker 退出由 docker 重启换证书（网关断线几秒，缓存补传）。账号 / ACL 两个 listener 共用（每网关一个账号，只能写自己的主题、读自己的 ack）。
- **树莓派安装**：开发机 `sh deploy/gateway/push.sh newco-gw01`（从 HEAD 打开发包 + 拷过去 + 从生产 .env 取密码经管道传入 + `install.sh`，幂等）。
  正式网关用发布页下载的包和清单：`install.sh --package … --manifest …`。第一次从旧布局（`app/` + `venv/`）升上来会原地换成新布局，
  不丢配置和缓存；不对劲用 `install.sh --restore-legacy` 退回，稳定后 `--purge-legacy` 清掉旧的。
  装好后：`newco-gw status`（积压 / gap / 对时）、`newco-gw ota status`（槽位和远程升级）、`newco-gw check`（试连云端）、`newco-gw logs`、`newco-gw fault plug_off=1`（模拟器故障注入）。
  文件：`/opt/newco-gateway/slots/{a,b}`（两套程序，`current` 指着在用的那套）、`/etc/newco-gateway/config.yaml`（样例 `deploy/gateway/config.example.yaml`）、`/var/lib/newco-gateway/buffer.db`；
  服务 `newco-gateway`、`newco-sim-lab`（driver=sim）、本机 `mosquitto`（只听 127.0.0.1）；journald 200 MB / 30 天。
  `gap` 里出现 `buffer_format_N`：有人绕过升级手工换过旧程序，没发完的数据被挪到 `buffer.db.fmtN.*`，尽快取走。
- 刷机清单、切换 / 回滚、下午测试计划：`../lab/树莓派上手清单.md`。
- 测试：`tests/test_gateway.py`（缓存 / 封批 / 重发 / 容量 / 对时 / 发送调度 / 混跑保护）、`tests/test_ingest_db.py`（需 TEST_DB_DSN）。

## 数据监控（11-12）：实时监控 / 历史曲线 / 告警

设计稿 `../design/monitoring/`（Fable 审稿 `fable-review-design.md`）；口径在 `newco/monitor.py`（单测 `tests/test_monitor.py`）。

| 接口 | 内容 |
|---|---|
| `GET /api/realtime?station_id=` | 按设备分组的测点最新值 + 数据质量 + 越限 + 工况摘要（出口 / 罐压、全站功率、运行台数），按站缓存 1 s |
| `GET /api/history?station_id=&points=a:b,site:p_total&range=10m\|1h\|24h\|7d\|30d` 或 `&start=&end=`（ms） | 最多 6 条；按跨度自动聚合：≤ 2 h 原始，≤ 2 天每 1 分钟，≤ 10 天每 15 分钟，更长每 1 小时；> 2 h 一律查 `telemetry_1m` 连续聚合（`95-telemetry-1m.sql`）。`data = [[ms, 均值, 最小, 最大]]`，缺数处插 null 断点并给 `gaps` |
| `GET /api/history/points` | 测点选择器（按设备分组，多表站有「全站总功率」） |
| `GET /api/alarms?station_id=<id>\|all&status=active\|unacked\|history\|all&severity=&since=` | 列表（进行中置顶）+ 计数（独立 count 查询） |
| `GET /api/alarms/{id}`、`POST /api/alarms/ack {ids}` | 详情 + 触发前后曲线；批量确认（逐条校验管辖范围，viewer 跳过） |

- **数据质量**：正常 / 超时（> max(15 s, 3 × 预期周期) 没有新值）/ 断线（网关离线、> max(60 s, 3 × 周期) 无应答 = 告警「测点无数据」同一阈值、
  BAD_OPEN / BAD_OVER / BAD_COMM）/ 未接入。**越限**单独计（只提示，不告警）：上下限 `config/point-limits.yaml`（压力上限 = 最高卸载设定 + 0.05、
  下限 = pressure_low；电表功率上限 = 额定 × 1.15）。
- **告警防抖**（`alarm-rules.yaml`）：`min_duration_s`（压力带 / 加卸载频繁 5 min）、`clear_after_s`（2 min）、`clear_below_*` 滞回
  （0.07 MPa / 10 次/h）、`merge_window_s: 600`（恢复后 10 min 内复发重开原告警）。
- **统计口径修正**（审查 E11/E13/E14/E2）：时长、电量、覆盖率按相邻样本时间差积分（上限 max(15 s, 3 × 周期)，不再按条数）；电能差分上限 =
  额定 × Δt × 1.5（75 kW / 60 s 一读的 1.25 kWh 不再丢），缺表时今日用电给小计不给全站；全站总功率某时刻缺任一块表就留空；
  启停式小机（实验台）不算比功率。
- **断网补传**：3～10 天前的补传也会重算聚合、电量和诊断，做法和以前漏算的怎么补见 [docs/late-data.md](docs/late-data.md)
- **电量口径**（P1-15，`newco/energy.py`）：小时聚合 `telemetry_1h` 每小时末值相邻相减、按站点时区自然日 / 月汇总；回退 / 超物理上限
  （计量对象额定 → `max_kw` → 电表额定 → 实测功率，× 1 h × 1.5）那一整小时不计、算一次分段（每次分段最多少计 1 小时电量，旧的分钟算法只丢 1 分钟）；只有功率的表按功率积分（估算）；缺小时标数据不全。
  总览「今日电量」：有总表用总表（多块相加），没有总表用全部分表之和（以前只算计量空压机的表）；没有总表时跳过一个测点都没有的分表、另报个数（总表没测点照样参与，按有表没数）；用能分析同一取表函数 `pick_total`。用能分析接口 `/api/stations/{站}/energy/*`
  由 `ENERGY_CONFIG=1` 打开。
- **金额开关**：`web/src/config.js` 的 `SHOW_MONEY`（构建时 `VITE_SHOW_MONEY=1` 打开）；现阶段关：总览浪费卡只显示电量，展示模式「年可省电费」换成进行中告警。
  实验台不显示浪费卡。诊断报告 / 节能对比为「规划中」页面。

### 预灌模拟历史（14 天）与清除

`newco/backfill.py`：用和实时模拟同一个物理模型（`Plant` / `Bench`）和同一份站点配置离线快跑，读数经 pointmap 编码 → 解码
（和网关同样的量化、换算、质量码），每 10 s 一个样本（LoRa 按上报周期 + 丢包），写到本站第一条实时数据之前的 14 天；
电能表读数整体平移接上实时第一条；所有灌入行 `time_quality = 'SIM_BACKFILL'`（实时行是 `SYNCED`）。灌完补算 `telemetry_1m`，清空该站
`diag_hourly` 让诊断任务按 14 天重算。

```bash
sh scripts/sim-history.sh fill st-demo-01 st-demo-02 st-lab-01          # 已灌过的站自动跳过
sh scripts/sim-history.sh purge st-lab-01 --backfill-only --yes         # 只删预灌（按 SIM_BACKFILL）
sh scripts/sim-history.sh purge st-lab-01 --before <切换时刻 ISO+08:00> --yes   # 接真设备前：删该时刻之前本站全部模拟数据
```

数据库集成测试（临时库 newco_test，不碰业务库）：服务器上 `sh scripts/test-db.sh`。

## 数据库备份（prod，2026-11-30 起）

- 每天 04:10（systemd `newco-backup.timer`）跑 `scripts/backup-db.sh`：`pg_dump -Fc` + 角色 → age 公钥加密（明文不落盘）→ 1000 MB 分片 →
  经 OSS 内网传到 keduyun 账号的桶 `keduyun-newco-backup-hz`（杭州、私有、版本控制），每次一个 `<前缀>/<日期>/<时间戳>/` 子目录（有 manifest.txt = 传全了）。周日另传 `weekly/`、每月 1 号另传 `monthly/`，
  生命周期规则按前缀删：日 7 天、周 28 天、月 183 天（7 / 4 / 6 份）。configd 签名私钥、`.env` + `secrets/` 打包加密传 `keys/`，内容或接收方变了才传。
- 服务器上没有 AccessKey：桶策略只允许服务器所在 VPC 匿名 PutObject（读 / 列 / 删都不行），服务器上也只有 age 公钥。
  age 私钥在开发机钥匙串 `keduyun-backup-age-identity`（离线另存一份）。最近一次成功：服务器 `/var/lib/newco-backup/last-success`、OSS `status/last-success.txt`。
- 安装（一次）：`sh /opt/newco/deploy/backup/install.sh <age 公钥>`。加接收方再跑一次（追加；只支持 `age1…` 公钥，不支持 ssh 公钥）；轮换公钥先手工删 `/etc/newco-backup/age-recipients.txt` 里的旧行。手动跑：`systemctl start newco-backup`，日志 `journalctl -u newco-backup`。
- 恢复：从 OSS 下载某次（`daily/<日期>/<时间戳>/`）的全部文件，`sh scripts/restore-db.sh <目录> <age 私钥文件> [--keep]`——起一个不接网络的临时库，
  pre_restore / pg_restore / post_restore，核对恢复出来的数不少于清单（不满足非零退出）。已有上次 `--keep` 留下的恢复库时拒绝运行。真灾备时用 `--keep` 保留卷，再接到 compose 的 db 上。
  2026-11-30 演练：1.2 GB 备份，pg_restore 9 分钟，0 错误；telemetry 2.2 亿行、3 个连续聚合、12 个 job、告警与线上一致；configd 私钥解密后 sha256 一致。

### 平台自检

- 每 5 分钟（systemd `newco-ops.timer`）跑 `scripts/ops-check.sh`：磁盘、内存、数据库、多久没进数、最近一次备份、容器有没有停或反复重启。阈值写在脚本开头。
- 结果在服务器 `/var/lib/newco-ops/status.json`。安装（一次）：`sh /opt/newco/deploy/ops/install.sh`；看一眼当前结果：`sh /opt/newco/scripts/ops-check.sh --dry`；日志 `journalctl -u newco-ops`。
- 默认不发通知。要发：在 `/etc/newco-ops.env` 填 `OPS_NOTIFY_URL`（是密钥，只放服务器，留着单引号）和 `OPS_NOTIFY_FORMAT`，再跑 `sh /opt/newco/scripts/ops-check.sh --test-notify` 看通不通。变化时发，恢复也发，严重的没好每天再发一次。
- 整台服务器挂了它也停，这种情况要靠外面的探活。

## 演示站（2026-12-05 老板会现场演示）

现场从零演示「登记 → 新型号 → 登记网关 / 开通包 → 虚拟网关上线 → 配设备下发 → 告警 → 日报」用。全部是模拟设备，不碰实验台和各模拟站。

- `newco/sim_demo.py` + `config/demo/sim-demo.yaml`：演示站模拟器（37 kW 定频空压机启停循环、DTSU666 电表、8CH 压力、汇川 MD520 变频冷却水泵跟随空压机），
  Modbus TCP；寄存器按型号库点表编码（水泵点表 `config/demo/pump-md520.json` 就是现场粘贴进型号库的那一份）。
  故障场景：`python -m newco.sim_demo fault pressure_low | idle | clear | show`。
- `deploy/demo/compose.yaml`：独立 compose 项目（服务器 `/opt/newco-demo`，和 `/opt/newco-sim03` 同一做法），不属于生产 compose、deploy.sh 不碰它。
  虚拟网关 = 真网关程序 `newco.gateway`（cloud 模式），配置和凭据来自平台下载的开通包；live = 现场演示站，b = 备用站「演示工厂 B」。
- 标准测点 key 新增 `p_suction` / `p_discharge`（水泵进 / 出口压力，MPa）；不复用 `p_outlet`（那是空压站出口压力，告警和实时页下限按它）。
- 演示步骤、账号（只有钥匙串条目名）、触发工具和重置脚本在 `deploy/demo/tools/`（12-12 从本机演示资料目录 demo-1205 收进来；演示手册在该目录 README.md，截图不在仓库）。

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
  collector.py               网关采集：轮询 → JSON → MQTT；session/seq 持久化（云端模拟网关用）
  gateway.py / buffer.py     边缘网关（树莓派）：采集 → SQLite 缓存 → MQTT/TLS，断网补传、应用层 ACK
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
deploy/gateway/               树莓派 install.sh / push.sh / config.example.yaml
docs/                        brand.md 品牌色与标志用法（VI 色值、页面主题色怎么对应）；api/ 接口文档快照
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
     └─ 实验台空压站 (st-lab-01) ── 网关 gw-lab-01「树莓派 5（实验台）」     已接入（模拟，见「实验台模拟」）
         ├─ dlx-c1     德力西 DLX-ACC6024 无油空压机（0.6 kW，12 L，单相，启停式 0.5 / 0.8 MPa）
         ├─ meter-c1   正泰 DDSU666 单相电表（Modbus RTU）：u、i、p_total、pf_total、freq、energy_imp_kwh
         ├─ ai8-lab    微雪 8CH 模块：CH1 p_tank、CH2 p_outlet（各接一台 PM300）
         ├─ pt-1/pt-2  建大仁科 PM300 压力变送器（4–20 mA，0–1.6 MPa；无自身测点）
         └─ env-1      建大仁科温湿度 + 大气压变送器（RS485）：temp_c、rh_pct、p_atm_kpa
用户：platform-admin（platform_admin）、demo-admin（tenant_admin @ AI 节能示范项目）、
      demo-operator（operator @ 华东一厂（模拟）；viewer @ 1 号空压站（模拟））、
      lab（site_manager @ 无锡实验室）、viewer（viewer @ 华东一厂（模拟））、
      east（site_manager @ 华东一厂（模拟）+ 华东二厂（模拟））、admin（platform_admin）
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

- 云端模拟网关（collector.py）仍无本地缓存，断网时只在内存排队 1 小时；边缘网关（gateway.py）有 SQLite 缓存 + 应用层 ACK（见「边缘网关」）。
- 首次部署时，ingest 订阅建立之前 collector 发出的几条消息会丢（持久会话从 ingest 第一次连接后才开始排队）。
- `/api/overview` 的机组状态暂按电表功率阈值判定（≥60% 额定为加载，<5% 为停机），角色（主机/调节/备用）按近 1 h 行为推断。
- 诊断：告警规则写死在配置文件；诊断 / 告警后台任务目前只跑模拟站（实验台接入后再加）；企业微信推送未接。
- MQTT 账号仍是静态密码文件 + ACL（dynamic-security 之后配）。
- 模拟器每次重启物理状态和电能表读数都会复位（电能计数按分段求差，不会算出负电量）。

## 1 号冷站（模拟，st-chiller-01，11-12）

方案 `../docs/platform-plan/冷站模拟方案.md`（Fable 内行审 `冷站-fable-review.md`、Codex 审 `冷站-codex-review.md`）。华东一厂下与 1 号空压站并列，验证「新场景 = 配置 + 模板 + 场景模块」。

- 链路同空压站：`simulator-chiller`（`newco/sim_chiller.py`，15 个 Modbus 从站：机组控制器 ×2、变频器 ×6、电磁流量计 ×2、8CH 温度 / 压差、室外温湿度、电表 ×3）→
  `collector-chiller`（gw-chiller-01，`config/site-chiller.yaml`）→ mosquitto → ingest → db。测点 86 个，5 s（电能 / 累计量 60 s，温湿度 10 s）。
- 站点 / 设备 / 测点：`deploy/db/init/97-chiller-station.sql`（主机 / 泵 / 塔 `kind = other`，类型在 `device_type`）；点表模板 `config/pointmap.yaml`（chiller_ctrl / vfd_generic / emf_flowmeter / ai8ch_chw_temps / dtsu666_plant / rika_th_outdoor）。
- 场景模块：`config/stations.yaml:modules`（`st-chiller-01: chiller`）；场景配置 `config/scenes/st-chiller-01.yaml`（refs 角色绑定、derived 派生测点公式、KPI、工况条、趋势、告警）；
  引擎 `newco/scene.py`（受限表达式，不用 eval；缺数 → 空；比值类历史按 ∫分子 / ∫分母），冷站诊断发现 `newco/scene_chiller.py`（写 diag_result module = chiller）。
  空压站规则（压力带 / 加卸载 / 压力低）对冷站不评估；平台规则（测点无数据、网关离线）照常。
- 孪生：`config/twin/st-chiller-01.json`（由 `scripts/gen-twin-chiller.py` 生成），`views.2d` = 坐标式工艺图（`web/src/components/twin/TwinSchematic2D.vue`），`views.3d` 用模型库
  （新增 `waterHeader` 分集水器、`airHandler` 空调箱；管道介质 chw_s / chw_r / cw_s / cw_r，冷冻水管带保温；`scene.rack` 管廊标高正交走管）。
- 派生 KPI：冷站综合能效 EER = 制冷量 / 总进线功率，kW/RT = 3.517 / EER（< 0.70 优、0.70–0.85 良、> 0.85 待改进）；制冷量 = 1.163 × 流量 × 温差；主机 COP（估算，流量按专用泵频率分配）；
  冷却塔逼近度 = 出水 − 湿球（Stull 2011）；输送系数 WTF；热平衡偏差。全站总功率只用总表（电表用电配置 `energy_meter.is_total`，P1-13a 起；原 `device.rated.role = main` 已回填），不和主机分表相加。
- 故意留的可诊断问题：① 冷冻泵下限 42 Hz → 部分负荷大流量小温差（夜间温差约 2–2.5 K）；② CT-2 逼近度 ×1.6（两塔同频，出水高约 2 K）；③ CH-1 冷凝器趋近温差 3.6 K（另一台 1.6 K）。
- 故障注入：`docker compose exec simulator-chiller python -m newco.sim_chiller fault chiller_trip=ch-2`（或 `pump_trip=chwp-1`、`fan_trip=ct-1`、`sensor_open=chw_supply_c`、`silent=1`）；
  `... fault clear` 恢复，`fault show` 查看。主机 / 泵故障告警立即开（严重），断线 / 中断走平台规则。
- **预灌模拟历史**：`sh scripts/sim-history.sh fill st-chiller-01 --emit-s 30`（14 天，30 s 一点，`time_quality = SIM_BACKFILL`）。
  **清除**：只删预灌的 `sh scripts/sim-history.sh purge st-chiller-01 --backfill-only --yes`；删某时刻之前本站全部模拟数据（含实时模拟、诊断、告警）
  `sh scripts/sim-history.sh purge st-chiller-01 --before 2026-12-01T00:00+08:00 --yes`。不要冷站时：`.env` 的 COMPOSE_PROFILES 不变，`docker compose stop simulator-chiller collector-chiller`。
- 权限：按组织授权。admin 全部；east（华东一厂 + 二厂）可见；**viewer 的范围是「华东一厂」整个分厂 → 也能看到冷站**（按工厂授权的现有逻辑，未改）。

## 现场能效 agent（newco/agent，11-14 初版）

自研轻量 agent（不用 LangChain / Agents SDK）：OpenAI 兼容 Chat Completions + tool calling 循环，模型默认百炼 qwen-plus，
工具全部只读、经平台 HTTP API 取数（不直连数据库），只给建议、不动设备。配置 `config/agent.yaml`；换模型 / 改走平台中转只改 `model.base_url`。

```bash
# 依赖：openai httpx pyyaml（11-14 起 openai 进了镜像，云端 agent 服务要用）；Python ≥ 3.10
export DASHSCOPE_API_KEY=…   # 百炼密钥，从自己的密钥库取，不要写进仓库
export NEWCO_API_USER=lab NEWCO_API_PASSWORD=…        # 平台账号（只读即可）
python -m newco.agent ask "实验台空压机今天运行怎么样？" --verbose   # --verbose：每步工具调用 / 耗时 / token；--trace f.json 存轨迹
python -m newco.agent chat -v                                         # 交互模式（/reset、/quit）
python scripts/agent-smoke.py out.md                                  # 5 个问题冒烟，输出 Markdown
python -m unittest tests.test_agent                                   # 假模型 / 假 API 单元测试
# 没装依赖时：uv run --no-project --with httpx --with pyyaml --with openai python scripts/agent-smoke.py out.md（失败题 → 退出码 1）
```

| 模块 | 内容 |
|---|---|
| `loop.py` | 最大轮数（最后一轮 tool_choice=none 强制总结）、单工具超时、整体超时、错误 / 坏 JSON / schema 不符回填给模型、同参调用复用、单结果截断、上下文超限时旧工具结果换占位 → 再丢最早历史 |
| `tools/data.py` | list_sites、get_site_overview（/api/realtime + /api/overview）、get_realtime、get_history（/api/history，客户端再聚合 ≤ 120 行）、get_alarms |
| `tools/compressor.py` | analyze_compressor_runs（启动次数 / 每小时 / 占空比 / 电量）、estimate_leak（夜间保压掉压法泄漏 + 打压法排气量与 kWh/m³ + 年泄漏电费 + 泄漏占空压机实际耗电比例）、estimate_saving（按实测耗电年化后算降停机压力 / 堵漏的节电，不用额定功率 × 小时）；参数和站点知识（`site_notes`，如 14 W 传感器电源不能关）在 `agent.yaml:sites`，目前只有 st-lab-01 |
| `tools/base.py` | 注册表；参数 schema 必须 `additionalProperties: false`；`kind: control` 的工具执行前必须过 `SafetyGate.check`，默认 DenyAll（一期没有任何控制工具） |

### 云端 AI 巡检 + 日报（compose 服务 `agent`，11-14）

**决定（11-14 技术负责人）：agent 先在云端（杭州）跑，不上树莓派、暂不部署大模型中转 llm-relay。** 中转代码（`newco/llm_relay.py`、
`98-llm.sql`）保留，compose 里放在单独 profile `llm-relay`，默认不拉起；`migrate.sh` 在 `COMPOSE_PROFILES` 不含 `llm-relay` 时跳过 98-llm.sql。

- 调度（`newco/agent/service.py`）：每小时 **HH:05**（间隔可配 `insight.patrol_every_hours`，默认 1，从 0 点起对齐，如 3 → 00:05、03:05 … 21:05）对 `agent.yaml:insight.sites`（一期只有 st-lab-01）巡检；每天 **07:00** 出前一日日报。
  **先占位再跑**：开始时插 `status=running`（调度产出每个时段唯一，`agent_insight_sched_uniq`）→ 两个进程不会重复跑 / 重复花钱，
  失败也占位 → 不重试；重启后只补当前时段；遗留 running 超过 10 分钟标 failed。单次整体超时 180 s（运行器 170 s 收尾，
  模型客户端 `max_retries=0`，到 180 s 守护线程判超时并取消）；超时 / 输出不合格 / 崩溃都记已花的 token 和费用。
- 站点按 `insight.tenant` + code 定位（code 只在租户内唯一）；模型补查工具锁定本站（别的站 / all 拒绝，不给 list_sites）。
- 数据库：agent 每条连接 `statement_timeout=10s`、`lock_timeout=3s`；AI 接口 / `/api/runs` 在事务里 `SET LOCAL`（10 s / 20 s）。
- 取数：工具经内网直连 `http://api:8000`（`NEWCO_PLATFORM_URL`），只读平台账号 **ai-agent**（viewer，只授权 st-lab-01，`99-agent.sql`；
  密码 `.env` 的 `AGENT_API_PASSWORD`，seed-test-users.sh 写哈希）。结果写 `agent_insight`，库账号 **newco_agent** 只能写这张表（`AGENT_DB_PASSWORD`）。
  百炼 key（`DASHSCOPE_API_KEY`）只注入 agent 容器。
- 看板问答（P2-12b 起用，`AI_CHAT` 开关）用另一个账号 **ai-chat**（`99zt-platform-reader.sql` 建并登记进 `platform_reader`）：全部站只读
  （新建的站自动覆盖），只能 GET、只能内网直连登录（带 `X-Forwarded-For` 的登录拒绝），管理平台不能停用 / 重置它。密码 `.env` 的
  `AGENT_CHAT_API_PASSWORD` **不自动生成**，人工写入后由 seed-test-users.sh 写哈希；没配 = 登不上。紧急关闭：
  `UPDATE users SET status = 'disabled' WHERE login = 'ai-chat'; DELETE FROM auth_session WHERE user_id = (SELECT id FROM users WHERE login = 'ai-chat');`
  （迁移重跑不会把它改回启用）。
- 结构化输出（`newco/agent/insight.py`）：代码预取固定一组工具（总览、今日 / 近 N h（= 巡检间隔）启停分析、24 h 告警、泄漏、节能）→ 数字整理成事实表 F1…、
  节省候选 S1… → 模型只写 summary / title / cause / suggestion，证据引用 F 编号、节省引用 S 编号 → **数值由代码按编号从工具结果填**；
  文字里的每个数字再和工具结果比对（容差按小数位；kW↔W、MPa↔kPa、s↔min 视为一致），对不上让模型改写一次（不带上下文），仍不对标
  `checks.unverified_numbers`；同单位比对时有效数字不能比工具值少（最多要求 3 位：12.4% 写 12% 不算对）。网关 > 5 min 无上报 → `stale_data`（不调模型）。
  告警明细进提示词前逐条补上对象（位号加名称）、所属网关、结束时间（没恢复的写「仍在持续」），事实表里一条告警一行
  （编号 = 规则|对象|开始时刻）；系统提示词第 8 条规定什么情况下才能把两条告警说成同一件事（起止时间有重叠，且对象相同或是
  网关离线和它下面的设备；拿不准就分开写并注明「时间接近，未确认相关」）。日报时间线的告警行带起止时刻和对象，前端按同一口径合并：
  同一对象（恢复后 20 分钟内再报也算），或网关离线和离线期间它下面开始的设备告警；同一网关下的平级设备不合并。
  日报的 kpis / timeline / 告警回顾 / markdown 全由代码算；告警条数、累计时长、网关在线率用 SQL 汇总当天告警（裁剪到 00:00–24:00，不受明细 50 条上限影响）。
- 计量：每次记 tokens 和估算费用（qwen-plus 输入 0.8、输出 2 元 / 百万 token，`insight.price_*`）；每站当日 ≥ 10 元（`daily_cap_cny`）→ 跳过记 `skipped`。
  实测一次巡检约 1.5 万 token、0.014 元，30 s 左右。
- 接口（`newco/api_ai.py`，按 user_scopes 校验站点）：`GET /api/sites/{site}/ai/latest`（最新巡检 + 正在跑的 running + 上次成功 + 今日发现计数 + 下次巡检时间）、
  `GET /api/sites/{site}/ai/patrols?date=`、`GET /api/sites/{site}/ai/daily?date=`（缺省最近一份 + 30 天目录）、
  `POST /api/sites/{site}/ai/feedback {"insight_id", "finding_key", "useful"}`（finding_key 空 = 整条；同一人可改）。
- 启停次数统一口径（11-14）：**以 1 s 原始数据为准**——功率 ≥ 5% 额定（实验台 30 W）为运行，启动 = 相邻有效样本 停机 → 运行。
  平台 `diag_hourly.cycles` 对启停机存的就是这个（以前是「加载 → 卸载」次数，启停机只有停机那一秒恰好落在 5–60% 额定时才计到，偏少）；
  agent 的 analyze_compressor_runs 改用 `GET /api/runs`（同一 SQL 口径；窗口前已在运行的段返回 `in_progress`，不算启动）。口径变更后回填
  （每 24 h 一批各自提交，不长时间占锁；11-14 已回填过 14 天，不用再跑）：
  `docker compose exec api python -m newco.diag_task rehour t-demo st-lab-01 14`。

```bash
docker compose exec agent python -m newco.agent patrol --site st-lab-01 --now      # 立即巡检（trigger=manual，不占调度时段）
docker compose exec agent python -m newco.agent daily --site st-lab-01 --date 2026-11-14
docker compose exec agent python -m newco.agent patrol --site st-lab-01 --now --dry-run   # 只打印，不写库
docker compose logs -f agent                                                       # 调度日志：每次 status / tokens / 费用 / 耗时
docker compose exec db psql -U postgres -d newco -c "SELECT id, kind, trigger, status, created_at, tokens, cost_cny_est FROM agent_insight ORDER BY id DESC LIMIT 10"
SERVICES="api agent" sh scripts/deploy.sh                                          # 只重建 api + agent（不重启采集链路 ingest / mosquitto）
```
