# 自动化 A 期：提醒类规则 + 群机器人通知（详细设计和 PR 拆分）

> 2026-12-12 起草，同日按 Fable 核对裁定改第二版；基于 `origin/main`（c524d35）实际代码核对。本文只是规划，不含代码改动。
> 来源：《8 件事裁定》（同目录 `自动化-8件事裁定.md`，第 4 条通知是硬规格）、《自动化与控制方案》（给强哥 / 陆总的 16 页方案 PDF，不在仓库：第 1–9 页、第 15–16 页）、energy-docs 仓库《设备与告警管理计划》§5、§7.3、§10。
> 口径同 `phase2-model-ai.md`：只合并不部署；每个新功能一个开关、默认关，关着时接口、页面、告警行为与现在逐条相同；凡写「现有 / 已有」的都在 `origin/main` 里看过，附文件和行号；没看到的写「未核实」。
> 界面文字一律用「服务商」「登记」（#195 已改名）。
> 2026-12-16 更新：告警通知怎么发、发给谁待强哥开会定，**N4–N6 暂停**；规则线（R2–R6）先做，通知只留位置——动作里「发到哪」显示「待定」，规则触发后只在平台里产生告警（`ALARM_NOTIFY` 保持 0）。R2–R6 不依赖 N4、N5：规则告警的通知在 N3 里本来就一律 `skipped/rule_no_notify`，接上通知路由那部分等通知线恢复再做。搭建页的设计图和两条取舍（没发布过的草稿可删、平均值第一版不露出）已由 Fable 裁定，写进 §3、§8、§10、§11。
> 叫法对照：本文「站点经理」= 角色 `site_manager`（界面现叫「管理员」）；裁定里的级别「严重 / 重要 / 一般」= `critical` / `warning` / `info`，**界面一律沿用现有的「严重 / 警告 / 提示」**，本文写界面文案处也按现有叫法。

## 0. 结论先行

1. **A 期主线 16 个编号（N6 超 600 行拆成两个 PR，实为 17 个），另有尾包 2 个**（T1 关口 H 前置必修、T2 内置规则调阈值），尾包不算进 A 期主线。通知链路排最前。
2. **两个演示节点。** N1–N5 合完 =「配一个群 → 现有告警进群」；再加 R1–R6（共 11 个）=「配一条规则 → 群里收到消息」，这是最小可演示集。**N6（防刷屏全套）合入前，`ALARM_NOTIFY` 只许对兜底群和实验台打开。**
3. **新开一个服务 `automation`**（同一镜像、单副本、`profiles: [automation]`），通知发送、规则评估、回放三个线程都在里面，不放进 api。理由：api 连接池只有 4 个连接（`newco/api.py:71`），每次部署都重启；发 webhook 是外网请求。api 是单进程 uvicorn（`compose.yaml:139` 没有 `--workers`），发送又不在 api 里，所以不会因为 api 多副本而重复发；`automation` 用会话级咨询锁保证同时只有一个实例在发、在判。库账号 `newco_auto` 单独建，最小授权。
4. **复用 `notify_task` 和触发器 `notify_enqueue` 做事件队列，不用 `notification`。** 告警写入和入队在同一事务里（`99ze-notify.sql`），三方写告警的地方都不用改。新增渠道、订阅、发送记录三张表。积压的 `pending` 在 N1 迁移里按写死的截止时刻标成 `skipped`，并且先以开关关着的状态上线一次（计划 §10 第 17 段「捡回通知前必修」①）。N1 同时收回 99ze 给 `newco_api` 的 `notify_task` / `notification` 写权限；PR #58 维持关闭。
5. **规则产出的告警写进现有 `alarm` 表，`rule = 'ur_<规则 id>'`、`module = 'automation'`、`subject` = 设备 code 或空。** 去重键、合并窗口、维护窗口、生命周期触发器全部沿用。R1 先行：让现有评估线程的 `open_alarms`（`newco/diag_task.py:601`）不再碰 `ur_` 告警，并把开 / 恢复告警的 SQL 抽成公用函数，两边用同一份。
6. **判定核心写成纯函数 `newco/rule_core.py`**，云端评估和回放共用（以后网关、补判也用它）。**计时一律用库的 `now()`**，状态存库，重启不丢。
7. **规则的草稿 → 发布 → 版本 → 回滚照搬孪生图那套**（`99zn-twin-layout.sql`；`newco/api_admin_twin.py:712` `_new_version`、`:723` 发布、`:754` 回滚）。
8. **内置规则 A 期只读展示，判定代码一行不动。** 调阈值和关口 H（切 `ALARM_RULES_SOURCE=db`）移到尾包 T1、T2，不进 A 期主线。
9. 告警线第 19、20 段并进本计划（覆盖接口进 T2，页签进 R6 / R10），第 21 段保留原样，第 22 段（关口 H）保留并挪进尾包；详见 §1.3。

## 1. 范围

### 1.1 A 期主线做什么

| 块 | 内容 |
|---|---|
| 通知 | 企业微信群机器人、钉钉群机器人（共用一个适配器）；渠道、订阅、分级、静默、去重、合并、限频、升级提醒、恢复通知、每日汇总、发送记录和重试、渠道自动停用、发送测试、地址加密、域名白名单、钉钉加签。裁定第 4 条逐条对照见 §6.10 |
| 规则 | 提醒类规则：触发（四种）→ 条件 → 动作；表单式搭建；草稿 / 发布 / 版本 / 回滚；停用；每站配额钩子（A 期不限） |
| 执行 | 云端评估线程（10 秒一轮）；持续计时存库；数据不可信不判 |
| 回放 | 用历史数据跑草稿或某个版本：触发次数、累计时长、估算电量、逐次清单 |
| 运行记录 | 每次触发 / 恢复 / 不判 / 停用都记一行，带当时读数和判定过程 |
| 模板 | 平台公共模板（种子）；从模板新建 |
| 日历 | 法定节假日 / 调休表（平台维护）+ 项目例外日 |
| 内置规则 | 现有写死规则在项目「自动化」页签里只读显示：名称、级别、当前参数、近 7 天次数 |

### 1.2 A 期主线不做

| 不做 | 去哪 |
|---|---|
| 控制类规则、网关执行器、写驱动、业主确认、急停 | B 期；`auto_rule.kind` 的 CHECK 只放 `reminder` |
| 短信、电话语音、个人推送、值班表 | A+ |
| 站内收件箱和铃铛 | 第 18 段已取消；`notification` 表不写不删 |
| 断网补传后的补判（含 `unknown_since`、延后 10 分钟执行那套） | A+；A 期数据不可信时只是不判 |
| 「告警产生 / 恢复」触发类型（含 `cursor`、`rule_note` 投递） | A+ |
| `count` 条件（近 N 分钟次数） | A+ |
| 服务商私有模板 | A+；进公共库仍是 C 期 |
| 跨项目规则列表页 | A+；A 期规则只在项目详情里看 |
| 「AI 写一段说明」动作、一句话搭规则 | A+；动作类型先在 schema 里占位、校验时拒 |
| 「记一笔」进 AI 日报 | A+；A 期只进运行记录 |
| 内置规则调阈值、关口 H 切库 | 尾包 T1、T2 |
| 规则触发规则、自由公式、跨项目取数、外部系统调用 | 不做（方案第 9 页） |
| 型号默认规则（点表 `alarms` 段）的展开求值 | 原第 19 段这一半作废，以后用「型号推荐模板」实现 |

### 1.3 和告警线第 19–22 段的关系（避免两套告警规则界面）

| 段 | 原范围（计划 §7.3） | 处理 |
|---|---|---|
| 19 型号默认规则求值 + 项目覆盖接口 | 点表 `alarms` 段展开；`diag_task` 加通用 `threshold` / `state` 求值；项目 / 设备覆盖接口 | **拆开**：覆盖接口进**尾包 T2**；通用求值**作废**，由规则引擎代替；点表 `alarms` 段展开以后用「型号推荐模板」做。`alarm.device_id` 填充 99zc 触发器已做（`99zc-alarm-lifecycle.sql:144`） |
| 20 告警规则前端 | 项目详情「告警规则」页签；型号详情默认告警 | **并进本计划**：项目详情新页签叫「自动化」（R6），内置规则只读列表（R10），调阈值抽屉随 T2；不另做「告警规则」页签。型号详情默认告警的字段对齐在 P2-08b |
| 21 统计 + 导出 + AI 衔接 | 统计四个维度、CSV、`get_alarms` 新字段 | **保留原样**。「按规则」统计要能把 `ur_<id>` 翻成规则名（R5 提供翻译函数，见 §4.3）；`alarm.module` 现在只写不读（全仓库只在 `diag_task.py:66、89` 出现），加 `automation` 不影响现有查询 |
| 22 关口 H | 全量审、越权矩阵、切 `ALARM_RULES_SOURCE=db`；复查要不要去掉 `notify_enqueue` | **挪进尾包 T1**，切库时点在部署时由强哥点头。「去掉 `notify_enqueue`」一条**作废**（本计划复用它） |

## 2. 现状核对（读代码确认的）

| 项 | 现状 | 位置 |
|---|---|---|
| 告警评估 | api 进程里的线程 `diag`，`Worker.run` 四个任务：诊断 60 s、告警 10 s、每日快照、归档 60 s；咨询锁 `LOCK_DIAG / LOCK_ALARM / LOCK_LIFECYCLE`（`0x6E6463_01..03`） | `diag_task.py:39`、`:816-830`；`api.py:80`（`DIAG_WORKER=0` 可关） |
| 规则读取 | `rules_for` 合并全局 + 场景 + 站级覆盖；来源 `ALARM_RULES_SOURCE`（缺省 yaml）；参数变了防抖清零 | `diag_task.py:83`；`alarm_rules.py:30、225、266-287` |
| 写告警 | `apply_alarms`：最短持续（内存单调时钟）、恢复 `clear_after_s`（缺省 30 s）、合并窗口重开、`prev_alarm_id`、`module` | `diag_task.py:607-664`（重开查询 `:634`，INSERT `:648`，恢复 `:660`） |
| 未恢复告警 | `open_alarms` 取本站全部未恢复告警，只排除 `EXTERNAL_RULES`；不在本轮 `active` 里的按 `clear_after_s` 恢复 | `diag_task.py:598-605`、`:657-663` |
| 重启 | 已开的告警先满 30 s 不成立才恢复 | `diag_task.py:759` |
| 场景规则 | 判定读场景 YAML，三态 | `diag_task.py:767-773`；`scene.py:307` |
| 移出互斥 | 按站的事务级咨询锁 `ALARM_STATION_LOCK = 7202` | `diag_task.py:194-200`、`:753` |
| 生命周期 | `alarm` 4 个触发器：按 subject 填 `device_id`、维护窗口标 `suppressed`、提示级恢复自动关闭、重开 `repeat_count+1`、状态跳变写 `alarm_event`（kind 已含 `notified`、`escalated`） | `99zc-alarm-lifecycle.sql:57-75、144-231` |
| 通知队列 | `notify_task`（triggered / reopened / unsuppressed / recovered / assigned / escalate；唯一键 = 事件 id，升级 = 告警 + 级数）；触发器 `notify_enqueue`：提示级（`alarm_level.notify = false`）、被屏蔽的、补种的不入队，恢复只在 `notify_recovery`（只有严重级）；函数级 `lock_timeout = 200ms` | `99ze-notify.sql` |
| 99ze 授权 | `GRANT SELECT, INSERT, UPDATE ON notify_task, notification TO newco_api`（「给 PR-B1 预留」）；`tests/test_notify_db.py:350-370` 断言这两项为真 | `99ze-notify.sql` 授权段 |
| 谁在写 notify_task | 全仓库 `newco/`、`web/src/`、`scripts/` 没有代码写 `notify_task` / `notification`（`grep` 已核实）；只有触发器（SECURITY DEFINER）和测试 | — |
| 升级种子 | `alarm_level` 严重级 `escalate_min = '{10,30}'` | `99zb-alarm-rules.sql:20-23` |
| 发送循环 | 未合并的 PR #58（已关闭，分支 `feat/p2-17b1-notify-loop` 8e32924）：`newco/notify.py`、开关 `ALARM_NOTIFY` 关时标 `skipped/disabled`、`LOCK_NOTIFY = 0x6E6463_04` | 分支，非 main |
| 规则中文名 | `RULE_NAME` 字典（内置 + 冷站规则）；看板列表 `RULE_NAME.get(rule, rule)`，不认识的直接显示代码；agent 日报 / 巡检也引用 | `newco/alarm_names.py:3`；`api.py:1678`；`newco/agent/insight.py:36`、`newco/agent/tools/data.py:221-226`（`newco/agent/store.py` 按原始规则码分组，不引用 `RULE_NAME`） |
| 授权 | 6 个角色；能力表 `ADMIN_CAPS`（默认拒绝）；演示账号 rw 降 ro；`platform_reader`（ai-chat）不进能力表；`ai-agent` 是 viewer | `authz.py:20、25、30-48、51、174-182`；`99-agent.sql:2` |
| 审计 | `audit(c, request, action, …)`；`ACTION_LABELS`；客户可见前缀 `CUSTOMER_AUDIT_PREFIXES` | `audit.py:35、56`；`api_admin.py:469` |
| 孪生图版本 | 不可变版本表 + 每站一行（`published_id`、`draft`、`draft_rev`）；按列授 UPDATE；反向 SQL 在 `deploy/db/rollback/` | `99zn-twin-layout.sql`；`api_admin_twin.py:269、371、473、646、712-796` |
| 开关透出 | `/api/admin/me` 的 `features`，新近开关只在开时出键 | `api_admin.py:186-200` |
| 历史数据 | `telemetry` 原始 90 天；`telemetry_1m`（avg/min/max/n_good/n）；`telemetry_1h` | `99h-retention.sql:2`；`95-telemetry-1m.sql`；`99i-telemetry-retention.sql:10-41` |
| 状态测点 | 标准键 `run`、`fault`、`p_total`、`energy_imp_kwh`；运行口径 `machines_running` | `device_types.py:20、25、37`；`diag_task.py:515` |
| 前端 | 告警中心、详情、维护窗口；项目详情页签；手机清单 `viewports` 是替换 | `web/src/admin/router.js:60`、`nav.js:21-23`、`views/ProjectDetail.vue:122-129`、`web/tests/e2e/mobile-pages.mjs:19、48、54` |
| 迁移 / 部署 | 最新 `99zx-rename-service-provider.sql`；`migrate.sh` 字节序、重跑后面全部；`deploy.sh` 缺省重建 `mosquitto ingest api agent caddy`；configd 用 profile | `scripts/migrate.sh:9-14`；`deploy.sh:104`；`compose.yaml:183` |

## 3. 规则模型

### 3.1 表（R2 `99zzd-automation-rules.sql`；R10 `99zzx-automation-templates.sql`（占位））

**`auto_rule`（每条规则一行，对应 `twin_layout`）**：`id`（告警 `rule` 写 `ur_<id>`，不随版本变）；`tenant_id` + `station_id`（复合外键到 `station`）；`name`（1–60 字，同站唯一）；`kind`（`CHECK (kind = 'reminder')`）；`status`（`draft` / `enabled` / `disabled`）；`published_id`（复合外键 `(id, published_id)` → 版本 `(rule_id, id)`）；`draft`（≤ 64 KB）、`draft_rev`、`draft_base_id`、`draft_by`、`draft_at`；`disabled_reason`、`disabled_by`、`disabled_at`；`created_by`、`created_at`。`template_version_id` 随 R10 的模板表一起加。`status = 'draft'` 当且仅当从没发布过。

**`auto_rule_version`（不可变）**：`id`、`rule_id`、`station_id`、`seq`、`content`（3.2）、`summary`（改动摘要）、`sentence`（一句人话）、`rollback_of`、`note`、`created_by`、`created_at`。触发器拒 UPDATE / DELETE（照抄 `twin_layout_version_guard`）。

**`auto_rule_state`（持续计时）**：主键 `(rule_id, subject)`；`version_id`、`phase`（`idle` / `pending` / `active` / `clearing`）、`cond_since`、`clear_since`、`unknown_since`（数据不可信的起点，相位保持原样、计时冻结）、`last_eval_at`、`last_values`（≤ 4 KB）、`alarm_id`。时间列全部由库的 `now()` 写。正在攒时间（`pending` / `clearing`）的每轮写；别的有变化才写，没变化每 60 秒写一次 `last_eval_at`。规则线程在内存里不留计时，每轮从库里读。

**`auto_rule_run`（运行记录）**：`id`、`rule_id`、`version_id`、`station_id`、`subject`、`at`、`kind`（`fired` / `cleared` / `skipped_unknown` / `suppressed` / `action_failed` / `disabled`）、`alarm_id`、`detail`（读数、每个条件真假、动作结果，≤ 8 KB）、`ledger`（「记一笔」）。索引 `(rule_id, at DESC)`、`(at)`、`(alarm_id)`。保留 180 天。

**`auto_heartbeat`**：每个线程一行（`thread`、`at`、`version`），规则线程每轮写一次，升级扫描和规则列表据此判断规则线程是否在跑（§6.4）。

**`auto_job`（回放任务）**：`id`、`kind`（A 期只有 `replay`，CHECK 留口给 A+ 的 `backfill`）、`rule_id`、`station_id`、`source`（`draft` 带内容快照 / `version_id`）、`t0`、`t1`、`status`、`progress`、`result`（≤ 256 KB）、`error`、`requested_by`、时间列、`lease_until`。

**`cn_calendar`（平台维护）**：`day`、`kind`（`holiday` / `workday` 调休上班）、`note`。一年一份种子 `99zzf-cn-calendar-2026.sql`、`99zzg-cn-calendar-2027.sql`，照国务院办公厅的放假通知原文写，链接在文件头，可重复执行；明年的通知（一般 11 月发）出来再加一份，不推算。**`auto_calendar_day`（项目例外）**：`station_id`、`day`、`kind`（`off` / `on`）、`note`。工作日 = 周一到周五 − `holiday` + `workday`，再按项目例外覆盖。

**`auto_template` / `auto_template_version`（R10）**：A 期只有平台模板（`owner_kind` 列 CHECK 只放 `platform`，A+ 再放 `agent`）；版本不可变，`content` = 规则内容 + `slots`（要选的设备）+ `params`（名称、类型、默认、上下限、步长、单位）。

授权：`newco_api` 对规则、版本 SELECT / INSERT，规则按列 UPDATE（同 99zn）；对规则另有 DELETE，但只删得掉从没发布过的：版本行用普通外键（不级联）指着规则，有任何版本就删不掉。项目例外日可增删改，`cn_calendar` 只读（平台用种子维护）。对 `auto_rule_run`、`auto_rule_state`、`auto_heartbeat` 只 SELECT——停用规则要动这些表，只能经 SECURITY DEFINER 函数 `auto_rule_disable(站, 规则, 操作人, 原因)`（停用信息三列不给 UPDATE，绕不过去；转启用时触发器自动清掉）；对 `auto_job` SELECT / INSERT、UPDATE 只给 `status`。`newco_auto` 对状态、运行记录、心跳、任务读写，对规则 / 版本 / 模板 / 日历只读；写 `alarm`、读 `telemetry` 等的授权随 R5（`99zze`）。

### 3.2 规则内容（`newco.rule/1`）

```json
{
  "schema": "newco.rule/1",
  "trigger":    { "type": "state_change", "targets": [101, 102], "to": "running" },
  "conditions": { "op": "and", "items": [ { "type": "period", "during": ["20:00", "07:00"], "days": "workday", "calendar": true },
                                          { "type": "fresh", "devices": ["$target"], "within_s": 180 } ] },
  "hold":       { "for_s": 1800, "clear_after_s": 120 },
  "actions":    [ { "type": "alarm", "severity": "warning", "title": "非生产时段空压机未停" },
                  { "type": "notify", "channel_ids": [12] },
                  { "type": "assign", "user_id": 345 },
                  { "type": "log", "meters": [881], "what": "energy" } ]
}
```

上例的空压机自己有读数。靠电表判断运行的设备自己没有读数，`fresh` 要选量它的电表。`fresh` 只能放在「并且」里（不新鲜 → 整条规则不判），放进「或者」校验报错。

**触发（A 期四种）**

| type | 字段 | 实例（subject） |
|---|---|---|
| `threshold` 测点越限 | `targets`（设备 id）、`key`、`op`、`value`、`clear`（恢复值，滞回）、`agg`（`last` / `avg`）、`window_s`（`avg` 时 60–3600） | 设备 code |
| `schedule` 到点 / 时段 | `at`（HH:MM）或 `during`（可跨零点）、`days`（`workday` / `offday` / `all` / 星期数组）、`calendar` | 空（整站） |
| `state_change` 设备状态 | `targets`、`to`（`running` / `stopped` / `fault` / `offline`） | 设备 code |
| `data_gap` 数据中断 | `targets`、`keys`（可空）、`gap_s`（≥ 60 且 ≥ 3 × 预期周期） | 设备 code |

设备状态：有 `run` 测点用它；没有的用计量它的电表 `p_total` ≥ `stop_ratio` × 额定（口径同 `diag_task.machines_running`，`:515`）；`fault` = 1 为故障；`offline` = 设备全部测点超时；都取不到 = 未知，不判。

**条件（且 / 或最多两层）**：`compare`（`device` 或 `$target`、`key`、`op`、`value`、`agg`、`window_s`）、`period`（同 `schedule.during`）、`state`（`device`、`is`）、`fresh`（`devices`、`within_s` 缺省 180；不新鲜 → 整条规则本轮未知）。

**平均值（`agg = avg`）第一版搭建页不露出**（Fable 裁定：「连续多久」和「恢复值」已能挡波动，「5 分钟平均低于」和「低于连续 5 分钟」用户容易分不清）。后端和校验保留；内容里已带平均值的（模板或接口来的），搭建页保存时原样保留，一句人话和条件行只读显示「出口压力 5 分钟平均值低于 0.6 MPa」。

「几点」那一分钟正好在重启或部署，当天就不触发，**不补判**（和断网补传一样，A 期只判当下）。

`hold.for_s`（0–86400）= 触发和条件同时连续成立多久才执行动作；「几点」只成立那一分钟，约 10 秒判一轮，所以它的 `for_s` 最多 30；`hold.clear_after_s`（缺省 120）= 连续不成立多久算恢复；`threshold.clear` 是滞回。

**动作**

| type | 字段 | 限制 |
|---|---|---|
| `alarm` | `severity`、`title`（缺省 = 规则名） | 每条规则最多一个。**选「提示」级时，搭建页明示「提示级不会即时通知，只在告警中心显示」**，08:00 汇总等通知渠道定了再写（99ze 触发器对提示级不入队） |
| `notify` | `channel_ids`（可空 = 只按订阅） | **通知方式定之前搭建页显示「待定」，`channel_ids` 非空一律拒。** 渠道必须能用于本站；**没有 `notify` 动作的规则，它的告警不进群，即时和 08:00 汇总都不发** |
| `assign` | `user_id` | 发布时和触发时都按指派候选人口径校验（`api_admin_alarms.py:578`）；不在了 → `action_failed`，告警照开（R9） |
| `log` | `meters`、`what`（`duration` / `energy`） | 恢复时算；电量 `energy_imp_kwh` 差值优先，没有就 `p_total` 分钟积分，都没有只记时长（R9） |
| `ai_note` | — | 占位，校验一律拒「A+ 再开」 |

**校验（`newco/rule_schema.py`）**：引用的设备 / 测点都在本项目且在用；`key` 在标准字典且设备有这个测点；数值在量程内；恢复值方向（「低于」的恢复值必须高于触发值，「高于」的必须低于触发值，否则报错；不要滞回就留空）；时间参数上下限；两层以内、条件 ≤ 10 项、目标设备 ≤ 50；采集周期 ≥ 60 s 的测点（DTU）`for_s` 小于 3 个周期给提醒；已启用规则数 ≤ 配额（`AUTOMATION_QUOTA_PER_STATION`，0 = 不限）。问题清单照抄孪生图 `_issue(level, code, msg, path)`（`api_admin_twin.py:371`），`error` 拦发布。

### 3.3 草稿 → 发布 → 版本 → 回滚（照搬孪生图）

| 动作 | 接口（R4） | 做法 |
|---|---|---|
| 新建 | `POST /api/admin/projects/{sid}/automation/rules` | 建 `auto_rule`（`draft`），可带 `template_version_id` + 参数 |
| 存草稿 / 丢草稿 | `PUT / DELETE …/rules/{rid}/draft` | 丢草稿只用于发布过的规则；带 `draft_rev`，不一致 409（同 `api_admin_twin.py:473`） |
| 发布 | `POST …/rules/{rid}/publish` | 带 `draft_rev` 和看到的状态、版本（`seen_status`、`seen_seq`），不一致 409：停用、回滚不动 `draft_rev`，免得把别人刚停用的又启用；全量校验 → 新版本（`seq` = max+1）→ `published_id` → 清草稿 → `enabled`；返回摘要和提醒；审计 `automation.rule_publish` |
| 版本列表 | `GET …/rules/{rid}/versions` | 页码分页 |
| 回滚 | `POST …/rules/{rid}/rollback {seq, seen_status, seen_seq}` | 看到的状态、版本对不上 409，同发布（退错了可以再退，不要求照抄规则名）；用旧内容发新版本，`rollback_of`；旧内容先重跑校验；启用 / 停用和草稿不变 |
| 停用 / 启用 | `POST …/rules/{rid}/disable {reason}`、`/enable` | 停用：同一事务里恢复本规则开着的告警、写 `auto_rule_run(kind = disabled, alarm_id)`、清状态；**这类恢复不发恢复通知**（§6.4）；启用：从 `idle` 重新计时 |
| 删除草稿 | `DELETE …/rules/{rid}` | 只限从没发布过的规则，真删；有任何版本 → 409（发布过的只能停用：历史告警靠编号显示规则名）。谁能改规则谁就能删，不限创建人；审计 `automation.rule_delete`，记规则名和一句人话 |

发布后评估线程下一轮读到新 `published_id`：`pending` 计时清零重来，已开的告警按新版本继续判，级别、标题、说明改成新版本的（当时的读数不动）（同 `alarm_rules.reset_debounce` 口径）。

## 4. 执行

### 4.1 放在哪、多久一轮

- `automation` 服务的 `rules` 线程（R5）。启动时在专用连接上拿会话级咨询锁 `LOCK_RULES = 0x6E6463_06`（`_04` 已被 PR #58 分支用过，`_05` 给发送循环），拿不到每 30 秒重试。
- 每 10 秒一轮，按站循环，每站一个事务。这个事务的 `now()` 就是本站本轮的时刻：取数、判定、写库都用它，不用容器时钟。事务开头拿 `ALARM_STATION_LOCK`（同 `diag_task.py:753`）；`statement_timeout = 5s`；一站出错只记日志。每轮写 `auto_heartbeat`；有规则要判、却一条都没判成时不写，页面就会显示没有在判断。
- 取数：每站合并全部启用规则要的测点去重后一起查。每条规则往回看的时间 = 10 分钟、`needs().lookback_s`、用到的每个读数的 `stale_s(iv)` 里最大的；回看时间相同的测点一条 SQL 查出最新一条和最近一条 GOOD。平均值按窗口各查一次，只用原始 `telemetry` 的 GOOD（`telemetry_1m` 不分质量码），窗口里有效数据不到一半就不给、按判不了。再查一次网关最近批次（超过 30 秒 = 离线；没挂网关的设备算在线）。运行 / 停机：自己有 `run` 用 `run`，没有就看量它的电表，功率不低于额定的 5%（`diag.yaml` 的 `state.stop_ratio`）算运行。
- 以告警表为准：状态记着开着、告警已经在别处结束的，从头判；告警开着而没有状态的，接着管。新版本不再管的设备，开着的告警恢复、状态删掉。
- 授权在 `99zze-automation-eval.sql`：`newco_auto` 读 `telemetry`、`ingest_batch`、点表，对 `alarm` 只给开、重开、恢复要写的列。
- 每站技术上限 200 条启用规则（防误用，不是配额）。

### 4.2 判定核心（`newco/rule_core.py`，纯函数）

```
needs(content) -> Needs
step(content, state, inputs, now) -> (state', events)     # events ∈ fire / clear / unknown / still
sentence(content, names) -> str
```

`sentence` 要说清平均值（「5 分钟平均值低于」）；多台设备时说「其中任意一台」。

不碰库、不取时钟（`now` 由调用方从库取）；三态：引用测点不可信 → 未知，不开、不恢复、计时冻结（同 `scene.eval_alarms` 三态，`diag_task.py:771-773`）；滞回同 `diag.eval_alarms`（`diag.py:458-476`）。重启时 `last_eval_at` 早于本轮 `now()` 60 秒以上的实例，空档按未知：`pending` 从头计，`active` 保持、恢复计时从现在重算（同 `diag_task.py:759` 口径）。

### 4.3 和现有告警怎么对接（REVIEW 12.1 B 类）

| 字段 | 取值 | 为什么不会坏现有的 |
|---|---|---|
| `rule` | `ur_<id>` | 内置规则 code 都不以 `ur_` 开头；R1 在 `alarm_rules.seed_rows` 加断言拒 `ur_` 前缀（同 `alarm_rules.py:66-68` 的 `raise ValueError` 写法） |
| `subject` | 设备 code / 空 | `alarm_lifecycle_bi` 按 subject 填 `device_id`（`99zc:146-148`），设备级维护窗口自然生效 |
| `module` | `automation` | 只写不读 |
| 去重 | `alarm_open_uniq`（`40-diag-alarm.sql:57`） | 不动 |
| 显示名 | `newco/alarm_names.py`：`user_rules(c, [(站, 规则编码)])` 查 `ur_<id>` 的名字和现行版本的一句人话（只认本站发布过的规则；没有 `ur_` 告警就不查库；规则表被回退掉也不报错），`rule_name(rule, 名字)` 取显示名：内置查 `RULE_NAME`，`ur_<id>` 用规则名，查不到显示「自定义规则 #id」；规则名和内置规则的名字或编码一样时加「（自定义）」 | R5a 已核实：看板告警列表 / 详情 / 总览（`api._alarm_json`、`_diag_and_alarms`）和告警中心（`api_admin_alarms._items`）已接上；看板表格对 `ur_` 写规则名、不写编码；AI 工具 `get_alarms` 用接口给的名字，两条规则同名时后一条带编号，统计不并在一起；日报 `store.alarm_stats` 按编码分组（`newco_agent` 读不到规则表，不加授权），`insight` 用 `get_alarms` 明细里的名字翻译，明细没带到的退到告警标题；通知（`notify_loop`）对规则告警一律不发，恢复通知时再接 |

**R1 先行（两件事一个 PR）：** ①`open_alarms`（`diag_task.py:601-605`）排除 `rule LIKE 'ur\_%'`，规则线程只取 `ur_` 前缀，两边互不恢复对方的告警；②`apply_alarms` 里「开或重开」「恢复」两段 SQL（`:633-663`）原样搬到 `newco/alarm_write.py` 的 `open_or_reopen`、`clear`，`apply_alarms` 改调它们，规则线程也用这两个函数。

### 4.4 防抖、维护窗口、数据不可信

| 情况 | 做法 |
|---|---|
| 防抖 | `for_s`、`clear_after_s`、`clear`；合并窗口（`merge_window_s = 600`，读同一个 `alarm-rules.yaml`）由 `alarm_write.open_or_reopen` 统一处理 |
| 维护窗口 | 告警照开（触发器标 `suppressed`），运行记录记 `suppressed`；通知不发；指派、记一笔照做 |
| 数据不可信 | 网关最近批次超过 30 s、测点超过 max(60, 3 × 预期周期)、最新质量码不是 GOOD → 未知，不判，运行记录记一行 `skipped_unknown`（同一实例 10 分钟内只记一次）。断网补传后**不补判**（A+） |
| 设备移出 | 实例删除，开着的告警恢复（同移出口径） |
| 线程异常 | 同 `Worker.run`（`diag_task.py:816-830`）：单次抛错只记日志，循环不退 |

### 4.5 动作的执行顺序

`fire` 时同一事务：开告警 → 写运行记录 → 指派（`alarm_lifecycle.assign`，`alarm_lifecycle.py:105`，系统身份，`detail` 带 `by_rule`）。通知不在这里发：告警插入后触发器入队，发送循环按 §6.2 查该版本的 `notify` 动作。`log` 在 `clear` 时算。

## 5. 内置规则（A 期只读）

项目「自动化」页签上半部「内置规则」（R10）：名称、级别、当前生效参数、「来自：平台默认 / 本项目已修改」、近 7 天触发次数、状态。数据来自 `rules_for(api_snapshot(pool), code)`（`alarm_rules.py:255`、`diag_task.py:83`）。没有任何写按钮，判定代码不动。

尾包 T2 再加调阈值：白名单 + 范围写在 `newco/builtin_rules.py`，写现有 `alarm_rule_override`（`seed_params` 为空 = 界面写的，种子不删，`alarm_rules.py:193-198`），只有 `ALARM_RULES_SOURCE=db` 才生效（yaml 模式 `Source.snapshot` 直接返回 YAML，`alarm_rules.py:234-236`），所以 T2 依赖 T1 切库。

## 6. 通知

### 6.1 表（N1 `99zy-notify-channels.sql`）

**`notify_channel`**：`id`、`name`、`kind`（`wecom` / `dingtalk`）、`owner_kind`（`platform` / `agent` / `station`）、`agent_id`、`tenant_id` + `station_id`、`url_enc bytea`、`url_tail`（末 4 位）、**`url_hash bytea`（地址规范化后的加盐 HMAC-SHA256，不可逆）**、`secret_enc bytea`（钉钉必填）、`mention_mobiles text[]`（≤ 5）、`is_fallback`、`enabled`、`verified_at`、`fail_streak`、`disabled_reason`、审计列、`rev`。CHECK：`enabled → verified_at 非空`。`url_hash` 建普通索引（不唯一）：同一个机器人登记成多个渠道允许，但保存时提示「这个机器人已登记为渠道 X」，**限频按 `url_hash` 算**，不按渠道。

**`notify_subscription`**：`channel_id`、`scope`（`all` / `stations`）、`station_ids`、`min_severity`（严重永远包含，只能调高）、`digest_info`（缺省 true）、`quiet_start` / `quiet_end`（缺省 22:00 / 07:00，北京时间）、`include_simulated`（缺省 false：模拟站告警不发）、`enabled`、审计列。

**`notify_delivery`（发送记录）**：`task_id`、`alarm_id`、`channel_id`、`url_hash`（冗余，限频用）、`kind`（`alarm` / `recovered` / `escalate` / `batch` / `digest` / `test` / `system`）、`status`（`queued` / `held` / `sending` / `sent` / `failed` / `merged` / `skipped`）、`reason`、`due_at`、`attempts`、`http_status`、`errcode`、`error`（≤ 300 字，脱敏）、`merged_into`、`body`、`lease_until`、`requested_by`、`created_at`、`sent_at`。唯一 `(task_id, channel_id)`；索引 `(status, due_at)`、`(url_hash, sent_at DESC)`、`(alarm_id)`。保留 90 天。

**发送测试的写入口：** `newco_api` 对 `notify_delivery` 只有 SELECT，**不给 INSERT**；改为 SECURITY DEFINER 函数 `notify_request_test(channel_id, user_id) RETURNS bigint`，只插 `kind = 'test'`、`body` 为空的一行（正文由发送端自己生成），授 EXECUTE 给 `newco_api`。

**同一迁移里还做：**
1. `CREATE ROLE newco_auto NOLOGIN` 及授权（同 99w 对 `newco_configd`，`99w-config-push.sql:3-13`）。
2. 积压标掉：`UPDATE notify_task SET status = 'skipped', reason = 'backlog', done_at = now() WHERE status = 'pending' AND created_at < '<合并当天写死的时刻>'`（写死时刻是 99zc 的先例）。
3. **收回 `newco_api` 对 `notify_task`、`notification` 的 INSERT / UPDATE**（保留 SELECT）。已核实没有代码在写（§2）。99ze 被级联重跑时会重新 GRANT，但 99zy 排在它后面、一定跟着重跑，最终结果不变——PR 里写明并用「两次 migrate」测试钉住。`tests/test_notify_db.py:350-370` 的授权断言要改（INSERT / UPDATE 期望改成 False，`UPDATE notify_task` 那一句换成 `newco_auto`），属有意改断言，PR 描述单列。
4. `alarm_level` 严重级 `escalate_min` 在仍是种子值 `{10,30}`（`99zb:20`）时改成 `{30,120}`；**开工前在生产只读核对当前值**，不是种子值就不改并报告。
5. 文件开头 `LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE`（理由同 99ze 注释）。
6. N1 的 PR 描述写明：PR #58 维持关闭、不 rebase，参考完后在 N3 合并时删分支。

### 6.2 发给谁（路由）

事件 → 订阅：渠道启用、订阅启用、级别 ≥ 门槛（严重总通过）、站在订阅范围内、非模拟站或订阅允许，且**发送那一刻**站仍在渠道归属范围内：

| 渠道归属 | 能订阅的站 | 发送时再判 |
|---|---|---|
| 平台 | 任意 | — |
| 服务商 | `station.agent_id = 渠道.agent_id` | 项目换了服务商 → 不再发（REVIEW 12.1 C） |
| 客户站点 | 只有 `渠道.station_id` | — |

规则告警（`ur_`）：先查版本有没有 `notify` 动作，没有 → 全部 `skipped/rule_no_notify`；有 → 订阅匹配 ∪ 动作里的 `channel_ids`，同一 `url_hash` 只发一次（R5）。兜底群：一个 `is_fallback` 渠道 + `scope = all`、`min_severity = critical` 的订阅，同时收系统消息（渠道自动停用、严重告警通知最终失败）。

### 6.3 分级、静默、汇总

| 级别 | 做法 |
|---|---|
| 严重 | 全天即时；@ `mention_mobiles`；未确认 30 分钟、2 小时各提醒一次 |
| 重要 | 非静默时段即时；静默时段 → `held`，静默结束合成一条「夜间告警汇总」 |
| 一般 | 不即时发（触发器本来不入队）；每天 08:00 每渠道一条「昨日提示级告警汇总」，按 `alarm` 表查过去 24 小时 `severity = 'info' AND NOT suppressed`，**同样套「`ur_` 规则没有 `notify` 动作就不发」和模拟站排除**；订阅 `digest_info = false` 可关 |

### 6.4 防刷屏

| 规格 | 做法 | PR |
|---|---|---|
| 维护窗口内不发 | 触发器已不入队；发送前再查 `alarm.suppressed` | N3 |
| 同规则同对象 30 分钟不重发 | 同 `url_hash`、同 `(station_id, rule, subject)` 30 分钟内已 `sent` → `skipped/dedup` | N3 |
| 每机器人 15 条 / 分 | 按 `url_hash` 近 60 秒 `sent` 条数（重启不丢）；N3 只排队不合并 | N3 基础、N6 合并 |
| 同站 60 秒内 ≥ 3 条合并 | 同机器人同站近 60 秒已发 2 条 → 后面的 `held`，窗口结束合成「清单」 | N6 |
| 队里超额度合成「另有 N 条」 | 队列超过剩余额度的部分合成一条 | N6 |
| 排队超 30 分钟转汇总 | `queued` / `held` 超 30 分钟 → `skipped/to_digest` | N6 |
| 静默、汇总 | 6.3 | N6 |
| 恢复通知 | 每分钟扫：**发过**（有 `sent`）的严重 / 重要告警，`ended_at` 后稳定 5 分钟没被重开才发到原渠道。**例外：该告警有 `auto_rule_run(kind = disabled)` 记录（停用规则导致的恢复）→ 不发**。触发器入队的 `recovered` 任务一律 `skipped/by_scan` | N6 |
| 升级提醒 | 每分钟扫：严重、未确认、未恢复、已发过的告警，满 30 分钟 / 2 小时 → 插 `notify_task(escalate, level 1/2)`（唯一键已有）。**`ur_` 告警在规则线程心跳（`auto_heartbeat`）超过 60 秒没更新时跳过**（见下） | N6 |
| 指派 | 只发群：`assigned` 任务 `skipped/no_personal` | N3 |

**关掉 `AUTOMATION_RULES` 后的 `ur_` 告警（选定做法：升级扫描跳过，不自动关闭）。** 规则线程停跑后，已开的 `ur_` 告警没人判，会一直「触发中」。选「升级扫描在心跳过期时跳过 `ur_`」而不是「服务带原因把它们关掉」，理由：关开关是临时动作，告警保持原状、重新打开后规则线程按库里的状态接着判，不丢、不重复开；自动关会在开关反复时制造成对的「恢复 / 再触发」。要永久撤掉（例如回退整个规则线），回退步骤里提供一条一次性 SQL：`UPDATE alarm SET ended_at = now() WHERE ended_at IS NULL AND rule LIKE 'ur\_%'`，同时插 `auto_rule_run(kind = disabled)`，这样恢复扫描也不会发恢复通知。规则列表在心跳过期时顶部提示「规则暂停运行，已开的规则告警不会自动恢复」。

### 6.5 内容

纯文本（两家都用 `text` 消息才能 @ 手机号），≤ 1500 字节（按字节截描述，保留链接）：站名、设备名、规则名、当前值 / 阈值、时间、`https://<ADMIN_DOMAIN>/alarms/<id>`（需登录）。不放账号登录名、服务商名。测试消息正文固定为「刻度云通知测试：<渠道名>，<时间>」，由发送端生成。

### 6.6 发送、重试、停用（N3）

- `notify` 线程，会话锁 `LOCK_NOTIFY_SEND = 0x6E6463_05`，每 5 秒一轮：①短事务 `SKIP LOCKED` 领任务、展开投递（幂等键）；②短事务领到点投递，置 `sending` + `lease_until = now() + 60 s`；③事务外发 HTTP（超时 5 秒、不跟随跳转、`trust_env=False`）；④短事务记结果。③ 中途进程死掉，租约过期后至多重发一条（写进文档，不做两阶段）。全部时间用库的 `now()`。
- 重试 10 秒、1 分钟、5 分钟共 3 次；限频错误不计次、顺延 60 秒（码值 N2 按官方文档核实后写进测试，未核实前不写死）。最终失败 → `failed` + `alarm_event(notified, status = failed)`；严重级给兜底群发系统消息。成功也写 `alarm_event(notified)`。
- 连续 5 次失败（限频不算）→ 渠道停用、审计 `notify.channel_auto_disable`、兜底群系统消息、渠道页和顶栏提示。

### 6.7 发送测试（N4）

保存后 `POST /api/admin/notify/channels/{id}/test` → api 调 `notify_request_test` → 发送循环优先领、自己生成正文发出 → 前端每秒轮询，30 秒超时提示「通知服务没在运行」。成功写 `verified_at`。未测通不能启用（库 CHECK + 接口 409）；每渠道每分钟最多 3 次。

### 6.8 密钥和防 SSRF（N2）

- **加密：** api 只持公钥 `NOTIFY_PUBLIC_KEY`（X25519），`automation` 只持私钥 `NOTIFY_SECRET_KEY`；临时 X25519 + HKDF-SHA256 + AES-256-GCM（`cryptography` 已在 `requirements.txt`），密文带版本号和公钥指纹。地址哈希用另一把 `NOTIFY_HASH_KEY`（api 和 automation 都有；只能算哈希、不能还原地址）。
- **只写不读：** 响应只给 `url_tail`、`has_secret`；审计只记「地址已更换（末 4 位）」；日志统一过 `redact`。
- **白名单：** 企微只认 `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…`，钉钉只认 `https://oapi.dingtalk.com/robot/send?access_token=…`；保存时、发送前各校验一次；只许 443、不跟随跳转；解析出的 IP 是内网 / 回环 / 保留段一律拒。
- **钉钉强制加签**；**「一键作废并更换」** = 停用 + 清空地址 + 指引，再走测试。

### 6.9 复用和替换一览

| 现有 | 本计划 |
|---|---|
| `notify_task` + `notify_enqueue` | 复用为事件队列 |
| `notification` | 不用、不删、不写；`newco_api` 写权限收回 |
| `alarm_level.notify` | 继续决定入队（所以一般级不即时） |
| `alarm_level.notify_recovery`、`notify_roles` | 不用（恢复改扫描、第一版只发群） |
| `alarm_level.escalate_min` | 严重级改 `{30,120}`（种子值时） |
| `alarm_event` 的 `notified`、`escalated` | 复用 |
| PR #58 | 维持关闭，只参考线程结构和「关时标 skipped」 |

### 6.10 裁定第 4 条逐条落地

| 裁定 | 落在 |
|---|---|
| 企微 + 钉钉、共用适配器 | N2 `newco/notify_wire.py` |
| 渠道、订阅模型；服务商 / 客户站点 / 平台兜底 | 6.1、6.2；N1、N4 |
| 只发群；严重 @ 手机号 | 6.3、6.4；N3 |
| 严重全天、重要静默攒早上、一般 08:00 汇总可关、不能关严重 | 6.3；N6 |
| 防抖之后、维护窗口、30 分钟去重、60 秒合并、15 条 / 分、静默、30 分钟 + 2 小时提醒、恢复 5 分钟、排队超 30 分钟转汇总 | 6.4 逐行 |
| 内容、≤ 1500 字节 | 6.5；N2 |
| 发送记录、重试、限频顺延、「通知未送达」 | 6.6；N3、N5 |
| 连续 5 次失败停用 + 提示 + 兜底群 | 6.6；N3、N5 |
| 测试成功才能启用 | 6.7；N1、N4 |
| 加密、环境变量密钥、只写不读、末 4 位、脱敏、审计、钉钉加签、白名单、禁跳转、一键作废 | 6.8；N2、N4 |

## 7. 回放（R8）

- 接口：`POST /api/admin/projects/{sid}/automation/rules/{rid}/replay {source, days: 1–30}` → 插 `auto_job` → 轮询 `GET …/replay/{job_id}`、`DELETE` 取消。
- 执行：`automation` 的 `jobs` 线程（`LOCK_JOBS = 0x6E6463_07`），一次一个任务；`telemetry_1m` 按 1 分钟步长喂 `rule_core.step`（与线上同一份代码）；`for_s` < 60 的提示「回放按分钟算」；数据不可信的分钟按未知，单列「有 N 段数据断了没判」。
- 没发布过的草稿被删时，它的回放任务随外键一起删；`jobs` 线程写结果时行已不在要当正常情况处理。
- 限制：≤ 30 天、≤ 50 个测点；单条查询 10 秒、按天分批；整任务 90 秒，超了返回已算部分；同一用户同时 1 个、同一项目每小时 10 个；结果保留 7 天。
- 输出：次数、累计时长、估算电量（有 `log` 动作时）、逐次清单前 200 条。

## 8. 权限

### 8.1 能力表新增（`ADMIN_CAPS`）

| 功能项 | 平台管理员 | 服务商管理员 | 租户管理员 | 站点经理 | 运维员 | 巡查员 |
|---|---|---|---|---|---|---|
| `automation` 规则（建、改、删没发布过的草稿、发布、回滚、停用、回放；内置规则只读列表） | rw 全部 | rw 本服务商项目 | ro | ro | ro | ro |
| `automation_templates` 模板 | rw | ro（只用来新建） | — | — | — | — |
| `notify_channels` 渠道与订阅 | rw（平台渠道 + 看全部） | rw（服务商渠道 + 名下站） | rw（本租户各站的站点渠道） | rw（本站渠道） | ro（名称、末 4 位、状态） | — |

- 客户侧「在范围内调阈值」随 T2 的 `automation_tune` 一起做，A 期主线客户侧对规则只读。
- 演示账号 rw 降 ro（`authz.py:174-182`）；`ai-agent`（viewer）规则只读、看不到渠道；`ai-chat`（`platform_reader`）全部 403。
- 服务商只限本服务商项目（按 `station.agent_id`）；看不到的项目一律 404（同 `api_admin_twin._station`，`:269`）。
- 全部写操作审计：`automation.rule_*`、`automation.calendar_*`、`automation.template_*`、`notify.channel_*`、`notify.subscription_*`；`ACTION_LABELS` 补中文名（`automation.rule_delete` =「删除规则草稿」）；客户可见的加进 `CUSTOMER_AUDIT_PREFIXES`（`api_admin.py:469`）。
- 越权用例：每个新接口 × 6 角色 + 演示账号 + `ai-agent` + `ai-chat`；服务商甲 × 乙；站点经理 × 别的站。

### 8.2 菜单

「告警」组加「通知渠道」（N5）；项目详情加「自动化」页签（R6）。A 期没有跨项目规则页、没有独立模板库页（模板在「从模板新建」对话框里选）。菜单只在开关开时出现。

## 9. 开关

全部是环境变量，默认关；只在开时往 `/api/admin/me` 的 `features` 放键（同 `api_admin.py:196`）。

| 开关 | 谁读 | 关着时 | 打开的前提 |
|---|---|---|---|
| compose `profiles: [automation]` | deploy | 服务不起 | `newco_auto` 已设密码；`.env` 配好 `AUTO_DB_PASSWORD`、`NOTIFY_SECRET_KEY`、`NOTIFY_HASH_KEY`；**生产机内存核实**（`free -m` 和现有 `mem_limit` 合计，新容器 200 MB） |
| `ALARM_NOTIFY` | automation | 只把到点 `pending` 标 `skipped/disabled` | N1 上线并核对积压为 0；**先以 0 上线至少一天**；兜底群已配并测通；**N6 合入前只许兜底群和实验台的订阅启用**（N3 在开关开、N6 未合时拒绝启用其他订阅：代码里一个常量 `FULL_SPAM_GUARD = False`，N6b 改成 True） |
| `NOTIFY_CHANNELS` | api | 渠道 / 订阅接口整组 404 | N4、N5 合完；`NOTIFY_PUBLIC_KEY`、`NOTIFY_HASH_KEY` 已配 |
| `AUTOMATION_RULES` | api、automation | 规则接口 404；规则线程不起；不会有 `ur_` 告警 | R1 已上线；R2–R6 合完；R5 的显示名核实项已做 |
| `AUTOMATION_REPLAY` | api、automation | 回放接口 404；`jobs` 线程不起 | `AUTOMATION_RULES` 已开；看一周库负载 |
| `AUTOMATION_QUOTA_PER_STATION` | api | 0 = 不限 | 陆总定收费后 |
| 尾包 `BUILTIN_RULE_TUNE` | api | 写接口 404 | T1 切库后 |

「关着时与现在逐条相同」：R1 是主线里唯一改现有判定路径的 PR，改动在没有 `ur_` 告警时无可观察差别，用现有测试不改断言 + 新用例钉住；其余都在新表、新文件、新服务里。

## 10. 界面

### 10.1 页面清单（线框随各前端 PR 附，不单开设计稿 PR）

| 页面 | 路由 | 内容 | PR |
|---|---|---|---|
| 通知渠道 | `/notify/channels` | 列表（名称、类型、归属、末 4 位、状态、最近发送、失败次数）；抽屉：类型、地址、加签密钥、@ 手机号、「发送测试」→「启用」；重复机器人提示；一键作废；订阅区；发送记录页签 | N5 |
| 告警详情通知栏 | 现有 `/alarms/:id` | 发到哪些群、状态、「通知未送达」；`ur_` 告警显示规则名和链接 | N5 |
| 项目「自动化」页签 | `/projects/:id?tab=automation` | 「本站规则」列表（新建、启停、近 7 天次数）；心跳过期提示 | R6 |
| 搭建页 | `/projects/:id/automation/rules/:rid` | 「当 / 并且 / 就」三段、一句人话、自动保存、发布对话框；「发到哪」显示「待定」；选「提示」级时提示「提示级不会即时通知，只在告警中心显示」 | R6 |
| 版本、触发记录 | 规则页头下面的「设置 / 版本 / 触发记录」（地址栏 `?view=`），只读角色也能看；列表点规则名、触发次数进来 | 版本列表，点开看这一版的话、恢复和标题、换成它会改什么；退回确认（改什么、现在还能不能用）；触发记录（什么时候触发、当时读数、什么时候结束、缺什么数据判断不了、每个条件成不成立） | R7 |
| 回放面板 | 搭建页右侧（手机在底部抽屉） | 次数、时长、电量、逐次清单 | R8 |
| 从模板新建、生产日历、内置规则只读列表 | 「自动化」页签内 | 模板选择对话框；本项目例外日；内置规则表 | R10 |

### 10.2 手机 390 / 360

搭建页三段纵向堆叠、条件卡片化（360 宽参数改一列）、下拉全宽、底部固定操作条不遮最后一张卡片；列表卡片化、无横向滚动；地址框 `inputmode="url"`、不自动纠错。全部新页面登记进 `mobile-pages.mjs`，`viewports` 写成标准三个 + 360（照 `:48`、`:54`）。每个前端 PR 附桌面和 390 线框（PR 描述里）+ 390 / 360 截图。

## 11. PR 清单

### 11.0 总表

行数是估计（不含截图基线、OpenAPI 快照、锁文件）。风险「高」= 命中 `REVIEW.md` 12.2 路径。迁移文件名是占位（`99zy-` < `99zz-` < `99zza-`，字节序里 `-` 排在 `a` 前），**合并时按 main 最新重排**。

| 顺序 | 编号 | 标题 | 来自 | 风险 | 行数 | 依赖 | 迁移（占位） | 开关 |
|---|---|---|---|---|---|---|---|---|
| 1 | N1 | 通知库表、积压标掉、收回 api 写权限、`newco_auto` | A-01 | 高（迁移） | 400 | 无 | `99zy-notify-channels.sql` | — |
| 2 | N2 | 群机器人适配器：报文、加签、白名单、加解密、哈希、脱敏 | A-02 | 高（密钥） | 480 | 无 | — | — |
| 3 | N3 | `automation` 服务骨架 + 基础发送循环 | A-03 | 高（compose、密钥） | 600 | N1、N2 | — | profile、`ALARM_NOTIFY` |
| 4 | N4 | 渠道 / 订阅接口 + 发送测试 + 能力表 | A-05 | 高（api_admin*、authz、audit） | 580 | N1、N2 | — | `NOTIFY_CHANNELS` |
| 5 | N5 | 渠道页面 + 告警详情通知栏 | A-06 + A-07 | 高（api_admin_alarms 加字段） | 600 | N3、N4 | — | `NOTIFY_CHANNELS` |
| 6 | R1 | `open_alarms` 排除 `ur_` + 抽出 `alarm_write` | A-08① + A-10 | 高（diag_task、alarm_rules） | 320 | 无 | — | — |
| 7 | R2 | 规则库表（含日历，不含模板） | A-09 | 高（迁移） | 420 | N1 | `99zzd-automation-rules.sql` | — |
| 8 | R3 | 判定核心 + 校验（四种触发） | A-11 | 高（告警判定） | 550 | 无 | — | — |
| 9 | R4 | 规则接口：草稿、发布、版本、回滚、停用 | A-12 | 高（api_admin*、authz） | 600 | R2、R3 | — | `AUTOMATION_RULES` |
| 10 | R5 | 评估线程 + 规则告警通知路由 + 显示名 | A-13 + A-14 通知部分 | 高（告警写入） | 600 | N3、R1、R4 | — | `AUTOMATION_RULES` |
| 11 | R6 | 项目「自动化」页签 + 搭建页（存草稿、发布） | A-18 + A-19 精简 | 中 | 600 | R4、R5 | — | `AUTOMATION_RULES` |
| 12 | N6a | 防刷屏（一）：合并、超额合并、排队转汇总、静默、汇总 | A-04 | 高（通知行为） | 450 | N3、R5 | — | `ALARM_NOTIFY` |
| 13 | N6b | 防刷屏（二）：升级提醒、恢复通知 | A-04 | 高（通知行为） | 380 | N6a | — | `ALARM_NOTIFY` |
| 14 | R7 | 版本 / 回滚 / 运行记录页 | A-20 部分 | 中 | 400 | R6 | — | `AUTOMATION_RULES` |
| 15 | R8 | 回放后端 + 面板 | A-15 去补判 + A-20 部分 | 高（api_admin*、长查询） | 580 | R5、R7 | — | `AUTOMATION_REPLAY` |
| 16 | R9 | 动作：指派、记一笔 | A-14 其余 | 高（告警处置写入） | 350 | R5 | — | `AUTOMATION_RULES` |
| 17 | R10 | 平台模板种子、从模板新建、项目例外日、内置规则只读列表 | A-16 + A-21 精简 | 高（迁移、api_admin*） | 580 | R6 | `99zzx-automation-templates.sql`（占位） | `AUTOMATION_RULES` |
| 尾 | T1 | 关口 H 前置必修 + 切库 | A-08②–④ | 高（diag_task、alarm_rules） | 300 | R1 | — | `ALARM_RULES_SOURCE` |
| 尾 | T2 | 内置规则调阈值 | A-17 | 高（api_admin*、authz） | 500 | T1、R10 | — | `BUILTIN_RULE_TUNE` |

主线合计约 8,500 行（17 个 PR），尾包约 800 行。

```
通知  N1 ┬→ N3 ──────────────→ N6a → N6b
      N2 ┘   N4（要 N1、N2）→ N5（要 N3）
规则  R1 ┐
      R2 ┼→ R4 → R5 → R6 → R7 → R8
      R3 ┘          └→ R9      R6 → R10
节点  N1–N5 =「配一个群 → 现有告警进群」     N1–N5 + R1–R6 = 最小可演示集（通知暂停期间：R1–R6 = 平台里看得到规则告警）
尾包  R1 → T1（切库，强哥点头）→ T2
```

两个人手：一人 N1–N5，一人 R1、R3（不依赖通知线；R2 依赖 N1——N1 建 `newco_auto` 角色，R2 要给它授权；R4 依赖 R2），之后合流。依赖以总表为准：R6 依赖 R4、R5（页签要显示规则线程心跳）。改同一块界面的串行：R6 → R7 → R8 → R10。R4–R6 各拆两个 PR：R4a 列表 / 新建 / 草稿 / 删草稿 / 权限，R4b 发布 / 版本 / 回滚 / 启停 / 运行记录；R5a 显示名，R5b 评估线程；R6a 页签和列表，R6b 搭建页。

### 11.1 每个 PR 都要满足的

- **迁移**：整文件一个事务、可重复执行；碰 `alarm` / `notify_task` 的先 `LOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE`；新外键设 `lock_timeout = '5s'`；反向 SQL 放 `deploy/db/rollback/<同名>`、末尾删台账行；`compose.yaml` initdb 挂载同步加；「正迁 → 反向 → 再正迁」输出贴 PR。
- **开关**：`os.environ.get(名, "0") == "1"`；关时新接口 404、旧响应一字不差；每 PR 一条「开关关时与合并前相同」测试。
- **新接口**：`require_admin_scope`；写接口审计；危险操作 `confirm`；越权按 §8.1；更新 `docs/api/openapi.json`。
- **前端**：假数据同步；`mobile-pages.mjs` 登记 + 360；PR 附线框和 390 / 360 截图。
- **时间**：库里存的时间、判定和通知用的「现在」一律来自库的 `now()`。
- **数据链路同级**：R1、R5 按 REVIEW 12.3 专项清单第 1 条——`test_gateway`、`test_ingest_db`、`test_diag`、`test_scene` 不改断言通过；另外 `test_monitor`、`test_alarm_rules*`、`test_alarm_lifecycle*` 也不改断言通过。
- **建议**：`newco/rule_core.py`、`newco/automation/**`、`newco/notify_wire.py`、`newco/alarm_write.py` 登记进 REVIEW 12.2（改 `REVIEW.md` 要负责人同意，单开小 PR）。

### 11.2 各 PR

**N1 通知库表。** 内容见 6.1（三张表、`notify_request_test`、`newco_auto`、积压标掉、收回 api 写权限、`escalate_min`）。开工前核实：生产 `alarm_level.escalate_min` 当前值（只读）；全仓库没有代码写 `notify_task` / `notification`（已核实，PR 里复跑 `grep` 贴结果）。关键测试：迁移连跑两遍；截止时刻之后的 `pending` 不被标掉；`newco_api` 直接 INSERT `notify_delivery` / `notify_task` → 权限错；`notify_request_test` 只能插 `test`、`body` 为空；`test_notify_db` 除授权断言外不改；未测试的渠道不能启用、钉钉无密钥不能存；「99ze 重跑后 99zy 跟着重跑，api 写权限仍是收回状态」。回退：反向 SQL 删三张表、函数、角色，**恢复 99ze 的 GRANT**；标掉的积压不恢复（没有消费者），PR 里写明。

**N2 适配器。** `newco/notify_wire.py`：`check_url`、`seal` / `open_sealed`、`url_hash`、`dingtalk_sign`、`build_payload`、`render`（≤ 1500 字节）、`render_test`、`classify`、`redact`、`send`；命令 `python -m newco.notify_wire keygen`。开工前核实：两家限频错误码、加签算法、`text` 消息 @ 手机号字段（按官方文档，链接写进代码注释）。关键测试：`httpx.MockTransport` 两家成功 / 限频 / 4xx / 5xx / 超时 / 302；白名单 20 个反例；加签对官方样例；加解密往返、篡改、错钥；同一地址不同写法（大小写、参数顺序）哈希相同；`redact`。回退：删文件。

**N3 服务骨架 + 基础发送循环。** 部署：`scripts/deploy.sh` 缺省服务列表不含 `automation`（它在 profile 里），N3 同时改部署说明：照 `sim` / `lab-sim` 的做法在服务器 `.env` 的 `COMPOSE_PROFILES` 里加 `automation`，部署时 `SERVICES` 带上 `automation`，PR 写清怎么让它随代码更新。N6b 合入前，N3 对 `recovered` / `escalate` 任务一律标 `skipped/before_n6`、不发（加一条测试）。 `newco/automation/__main__.py`、`notify_loop.py`；compose `automation` 服务（`profiles: [automation]`、`DB_USER: newco_auto`、`mem_limit: 200m`、`restart: unless-stopped`）。做 6.6 全部、6.2 路由（含模拟站排除、发送时再判归属）、6.4 里标 N3 的四行；`FULL_SPAM_GUARD` 拦非兜底群 / 非实验台订阅（§9）。开工前核实生产机内存（`free -m`、各容器 `mem_limit` 合计），结果贴 PR。关键测试：开关关零外发且积压被标掉；同一任务只发一次；租约过期重发；换服务商后不发旧群；被屏蔽不发；同一机器人两个渠道合计限频 15 条 / 分；3 次失败 → `failed` + 时间线；连续 5 次失败停用 + 审计 + 兜底群；`ur_` 告警在没有 R5 时一律 `skipped/rule_no_notify`（防止 R5 前出现的规则告警被按订阅发出）。回退：`ALARM_NOTIFY=0` 或去掉 profile；投递行留着无害。

**N4 渠道 / 订阅接口。** `newco/api_admin_notify.py`：渠道增改、替换地址、启停、一键作废、发送测试（调 `notify_request_test`）与结果、订阅增删改、发送记录、「自动停用渠道数」。`ADMIN_CAPS` 加 `notify_channels`；`features.notify_channels`；`ACTION_LABELS`；api 环境变量 `NOTIFY_PUBLIC_KEY`、`NOTIFY_HASH_KEY`、`NOTIFY_CHANNELS`。关键测试：全部响应 JSON 字符串扫描不含明文地址和密钥，审计 detail 也没有；重复机器人返回提示（不拒）；越权矩阵；站点经理只能建本站渠道；服务商只能订名下站；没测通启用 409；改地址后 `verified_at` 清空并转停用；开关关 404。回退：开关关。

**N5 渠道页面 + 告警详情通知栏。** 后端：`GET /api/admin/alarms/{id}` 开关开时多带 `notify` 和 `undelivered`（客户侧把平台 / 服务商群显示成「平台 / 服务商运维群」）。前端：`views/NotifyChannels.vue`、`components/notify/{ChannelDrawer,SubscriptionEditor,DeliveryTable}.vue`、`AlarmDetail.vue` 通知栏、顶栏「N 个渠道已自动停用」。超 600 行就把通知栏拆成 N5b。关键测试：开关关时详情响应逐字相同（快照）；客户侧看不到服务商渠道名；截图：新建 → 测试 → 启用、测试失败、一键作废、站点经理视角、运维员只读、390 / 360。回退：开关关。

**R1 `open_alarms` 排除 `ur_` + 抽出 `alarm_write`。** 见 4.3；另在 `alarm_rules.seed_rows` 拒 `ur_` 前缀。SQL 原样搬家，PR 贴前后对照。关键测试：插一条 `ur_1` 未恢复告警，`run_alarms` 跑过 30 秒后仍未恢复；直接测 `open_or_reopen`（合并窗口重开、人工关闭后新建带 `prev_alarm_id`）和 `clear`；现有告警测试全部不改断言。回退：代码回退；**回退前必须先关 `AUTOMATION_RULES` 并执行 6.4 的一次性 SQL**，否则 `ur_` 告警会被现有线程 30 秒内恢复、且会按订阅发恢复通知。

**R2 规则库表。** 3.1 除模板外全部（含 `cn_calendar`、`auto_calendar_day`、`auto_heartbeat`、`auto_job`）。关键测试：迁移两遍；版本改删被拒；别站版本挂不上；`newco_api` 不能写状态和运行记录；没发布过的规则能真删、名字能重用，有版本的删不掉；停用函数只恢复本规则的告警、和规则线程按站互斥。回退：反向 SQL（规则、版本、运行记录、回放任务、法定节假日、例外日先备份成表，开着的 `ur_` 告警恢复）。

**R3 判定核心 + 校验。** `rule_core.py`、`rule_schema.py`、`sentence()`；只有四种触发、四种条件。关键测试（表驱动）：持续够才 `fire`；滞回；`clear_after_s`；不新鲜 → 未知且计时冻结；跨零点；工作日 + 调休 + 项目例外；两层且 / 或、第三层被拒；`alarm` 触发类型、`count` 条件、`ai_note` 被拒（提示 A+）；逐步跑和批量跑结果相同；恢复值方向反了报错；一句人话的平均值和多台设备说法。回退：删文件。

**R4 规则接口。** §3.3 全部接口 + 项目内规则列表 + 运行记录列表；`ADMIN_CAPS` 加 `automation`；配额钩子；`features.automation`。关键测试：草稿 409；发布校验（引用别站设备 422）；回滚重跑校验；停用在同一事务里恢复已开告警并写 `disabled` 运行记录；有版本的规则删除 409、没版本的删后名字能重用（含审计、越权）；越权矩阵；开关关 404。回退：开关关。

**R5 评估线程 + 规则告警通知路由 + 显示名。** `newco/automation/rules_loop.py`（§4.1–4.4）；发送循环接上 6.2 的 `ur_` 分支（查 `notify` 动作、`channel_ids` ∪ 订阅、同一 `url_hash` 只发一次）**等通知线恢复再做，本期规则告警一律不发**；`alarm_names.rule_name()` 并替换 §4.3 列出的各处。开工前核实项：全仓库按 `rule` 枚举 / 翻译名称的地方（`grep RULE_NAME`、`rule_name`、`by_rule`），逐个列出 `ur_<id>` 在统计、`get_alarms`、告警列表、看板告警页的表现，贴进 PR。关键测试（库测试）：越限持续够时间开一条 `ur_` 告警，`module = automation`、`device_id` 已填；恢复；合并窗口重开；维护窗口 `suppressed`；网关离线不开不恢复；重启接计时、空档超 60 秒从头计；计时状态真存库再读回来（待触发、恢复中、未知、换版本各一种），和一直留在内存里逐轮判的结果相同；取数往回看的时间不少于 `rule_core.needs().lookback_s`，也不少于用到的每个读数的 `stale_s(iv)`（慢测点超过 10 分钟）；两个规则线程只有一个在判；与现有评估线程同时跑互不恢复；判定时刻来自库 `now()`（把容器时钟拨快 1 小时，结果不变）；无 `notify` 动作的规则告警不发群；告警中心、看板、`get_alarms` 都显示规则名；100 条规则一轮耗时贴 PR。回退：`AUTOMATION_RULES=0`（已开的 `ur_` 告警保持，见 6.4）。

**R6 「自动化」页签 + 搭建页。** `components/automation/AutomationTab.vue`、`views/RuleBuilder.vue`、`{TriggerBlock,ConditionGroup,ConditionCard,ActionList,SentenceBar,PublishDialog}.vue`；自动保存带 `draft_rev`。关键验收：选「提示」级显示「提示级不会即时通知，只在告警中心显示」；「发到哪」显示「待定」，发布对话框说明触发后先在平台里产生告警；带平均值的规则打开再存一次内容不变；设计图里的状态都要有：填错不能发布、停用确认（原因必填、说明会一起结束几条告警）、规则没在判断、没发布过的草稿和删除确认；规则线程心跳过期时页签顶部提示；截图 390 / 360。回退：开关关。

**N6a / N6b 防刷屏。** 6.3、6.4 标 N6 的各行；**N6b 合入时**才把 `FULL_SPAM_GUARD` 改成 True（与 §0、§9 一致：整套防刷屏合完才放开）。N6b 合入前 N3 对 `recovered` / `escalate` 任务一律标 `skipped/before_n6`（见 N3 段）。关键测试（每条规格一条，时钟取库 `now()`，测试里用可注入的「库时间」）：60 秒第 3 条起合并；第 16 条排队、超额合成「另有 N 条」；静默时段重要级攒到 07:00；08:00 一般级汇总（含「`ur_` 无通知动作不进汇总」「模拟站不进」）；排队 30 分钟转汇总；严重未确认 30 分钟 / 2 小时各一次、确认后不提醒；**规则线程心跳过期时 `ur_` 严重告警不升级**；恢复 5 分钟内重开不发、没发过的不发；**停用规则导致的恢复不发恢复通知**。回退同 N3。

**R7 版本 / 回滚 / 运行记录页。** `RuleVersions.vue`、`RuleRollbackDialog.vue`、`RuleRuns.vue`。接口补：版本详情带 `extras`、`current_seq`、`changes`、`issues`；回滚核对看到的状态和版本；运行记录带 `facts`（每个条件写成话、当时读数、成不成立）、`ended_at`、`open`。截图：版本、退回确认、触发记录。回退：开关关。

**R8 回放。** §7 的接口和 `jobs` 线程；`ReplayPanel.vue`。关键测试：回放结果与逐步喂 `step` 一致；90 秒返回部分；429；取消；回放不写 `alarm`、`notify_delivery`。回退：`AUTOMATION_REPLAY=0`。

**R9 指派、记一笔。** 关键测试：指派人失去权限 → `action_failed`、告警照开；记一笔三种电表情况；维护窗口内照做。回退：开关关（动作随规则线程停）。

**R10 模板、例外日、内置只读。** `99zzx-automation-templates.sql`（占位）（平台模板表 + 授权）；模板接口（列表、详情、平台发布、实例化）；种子 `deploy/db/seed/automation-templates.sql`（在 `init/` 之外，开开关时手工执行，同 P2-03a），首批 7 个：非生产时段设备未停、出口压力过低、待机过久、数据中断提醒、冷冻水供水温度偏高、夜间严重告警指派、加卸载频繁（自定义版）；（2026、2027 年法定节假日已随 R7 提前导入）例外日接口与界面；内置规则只读表（§5）。关键测试：参数超范围实例化 422；模板版本不可变；内置列表与 `rules_for` 结果一致、无任何写接口。回退：反向 SQL；种子行随表删除。

**T1（尾包）关口 H 前置必修 + 切库。** ①库模式停用场景规则 = 不判（`diag_task.py:770-771`）；②外部规则补成 platform 行；③`merge_window_s`、`eval_interval_s` 仍读 YAML，写进清单；④`alarm_rules.check` 加设备级覆盖为 0 的断言。然后按关口 H 原流程切 `ALARM_RULES_SOURCE=db`（前后各比 24 小时告警条数）。切库时点部署时强哥点头。

**T2（尾包）内置规则调阈值。** §5 后半；`automation_tune` 能力（平台、服务商、租户管理员、站点经理受限）；超范围 422、客户侧调低级别 / 停用严重平台规则 403；来源仍是 yaml 时 409。

## 12. 取舍和待定

### 12.1 取舍（已定）

| # | 取舍 | 选择 | 理由 |
|---|---|---|---|
| 1 | 发送和评估放哪 | 新服务 `automation` | api 连接池 4、每次部署重启；外网请求和长查询不能拖看板；`configd`、`agent` 是先例 |
| 2 | 通知表 | 复用 `notify_task` + 触发器，新增渠道 / 订阅 / 投递，`notification` 不用并收回 api 写权限 | 同一事务入队已上线验过；收回权限让 api 只能走「测试」这一个口子 |
| 3 | 规则告警进哪 | 现有 `alarm`，`ur_` 前缀 | 处置、维护、统计现成；代价是 R1 先行 |
| 4 | 地址加密 | 公钥在 api、私钥在 `automation`；另一把只算哈希的钥匙两边都有 | api 只需写；哈希让「同一机器人多渠道」也受同一限频 |
| 5 | 计时 | 存库、库 `now()` | 重启不丢、回放同口径、不受容器时钟影响 |
| 6 | 关开关后的 `ur_` 告警 | 升级扫描按规则线程心跳跳过，不自动关闭 | 开关是临时的，保持原状最不意外；永久撤掉另有一次性 SQL |
| 7 | 恢复通知 | 扫描「发过的、恢复满 5 分钟的」，停用导致的不发 | 不改 `alarm_level.notify_recovery` 的入队行为 |
| 8 | 静默时区 | 一律北京时间 | 现在所有站在国内 |
| 9 | 回放步长 | 1 分钟 | 30 天原始数据扫不动 |
| 10 | 模拟站 | 订阅默认不发 | 演示数据会刷屏 |

### 12.2 待定和谁定

1. **关口 H 不进 A 期**，放尾包 T1；切库时点在部署时由强哥点头。
2. **首批打开三步走**（兜底群 + 实验台一周 → 服务商自配群 → 客户站点经理自配群），模拟站默认不发；每一步属部署动作，届时强哥点头。
3. **唯一要强哥给的东西：兜底群的机器人地址和 @ 的值班手机号。** 只卡打开 `ALARM_NOTIFY`，不卡任何 PR 合并。

### 12.3 风险

| # | 风险 | 应对 |
|---|---|---|
| 1 | 现有评估线程和规则线程互相恢复对方的告警（REVIEW 12.1 B） | R1 先行；各取各的前缀；R5 有同时跑的库测试 |
| 2 | N6 之前刷屏 | N6 合入前 `FULL_SPAM_GUARD` 只放兜底群和实验台 |
| 3 | 积压旧任务被发出 | N1 写死截止时刻 + 先关开关上线一次 + 部署核对 `SELECT status, count(*) FROM notify_task GROUP BY 1` |
| 4 | 地址泄漏 | 只写不读、密文、私钥不在 api、api 不能写投递正文、日志脱敏、全响应扫描测试 |
| 5 | 同一机器人多渠道绕过限频 | 按 `url_hash` 限频 + 保存时提示 |
| 6 | `ur_` 告警在各处显示成代码 | R5 开工前逐处核实并改成调 `rule_name()` |
| 7 | 新容器挤占内存 | N3 开工前核实生产机内存，不够就先不开 profile |
| 8 | 规则配错造成大量告警 | 回放、每站上限、同一套合并限频、停用一键恢复且不发恢复通知 |
