# 接口变更记录

`docs/api/openapi.json` 快照每次有变化，在这里加一行（接口文档计划 §11.2 第 6 条）。
删接口、删字段、改类型等破坏性变更写在「破坏性变更」小节，并注明谁同意的。

## 2027-01-01 · 一个 UC100 接几块电表、低频网关（开关 `UC100_SPLIT`，默认 0）

- 设备地址 `conn` 多一个选填 `channel_start`（1–23），只给 `params.uc100_split = true` 的 LoRa 点表用；同一个 DevEUI 上几台设备的通道不重叠才收。说明见 `docs/uc100-split.md`。
- 新接口 `POST /api/admin/gateways/{gateway_id}/low-freq` `{period_s}`（31–600，`null` = 取消）：只给平台管理员；关着时 404。网关详情多 `low_freq_period_s`。
- 下发分表配置时，网关没有 `uc100.split.v1` 能力 → 409 `gateway_caps_missing`。
- 开着时 `GET /api/admin/me` 多 `uc100_split`。
- 迁移 `99zzr-low-freq-gateway.sql`：`gateway` 加一列、新视图 `gateway_live`。反向 SQL 在 `deploy/db/rollback/`。

## 2026-12-23 · 孪生图编辑器：AI 建议（开关 `TWIN_AI_SUGGEST`，默认 0）

- `POST /api/admin/projects/{station_id}/twin/suggest`：建一个任务，返回 202 `{id, status, message, result}`；`GET …/twin/suggest/{suggest_id}` 取结果。只给能编辑孪生图的人；关着时两个接口 404。每站每天最多 20 次、2 元，超了 429 `daily_quota_exceeded`。
- `GET …/twin/library` 多 `ai_suggest`（开没开）。
- 迁移 `99zzo-twin-suggest.sql`：新表 `twin_suggest`。反向 SQL 在 `deploy/db/rollback/`。

## 2026-12-23 · 系统状态

- 新接口 `GET /api/admin/system/status`（只给平台管理员）：平台自己的磁盘、内存、数据库、进数、备份、容器，服务器上每 5 分钟查一次的结果。没装自检时 `state` = `absent`，超过 15 分钟没更新 = `stale`，结果文件读不了 = `broken`。

## 2026-12-23 · 给账号加项目授权：别的客户的账号

- `POST /api/admin/users/{user_id}/grants`：账号属于别的客户时，非平台管理员由 409 改为 403，和账号不存在回得一样。平台管理员照旧 409。
- 编号不存在、或不归自己管时，非平台管理员拿到的 403 提示文字统一（项目、账号、授权、登记单、看板的站）；状态码不变，平台管理员照旧 404。

## 2026-12-22 · 问 AI 带附件时，来源里有附件原文

- `GET /api/sites/{site}/ai/chat/{chat_id}`：`sources[]` 里 `kind = "attachment"` 的多一个 `quote`（没有要摆的就不带）：`{image, cited, more, rows}`。`rows[]` 是附件里的整行，文字行 `{part, no, text}`，表格行 `{part, no, cells: [{head, text, on}]}`；`part` 是工作表 / 第几页，`no` 是第几行，`on` 是回答用到的那格；很长的一段只摆有关的几句，带 `part_of_line: true`。只加字段，只有带附件的回答才有。
- 表结构不变；`agent_chat_file.content_text` 改存按行切好的 JSON（开关没开过，没有旧数据）。

## 2026-12-22 · 问 AI 能带图片和文件（开关 `AI_CHAT_FILES`，默认 0；要先开 `AI_CHAT`）

- `POST /api/sites/{site}/ai/chat/files?filename=`：请求体是文件原始字节（`application/octet-stream`），返回 201 `{id, name, size, kind, mime, url, thumb_url, state, expires_at}`。收 JPG / PNG / WEBP（≤ 5 MB）和 xlsx / csv / docx / 文字版 pdf（≤ 8 MB），类型按内容判断。每人每天 30 个、100 MB，全平台每天 500 MB，超了 429 `daily_quota_exceeded`。
- `GET /api/sites/{site}/ai/chat/files/{id}`：原件；只有上传的人在同一个站上取得到，其他情况一律 404。7 天后清空；传了没随问题提交的 1 小时后清空。
- `POST /api/sites/{site}/ai/chat` 多一个选填 `attachments`（附件 id，最多 4 个）；取结果多 `attachments`（没带为 null），`state` = `ok` / `expired`；`sources[]` 里用到的附件是 `{label: "附件", kind: "attachment", attachment_id, name}`。
- `GET /api/stations`：平台管理员在两个开关都开时多 `ai_chat_files: true`。
- 迁移 `99zzn-agent-chat-file.sql`：新表 `agent_chat_file`，`agent_chat` 加 `file_ids`。反向 SQL 在 `deploy/db/rollback/`。
- 图片由 `config/agent.yaml` 的 `chat_files.vision_model` 读成文字，百炼密钥要有这个模型的权限。

## 2026-12-22 · 问 AI 的来源带测点名称和数值

- `GET /api/sites/{site}/ai/chat/{chat_id}` 的 `sources[]` 多两个字段，只加不改，以前的回答没有：
  - `items`：`[{point, device, name, unit, values: [{agg, value}]}]`，实时数据、历史数据、按日汇总才有。`device` 是测点自己那台设备的「名称（位号）」，全站测点（`site:*`）为 null；`agg` = `last`（最新）/ `avg` / `max` / `min` / `sum`（这段时间的电量，单位 kWh，单独一项）；`value` 是取位之后的数，和回答里照抄的一样。
  - `count`：告警记录的条数。

## 2026-12-22 · 问 AI 找设备更直接

- `GET /api/sites/{site}/devices/find`：形状不变，判断变了。说了设备类型（空压机、冷机、水泵……）时只给这类设备，不给计量它的电表；全站该类型只有一台、或只说编号而只有一台对得上时 `unique`（以前 `ambiguous`）。编号对不上的照旧 `ambiguous`。
- `GET /api/realtime` 的 `devices[]` 多 `measures`：这台设备计量的是哪台（`{code, name}`，没有为 null），不限空压机（`machine` 仍只有空压机的电表带）。只加字段。

## 2026-12-20 · 改项目名称（开关 `ADMIN_STATION_ADDRESS_EDIT`，和改地址同一个，默认 0）

- 新增 `PATCH /api/admin/projects/{id}/name`（`{"name"}`）：谁能改和改项目地址相同（平台管理员改任意项目，服务商管理员只改本服务商名下的）。去掉首尾空白后 1–100 字、不能换行，否则 400；允许重名（同登记）。返回改后的项目详情。和现值相同不写库、不记审计；改了记操作日志 `station.rename`（`station_code`、`from_name`、`to_name`）。站码和登记单不变。开关关时 404。
- 登记时按项目名建的同名组织节点（`GET /api/stations` 的分组名）还叫旧名、下面只有这一个项目时一起改。
- 迁移 `99zzm-station-rename.sql`：给 api 账号放开 `station.name`、`org_unit.name` 两列。反向 SQL 在 `deploy/db/rollback/`。

## 2026-12-18 · AI 问答只答平台相关的问题：拒答原因、每人每天上限、用量（开关 `AI_CHAT_SCOPE`，默认 0）

- `GET /api/sites/{site}/ai/chat/{chat_id}` 多 `refuse_reason`：`refused` 时 `cost_cap`（本站当日费用到上限）或 `out_of_scope`（和平台无关），其他状态 null。开关关时只会是 `cost_cap` 或 null。
- `POST /api/sites/{site}/ai/chat`：开关开时每个账号每天（北京时间，跨站合计）最多 200 问，超了 429 `user_daily_limit`（带 `Retry-After`）。
- 新接口 `GET /api/admin/ai/chat-usage?range=today|7d|30d`（只给平台管理员，开关关时 404）：每个账号的提问数、被拦数、夹带数、被拦归类、估算费用、最近一次被拦时间，不含问题原文。`GET /api/admin/me` 开时 `features` 多 `ai_chat_scope: true`。

## 2026-12-18 · 设备台账按区域筛

- `GET /api/admin/devices` 多一个选填 `area_id`：区域 id（连下级区域一起）或 `none`（没划区域），逗号分隔多值。
- `facets` 多一个维度 `area_id`：按设备直接所在的区域数台数，没划区域的记在 `none`；只在 `station_id` 恰好一个时能要，否则 400 `invalid_filter`。不带这两样时响应和以前一样。

## 2026-12-18 · 开通包清单和作废（开关 `GATEWAY_PROVISION`，默认 0）

只给平台管理员，开关关时 404，`GET /api/admin/me` 和之前一字不差；开时 `features` 多 `gateway_provision: true`。
- `GET /api/admin/gateway-provisions`（分页）：一台网关一行，账号状态 `waiting` / `none` / `in_use` / `revoked` / `disabled` / `static`、生成时间和生成人、首次上线、最近数据；`counts` 是各状态台数，`broker_ok` 是账号改动有没有同步到 broker。不含密码和哈希。
- `POST /api/admin/gateways/{gateway_id}/credentials/revoke`（`confirm_id` 填网关编号）：只作废、不重发，网关随即掉线；没有有效账号、静态账号或 `MQTT_DB_AUTH=0` 时 409。
- 操作日志里网关登记、停用、启用、切换配置来源、生成 / 重置 / 作废开通包有了中文名。

## 2026-12-18 · 看板「对不上的数」（开关 `DATA_MISMATCH`，默认 0；关时 404）

- 新接口 `GET /api/stations/{station}/mismatches`：分表超过总表、总表比分表多一大块、设备没数据、测点没数据、网关多报，逐条带原因和点过去的对象。权限同总览。
- `GET /api/stations` 开关开时多 `mismatch: true`。

## 2026-12-18 · 用能分析带计算时间

- `GET /api/stations/{station}/energy/breakdown`、`/energy/trend` 多 `computed_at`（什么时候算的；预设范围 60 秒缓存命中时是当初算的时间）。

## 2026-12-18 · 规格小尾巴：驱动方式选项、存时拦非数字、台账带规格、传感器 LoRa 接入放开

- 类别 `spec_schema` 每项的 `type` 多一种 `choice`，配 `options: [{value, label}]`（1–20 个，value 不重复；别的类型不收 options）。空压机的种子多一项「驱动方式」`drive`（fixed 定频 / vsd 变频 / start_stop 启停式）。
- 新建 / 改型号、新建 / 改 / 批量建规格：`rated` 里 `rated_kw`、`fad_m3min`、`tank_l` 不是数字，或 `drive` 不是上面三个值 → 422（以前要到写设备时才拦）。
- `GET /api/admin/assets`、`GET /api/admin/assets/{id}` 和改台账状态的几个接口：开关 `MODEL_SPEC` 开时多 `spec: {id, model_no} | null`；`GET /api/admin/devices` 每行多 `spec`（规格完整型号或 null）。开关关时和以前一样。
- 配入传感器 `form.access`：`lora_direct`（要网关和总线）、`lora_node`（不接网关）不再 422「待接入线」。

## 2026-12-18 · 点表 AI 导入：核对时少点几下（开关 `PROFILE_IMPORT_CARDS`，默认 0）

- `GET` / `POST /api/admin/profile-imports/{import_id}/review` 响应多 `cards`（开关关时恒为 `[]`，其余字段和以前一样）。开时最多一张：整表字节序。
- `POST …/review` 请求体多可选 `card: {id: "order", gsig, v}`，和 `cells` 二选一；`gsig` 对不上 → 409，开关关时带 `card` → 422。
- 开关开时另有两处变化：「自定义点开关没开」从每行一条合成整表一条（`row: null, field: "key"`）；量程两遍不一致不再要求确认（两遍对倍率的判断不同、或像是把倍率写进了量程格的除外）。
- 卡里 `by_hand`：`read` 的值全是人逐格改出来的，不是 AI 读到的。

## 2026-12-18 · 登录可选「保持登录」

- `POST /api/auth/login` 多一个选填 `remember`（默认 false）：true 时会话和 cookie 有效 `REMEMBER_DAYS` 天（默认 30），false 时照旧 `SESSION_HOURS` 小时（默认 12）。改密码、停用账号照旧立刻清会话。

## 2026-12-18 · 操作日志默认不列系统账号的登录

- `GET /api/admin/audit`、`GET /api/admin/audit/export`：多一个选填 `system`（默认 false）。false 时不列系统账号（`ai-agent` 巡检、`ai-chat` 问答）**登录成功**的记录；登录失败照常列，`mine=1` 不受影响。要和以前一样全列，传 `system=1`。
- 导出 CSV 里 `auth.*` 行的「对象」写登录名，不再是账号 id（列表接口的 `target_id` 没变）。

## 2026-12-17 · 已装设备的额定值跟着型号规格走（开关 `MODEL_SPEC`，默认 0；关时接口和以前一样）

- `POST /api/admin/config-devices/{device_id}/replace`：`asset_id` 改成选填，另可给 `model`（型号 + 规格，自动建台账），二选一；带 `asset_id` 时可用 `spec_id` 指明规格。换上的规格和原来不同，设备额定值换成新规格的。
- `POST …/restore`：带 `asset_id` 时可给 `spec_id`，额定值同样跟着换；自动新建的台账沿用设备的规格。
- 新接口 `POST /api/admin/config-devices/{device_id}/sync-spec`：把型号规格改过的额定参数同步到一台设备。
- 项目设备的响应开关开时多 `spec_id`、`spec_name`、`rated`、`spec_update`（型号参数有更新时的逐项差别）。
- 配入没指定规格时，默认规格的额定参数也写到设备上（开关开时）。

## 2026-12-16 · 网关程序远程升级 P5b：升级任务的推进、重试，一台网关的升级情况（开关 `GATEWAY_OTA`，默认 0）

只给平台管理员，开关关时 404。`/api/admin/ota/rollouts/{rollout_id}` 下：
- `POST /start`、`/resume`（`confirm` 填版本号）、`/advance`（另带 `stage`，要等于当前批号加一）、`/pause`（`reason`）、`/cancel`（`confirm`、`reason`），都返回任务详情。
- `POST /targets/{gateway_id}/retry`（`confirm` 填网关编号）、`/targets/{gateway_id}/reviewed`（可带 `note`），返回这一台。
- `GET /api/admin/gateways/{gateway_id}/ota`：程序版本、架构、槽位，最近 20 次升级。
- 新错误码 `not_ready`（409，`detail` 是原因清单）。

## 2026-12-16 · 网关程序远程升级 P5a：升级任务的预览、新建、查看（开关 `GATEWAY_OTA`，默认 0）

只给平台管理员，开关关时 404：
- `POST /api/admin/ota/rollouts/preview`：按范围（全部 / 服务商 / 项目 / 网关，取并集）算出哪些能升、先后和分批，哪些不能升和原因；不落库。
- `POST /api/admin/ota/rollouts`：同样的规则建一个草稿任务，开始以前不发指令。
- `GET /api/admin/ota/rollouts`（分页）、`GET /api/admin/ota/rollouts/{rollout_id}`（每台网关的进度，`can_advance`、`advance_blockers`、`soak_until`）。
- 新错误码：`release_not_ready`、`rollout_active`（409），`scope_empty`、`first_gateway_invalid`（422）。

## 2026-12-16 · 网关程序远程升级 P4：升级时不能下发配置

`POST /api/admin/gateways/{gateway_id}/config-push`、`/config-rollback` 多一种 409：`ota_in_progress`，这台网关正在远程升级程序（指令发出后、有结果前）。没有开过远程升级的平台碰不到。

## 2026-12-16 · 网关程序远程升级 P2：发布版本和下载（开关 `GATEWAY_OTA`，默认 0）

开关关时全部 404，`GET /api/admin/me` 和之前一字不差；开时 `features` 多 `gateway_ota: true`。
- 只给平台管理员：`GET /api/admin/ota/releases`（版本列表，分页）、`POST /api/admin/ota/releases`（上传离线签好的发布清单）、`PUT /api/admin/ota/releases/{release_id}/artifacts/{sha256}`（上传包文件，请求体是原始字节，包到齐自动变 `ready`）、`POST /api/admin/ota/releases/{release_id}/yank`（下架，`confirm` = 版本号）。
- `GET /api/gateway/ota/a/{sha256}`：网关下载包，不用登录会话，`Authorization: Bearer <升级指令里的令牌>`；支持 `Range: bytes=N-`（续传）和 `bytes=N-M`（只取一段）。
- 新错误码：`manifest_invalid`、`manifest_signature`、`artifact_mismatch`（400），`version_exists`、`keys_seq_regress`、`buffer_format_rule`（409），`range_not_satisfiable`（416）。

## 2026-12-16 · 网关列表带程序版本

`GET /api/admin/gateways` 每台多 `sw_version`（网关上线时自报的程序版本，如 `0.3.0`；没报过为 null）。没有开关，其余不变。

## 2026-12-16 · 自动化 A 期 R7：版本详情、触发记录说得更全；回滚要带看到的状态和版本（开关 `AUTOMATION_RULES`，默认 0）

都在 `/api/admin/projects/{station_id}/automation/rules/{rid}` 下：
- `POST /rollback`：去掉 `confirm`，多两个必填 `seen_status`、`seen_seq`，和现在的不一样 409 `state_changed`，什么都不改（同发布）。开关没开过，没有别的调用方。
- `GET /versions/{seq}` 多 `extras`（一句人话里没说到的设置）、`current_seq`、`changes`（从现行版本换成它会改什么）、`issues`（按现在的设备重新校验）。
- `GET /runs` 每条多 `facts`（判的每一条写成话：`text`、`value` 当时读数、`ok`、`any` / `alt` 在哪一处「或者」的哪一组、`blocks` 是不是因为它才不成立）、`ended_at`、`open`（触发的这一次什么时候结束、是不是还没结束）。

## 2026-12-16 · 自动化 A 期 R6d：发布规则要带看到的状态和版本（开关 `AUTOMATION_RULES`，默认 0）

`POST /rules/{rid}/publish` 的请求多两个必填：`seen_status`、`seen_seq`（上次读到的 `status`、`seq`）。和现在的不一样 409 `state_changed`，什么都不改。停用、启用、回滚都不动 `draft_rev`，以前打开确认框后别人停用了规则，点发布会把它又启用。接口还没上线，没有别的调用方。

## 2026-12-16 · 点表 AI 导入：少核对几类格（开关 `PROFILE_AI_IMPORT`）

- `GET /api/admin/profile-imports/{import_id}` 等返回的 `pending` 变少：两遍一致、只是把握不大（flag 只有 `low_conf`）的量程、读写，以及有原文出处的数据类型、功能码，不再要求确认。格上的值和 `flag` 照旧返回。请求和响应的结构没变。

## 2026-12-16 · 自动化 A 期 R6c：规则草稿带「改了什么」（开关 `AUTOMATION_RULES`，默认 0）

规则草稿（`GET /rules/{rid}` 的 `draft`、`PUT /rules/{rid}/draft` 的返回）多一个 `changes`：和现行版本比，逐条 `[哪一项, 原来, 现在]`。版本的 `summary` 用同一份比较，条件那一项从「1 条 → 2 条」改成念出加了、去掉了哪一条。

## 2026-12-16 · 自动化 A 期 R6a：规则列表带「有没有在判断」（开关 `AUTOMATION_RULES`，默认 0）

`GET /api/admin/projects/{station_id}/automation/rules` 多两个字段：`judging`（判定线程一分钟内有心跳）、`judged_at`（最近一次心跳，从没判过为 null）。

## 2026-12-16 · 自动化 A 期 R5a：自动化规则的告警显示规则名

`GET /api/overview` 的 `alarms` 每条多一个 `rule_name`（规则的中文名，同 `GET /api/alarms`），没有自动化规则时也有。别的告警接口字段不变：自动化规则开的告警（`rule` = `ur_<id>`），`rule_name` 是规则名，`rule_text` 是现行版本的一句人话。

## 2026-12-16 · 自动化 A 期 R4b：提醒类规则（二）发布、版本、停用、运行记录（开关 `AUTOMATION_RULES`，默认 0）

「自动化规则」分组多 7 个接口，都在 `/api/admin/projects/{station_id}/automation/rules/{rid}` 下，开关关时 404：
- `POST /publish`（带 `draft_rev`）：有错 422 `rule_invalid`，`detail` 是问题清单；停用中的规则发布后一并启用。`POST /rollback`（`confirm` = 规则名）：旧内容按现在的设备重新校验，启用 / 停用不变，草稿不动。
- `POST /disable`（原因必填）：开着的告警一起结束，返回结束了几条。`POST /enable`：从头计时。
- `GET /versions`、`GET /versions/{seq}`、`GET /runs`（游标分页）：只读角色也能看；从没发布过的规则对只读角色 404。
- 启用的规则到上限 409 `rule_limit`：每站 200 条，或 `AUTOMATION_QUOTA_PER_STATION`（0 = 不限）。

## 2026-12-16 · 自动化 A 期 R4a：提醒类规则（一）（开关 `AUTOMATION_RULES`，默认 0）

开关关时整组 404，`GET /api/admin/me` 和之前一字不差；开时 `caps` 和 `features` 各多一个 `automation`，操作日志类别筛选多 `automation`（关时照旧 400）。新分组「自动化规则」8 个接口，都在 `/api/admin/projects/{station_id}/automation` 下：
- `GET /rules`（分页、按状态筛，带各状态条数）、`GET /rules/{rid}`：所有管理角色各看各范围内的。客户侧只看得到发布过的规则，看不到草稿。
- `GET /library`：搭建页下拉用的设备、能判断的状态和读数。只给平台管理员、服务商管理员。
- `POST /rules`、`PATCH /rules/{rid}`（改名，立即生效）、`PUT /rules/{rid}/draft`、`DELETE /rules/{rid}/draft`（回到现行版本）、`DELETE /rules/{rid}`（只删得掉从没发布过的）：平台管理员、服务商管理员（限本服务商的项目）。
- 草稿可以没填完，问题在 `issues` 里（`level`、`code`、`msg`、`path`）；带 `draft_rev`，不是最新 409 `draft_conflict`；超过 64 KB 413。
- 发布、版本、回滚、停用 / 启用、运行记录随 R4b。

## 2026-12-15 · P2-09b-2：服务商复制公共型号（开关 `MODEL_REVIEW`，默认 0；另要 `AGENT_MODELS` 开）

- `POST /api/admin/models/{model_id}/copy`：把公共型号复制成自己的私有型号，型号和点表都是草稿；`model_no` 可改。关时 404 `feature_disabled`。
- `GET /api/admin/me`：开时 `features` 多 `model_review: true`；关时没有这个键，响应不变。

## 2026-12-15 · P2-09b-1：平台审核型号提交（开关 `MODEL_REVIEW`，默认 0；另要 `AGENT_MODELS` 开）

新接口，只给平台，关时 404 `feature_disabled`：
- `GET /api/admin/model-submissions/{submission_id}`：审核详情，含提交时的快照、提交后被改过的部分、公共库里同号和相近的型号。
- `POST /api/admin/model-submissions/{submission_id}/approve`：通过，型号原地转公共、归平台维护；私有品牌要选 `brand` = `publish` 或 `merge`。
- `POST /api/admin/model-submissions/{submission_id}/reject`：驳回，`comment` 必填。
- 提交单多 `agent_id`、`agent_name`；`GET /api/admin/model-submissions` 多 `status` 筛选。

## 2026-12-15 · P2-09a：型号提交公共库（开关 `MODEL_REVIEW`，默认 0；另要 `AGENT_MODELS` 开）

新接口，关时 404 `feature_disabled`：
- `POST /api/admin/models/{model_id}/submissions`：服务商提交自己的私有型号。规范检查或实测没过 → `need_fix`，`problems` 写明原因；过了 → `pending`。
- `POST /api/admin/model-submissions/{submission_id}/withdraw`：撤回待审核的。
- `GET /api/admin/model-submissions`：提交记录，服务商看自己的，平台看全部。
- 开时，待审核的型号服务商改不了：型号库各写接口返回 409 `state_changed`，要先撤回。

## 2026-12-15 · P2-30d：点表 AI 整理标出倍率方向不一（开关 `PROFILE_AI_IMPORT`，默认 0）

接口形状不变：`scale` 格的 `flag` 多 `scale_mixed`（同一列写的都是放大倍数，有的行取了倒数、有的照抄，两边都标）。

## 2026-12-15 · 孪生图编辑器 F5：手画的图转成可编辑的

- 新增 `POST /api/admin/projects/{station_id}/twin/convert`（`draft_rev`）：仓库 / 主机文件管的、整份导入的图转成改动层草稿（旧格式 version 1 先升成 schema 2；和原来画得不一样的地方在 `issues` 里，码 `convert_changed`），替换现有草稿，不发布。权限同存草稿。没有手画图或已经能编辑 → 409 `nothing_to_convert`；手画图本身有错误 → 422 `twin_invalid`。返回同导入接口。旧文件看板现在就画不出来的 → 422 `twin_invalid`（`bad_structure`）。
- 改动层（`newco.twin.overlay/1`）多一个可选字段 `base`：一份 schema 2 文档，有它时合并用它当底图，不用自动底图。没有 `base` 的改动层结果不变。
- `GET …/twin/preview`、`GET …/twin/export` 的 `source` 多一种 `base`：编辑器叠改动用的底图。导出它要写权限。

## 2026-12-15 · 孪生图编辑器 F4c：模板清单带 3D 模型，发布校验压力带

- `GET /api/admin/projects/{station_id}/twin/library`：`templates` 每项多 `model`（`{ type, params }`；一体机内含件为 null）。编辑器换模板后 3D 预览要用。
- 草稿预览、导入、发布的问题清单多一种 `bad_band`（错误）：图上的压力带没有下限、加载、卸载、上限四个数，或顺序不对。带着它不能发布（422 `twin_invalid`）。已经发布的照旧显示，清单里记成提醒。

## 2026-12-15 · P2-30c：点表 AI 整理对照原文查漏行、错行（开关 `PROFILE_AI_IMPORT`，默认 0）

接口形状不变（`openapi.json` 无变化），开关开时整理结果多几种取值：
- 行的 `flag` 多 `missed`：AI 两遍都没认出来的寄存器行，程序照原文补的占位行（只有 `addr`、`name` 有值，`conf` 为 0，两格都标黄）。补全或排除后才能存草稿。
- `addr` 格的 `flag` 多 `addr_source`（地址和它引用的原文对不上）、`row_mismatch`（表格里地址和名称取自不同的行）、`addr_filled`（AI 出了这一行但没写地址，程序照原文填的）。
- 连着一大段都没整理、多半是另一张表（如故障码表）时，只补一条 `missed`，名称里写明有多少行。

## 2026-12-15 · P2-07：服务商能筛出名下还有闲置硬件的停产型号

- `GET /api/admin/models`：服务商的 `status` 里带了 `retired` 时，多列出「自己名下还有闲置硬件（已分配、没装上）」的停产型号，别的停产型号仍看不到；不带 `retired` 的请求结果不变。不受开关管。「从闲置硬件选」靠它选到停产型号。
- 开关 `AGENT_MODELS` 开时，型号列表 / 详情、品牌列表每项再多 `owner_id`（私有的归属服务商 id，公共的为 null）。
- `PATCH /api/admin/models/brands/{brand_id}`：改别名时只查新加的别名，原来就有的不再拦（之前平台后建的品牌撞上旧别名时，再改别名会 409）。不受开关管。

## 2026-12-15 · P2-06b-3：服务商的私有品牌、列表带归属（开关 `AGENT_MODELS`，默认 0）

开关关时响应和之前相同，只有一处不同：新建 / 修改品牌时名称、别名里有空字符等存不了的值，由 500 改成 422。开时：
- 服务商管理员可以新建 / 修改 / 删除自己的私有品牌；公共的、别家的、不存在的 403 `out_of_scope`。新建不填 `code`，由平台生成（`a<服务商 id>-<8 位十六进制>`），填了或改 `code` → 422；平台建公共品牌仍必填。
- 查重：服务商的和启用的公共品牌、自己的品牌比，撞上 409；别家有同名的照建，不透露。平台建公共品牌只和公共的比。
- `GET /api/admin/models`、`GET /api/admin/models/{id}` 的 `model`、`GET /api/admin/models/brands` 每项多 `visibility`（public / private）、`mine`（自己的私有，能改）、`owner_name`（只给平台管理员）。型号列表多筛选 `visibility`。服务商的品牌列表带上自己停用的私有品牌。

## 2026-12-15 · P2-06b：服务商写自己的私有型号（开关 `AGENT_MODELS`，默认 0）

开关关时各接口的响应、状态码和之前相同（开过再关也是：私有草稿又看不见了，启用的照看）。开时：
- 能力表加一格 `models_own`（平台、服务商可写；`models` 不变），`GET /api/admin/me` 的 `caps` 多 `models_own`、`features` 多 `agent_models: true`；关时两个键都不出。
- 服务商管理员可以调下面这些写接口，只限自己的私有型号；公共的、别家的、不存在的都是 403 `out_of_scope`：新建 / 修改型号、新建 / 修改用法、导入 / 发布 / 停用点表版本、新建 / 修改 / 批量规格（另受 `MODEL_SPEC` 管）、点表上传预演、3D 图元模板清单。这些接口的文档多一个扩展字段 `x-own-models`。类别和点表 AI 导入仍只给平台。
- 服务商新建的型号归自己（`visibility = private`），只能建在 `model_scope = agent` 的类别下，否则 403；账号管着多家服务商时 409（判断不了归哪家）。查重只和自己的比；公共库里已有启用的同号型号 / 规格时照建，响应带 `hint` 提醒（没有为 null；平台建时没有这个字段；平台的草稿不透露），别家有同号的不透露。
- 读：服务商在型号列表、详情、规格列表里看得到自己私有型号的草稿、停用和没发布的点表版本，`status` 筛选也能筛到；类别、品牌的型号数一并计入。公共型号照旧只看启用的。
- 型号不能挂在别的归属的私有品牌下（平台也一样）→ 403。服务商建品牌见上一节。
- 项目换服务商时，站上有原服务商私有型号的仍然拒绝（不变）。
- 操作日志：私有型号的写操作记在归属服务商名下，它看得到（包括平台改的），别家看不到。
- 类别、品牌的 `locked`：服务商看不见有型号在用时给 `false`，免得看出别家在用。
- 不受开关管的几处：型号、用法、规格、点表的写接口，内容里有空字符（`\u0000`）、残缺字符、NaN / 无穷大时由 500 改成 422 `validation_failed`；任何接口的参数校验错误，原样带回的输入编不成 JSON 时由 500 改成 422，`detail` 各项只有 `type` / `loc` / `msg`；台账批量导入按名称对型号 / 品牌，公共的没有、几家服务商各有一个同名私有的时报错，不再落到 id 小的那家（现在没有私有型号，遇不到）。

## 2026-12-15 · P2-29b-3：点表 AI 整理适应大表（开关 `PROFILE_AI_IMPORT`，默认 0）

接口形状不变（`openapi.json` 无变化），开关开时整理结果和检查结果的取值多了几种：
- 格子的 `flag` 多 `from_note`：倍率只依据 Word 表格外面的正文，要核对说的是不是这张表。一遍空、一遍有值的格，`v` 给有值的那个（仍标 `disagree`，`alt` 为 null）。
- 检查问题多 `scale_assumed`（warn：整数寄存器有单位、或是功率因数，却没写倍率，按 1 读）和 `addr_zone`（error：地址写成 `4X8003` / `3X0001`，减不减 1 各手册不同，要人改成协议地址或 40001 写法）。

## 2026-12-13 · 改项目地址（开关 `ADMIN_STATION_ADDRESS_EDIT`，默认 0）

- 新增 `PATCH /api/admin/projects/{id}/address`（`{"address", "city_code"}`）：平台管理员改任意项目，服务商管理员只改本服务商名下的项目，客户侧 / 只读账号 403。只改站（`station.address` / `city_code`），不动客户（租户）地址。校验同登记：地址去空白后 4–200 字，`city_code` 要在省市字典里，否则 400。返回改后的项目详情（同 `GET /api/admin/projects/{id}`，不带登记单）。和现值相同不写库、不记审计；改了记操作日志 `station.address`（`station_code`、`from_address` / `to_address`、`from_city_code` / `to_city_code`）。开关关时 404。
- `GET /api/admin/me`：开关开时 `features` 多 `station_address_edit: true`；关时不出这个键，响应不变。
- 迁移 `99zza-station-address.sql`：给 api 账号放开 `station` 的 address / city_code 两列（`deploy.sh` 跑 `migrate.sh` 时执行，要在打开开关之前；代码、迁移、开关一起上）。反向 SQL 在 `deploy/db/rollback/`。

## 2026-12-12 · P2-30a-2：点表 AI 导入存草稿、「AI 整理，未实测」标记（开关 `PROFILE_AI_IMPORT`，默认 0）

- 新增 `POST /api/admin/profile-imports/{id}/draft`（`{"confirm": true, "note"?}`，只给平台管理员，开关关时 404）：确认完的结果按程序检查换算好的测点拼成点表（轮询块按地址自动生成，同点表上传预演；量程不进点表），存成该用法的新**草稿**版本（`source = ai_import`、`import_id`；`x_` 自定义点总带名称，不管 `CUSTOM_POINTS` 开没开，发布时再由开关决定），任务 → `saved`，返回任务。确认进度里字节序认不出或有歧义（如「小端」）改成 error（存不了，否则网关会按 ABCD 读），原文没写字节序改成要确认的 warn。还有 error 级问题、字节序不止一种、没有可导入的测点、拼成的点表有行放不进或装不到网关上 → 422；标黄的格没确认完 → 409 `review_incomplete`（新错误码，响应顶层 `pending` 列出前 100 个）；任务不在 `need_review`、型号已停产 / 用法已停用 → 409。没有直接发布的入口，发布照常走点表发布。审计 `model.import_save`、`model.profile_create`。
- `GET /api/admin/models/{id}`：开关开时每个点表版本多 `source`、`verified_at`、`ai_mark`，顶层多 `ai_mark`（有可见版本是 AI 导入且没实测时为「AI 整理，未实测」）；开关关时响应不变。`verified_at`（问题 N12，不改 configd；库里没有逐台试读结果，宁少勿错）：某次下发已 `applied`（回执 + 新版本数据）且 ack 已过 1 小时（网关观察窗 300 秒只算运行时间）、配置的数据来源是现场、用这个版本的设备进了试读（同网关上一份生效的配置里没有这台设备，或它那时的点表内容不同）、版本是 modbus → 写上那次生效的时间；只写空的，写过不再改。「已实测」只说明现场读通了，不代表倍率、字节序核对过；设备实例覆盖（字节序、倍率）会让试读跑的是覆盖后的点表，这里不区分。

## 2026-12-12 · P2-30a-1：点表 AI 导入逐格确认（开关 `PROFILE_AI_IMPORT`，默认 0；只给平台管理员，关时 404）

新增 `GET /api/admin/profile-imports/{id}/review`（确认进度：套上人改的值跑程序检查，返回 `status`、每行 `cells`（改过的带 `edited: true`）/ `issues` / `point`、整表 `issues`、还没确认的标黄格 `pending`（`{row, field, sig}`，`row` 空 = 整表）、error 级 `errors`、`review`（没有时 `{}`）；没有整理结果 → 409，已失败 / 已取消另有提示）和 `POST .../review`（`{"cells": [{"row", "field", "v"? , "sig"?}]}`，≤ 500 格，请求体 ≤ 256 KB 否则 413：先按带 `v` 的改值（`v` 只收字符串 / 数字 / null，改完还黄的要再确认），再确认带 `sig` 的格：`sig` 要等于 pending 里给的、且在锁内和改完后的现在签名一致，否则 409「已变化，请刷新」；确认不带 sig、改值带 sig、同一格出现两次 → 422。签名 = flag + warn 的 code、msg + 参与检查的值（行级为本行全部值，整表为本列等几列），变了就重新标黄，宁可多标；任务不在 `need_review` → 409；审计 `model.import_review`）。标黄 = 格上有 AI 的 `flag` 或程序检查报 warn；skip 的行不用确认。存草稿和「AI 整理，未实测」标记在 P2-30a-2。

## 2026-12-12 · P2-29a：点表 AI 整理（开关 `PROFILE_AI_IMPORT`，默认 0）

接口形状不变（`openapi.json` 无变化），开关开时任务的状态和字段变了（开关关时 agent 不领任务，行为同前）：
- 抽取成功后接着由模型整理：成功 → `need_review`（`finished_at` 有值），`result` 有值；失败 → `failed`，`extracted` 照写，`error` 是给人看的中文原因。不再停在 `running`。
- `result`：`{"version": 1, "model", "passes": 2, "chunks", "rows": [...], "calls": [{"chunk", "pass", "prompt_tokens", "completion_tokens", "cost_cny", "est"?: true}]}`（`est` = 费用未知、按最坏估算记）。每行 `{"cells": {字段: 格}}`，要核对的行多 `"flag"`：`one_pass`（只在一遍里出现）、`ambiguous`（两遍对不上号：地址重复或没有地址和名称）、`no_source`（没有出处），这些标记也加到该行有值的格的 `flag` 上（标黄）。字段 `key`（建议的标准点名，未校验）、`name`、`addr`（照原文写法）、`fc`、`type`、`order`（原文没写为 null）、`scale`、`unit`、`rw`、`range`。格 `{"v": 字符串 / 数字 / null, "conf": 0–1, "src": [{"b": extracted.blocks 的下标, ...位置}]}`，标黄的格多 `"flag": ["disagree" | "low_conf"]`（两遍不一致 / 把握低于 0.6），两遍不一致时 `"alt"` 是第二遍的值。程序检查、对到标准点名在 P2-29b，形状可能加字段（`version` 递增）。
- 圈的范围 `scope`：完整工作表名或页码（如「12-15」「3、5」，1–10000），逗号顿号分隔；有一项认不出或筛完为空 → `failed`，`error` 说明（不再整份处理）。
- `tokens` / `cost_cny` 每次调用后累加写进任务（按 `config/agent.yaml` 的 insight 单价估算；超时、出错或没回用量的调用按调用前的最坏费用记）。开工前估算或调用中已花加下一次（含重试）的最坏费用超过单次上限（2 元，输入按 UTF-8 字节数估上界）→ 停下，`failed`，`error` 提示圈页码或拆文件。其他 `error`：整理超时（15 分钟）、模型调用失败、模型输出格式不对（重试一次后）、内容太密模型写不完、没整理出测点、模型没配置好。
- 整理中被取消的：正在跑的那次调用结束后停下（最多多花这一次），状态保持 `cancelled`，已花的 `tokens` / `cost_cny` 照记。

## 2026-12-12 · P2-32：自定义点 `x_`（开关 `CUSTOM_POINTS`，默认 0）

- `POST /api/admin/models/profile-plan`（点表上传预演）的测点行 `PlanRow` 加可选字段 `name`（≤ 60 字）：只有 `x_` 自定义点用，标准测点忽略。`key`、`unit` 的说明跟着改。开关关时和之前相同：带 `name` 按多余字段 422（`extra_forbidden`），`x_` 行照旧报「不在标准 key 字典」。
- 开关开时：发布校验和预演放行 `x_` 开头的测点，键名须是 `x_` + 1–40 位小写字母 / 数字 / 下划线，必须带 `name`（1–40 字）和 `unit`（字符串，无量纲写空串，≤ 32 字），不查标准字典；型号默认告警（点表 `alarms`）不能引用 `x_` 点。`GET /api/admin/me` 的 `features` 多一个 `custom_points: true`（关时没有这个键，响应和之前逐字相同）。
- 配入设备时 `x_` 点的名称、单位写进测点（换点表版本时跟着改；迁移 `99zy-custom-point-names` 给 api 账号放开 `point` 的 name / unit 两列），`GET /api/realtime`、`/api/history`、`/api/history/points` 的测点 `name` / `unit` 按点表里写的显示；接口形状不变。下发给网关的配置包去掉 `x_` 点的 `name`（网关白名单没有它），网关程序不用升级。
- `x_` 点不参与诊断、告警（型号默认告警、测点超时 / 传感器断线都不判）、孪生图自动取点。

## 2026-12-12 · 用能分项加「按电表」切分（`by=meter`）

`GET /api/stations/{station}/energy/breakdown` 的 `by` 多一个取值 `meter`：每块在用电表一项（总表、已归类和未归类的分表都在，不分大类），不带 `category` / `subitem`（带了 400，同 `by=category` / `area`；超出长度上限的照旧先被通用参数校验拦成 422）。各项的 `meter_code` / `device_code` / `avg_kw` 同 `by=device`，`share` 的分母同 `by=area`；总表和分表会重复计量同一部分用电，各项 `share` 加起来可能超过 1，不可相加。AI 问询查某块表的按天电量改用它（一天一次请求），总表和未归类分表不再降级成「请到用能分析页查看」。只加取值，没有破坏性变更。

## 2026-12-12 · AI 问询线上修正（找设备、步骤、设备写法）

接口形状不变（`openapi.json` 无变化）：
- `GET /api/sites/{site}/devices/find`：名称 / 别名带括号说明的（「1# 空压机（75 kW 定频）」），去掉括号的那段也算名称词条，「1号空压机」能唯一命中、`status` 为 `unique`。
- 问答任务的 `steps` 不再出现「查数据出错，已跳过」：工具出错只给模型看。
- 问答 `answer` 和看板候选里，名称自己以括号结尾的设备写成「名称（说明，位号）」，不再套两层括号。

## 2026-12-12 · 改名：代理商 / 经销商 → 服务商，项目报备 → 项目登记

只改给人看的文字：接口说明、字段说明、分组名（`APPS` 分组改叫「项目登记」、`AGENTS` 分组「服务商」）、错误提示 `message`、审计动作的中文名（`project.submit` 等显示为「提交登记」「撤回登记」「通过登记」「驳回登记」）。路径、字段名、错误码、枚举值都不变，没有破坏性变更。角色 `agent_admin` 的显示名由迁移 `99zx-rename-service-provider` 改为「服务商管理员」。下面旧条目里的旧说法保持原样，不回改。

## 2026-12-11 · P2-28b：点表 AI 导入的文件抽取（开关 `PROFILE_AI_IMPORT`，默认 0）

接口形状不变（`openapi.json` 无变化），开关开时任务的状态和字段开始有值（开关关时 agent 不领任务，行为同前）：
- agent 领到任务：`uploaded` → `running`，`started_at` 有值。
- 抽取成功：**状态仍是 `running`**（抽取和 AI 整理是同一次处理的两段，P2-29a 整理完才到 `need_review`），`GET /api/admin/profile-imports/{id}` 的 `extracted` 变成 `{"format": "xlsx" | "csv" | "docx" | "pdf", ...文件概况, "blocks": [{位置..., "text"}]}`。位置：xlsx `sheet` / `row` / `col`；csv `row` / `col`；docx 正文 `para`，表格 `table` / `row` / `col`（单元格里套的表格 `table` 是字符串 `"1.1"`、`"1.1.1"`，紧跟在外层那格之后）；pdf `page` / `line`（都从 1 起）。文字里的 NUL 等控制字符去掉。`duration_s` 有值、`finished_at` 仍为空。
- 文件不能用 → `failed`，`error` 是给人看的中文原因：文件损坏、PDF 加密（含只设了权限密码、打开不用密码的：「PDF 加密（含只限权限的），暂不支持」）、PDF 超过 200 页、CSV 编码不是 UTF-8 / GBK、没有文字（扫描件）、文字过多、解析超时（60 秒）、解析时超出内存上限、解析程序异常退出、原始文件不见了、处理中断（内部错误）。
- 处理中被取消的：状态保持 `cancelled`、不写 `extracted`，但 agent 照写 `tokens` / `cost_cny` / `duration_s`，当天的 2 元预占随即释放。

## 2026-12-11 · P2-06a：型号和品牌归属、可见范围

库加型号 / 品牌归属（迁移 `99zw-model-owner`），所有读型号库的入口按「公共 + 自己私有」过滤（`newco/model_vis.py`）。现在库里没有私有型号（代理商建私有型号在 P2-06b，开关 `AGENT_MODELS`），除下面第一条外各接口响应和之前相同；响应形状不变。

- **状态码变化（非平台账号）**：`GET /api/admin/models/{model_id}`、`/api/admin/models/{model_id}/specs` 对不存在、未启用（草稿 / 停用）的型号由 404 改为 403 `out_of_scope`，和别家私有型号一样（同 `missing_status`：非平台账号看不出 id 存不存在）；`GET /api/admin/models?brand_id=`、`GET /api/admin/assets?model_id= / brand_id=`、配入 `model` / `customer` 给的型号 id 不存在时也是 403。平台管理员照旧 404 / 422。
- 有私有型号以后，`GET /api/admin/models`、`/categories`、`/brands`：代理商只看到公共型号和自己的私有型号，类别 / 品牌的 `model_count` 只数这些；品牌列表只列公共品牌和自己的私有品牌。别家私有型号按 id 请求 403；型号列表、设备库按别家私有品牌 / 型号筛选 403（多值里有一个就算）。
- 写侧：私有型号只能进归属代理商名下，按目标站 / 目标代理商判，平台管理员也一样，否则 403 `out_of_scope`：配入（三种给法）、原位更换、`POST /api/admin/assets/allocate`、`POST /api/admin/gateways`（新建和现成资产两种）、项目换代理商 / 挂到代理商 / 移回直营（站上有原代理商的私有型号）。因此已配在看得见的站里的设备、台账读型号号时不再过滤。
- 台账批量导入按名称对型号 / 品牌时，同名的先认公共的。孪生图自动底图只用本站代理商看得见的型号的 3D 模板和类别。
- 已知限制（打开 `AGENT_MODELS` 前要改，见规划 P2-06b）：规格层唯一性（`model_spec_brand_no_key`、`spec_no_taken`）还不分归属。

## 2026-12-11 · P2-05 补：各类别规格参数种子、spec_schema 加 type（开关 `CATEGORY_FORMS`，默认 0）

- `SpecField`（`POST` / `PATCH /api/admin/models/categories` 的 `spec_schema` 每项）加可选字段 `type`：`number` / `text`，其余值 422。不带时和以前一样，落库也不写这个键（不写 null）。`GET` 的 `spec_schema` 本来就原样带出，读出来再 `PATCH` 回去是 200、库里不变。前端：`number` 只存有限数（填的不是数不存，必填时算「还差」），`text` 一律存字符串，没有 `type` 照旧。
- 开关关时接口不收 `spec_schema`（422 和以前逐字相同），响应不带它，无变化。只加一个可选字段，无破坏性变更。
- 新种子 `deploy/db/seed/category-spec-schema.sql`（不是迁移）：给空压机、冷机、水泵、冷却塔、变频器、电表、压力 / 温湿度 / 流量传感器 9 个类别填规格参数（键名跟分析代码：`rated_kw`、`cap_kw`、`fad_m3min` 等），只改 `spec_schema = '[]'` 的行；打开 `CATEGORY_FORMS` 前手工执行一次。撤销用 `category-spec-schema-rollback.sql`（只改回和种子值完全相等的行）。

## 2026-12-11 · P2-28a：点表 AI 导入的任务表、上传、费用上限（开关 `PROFILE_AI_IMPORT`，默认 0）

- **开关关时响应逐字不变**：新接口 404（开关先于参数和请求体校验，畸形请求也是 404）；往上传路径发 `application/octet-stream` 照旧 415；`GET /api/admin/me` 的 `features` 里**没有** `profile_ai_import` 这个键（开时为 `true`，前端只认 `=== true`）。
- 新接口（只给平台管理员；代理商、客户侧四个角色、AI 巡检和全站只读账号 403）：
  - `POST /api/admin/profile-imports?model_id=&variant_id=&filename=&confirm=true[&scope=]`：请求体是文件原始字节（`Content-Type: application/octet-stream`，开关开时写请求中间件只对这一条路径另收这个类型）。只收 xlsx / csv / docx / 文字版 pdf，≤ 8 MB（413 `too_large`）；带宏、旧版 xls / doc、加密 Office（含 zip 条目加密）、zip 条目超过 5000 个、内容和扩展名对不上 → 422。全平台每天（北京时间）合计：已花的 + 没结束的任务（含处理中被取消、agent 还没记下实际费用的）按每次 2 元预占 + 这一次 2 元超过 10 元，或当天已传 50 次 → 429 `daily_quota_exceeded`。提示写明「今日额度已用 X 元，另有 Y 元在处理中」：等处理中的任务结束就放得下的，提示稍后再试（`Retry-After` ≤ 60 秒，任务结束后多占的额度自动退回）；实际花费本身已放不下或次数到顶的，提示明天再传（`Retry-After` 到北京时间次日 0 点）。返回 201 任务（`uploaded`）。审计 `model.import_upload`。
  - `GET /api/admin/profile-imports`（`status`、`model_id`、`page`、`page_size`，页码分页）、`GET /api/admin/profile-imports/{id}`（多 `extracted` / `result` / `review`，本期都是 null）。
  - `POST /api/admin/profile-imports/{id}/cancel`（`{"confirm": true}`）：`uploaded` / `running` / `need_review` → `cancelled`，其余 409。处理中取消的照旧占 2 元额度，直到 agent 写下实际费用（P2-28b 的 agent 停下时无条件写 `tokens` / `cost_cny` / `duration_s`）。审计 `model.import_cancel`。
- 错误码表里 `too_large`、`daily_quota_exceeded` 的说明补了点表 AI 导入；码不变。现有接口无破坏性变更。

## 2026-12-11 · P2-08a 补：温控器必填点

- `GET /api/admin/models/{model_id}` 的 `lint`（只在 `PROFILE_LINT=1` 时有）：房间温控器（`room_thermostat`）类别按必填点查。`CATEGORY_FORMS=1` 时要 `temp_c`、`room_sp_c`、`on_off`、`hvac_mode`、`fan_speed` 5 个点，`room_sp_c` 没写量程报 `range_missing`，开关 / 模式 / 风速不报；`CATEGORY_FORMS` 关时 4 个新 key 照旧只报发布校验的 `validate`，必填点只查 `temp_c`。`PROFILE_LINT_ENFORCE=1` 时发布按同样的结果拦。其他类别、开关关时的响应不变；形状不变，无破坏性变更。

## 2026-12-11 · P2-13a：看板 AI 问答入口

- `GET /api/stations`：顶层多一个 `ai_chat: true`，只在 `AI_CHAT=1` 且当前账号是平台管理员时出现；开关关时谁都不带，开关开时代理商、客户侧四个角色、AI 巡检账号拿到的返回与开关关时逐字段相同。看板只认 `=== true`，据此显示右下角「问 AI」按钮；问答接口本身的校验不变（P2-12a）。现有字段不变，无破坏性变更。

## 2026-12-11 · P2-12b：问答逻辑（锁站、找设备、反问、补位号、数据来源）

开关仍是 `AI_CHAT`（默认 0），关时下面的接口照旧 404，响应不变。

- `GET /api/sites/{site}/devices/find`（问答 agent 用站 id 拼路径）：放宽为「平台管理员，或 `platform_reader` 登记的全站只读账号（`ai-chat`）」；产品模块闸、年费许可闸照旧；其他账号（含巡查员、只读演示账号）仍 403。匹配加两条：「压缩机」「空气压缩机」当「空压机」；「N号机」匹配名称 / 别名以同一编号开头、以「机」结尾的设备（响应形状不变）。
- `POST /api/sites/{site}/ai/chat`：请求体加可选字段 `pick_from`（上一轮 `need_pick` 的任务 id）。接口约定：
  - 要学别名，必须 `pick_from` 和 `picked_device_id` 一起传。要求那一轮是本人在本站问的、状态 `need_pick`、选中的设备在那一轮的候选里，否则 422 `validation_failed`（不建行）。通过后先把那一轮找设备用的说法（候选里的 `term`）写成这台设备的 `learned` 别名，再建新任务。
  - 下面几种照样建任务，只是不学：说法不是那一轮原问题里的连续片段（按原问题的字符比，只做大小写和全半角归一，不去掉内部空格）；泛称（等于候选的类型名、区域名，或别的候选的名称 / 位号）；组合说法（同时含区域名和类型名）；纯序号（「二号」「2号」「1#」「2号机」这类只有编号、没有类型词的）；这台设备学来的别名已有 20 条（按设备加锁再数，并发点选也不超）；已有同名别名。
  - 只传 `picked_device_id`：保持 P2-12a 的行为（agent 拿它在有歧义时选设备），不学别名——单传设备 id 不证明用户点过上一轮的候选。
  - 审计 `ai.chat_ask` 的明细多 `pick_from`、`learned_alias_id`。
  - 一次只支持点选一台：一个问题里两台设备都有歧义时会轮流反问，留给 P2-13b 评测集。
- `GET /api/sites/{site}/ai/chat/{chat_id}`（形状不变，内容由 agent 真实填写）：
  - `need_pick`：`answer` 是固定句，`candidates` = `[{device_id, code, name, type_name, area, score, term}]`（`term` 是这一轮找设备用的说法；没找到时为空数组）。
  - `refused`：本站当天问答费用满 5 元，`answer` 是固定句。
  - `done`：回答里的设备统一写成「名称（位号）」；`sources` = `[{label, devices?, points?, start?, end?, at?}]`，由程序按本轮实际调用过的工具汇总，不在 `answer` 里。
  - `sources` 里 `label` 为「按日汇总」的条目每个自然日一条（站时区 00:00–24:00，今天到现在），各带当天的 `start` / `end`；计量设备的电表测点记在被计量设备名下（`devices` 写设备，`points` 写电表测点）。
  - 问到别的站或所有站时，`answer` 以「这里只能查本站（本站名）的数据，查不了别的站。」开头；回答里的状态码、工具字段名换成中文。
  - `steps` 只有这几种：正在识别问题 / 正在找设备 / 正在查数据 / 正在查「名称（位号）」的数据 / 查数据出错，已跳过 / 正在汇总 / 正在生成回答。

## 2026-12-10 · P2-03b：按表单族校验、测点计量对象可写（开关 `CATEGORY_FORMS`，默认 0）

- **开关关时响应逐条不变**：类别接口不带新字段；带了新字段（类别的 `form_kind` / `model_scope` / `spec_schema`、配入的 `form`，显式 `null` 也算）→ 422，按 P2-03b 之前的请求体模型校验，响应和以前逐字相同（pydantic 的 `extra_forbidden` 列表）；新接口 404；`GET /api/admin/me` 的 `features` 里**没有** `category_forms` 这个键。前端只认 `features.category_forms === true`，缺这个键按关。
- 关着也变的一处（不进响应）：`POST /api/admin/models/categories` 按角色显式写 `form_kind`（网关角色 → `gateway`，其余 → `device`）；`PATCH` 改角色跨了网关 / 非网关时表单族跟着换。以前网关角色的新类别会取列默认值 `device`。开关关时审计 `model.category_create` / `model.category_update` 的 detail 不带 `form_kind`（和以前相同）；**开关开时** detail 会多 `form_kind`。
- 开关开时：
  - 类别：`GET/POST/PATCH /api/admin/models/categories` 每项多 `form_kind`、`model_scope`、`spec_schema`；新建 / 修改可写这三项。`form_kind` 不能写成 `thermostat`（422，只由种子建），`thermostat` 的类别也不能改走、不能改编码（409；改编码这条**开关关时也拦**，只有执行过温控器种子的库才会碰到）；被型号引用后不能改表单族（409）；网关角色和 `gateway` 表单族要对应（400）。
  - 型号：`POST /api/admin/models`、`PATCH`（改了类别或额定参数时）按表单族查 `rated`：电表要 `phase`（`1P` / `3P`）和 `ext_ct`（bool），传感器要 `range: [下限, 上限]`；不过 → 422。
  - 发布点表：温控器表单族的点表要有 `temp_c`、`room_sp_c`、`on_off`、`hvac_mode`、`fan_speed`；带协议设备（`device`）的型号第一次发布（草稿 → 启用）时要至少一条启用的规格（`model_spec`）。不过 → 422。
  - `POST /api/admin/projects/{id}/config-devices` 加 `form`：电表 `wiring`（必填，和相数对得上）、`ct_ratio`（外接互感器时必填）；温控器 `area_id`（必填）；传感器 `access`（必填；`lora_direct` / `lora_node` 暂拒）和 `measures_device_id` / `area_id` 至少一个；设备 `area_id` 可选。表单族不收的字段 → 422 `config_invalid`。接线方式、变比和传感器接入方式（`access`）写进 `device.rated`（不进配置包），审计 `form` 里也有，区域、计量对象写进 `device.area_id` / `measures_device_id`。
  - 和规格（`MODEL_SPEC`）同开时：非默认规格的 `rated` 先写进设备，表单的同名键覆盖；审计同时带 `spec_id` 和 `form`。原位更换成另一型号时，只清规格抄来的键，表单写的 `wiring` / `ct_ratio` / `access` 保留（现场装法不随硬件型号变；`CATEGORY_FORMS` 关时和以前一样整个清成 `{}`）。
  - 新接口 `PATCH /api/admin/config-devices/{id}/points/{key}`（`{"measures_device_id": id | null}`）：写测点的计量对象，只能指本项目在用的设备、不能指自己；权限同设备配置写（平台 + 本代理商管理员，客户侧 403），还要 `PROJECT_DEVICE_CONFIG=1`；审计 `device_config.point_measures`（改前改后）。
  - `monitor.point_name` 按 `device_types.keys()` 取名，温控器 4 个新键显示字典里的中文名。

## 2026-12-11 · P2-08a：《型号与点表规范》自动检查（型号详情 lint 字段、发布拦截开关）

- `GET /api/admin/models/{model_id}`（型号详情）：开关 `PROFILE_LINT=1` 时，`variants[].profiles[]` 和 `profiles[]` 的每个点表版本多一个字段 `lint: [{rule, level, where, msg}]`，按型号类别跑《型号与点表规范》（`docs/model-profile-spec.md`）检查，只读展示。`level` 是 `error`（不合规范）或 `warn`（提醒）；`rule` 有 `validate`（发布校验原有的问题，原文照搬）、`required_key`（缺类别必填测点）、`range_missing`（模拟量没写量程）、`manual_missing` / `manual_version`（没写出处 / 出处看不出版本）。开关关（默认）时没有这个键，响应和以前逐字相同；`openapi.json` 里点表版本的模型换成 `ProfileLintOut`（`ProfileOut` 加可选的 `lint`）。
- `GET /api/admin/me`：`PROFILE_LINT=1` 时 `features` 多 `profile_lint: true`；关时不出这个键。
- `POST /api/admin/models/profiles/{profile_id}/publish`：开关 `PROFILE_LINT_ENFORCE=1` 时，规范 `error` 级（缺类别必填测点）也回 422 `validation_failed`，detail 以「点表不符合《型号与点表规范》：」开头；原有校验不过时仍按原文案先报。开关关（默认）时发布判定不变。
- 无破坏性变更。

## 2026-12-10 · P2-02：系列 / 规格页面、添加设备选规格（前端，接口无变化）

- `openapi.json` 不变，只是前端开始用 P2-01b 的规格接口和 `model.spec_id`。显隐只认 `GET /api/admin/me` 的 `features.model_spec === true`（键缺失、false 都当关）。开时：型号库列表标题改「系列」并多一列规格数（列表接口不带规格数，按本页逐个 `GET /api/admin/models/{id}/specs`）；型号详情多「规格」页签（加一条、粘贴一张表走 `…/specs/batch`、编辑；写入口只给平台管理员）；改后缀时前端把「系列号 + 旧后缀」拼的完整型号跟着改并一起传 `model_no`；添加设备多一级「规格」，只有一条时自动选上并隐藏，选了非默认规格才在 `model` 里带 `spec_id`。关时三处和以前一样、不请求规格接口。

## 2026-12-10 · P2-03a：类别表单族等三列、房间温控器类别种子（只改库 + 开关后面的字典）

- 接口不变，`openapi.json` 不变。迁移 `99zu-category-forms.sql`：`device_category` 加 `form_kind` / `model_scope` / `spec_schema` 三列并按规划 4.2、4.3 对照表回填，`newco_api` 对 `point` 追加 `UPDATE (measures_device_id)`；类别接口不带新列（P2-03b 开关 `CATEGORY_FORMS` 打开时才带）。
- 新类别「房间温控器」`room_thermostat` 不在迁移里，在 `deploy/db/seed/room-thermostat.sql`，打开 `CATEGORY_FORMS` 前手工执行。
- 温控器的 4 个新测点键（`room_sp_c`、`on_off`、`hvac_mode`、`fan_speed`；室温沿用 `temp_c`）和设备类型 `room_thermostat` 只在 `CATEGORY_FORMS=1` 时生效：开关关时点表发布校验、`POST /api/admin/models/profile-plan` 对这几个键照旧报「不在标准 key 字典」，设备列表 / 测点分组的 `type_name` 照旧。

## 2026-12-11 · P2-27a：点表数据类型 32 位整数、按位取值（开关 `POINT_TYPES_EXT`，默认关）

- `POST /api/admin/models/profile-plan` 测点行加可选字段 `bit`（整数 0–15，超出 422）：取 16 位寄存器的第几位（0 = 最低位），值 0 / 1。`type` 字段说明补一句开关开时另收 `uint32` / `int32`。
  - 开关关（默认）：`uint32` / `int32` 的行与原来同一句「暂不支持」；带 `bit` 的行标「按位取值（bit）暂不支持」、不放进点表（原来带 `bit` 是 422 未知字段）。不带新写法的请求，响应与原来相同。
  - 开关开：`uint32` / `int32` 各占 2 个寄存器（字序跟点表 `byte_order`，四种都认）；`bit` 只能用在 `uint16` / `int16`、不能带倍率；同一寄存器上取不同位的几行不算地址重叠，合进同一个轮询块。
- 点表发布校验（`POST /api/admin/models/profiles/{profile_id}/publish` 的 422、型号详情各版本的 `errors`）：开关关时新类型和 `bit` 报「暂不支持」；开时查 `bit` 的类型、取值、倍率，同一寄存器同一位算重叠。
- `GET /api/admin/me` 的 `features`：开关开时多一个 `point_types_ext: true`；关时不出现，响应与原来一字不差。
- 配置包（不是接口）：含新写法时多一个顶层字段 `min_gateway_version: "0.3.0"`，0.3.0 以下的网关整包拒收、保留旧配置；不含时配置包与原来逐字节相同。无破坏性变更。
- 本地 YAML 点表（网关 `config_source: local`、模拟器，不是接口）：原来写了 `bit` 会被忽略、按完整 16 位解码；升级后网关进程环境 `POINT_TYPES_EXT` 不是 `1` 时照旧忽略（打一条警告日志），采集值与原来逐值相同；设成 `1` 才按位解码。

## 2026-12-10 · P2-01b：规格接口、配入带规格（开关 `MODEL_SPEC`，默认关）

- 新接口（分组「型号库」，开关关时整组 `404 feature_disabled`）：`GET/POST /api/admin/models/{model_id}/specs`（规格列表 / 新建）、`PATCH /api/admin/models/{model_id}/specs/{spec_id}`（修改）、`POST /api/admin/models/{model_id}/specs/batch`（批量粘贴，1–200 行，有一行不对整批不写，`422` 带 `rows: [{row, errors}]`）。权限同型号库：读 = 平台、代理商管理员（代理商只看启用的型号下启用的规格），写只给平台管理员；客户侧 403。写记审计 `model.spec_create` / `model.spec_update`。
  - 规格 `{id, model_id, suffix, model_no, rated, variant_id, status, sort, is_default}`。默认规格（后缀空）跟随系列，`PATCH` 只能改 `sort`，其余字段 `422`。完整型号不填 = 系列型号号 + 后缀；同系列后缀、同品牌规格型号、同品牌系列型号之间都不能重复（忽略大小写、空白、`-`、`_`），撞了 `409 already_exists`。
- `GET /api/admin/models/{model_id}`：开关开时多字段 `specs`；关时没有这个字段（响应与以前相同）。
- `POST /api/admin/projects/{station_id}/config-devices`：`model` 里加可选 `spec_id`。给了要属于该型号且启用（否则 `422 config_invalid`）；非默认规格的 `rated` 抄到新设备的 rated；规格指定了点表用法时按它取点表（`profile_id` 给了别的用法的版本 → 422）。开关关时传 `spec_id` → `422 validation_failed`。不传 = 和以前一样。
- `GET /api/admin/me` 的 `features` 多 `model_spec`。
- 开关关着也变的（响应不变）：新建型号、`import-models`、`backfill-assets` 和登记网关（`POST /api/admin/gateways`）建的占位型号自动建默认规格；改型号的型号号 / 额定参数同步到默认规格；新建 / 改型号号时不能和同品牌已有的规格型号重复（库里有非默认规格时才可能，`409`；`import-models` 新建型号撞上时整批报错不写，占位型号撞上时改名）；原位更换换了型号时，从非默认规格抄来的设备 rated 清回 `{}`。改型号和并发配入撞锁时 `409 state_changed`（兜底，正常不会出现）。无破坏性变更。

## 2026-12-11 · P2-12c：问答专用全站只读账号 ai-chat

接口形状不变，`openapi.json` 不变。只对登记在 `platform_reader` 表里的账号（迁移 99zt 建的 `ai-chat`）生效，其他账号的请求和响应与合并前相同。

- 登记账号的可见站 = 当前全部站（跨租户，以后新建的站自动覆盖），`GET /api/stations` 里每个站的 `roles` 是 `["platform_reader"]`；看板读接口按站点可见放行。管理平台接口除 `GET /api/admin/me`（`role` 为空、`caps` 全 none）和 `GET /api/admin/settings/public` 外都是 403；按角色判的接口（确认告警、「谁能看我的数据」等）403。
- 登记账号的所有非 GET 请求（退出除外）403 `readonly_account`。
- `POST /api/auth/login`：登记账号带 `X-Forwarded-For` 的登录一律 401 `invalid_credentials`（和密码错一样），审计 `auth.login_failed` 的 `detail.reason = forwarded`；登录名和登记账号只差大小写时同样处理（只计 IP 限流键）。
- `POST /api/admin/users/{user_id}/disable|enable|reset-password`：目标是登记账号时 403。
- `POST /api/admin/users`、`POST /api/admin/agents/{agent_id}/users`：登录名和登记账号只差大小写（如 `AI-Chat`）时 409 `already_exists`。

## 2026-12-10 · P2-12a：AI 问答任务通道（建任务 / 取结果，agent 先接假应答）

- 新接口（分组「AI 巡检与运行记录」），只给平台管理员，开关 `AI_CHAT`（默认 0）关时对所有人 `404 not_found`（站不存在也是 404）。请求体格式错误（缺 `question`、类型不对、未知字段、`chat_id` 不是整数）先于开关和身份检查，返回 422 `validation_failed`（同 P2-11a；不建行、不泄漏数据）。例外：全局中间件更早——未登录一律 401，只读演示账号的 POST 一律 403：
  - `POST /api/sites/{site}/ai/chat`（202）：`{question, session_id?, picked_device_id?}` → `{id, status: "queued", created_at}`。`question` 去首尾空白后 1–500 字、不含控制字符（换行、制表符可以）；`session_id` 1–64 个字母数字下划线横线；`picked_device_id` 要是本站在用的设备；未知字段 422。依次查：开关 → 平台管理员（代理商、客户侧四个角色、AI 巡检账号对自己看得见的站也 403，不建行）→ 站点可见、产品模块闸（`403 product_not_enabled`）、年费许可闸（`402 license_suspended`）→ 校验 → 本站当天（站本地日期）问答估算费用合计满 5 元 `429 daily_quota_exceeded`（`Retry-After` 到站本地次日 0 点；单独记在问答表，不和巡检共用）→ 每个账号 60 秒内 6 问，超了 `429 rate_limited`（带 `Retry-After` 和 `retry_after_s`）。建成后通知 agent 容器领取。
  - `GET /api/sites/{site}/ai/chat/{chat_id}`：`{id, site, status, question, session_id, picked_device_id, answer, candidates, sources, steps: [{at, text}], fail_reason, error, tokens, cost_cny_est, created_at, started_at, finished_at}`。`status` = `queued` / `running` / `done` / `need_pick` / `failed` / `refused`。只有提问人本人在同一个站上取得到（别的平台管理员、换个站的路径一律 404）。`steps` 是程序按固定模板写的中文进度（不含模型原文、别站编码、原始错误），轮询时逐行追加；`fail_reason` = `queue_timeout` / `timeout` / `internal`，`error` 是对应的固定说明。建任务起超过 240 秒仍未结束、或排队超过 60 秒没被领走的，按 `failed` 返回（只算，不写库）。
  - 本 PR 的 agent 只接假应答：5 条步骤进度 + 一段固定说明，不调模型、不读数据，`sources` 为空数组。
  - 审计 `ai.chat_ask`（「AI 问答提问」）：不记问题原文；站和任务 id 只写在明细里，审计行不挂站，代理商、客户的操作日志里看不到。
- 操作日志 `GET /api/admin/audit` 的 `category` 多一个 `ai`（开关关时同以前，`400 未知类别`）。
- 新错误码：`429 daily_quota_exceeded`。`429 rate_limited` 的说明补上 AI 问答。现有接口行为不变，无破坏性变更。

## 2026-12-10 · P2-11b：找设备（打分函数和只读接口）

- 新接口 `GET /api/sites/{site}/devices/find?q=`（分组「AI 巡检与运行记录」）：按用户说的词在本站在用的设备里找，返回 `{status, candidates}`。
  - `status`：`unique`（可以直接用第一名）/ `ambiguous`（第一名分数不到 0.65，或前两名差不到 0.1，要让用户点选；只说一个区域名或类型名、只说中名称或别名的一段、说了站里没有的编号（「2号总进线电表」）都不会是 unique）/ `none`（没找到）。
  - `candidates`：最多 5 个，分数从高到低，每个 `{device_id, code, name, type_name, area, aliases, score, reasons: [{field, match, text}]}`；`area` 是区域路径（从上到下），`aliases` 含手工的和学来的别名。
  - 比的是名称、位号、别名、类型中文名、型号、区域路径；支持拼音全拼和首字母（「一号冷机」打 yhlj 或 1hlj，「2号空压机」打 2hkyj、ehkyj 或 erhaokongyaji 都行）、数字后面的「号」可省（「3车间」=「3号车间」）、中文数字和阿拉伯数字互通（「二号」「两号」「2#」都当「2号」）、同音字和一个错字、「3 号车间的空压机」这种区域加类型的说法。打分规则在 `newco/devfind.py`。
  - 权限和 AI 问询同一条边界：只给平台管理员。代理商管理员、客户侧四个角色、AI 巡检账号对自己看得见的站也 403。还要过站点可见范围、产品模块闸（诊断报告，`403 product_not_enabled`）和年费许可闸（`402 license_suspended`）。
  - `q` 去首尾空白后 1–40 个字，否则 `422 validation_failed`（在鉴权之后才校验）。只读，不记审计；已移出的设备、别站的设备不返回。
- 开关 `AI_CHAT`（P2-11a 已加，默认 0）：关时这个接口对所有人 `404 not_found`（`q` 缺失或不合格也是 404）。现有接口行为不变，无破坏性变更。
- 新依赖 `pypinyin==0.55.0`（纯 Python，`requirements.txt`）。

## 2026-12-10 · P2-01a：型号规格表和回填（只改库）

- 接口不变，`openapi.json` 不变。迁移 `99zr-model-spec.sql`：新表 `model_spec`（系列下的规格），`device` / `device_asset` 加可空 `spec_id`，现有每个型号回填一条默认规格、现有设备和台账指过去；`device.rated` 不动。规格接口、配入带规格在 P2-01b（开关 `MODEL_SPEC`）。

## 2026-12-10 · P2-11a：设备别名（库和后端）

- 新开关 `AI_CHAT`（默认 0，第二期 AI 问询总开关）：关时下面三个接口一律 `404 not_found`（别名内容不合格也是 404；缺字段、多字段、类型不对、`alias` 超过 200 字这类请求体结构错误在进处理函数之前就回 422，和 `PROJECT_DEVICE_CONFIG`、`ENERGY_CONFIG` 两组接口一样）。`GET /api/admin/me` 的 `features` 多一项 `ai_chat`（跟开关走），其余字段不变。
- 新接口（分组「设备与网关」），路径都在 `/api/admin/projects/{station_id}/devices/{device_id}/aliases` 下：
  - `GET …/aliases`：一台设备的别名 `{device_id, items: [{id, alias, source, created_at}]}`，按添加时间，不分页。`source` = `manual`（管理平台手工加）/ `learned`（问答里学来的，P2-12b 才会写）。
  - `POST …/aliases`（201）：`{alias}` 加一个手工别名；去首尾空白后 1–40 个字、不含控制字符，否则 `422 validation_failed`。同一台设备下归一后（全角转半角、ASCII 小写、去首尾空格）重名 → `409 already_exists`（学来的也算）；每台设备最多 20 个手工别名 → `409 limit_reached`。别的设备可以同名。YAML 管理的设备、已移出的设备也能加。
  - `DELETE …/aliases/{alias_id}`：删一个别名（手工的、学来的都能删），返回删掉的那条；不属于这台设备的 404。
  - 权限同项目设备配置：能力表 `devices`，读写都只给平台管理员（全部项目）和代理商管理员（本代理商名下项目）；看不到的项目、不属于该项目的设备一律 404；客户侧四个角色和 AI 巡检账号 403，演示账号写 403。
  - 审计 `device_alias.create` / `device_alias.delete`（内部类，不进客户可见的操作日志）。
- `limit_reached` 的说明补上设备别名上限。现有接口行为不变，无破坏性变更。

## 2026-12-10 · 孪生图编辑器 F0：模板和测点清单接口；改动层认母管条；模板补测点和出口

- 新接口 `GET /api/admin/projects/{station_id}/twin/library`（分组「孪生图」），给孪生图编辑器的设备库和绑点位下拉用。读接口，不记审计。权限同草稿原文：能力 `twin_layout` 写（平台管理员：全部项目；代理商管理员：本代理商名下项目），只读角色（租户管理员、管理员、运维员、巡查员）和演示账号 403，看不到的项目 404。
  - `templates`：图元模板清单（`config/twin/templates.yaml`，按文件顺序），每项 `{name, label, type, ports, points: [{key, label, unit, dp, required}], extra_points, band}`；`band` = 有压力带（储气罐类）。
  - `points`：本站在用设备的全部测点，每项 `{ref: "设备:key", device, device_name, key, name, unit, status, measures, value, quality, age_s}`。`name` / `unit` 测点没填时用标准字典的；`measures` = 这个测点（或所在设备）量的是本站哪台设备，指向别站或已移出的设备时为 `null`；最新值只看近 max(5 分钟, 3 × 预期周期)，同看板实时。不含别站、已移出设备的测点。
- 改动层（`newco.twin.overlay/1`）多认一个键 `views.2d.bars`（长母管：`{节点 id: [[x1, y1], [x2, y2]]}`），整段替换底图的；指向图上没有的节点、两端坐标不对的逐项忽略（问题码 `overlay_orphan`，只写第几项），整段类型不对记 `overlay_bad`。以前合并时这个键被丢掉。存草稿 / 发布的接口形状不变；改动摘要把它算进「改标注 / 区域 / 3D」。
- 图元模板（`templates.yaml`，`/twin/library` 和 `GET /api/admin/model-library` 都能看到）：
  - `header.air`（压缩空气总管）接口从 `[a, b]` 加到 `[a, b, b2, b3, b4]`，一个总管能接几个车间。自动底图的总管收窄到 `[a, b]`，按自动底图（含改动层）出图的站不多出「接口没有连接」的提醒；整份文档或改动层 `assets.add` 里自己写了 `header.air`、又没写 `ports` 的，会多出 b2–b4 三条提醒（只是提醒，不拦发布、不影响看板）。3D 的总管模型暂时只有 a / b 两个接口，接到 b2–b4 的管道 3D 里先不画，跟编辑器画管道（F2）一起补。
  - `filter.line`（管道过滤器）加标准测点 `dp`（压差，kPa，必绑）。自动底图不自动绑它：底图里有过滤器（型号指定了这个模板）的站，问题清单多一条提醒「必绑测点 dp（压差）未绑」，不影响发布和看板显示。
  - `zone.workshop`（用气车间）加标准测点 `flow`（用气流量，m³/h，选填）。
- 无破坏性变更。

## 2026-12-10 · 孪生图 PR-9a：看板布局按编辑权限给提示、编辑链接；悬空引用逐项摘除

- `GET /api/stations/{station}/twin/layout`（没有响应模型，`openapi.json` 只是描述多一段）：
  - 加字段 `can_edit: bool`：能在管理平台编辑这个站的孪生图（`twin_layout` 写权限且看得见该站；演示账号为 false）。看板总览「工艺流程」卡片和展示模式的角落菜单据此显示「编辑孪生图 ↗」，跳到管理平台「项目详情 → 孪生图」页签。
  - `layout_warning` 只给 `can_edit` 的人，其他人为 `null`（计划 §3.2：客户看了也处理不了）。文案「…与本站对不上（设备 / 测点不在本站、管道缺一端或引用了图上没有的设备）…」多了悬空引用一类。
  - **破坏性变更**：去掉字段 `issues`（schema 2 布局的编译提醒清单，原样带节点 id / 引用）。看板前端从没用过这个字段（3D 场景打印的是前端自己的提示）；逐项清单只在管理平台孪生图接口按编辑权限给。依据计划 §3.2、§4.3 和 #132 Opus 老问题 1，把关人在 PR-9a 任务里确认。
- 布局文件里的悬空引用（指向图上没有的设备 / 管道：`part_of` / `select` / `status_of`、2D 坐标 / 标签 / 母管 / 走线、3D 走线 / 线缆 / 分镜、旧格式的 `signals`）读的时候逐项去掉，不再原样进看板布局。管理平台孪生图接口的问题清单多一个问题码 `ref_dangling`（提示级，只写位置和条数；只读角色也能看到）。
- 新命令 `python -m newco.twin_import`（不是接口）：把孪生图文件导入数据库并发布，走管理平台导入 → 发布同一套权限、校验和审计。

## 2026-12-10 · P1-20：点表上传预演（自动生成轮询块）

- 新接口 `POST /api/admin/models/profile-plan`（分组「型号库」）：只算不存、不记审计。权限同「导入点表草稿」（能力表 `models` 写：只有平台管理员；代理商管理员和客户侧 403，演示账号 403）。请求体 `{byte_order?, manual?, points: [{row?, fc?, addr, key, type, unit, scale?, interval_s?, range?, counter?, note?}]}`，测点行 1–1000 条，未知字段 422。
  - 逐行校验：功能码只收 03 / 04（不填按 03）；地址 0–65535，且起始地址加寄存器数不超出 0xFFFF；数据类型只收 float32 / uint16 / int16，其余（32 位整数、按位状态字等）标「暂不支持」；测点键在标准字典里、单位和字典一致、量程下限 < 上限（和发布校验同一段 `registry.point_issues`）；倍率不能是 0、不超过 ±1e9；读周期不小于 0.1 秒；测点键只能用字母、数字、下划线、点、横线（同网关白名单）；地址重叠（不分功能码：网关按地址把测点归到轮询块；同一起始地址时文件里先出现的留下）；测点键重复（在重叠之后查，没放进点表的行不占键）。地址、功能码、数据类型、倍率为 0 或超限、读周期太短、键名格式、重叠、重复的行不放进点表（`included = false`），其余问题（键不在字典、单位不对）照常放进去、发布前要改。
  - 轮询块：按 (功能码, 读周期) 分组，地址首尾相接才合并（不跨空着的地址），每块 ≤ 125 个寄存器，float32 不拆到两块。
  - 响应 `{rows: [{row, included, errors}], polls, content, errors, gateway_errors, stats}`：`content` 是拼好的点表（可直接交给 `POST /api/admin/models/{id}/profiles` 存草稿），`errors` 是对它跑发布校验的结果（另含字节序不认识），`gateway_errors` 是网关收配置时的结构上限（同 `cfgcheck`：轮询块 ≤ 64、测点 ≤ 512 等；发布校验不查这些，不空时前端不让保存）。
  - 上限：请求头 Content-Length 超过 256 KB 时 `413 too_large`（请求体已经读完才判；没带 Content-Length 的分块请求靠行数 ≤ 1000、各字段长度上限兜底）；每个账号 60 秒内 30 次（进程内计数），超了 `429 rate_limited`，带 `Retry-After` 和 `retry_after_s`。
- 新错误码：`429 rate_limited`。`413 too_large` 的说明补上本接口。现有接口行为不变，无破坏性变更。

## 2026-12-10 · 点表发布校验：网关结构上限和倍率 0

依据产品决策（决策记录 2026-12-10「P1-20 点表上传口径」第 4 条）。接口形状不变，`openapi.json` 不变。

- `POST /api/admin/models/profiles/{profile_id}/publish` 的 422 `validation_failed` 多三种原因：测点超过 512 个、轮询块（`polls`）超过 64 个（两个上限取自网关收配置的结构白名单 `cfgcheck.MAX_POINTS` / `MAX_POLLS`，原来发布能过、下发时整包被网关拒收）；测点倍率（`scale`）为 0（和实例覆盖同一口径）。
- 型号详情里每个点表版本的 `errors`、`pointmap.yaml` 导入（部署时）用同一校验，同样会列出这三类问题。仓库里现有点表都不超限、没有倍率 0。

## 2026-12-10 · 孪生图 PR-4：孪生图管理接口

- 新分组「孪生图」（管理平台大组），11 个接口，路径都在 `/api/admin/projects/{station_id}/twin` 下。新能力 `twin_layout`（`GET /api/admin/me` 的 `caps` 多一项）：6 个角色都能读（客户侧只读）；写只给平台管理员（全部项目）和代理商管理员（本代理商名下项目），演示账号写 403。看不到的项目一律 404。没有开关：表空时只读接口返回「没发布过」，看板不受影响。
  - 读：`GET …/twin`（状态：`source` = db / repo / local / auto / default、`published`、`draft_rev`、`draft`（改动数 + 摘要）、`issues` 条数、`devices` 上图 / 未摆放 / 隐藏、`can_edit`）；`GET …/twin/preview?source=current|draft|published|auto&seq=`（编译后的 `layout` + 逐项 `issues`，`used` / `fallback` 说明画出来的是哪份）；`GET …/twin/versions`（页码分页，新在前；客户侧看平台账号发布的显示「刻度云平台运维」）；`GET …/twin/draft`（原文 + `draft_rev`）；`GET …/twin/export?source=draft|published|auto&seq=`（JSON 原文附件，可原样再导入）。草稿原文、导出草稿 / 版本原文只给有写权限的人（原文没经过逐项核对，可能含别站引用），只读角色 403；导出自动底图 6 个角色都能调。只读角色在预览 / 状态里拿到的问题清单只留不含外部信息的项（编译问题只给级别、问题码和通用说明，不带 `ref`），`fallback` 和预览的 `layout.layout_warning` 只给固定的通用说明（不带文件 / 异常原文），预览的 `layout` 不带编译问题清单。
  - 写（都记审计 `twin_layout.*`）：`PUT …/twin/draft`（`draft_rev` + `mode` + `content`）、`DELETE …/twin/draft?draft_rev=`、`POST …/twin/import`（进草稿不发布；`check_only` 只校验）、`POST …/twin/publish`（`draft_rev` + 选填 `note`，不填用自动改动摘要；201）、`POST …/twin/rollback`（`seq` + `confirm` = 站码；用旧内容发新版本，`rollback_of_seq` 指向它）、`POST …/twin/withdraw`（`confirm` = 站码）。发布 / 回滚 / 撤回后看板 `GET /api/stations/{station}/twin/layout` 立即返回新内容。
- 新错误码：`409 draft_conflict`（`draft_rev` 不一致；`detail` 是对象 `{message, draft_rev, by, at}`）、`422 twin_invalid`（`detail` 是问题清单 `[{level, code, msg, path?, ref?, device?, name?}]`：格式认不出、文件写着别的站、引用了不在本站的设备 / 测点、编译有 error）、`413 too_large`（草稿 / 导入内容超过 512 KB：按紧凑 JSON 文本，存进库后按 jsonb 存储大小再判一次）。
- 看板接口形状不变。`GET /api/admin/me` 的 `caps` 多 `twin_layout`。

## 2026-12-10 · P1-17：经销商贴牌（库和后端）

- 新分组「品牌」（看板大组），两个接口，任何已登录账号可调：
  - `GET /api/brand?station_id=`：当前账号该看到的品牌 `BrandOut`：`{source: agent | default, name, tagline, logo_light_url, logo_dark_url, icon_url, support: {name, phone, email, hours}, show_powered_by}`。平台管理员始终 `default`；直营项目、没开通、代理商已停用 → `default`（`name` = 刻度云，`support` = 平台设置里的服务联系方式，`show_powered_by = false`，logo 地址为 null = 用前端内置 logo）；项目所属代理商开通了贴牌 → `agent`。`station_id` = 当前选中的项目（站 id 或站码，同看板各接口；不在可见范围或不存在都是 403 `out_of_scope`，文案相同）；不给时按看板缺省选中的项目（和 `GET /api/stations` 的 `default_station_id` 同一套逻辑），只有名下还没有项目的代理商管理员按自己的代理商（预览）。代理商停用时其客户看到缺省品牌，品牌数据不清，重新启用原样恢复。
  - `GET /api/brand/logo/{agent_id}/{kind}?v=`：`kind` = `logo_light` / `logo_dark` / `icon`。返回 `image/png`，带 `ETag`（内容哈希）、`X-Content-Type-Options: nosniff`；`v` 等于当前版本（`/api/brand` 给的地址里带着）时 `Cache-Control: private, max-age=31536000, immutable`（有意：地址带内容版本，换图就换地址），否则 `private, no-cache`；`If-None-Match` 一致时 304。能看的人：平台管理员、该代理商的管理员（没开通也能看，预览用）、能看到该代理商名下项目且贴牌已开通的账号；其他 403 `out_of_scope`。图没传 404。
- 管理平台（分组「代理商」，能力表新增一项 `brand`：平台管理员、代理商管理员可读写，代理商只能是自己的，别家 403 `out_of_scope`；客户侧 403）：
  - `GET /api/admin/agents/{agent_id}/brand`、`PATCH …/brand`：`AgentBrandOut`（`enabled, brand_name, tagline, support, show_powered_by, images.{logo_light, logo_dark, icon} = {sha256, bytes, width, height, url} | null, configured, is_direct, updated_at, updated_by, can_set_enabled, can_set_powered_by`）。PATCH 只改给了的字段，文字空串 / null = 清空；`enabled`、`show_powered_by` 只有平台管理员能改：代理商带了但值没变时忽略这两项、其余照常保存（设置页整表提交），值变了整个请求 403 `forbidden`，什么都不改；开通时必须有品牌名称。限值：名称 ≤ 20 字、副标题 ≤ 40、客服联系人 ≤ 40、电话 ≤ 20（数字、+、-、空格）、邮箱 ≤ 100（基本格式）、服务时间 ≤ 40，不许带换行 / 控制字符 / 文字方向控制符。什么都没改的请求不建行、不记日志。同一家代理商的写入排队（事务级咨询锁 7204），审计的 `before` 不会因并发读错。
  - `PUT …/brand/images/{kind}`（请求体 `{png_base64}`，全站写接口只收 JSON）、`DELETE …/brand/images/{kind}`：只收 PNG，按文件内容判断（签名、IHDR、逐块 CRC、IEND 后不许有多余字节），不看文件名和类型；单张 ≤ 256 KB；logo 宽 32–1600、高 16–800 像素，图标必须是正方形、边长 32–1024 像素。和现在一样的图不改、不记日志；删一张没有的图照常返回。
  - 直营代理商不能设置贴牌（写接口 409 `conflict`）。
- `GET /api/admin/me` 的 `caps` 多一项 `brand`（没有响应模型，`openapi.json` 里不体现）。
- 新错误码：`brand_invalid`（422）。
- 审计（内部类，不进客户可见的操作日志；操作日志「代理商」类别包含 `brand.*`）：`brand.update`（`before` / `after`，只记变了的字段）、`brand.enable` / `brand.disable`、`brand.image_set`（种类、新图 sha256 / 字节数 / 宽高、旧图 sha256 / 字节数）、`brand.image_delete`（种类、被删图 sha256 / 字节数）；不记图片内容。
- 迁移 99zp：新表 `agent_brand`（和代理商一对一，没有行 = 没开通）。默认都不开通，现有接口和页面行为不变。无破坏性变更。新模型名 `CurrentBrandOut`、`AgentBrandOut`、`AgentBrandPatch` 等，型号库原有的 `BrandOut` / `BrandPatch` 不受影响。

## 2026-12-10 · 多块总表（多路进线）显式确认

依据产品决策（决策记录 2026-12-10「P1-15 用能分析两个口径」第 1 条）：一个项目可以有多块在用的总表，但再设一块要显式确认。

- 新错误码 `409 multi_total_confirm`：本项目已有在用的总表时，把另一块表设成总表（`PATCH /api/admin/projects/{id}/energy-meters/{device_id}`、批量 `PATCH …/energy-meters`）或移回一块总表（`POST /api/admin/config-devices/{id}/restore`）没带确认 → 409，`detail` =「本项目已有总表 XX，多路进线请确认后再设」（XX = 现有在用总表位号，按位号排序，多块用顿号连；批量时前面加「电表 位号：」、后面加「；整批没有生效」），响应顶层另有 `total_meters`（现有总表位号列表，给确认框列出）。以前这三处是 `409 meter_conflict`、不能放行。
- 三个请求体各加一个可选字段 `confirm_multi_total`（缺省 false）：单块写和移回放在请求体上；批量放在整批上（不放在 `items[]` 每项里，放了是 422）。带 true 时放行，审计 `energy_meter.update` / `device_config.restore` 照记改前改后，另记 `multi_total`（当时已有的总表位号）。没有现有在用总表、或这块表本来就是总表时不用带。同站的写照旧按站锁排队：两个都不带确认的并发请求只成一个，都带确认两个都成。
- `meter_conflict` 不再用于总表，只剩「被测设备已有另一块在用电表」（计量对象冲突）；错误码表的说明同步改。
- 全站总功率（实时 `/api/series` 的 `site:p_total`、历史曲线「全站总功率」、告警详情曲线）口径：多块在用总表时全部相加（以前只取位号最小的一块），同用能分析电量口径「总表之和，多块相加」；历史曲线这时名字写「全站（N 块总表之和）」，测点选择器 `/api/history/points` 多出「全站总功率」站级点（`note` =「N 块总表之和」）。只有一块总表、没有总表的站不变。实时监控总功率本来就是在用总表之和，不变。

## 2026-12-10 · P1-16：用能分析前端；/api/stations 加字段 energy_config

- `GET /api/stations`（没有响应模型，`openapi.json` 只是描述多一行）：只加字段，顶层 `energy_config: bool` = 用能分析 / 用电配置开关 `ENERGY_CONFIG`（同 `/api/admin/me` 的 `features.energy_config`），和 `product_enforced` 并列。看板按它显隐「用能分析」（缺这个字段按关）。
- 用能分析 breakdown / trend：开关 `ENERGY_CONFIG` 关时的 404 改带专用码 `feature_disabled`（原来是 `not_found`，`detail` 不变；P1-15 还没上线，前端只有本 PR 在用，不算破坏性变更）；站 / 大类 / 细分不存在仍是 `not_found`。错误码表加 `feature_disabled`。
- 看板开始用 P1-15 的 `GET /api/stations/{station}/energy/breakdown`、`/trend`（接口无变化）。

## 2026-12-10 · P1-15：用能分析接口、总览今日电量口径

- 新分组「用能分析」（看板大组），两个只读接口，和用电配置同一个开关 `ENERGY_CONFIG`（关时 404）。权限同历史曲线：`{station}` = 站码或 id，不在管辖范围 403 `out_of_scope`；属于能源管理模块，`PRODUCT_ENFORCE=1` 且项目没开通 → 403 `product_not_enabled`；年费许可停了不拦（同历史曲线）。预设范围（`range`）同一项目同样参数缓存 60 秒（最多 256 条），自定义 `start` / `end` 每次现算。
  - `GET /api/stations/{station}/energy/breakdown?range=|start=&end=&by=&category=&subitem=`：`range` = today / yesterday / 7d / this_month / last_month，或 `start` / `end`（YYYY-MM-DD，含 end 当天，≤ 366 天）；`by` = category（缺省）/ subitem（要 category）/ device（要 category，可带 subitem：细分 id（ASCII 数字，前导零按同一个 id 处理，返回的 `subitem` 是规范写法；全角等其它数字 → 400）或 `none` = 没填细分的表，和 items 里「没有细分 / 没有区域」那一项的 `key` 同一写法）/ area。返回 `total`（总表之和，多块相加；没有总表 = 全部分表之和，`source` 区分）、`classified`、`unclassified`（`{kwh, over_total, message, incomplete}`，超出容差 max(2 %, 1 kWh) 的负数 `kwh = null`；没有总表时整个为 null）、`no_total` / `no_total_message`、`uncapped_meters`、`items[]`（`key, name, kwh, share, meters, incomplete, coverage, estimated, jumps`，按设备时另有 `meter_code, device_code, avg_kw`（平均功率按有数据的实际时长），按区域时有 `parent_id`）、`prev`（上一个同长周期的总用电，环比用：today / 7d / 自定义到今天时上期截到对应时刻，和本期等长；this_month 比上月同样长的一段，last_month 比上上月整月）。不分页（一层下钻一次取全，登记在分页豁免）。
  - `GET /api/stations/{station}/energy/trend?range=|start=&end=&interval=day|hour`：`buckets[]` + 每个大类一条 `series[]`（`kwh[]`、`incomplete[]`、`over_total[]` 与 buckets 对齐），有总表时最后一条是 `_unclassified` 未分项（逐格算，超出容差的格为 null），没有总表时是 `_uncategorized` 未归类分表；另给 `total` 一条。按小时最多 31 天。
  - 电量口径：小时聚合 `telemetry_1h` 每小时末值相邻相减，按站点时区自然日汇总（非整点时区的日边界向前取整到整点，边界那一小时只归后一天，breakdown 和按日 trend 同一口径）；回退 / 超物理上限（计量对象额定 → `max_kw` → 电表额定 → 实测功率，× 1 h × 1.5）那一整小时不计，计入 `jumps`（每次分段最多少计 1 小时电量）；只有功率的表按功率积分，`estimated = true`；缺小时 `incomplete = true`、`coverage` = 有数据的小时 / 应有的小时。只算在用的电表。
- `GET /api/overview`（没有响应模型，`openapi.json` 里不体现）：`kpis.energy_today_kwh` 口径变了——有在用的总表用总表（多块相加），没有总表用全部在用分表之和（以前只算计量空压机的电表）；同样按上面的小时口径算（以前按 1 分钟聚合）。只加字段：`energy_today_source`（`total_meters` / `all_meters` / null）、`energy_today_estimated`、`energy_today_no_point_meters`（没有总表时，电能、功率测点都没有、被跳过的分表块数；总表没有测点照样参与，按「有表没数」不给全站数）。breakdown 同一取表规则，另给 `no_point_meters`。`energy_today_partial`、`energy_vs_yesterday_pct` 形状不变（较昨日同时段只在昨天那段数据完整时给）。冷站场景的「今日电量」和数字孪生摘要同口径。

## 2026-12-10 · P1-12：产品模块前端（接口无变化）

- `openapi.json` 不变，只是前端开始用 P1-11 的字段和接口。看板：菜单按 `GET /api/stations` 的 `product_pages` 分组（公共 / 能源管理 / 设备运维）、按当前项目的 `products` 显隐，手机底栏同；项目没开通设备运维时总览不调 `/api/sites/{site}/ai/latest`、`/twin/*`，展示模式不调 `/twin/*`；`product_enforced = true` 时直接打开没开通的页面给一句说明。`403 product_not_enabled` 前端单独认（原话提示，不当成后端不可用）。
- 管理平台：「标记已签合同」`POST /api/admin/projects/{id}/sign`、续费 `POST …/license/renew` 带 `products`（签合同缺省两个都勾，续费缺省沿用当前）；许可卡片显示模块，平台管理员「改开通模块」调 `POST …/license/products`（只带 `products`、`note`、`confirm`）。

## 2026-12-10 · 日报文案：时长 / 单位写成人话、告警写中文名、节省太小写「可忽略」、跨日告警进当天经过、一次性事件只算发生当天

`GET /api/sites/{site}/ai/daily`（没有响应模型，`openapi.json` 不变；只加字段，不删不改）。口径见产品决策 A1 / B1（2026-12-09）。

- `findings[].saving`：量太小（有电价按年省电费上限 < 10 元，没有电价按年节电上限 < 10 kWh，用取整前的原值判）时多 `negligible: true`、`negligible_text: "可忽略（年省不足 10 元）"`，数值字段照留；网页 / markdown 只写这句、排在同级节省机会最后。取数工具 `estimate_saving` 的 `measures[]`、`estimate_leak` 的 `leak_cost_estimate` 多一个 `negligible`（布尔）。
- `findings[].evidence[]` 多 `text`（给人看的「数值 单位」，时长写成「约 1 天」）；`alarm_review[]` 多 `duration_text`（一次性事件写「一次性事件」）。网页优先显示这两个字段。
- `alarm_review[].rule` / `title` 一律中文名（补了「网关来源 IP 变化」「网关硬件序列号重复」；没登记的规则退到告警标题）。
- 一次性事件（`gateway_new_ip`）：只在发生当天的日报里计数、进回顾、喂给 AI（往日发生、库里还没结束的不算）；不算「进行中」，累计时长 0。持续型告警仍按与时段重叠。
- 喂给 AI 的 `get_alarms` 结果（日报内部，不是对外接口）：一次性事件按 [当天 00:00, 次日 00:00) 过滤；`total` 用数据库聚合的条数，聚合不可用时只给过滤后可核实的条数，明细被分页截断时带 `truncated: true` 和说明。模型补查别的时段（如近 7 天）只去掉不属于报告日的一次性事件，时长、条数按原时段。
- `timeline[]`：前几天开始、跨进当天的状态类告警多一行 `kind = "alarm"`、`time = "00:00"`，按真实恢复时刻和报告日 24:00 比：「自 12-03 05:48 起仍在持续」/「…，01:30 恢复」/「…，至 24:00 未恢复」；`start_at` 是真实开始时刻，另有 `day_start_at`（报告日 00:00，前端按它写恢复时刻）。当天的一次性事件写「（一次性事件）」，`active = false`、`end_at = start_at`。
- 只影响文字：markdown、`kpis[].sub` 的时长写成人话；样本数单位「个」不再跟测点写成 MPa。

## 2026-12-09 · P1-14：用电分类前端（接口无变化）

- `openapi.json` 不变，只是前端开始用 P1-13a / 13b 的接口。前端调用方（已同步）：项目详情「用电分类」页签读 `GET /api/admin/projects/{id}/energy-meters`、`/areas`、`/energy-subitems` 和 `GET /api/admin/energy-categories`，逐块 / 批量写走 `PATCH …/energy-meters[/{device_id}]`（批量报错原样显示 `detail`），区域增删改、就地新建项目细分走对应的写接口；计量对象下拉和 YAML 标记取 `GET /api/admin/projects/{id}/config-devices`（不带网关，按 `kind` 去掉电表）。
- 添加设备（类别的 `legacy_kind = meter`）和电表的「配置」对话框：设备保存成功后再调 `PATCH …/energy-meters/{device_id}`，两步不在一个事务里，后一步失败时界面说明设备已保存、用电配置没存，可重试。
- 型号库加「用电大类」页签：`PATCH /api/admin/energy-categories/{code}`、平台预置细分增改（只给平台管理员，代理商只读）。
- 整组按 `GET /api/admin/me` 的 `features.energy_config` 显隐（缺这个字段按关），客户侧不出。

## 2026-12-09 · P1-13b：用电分类写接口

- 新接口（分组「设备与网关」；和只读接口同一个开关 `ENERGY_CONFIG`，关时整组 404）。项目里的写：能力 `devices` 写，平台管理员任意项目、代理商管理员本代理商名下项目（别家的 404），客户侧 403。字典的写：只给平台管理员（代理商 403）。
  - `PATCH /api/admin/projects/{station_id}/energy-meters/{device_id}`：改一块电表的用电配置，请求体 `{is_total?, category_code?, subitem_id?, area_id?, measures_device_id?, max_kw?, parent_meter_id?}`，只改给了的字段。`is_total = true` 时大类、细分强制清空；改大类没给细分时细分清空；取消配置 = `is_total: false` / `category_code: null`（配置行保留，不删）。`parent_meter_id` 给非空值 → 400 `bad_request`（两级电表不做）。返回同 `EnergyMeterOut`。
  - `PATCH /api/admin/projects/{station_id}/energy-meters`：批量 `{items: [{device_id, ...同上}]}`（1–500 块），一个事务，任何一块不通过整批不生效，`detail` 开头写明「电表 位号：」。返回项目全部电表（同读接口）。
  - `POST /api/admin/projects/{station_id}/areas`、`PATCH …/areas/{area_id}`、`DELETE …/areas/{area_id}`：区域增删改。上级必须是本项目的、不能成环（422 `energy_invalid`）；有下级区域或有设备（含已移出的）挂着的不能删（409 `in_use`）。
  - `GET / POST /api/admin/projects/{station_id}/energy-subitems`、`PATCH / DELETE …/energy-subitems/{subitem_id}`：项目自建细分（`EnergySubitemDetail`：`{id, category_code, station_id, name, std_code}`）。同一大类下和平台预置或本项目已有的重名 → 409 `already_exists`；被电表用着的不能删（409 `in_use`）；平台预置细分在这个路径下 404。
  - `PATCH /api/admin/energy-categories/{code}`：改大类 `{name?, std_code?, sort?, status?}`；`POST /api/admin/energy-categories/{code}/subitems`、`PATCH /api/admin/energy-subitems/{subitem_id}`：平台预置细分增改。没有删除接口：大类停用用 `status = disabled`，平台预置细分只改不删。
- 校验：大类必须启用（已停用的大类保留在已配置的电表上，但不能再新选）；细分是平台预置或本项目自建、且属于所填大类；区域、计量对象必须是本项目的，计量对象不能是电表；只给电表（`kind = meter`）。都是 422 `energy_invalid`。本项目已有在用的总表时再设一块 → 409 `meter_conflict`（多路进线相加由后续的用能分析支持）；计量对象已有另一块在用的电表 → 409 `meter_conflict`。
- `EnergyMeterOut` 加 `category_name`、`category_status`（大类停用后已配置的电表照样给出名称，`category_status = disabled` 供界面标「已停用」）、`subitem_name`。只加字段。
- 新错误码：`energy_invalid`（422）、`in_use`（409）；`meter_conflict` 的含义扩到设总表、改计量对象。
- 审计：`energy_meter.update`（`detail = {code, before, after, batch?}`，没有变化不记）、`energy_area.create / update / delete`、`energy_subitem.create / update / delete`、`energy_category.update`（改的都带 `before` / `after`）。内部类，不进客户可见的操作日志（同 `device_config.*`）。
- 迁移 99zm：`newco_api` 的写权限（按列；`energy_meter` 不含 `parent_meter_id`、不给 DELETE；`device` 只加 `area_id`、`measures_device_id`）。无破坏性变更。

## 2026-12-09 · P1-13a：用电分类只读接口、总表口径改读用电配置

- 新接口（分组「设备与网关」；权限同项目设备配置的读：能力 `devices` 读，只给平台管理员和代理商管理员，代理商限本代理商名下项目、看不到的项目 404，客户侧 403；`ENERGY_CONFIG` 关时整组 404，缺省关）：
  - `GET /api/admin/energy-categories`：用电大类字典 `{items: [{code, name, std_code, sort, status, subitems: [{id, name, std_code}]}]}`，`subitems` 只含平台预置细分；平台管理员看全部，代理商管理员只看启用的。不分页。
  - `GET /api/admin/projects/{station_id}/energy-meters`：项目的全部电表（含 YAML 管理的、已移出的）`{station_id, items: [{device_id, code, name, status, configured, is_total, category_code, subitem_id, area_id, measures_device_id, max_kw, updated_at}]}`；没有配置行的 `configured = false`，按分表、未归类给出。不分页。
  - `GET /api/admin/projects/{station_id}/areas`：项目区域 `{station_id, items: [{id, parent_id, name, kind}]}`，平铺，前端按 `parent_id` 拼树。不分页。
- `GET /api/admin/me` 的 `features` 多一项 `energy_config`（没有响应模型，`openapi.json` 不变）。
- 看板的「总进线表」改读 `energy_meter.is_total`（实时总功率、历史 / 近期曲线的「全站总功率」、冷站今日电量、「总表已移出」说明、移回电表时的总表冲突 `meter_conflict`），不再读 `device.rated.role = main`；迁移 99zl 把原来的 `role = main` 电表回填成总表，接口返回与上线前相同。无破坏性变更。

## 2026-12-09 · P1-11：许可记产品模块（能源管理 / 设备运维）、按模块拦接口（默认关）

- 迁移 `99zk-license-products.sql`：`station_license` 加 `products`（`text[]`，非空，缺省 `{energy,ops}`，只许 `energy` / `ops`、非空）；现有许可全部两个都开。新视图 `station_license_products`（每站当前生效许可的模块，没有许可行为 NULL）。库函数 `sign_project` 加 7 参数版（多 `p_products`），6 参数版保留（旧调用 = 两个都开）。
- 许可对象（`license`，出现在 `/api/stations`、`/api/admin/projects`、`/api/admin/projects/{id}`、`/api/admin/licenses`、`/api/admin/projects/{id}/license`）多一个字段 `products`：当前许可行的模块（`["energy","ops"]` 的子集，按这个顺序）；没有许可行时为 `null`。客户侧也有（菜单要用）；客户侧仍然没有 `kind` / `note` / `license_id` / `history` / `contract_no`。`/license` 的 `history[]` 每行多 `products`。
- `GET /api/stations`：每个站（`stations[]` 和 `tree` 里的站节点）多 `products` = 项目开通的模块，菜单按它分组。没有许可行（跟进阶段未开通等）或许可查询失败时按两个都开，和拦截同一口径。顶层多 `product_enforced`（开关 `PRODUCT_ENFORCE`）和 `product_pages`（页面 → 所需模块：`realtime` / `report` → `ops`，`energy_analysis` → `energy`；唯一来源 `newco/products.py`）。
- `POST /api/admin/projects/{id}/sign`：请求体可带 `products`（至少一个，重复的去掉）；不带 = 两个都开。响应 `StageOut` 多 `products`。`project.sign`、`license.create` 操作日志 detail 多 `products`。
- `POST /api/admin/projects/{id}/license/renew`、`/license/end-date`：请求体可带 `products`；不带 = 沿用当前那一行许可的模块（没有许可行时两个都开）。操作日志 detail 多 `products`、`from_products`。
- 新接口 `POST /api/admin/projects/{id}/license/products`「改开通的产品模块（加购 / 减购）」（只给平台管理员，同续费）：请求体 `{products, note?, confirm: 站码}`；追加一行，类型和起止日期沿用当前许可（对齐到期日）；跟进阶段 409 `state_changed`；没有许可行、模块和当前相同 400；操作日志 `license.set_products`「改开通模块」（客户可见类，不写备注）。响应同 `GET /license`（新增响应模型 `LicenseOut`）。
- 拦截（新开关 `PRODUCT_ENFORCE`，缺省 0 = 不拦）：开时，项目没开通设备运维（`ops`）→ `GET /api/realtime`、`/api/stations/{id}/twin/layout`、`/twin/live`、`/api/sites/{site}/ai/*`（latest / patrols / reports / daily / feedback）返回 403，新错误码 `product_not_enabled`，detail「该项目未开通设备运维模块」。检查在鉴权 / 可见范围之后、年费许可 402 之前。总览、告警、历史曲线、`/api/runs`、测点 / 实时数据和管理平台接口不拦；没有许可行的项目不拦（阶段、许可另有各自的闸）。用能分析（`energy`）还没有接口，归属先登记。
- 新错误码 `product_not_enabled`（403）。无破坏性变更（都是加字段 / 加可选参数）。

## 2026-12-09 · P1-10：设备库不管 SN（前端），设备台账带台账

- `GET /api/admin/devices`（设备台账）列表项新增 `asset`：这台设备绑着的台账 `{id, asset_code}`（硬件详情页的入口）；没有台账的设备为 `null`。按行判（同许可接口的 `_privileged`）：平台管理员都给；代理商管理员只在这台设备的站归自己管辖、且台账也在自己名下时给（否则硬件详情对它是 404，不给死链）；客户侧角色（含混合角色账号里按客户口径的那些站）为 `null`。只加字段，无迁移，OpenAPI 快照不变（这个接口没有响应模型）。
- 前端：设备库菜单和列表页删掉，入库 / 导入 / 分配 / 收回接口和 `registry` 能力不变；原设备详情改名「硬件详情」，路径 `/hardware/{id}`（旧链接 `/registry/{id}` 转过去）。

## 2026-12-09 · P1-08：项目阶段前端（接口无变化）

- `openapi.json` 不变，只是前端开始用 P1-07 的字段和接口。前端调用方（已同步）：项目列表加「阶段」列和 `stage` 筛选 / facets，原「状态」列改名「运行状态」，跟进阶段显示 `lead_days`、按 `lead_overdue` 标超期；项目详情头部阶段条调 `POST /api/admin/projects/{id}/sign`、`/deliver`（按钮只给平台管理员，`deliver` 响应的 `warning` 原话提示、不拦）；审核「通过」按 `GET /api/admin/me` 的 `features.project_stage_flow` 决定带不带许可日期（缺这个字段按关）；登记网关的项目下拉改为 `GET /api/admin/projects?view=brief&stage=signed,delivered`；运营概览另取 `GET /api/admin/projects?stage=lead&facets=license_state` 标跟进超期和未开通数（概览接口本身没有阶段字段）。
- 许可状态 `not_activated` 的界面文案定为「未开通」，剩余天数一栏「签合同后开通」，中性配色，看板不出欠费横幅。

## 2026-12-09 · P1-09：设备库不管 SN，网关用平台编号（后端）

- `POST /api/admin/gateways`（登记网关）：`asset_id` 改为可选，新增可选 `model_id`。不给 `asset_id`（主路径）：平台生成编号 `kd-gw-` + 6 位 Crockford base32 随机（小写，不含 i l o u），同一事务建好台账记录——资产编码 = 编号大写（`KD-GW-xxxxxx`，同一个号）、SN 同、平台供货、已安装、绑定到该网关，履历 `register`；`model_id` 要是已启用的网关类别型号，不给记在「未登记网关」占位型号下。编号先查网关编号和台账资产编码两边，插入时仍撞（按约束名认）就换号重试，最多 5 次，仍撞 409 `already_exists`；别的唯一冲突不重试，409 `already_exists` 按真实原因说明（如同型号已有一台铭牌序列号相同的硬件），尾部带约束名。给 `asset_id`（在库存货）：网关编号 = 该资产的资产编码小写；编号已被占用 → 409 `already_exists`。`asset_id` 和 `model_id` 同时给、型号不存在 / 未启用 / 不是网关类别 → 422 `validation_failed`（先鉴权，未登录仍是 401）。审计 `gateway.register` 的 detail 多 `asset_source`（`new` / `asset`），主路径另带 `model_id`。老网关（`gw-*`）编号不改。
- 网关响应（详情、登记、停用 / 启用、切换配置来源）和 `GET /api/admin/gateways` 列表项新增只读 `display_code`：平台编号显示大写（`KD-GW-xxxxxx`），老网关原样。
- `GET /api/admin/gateways/{gateway_id}`：编号输入容错——不分大小写、可省略 `KD-GW-` 前缀、去空格横杠、o / i / l 按 0 / 1 / 1 认；老网关编号原样匹配；返回里的 `id` 是库里的编号。其余带编号的接口仍只认库里的小写编号。
- 搜索（`q`）：`GET /api/admin/gateways` 的网关编号、`GET /api/admin/devices`（设备台账，新增资产编码和铭牌序列号两项）、`GET /api/admin/assets` 的资产编码 / 序列号——资产编码 / 网关编号按上面的归一化匹配，后 4 位以上就能搜到；序列号另按去空格横杠比较。原来的包含匹配照旧。
- `POST /api/admin/projects/{station_id}/config-devices`（配入）：新增第三种给法 `model: {model_id, ownership?, sn?}`——直接选型号，一步建台账记录（资产编码自动生成，`ownership` 缺省 `platform` 平台供货、`customer` 客户自有；`sn` = 铭牌序列号选填，不填用资产编码）并直接算已安装，不经过入库和分配。`model` / `asset_id` / `customer` 三选一（原来是 `asset_id` / `customer` 二选一），不满足 422 `validation_failed`。履历 `register`（detail 带 `via: model`、`ownership`），审计 `device_config.assign` 多 `ownership`、`via`。`asset_id`（把闲置硬件再装回去）和 `customer` 照旧。
- `POST /api/admin/config-devices/{device_id}/restore`（移回）：原硬件报修、报废，或项目换过代理商（原硬件还分配在原代理商名下），且没带 `asset_id` 时（调用方是代理商、原硬件不在其名下时不看状态，一律如此；这时带原台账 id → 404，同设备库），不再 409，改为按设备型号自动新建一条平台供货的台账记录（履历 `register`，`detail.auto = true`、`restored_from` = 原台账 id；审计 `asset_source = platform_new`）。原硬件被收回入库或装到了别的设备上（实物可能还在现场）不自动新建，照旧 409 `asset_unavailable`，提示带 `asset_id` 指定一台。要新建台账而设备的型号已停用（`retired`；草稿型号照常）→ 409 `asset_unavailable`（客户自有设备移回同样）。审计 `device_config.restore` 在代理商看不见原硬件时多一个只给平台管理员的 `platform_only`（原台账 id、当时状态），操作日志列表和导出对其他角色去掉它。带 `asset_id` 换一台同型号硬件照旧；带的就是原台账 id 而原硬件已不可用仍 409。
- 项目设备列表（`GET /api/admin/projects/{station_id}/config-devices`）和设备配置接口返回的设备对象新增 `prev_asset`：已移出的行给移出前那台硬件 `{id, asset_code, status, state, state_name}`，`state` = `idle` 闲置（在库 / 已分配）/ `repair` 维修中 / `scrapped` 已报废 / `installed` 已装到别的设备上；代理商看已不在自己名下的硬件时 `state = elsewhere`、`status = null`，不给现状。在用的行为 `null`。`asset_code`（资产编码）原本就有，前端用它代替 SN 列。
- 入库、批量导入、分配、收回接口和 `registry` 能力不变。无迁移。行为变化都是放宽：配入「二选一」→「三选一」、登记网关 `asset_id` 改为可选，原来合法的请求结果不变；唯一的结果变化是「原硬件报修 / 报废 / 项目换过代理商、不带 asset_id 的移回」由 409 变成 200（产品决策「网关编号与设备库页面」）。

## 2026-12-09 · P1-07：项目阶段（跟进 → 已签合同 → 已交付）、许可状态「未开通」

- 迁移 `99zj-project-stage.sql`：`station` 加 `stage`（`lead` / `signed` / `delivered`，非空，缺省 `delivered`）、`contract_no`、`signed_on`、`delivered_on`、`stage_since`；现有的站全部是 `delivered`。库函数 `approve_project_lead`、`sign_project`、`mark_project_delivered`。
- `POST /api/admin/applications/{id}/approve`：由新开关 `PROJECT_STAGE_FLOW` 决定（缺省 0）。关：同上线前（必须带 `license_starts_on` / `license_ends_on`，通过时建 paid 许可、写 `license.create`，站为已交付）。开：改走 `approve_project_lead`，项目阶段 = 跟进（`lead`），不建许可，请求体的许可日期传了也忽略；`project.approve` 的 detail 不带许可日期，带 `from_stage: null`、`to_stage: "lead"`。
- `GET /api/admin/me`：`features` 多一项 `project_stage_flow`（上面的开关），前端据此决定审核抽屉要不要许可日期。
- 新接口 `POST /api/admin/projects/{id}/sign`「标记已签合同」（只给平台管理员）：请求体 `{contract_no, signed_on, license_starts_on, license_ends_on, confirm: 站码}`；跟进 → 已签合同，同一事务建一条 `paid` 许可。不在跟进阶段 409 `state_changed`；跟进阶段却已有 `paid` 许可行（手工补录 / 旧数据）409 `state_changed`，拒签、不叠加；confirm 不对 400 `confirm_required`；许可到期日早于起始日、合同编号为空 400。操作日志 `project.sign`（`from_stage` / `to_stage`、合同编号、签约日期、许可 id）和 `license.create`（客户可见，不含合同编号）。
- 新接口 `POST /api/admin/projects/{id}/deliver`「标记已交付」（只给平台管理员）：请求体 `{delivered_on, confirm: 站码}`；已签合同 → 已交付。不强拦：项目下没有网关在线也照样标记，响应 `warning_code = "no_gateway_online"`、`warning = "还没有网关在线"`。不在已签合同阶段 409 `state_changed`；交付日期早于签约日期 400。操作日志 `project.deliver`（`from_stage` / `to_stage`、交付日期、当时是否有网关在线）。两个新接口的响应是 `StageOut`（阶段字段 + 当前许可状态 / id + `gateway_online`）。
- `GET /api/admin/projects`、`/api/admin/projects/{id}`（没有响应模型，只加字段）：每个项目多 `stage`、`stage_name`、`stage_since`（进入当前阶段的时间，上线前的站为空）、`signed_on`、`delivered_on`、`lead_days`（只在跟进阶段有值）、`lead_overdue`（跟进超过 `PROJECT_LEAD_REMIND_DAYS`，缺省 90 天；只提醒、不自动处理）；`contract_no` 只给平台和本代理商（客户侧不出）。列表加筛选 `stage`（逗号分隔多值）和 facets 维度 `stage`；`view=brief` 每项带 `stage`（登记网关的项目下拉用 `stage=signed,delivered`）。
- 许可状态加 `not_activated`（未开通）：只在项目处于跟进阶段且没有任何许可行时出现；已签合同 / 已交付（含上线前的站）没有许可行仍是 `suspended`。不算停服（`blocked = false`，AI / 日报接口不 402，AI 巡检不跳过）。影响 `/api/stations` 每站的 `license.state`、`/api/admin/projects` 的 `license.state` 和 `license_state` 筛选 / facets、`/api/admin/licenses` 的 `state` 筛选 / facets、运营概览每日快照。上线前已有的站都有许可，现有数据不变。
- 拦截（新开关 `PROJECT_STAGE_ENFORCE`，缺省 0 = 不拦）：开关开时，跟进阶段的项目上 登记网关、生成开通包、启用网关、切换配置来源、加 / 改 / 删总线、配入设备、移回设备（同配入）、改设备配置、原位更换、提交配置版本、下发、回滚 → 409，新错误码 `project_lead`「项目还在跟进阶段，签合同后才能配置网关和设备」。读接口、停用网关、移出、报废不拦。检查在权限 / 可见范围之后（看不到的照旧 403 / 404）。
- `POST /api/admin/projects/{id}/license/renew`、`/license/end-date`：项目在跟进阶段时一律 409 `state_changed`「项目还在跟进阶段，请先标记已签合同」（不看开关；许可只能经「标记已签合同」建）。上线前的站都是已交付，不受影响。
- 新错误码 `project_lead`（409）。新操作日志动作 `project.sign`「标记已签合同」、`project.deliver`「标记已交付」（不在客户可见类里）。无破坏性变更（审核通过不再要求许可日期属于放宽）。

## 2026-12-09 · P1-05：型号的 3D 图元模板改下拉，保存时校验

- 新接口 `GET /api/admin/models/twin-templates`（分组「型号库」；权限按最小权限给型号库写：能力 `models` 写，只有平台管理员可看，代理商管理员和客户侧 403——只有新建 / 编辑型号的弹窗用它）：返回 `{items: [{name, label, type}]}`，按 `config/twin/templates.yaml` 里的顺序，只给模板名、中文名和孪生类型（`part` = 只在 3D 里出现的部件），不带测点和 3D 参数。旧的 `GET /api/admin/model-library`（只给平台管理员）不变。
- `POST /api/admin/models`、`PATCH /api/admin/models/{id}`：`twin_template` 非空时必须是清单里的模板名，否则 400 `bad_request`（「3D 图元模板 … 不在模板清单里」）；空串按 `null`（不关联）存。PATCH 只校验本次真正改动的值：库里已有的清单外旧值，不传或原样传回都不报错，改别的字段照常保存。
- 管理平台新建 / 编辑型号的「3D 图元模板」由文本框改为下拉（中文名 + 模板名，可搜，含「不关联」）；编辑时清单外的旧值单列为「xxx（清单外，请改选）」。
- 无迁移；不是破坏性变更（此前能存任意字符串，现在新写入的值收紧到清单内，已有值不动）。上线前可用只读 SQL 查一下库里有没有清单外的旧值。

## 2026-12-09 · P1-04：报备省市必填，以所选为准

- 新接口 `GET /api/admin/applications/resolve-city?address=`（分组「项目报备」；平台管理员、代理商管理员可用，客户侧 403）：从地址解析所在市，返回 `{city_code}`，解析不出为 `null`。报备表单输完地址后用它把省市预先选上；规则与提交时判「不一致」的相同。只读，不记审计。
- `POST /api/admin/applications`：以提交的 `city_code` 入库（通过后建出的项目 `station.city_code` 也是它），不再用地址解析结果覆盖。`flags` 多两项：`address_city`（地址解析出的市码，解析不出为 `null`）、`city_mismatch`（解析得出且与所选不同 = `true`）。`cross_region` 在不一致时两个市都判，任一个不在代理商负责的市里即为 `true`。`city_source` 含义不变：所选与地址解析一致为 `address`，否则 `manual`。审计 `project.submit` 的 detail 多记 `address_city`、`city_mismatch`。报备单列表 / 详情原样返回这两项（代理商也看得到）。旧报备单没有这两项，不回填。
- 无迁移（标记放在已有的 `project_application.flags` jsonb 里）。

### 破坏性变更

- `POST /api/admin/applications` 的 `city_code` 由选填改为必填：不带或为 `null` → 422 `validation_failed`（`loc = ["body", "city_code"]`）；带了但不在省市字典里（省级码、区县码、重庆县 5002xx、不存在的码、空串、超过 6 位的串）→ 400（`city_code` 不再有 `maxLength`，长度也由字典校验管），detail 以 `city_code:` 开头。此前地址解析得出市时可以不带，且带了也以地址为准。调用方只有管理平台前端，已同一 PR 改好。同意人：规划条目 23（省市必填）与第七章问题 21（已定建议 A：以所选为准，标记不一致，跨区两个市都算）。

## 2026-12-09 · 全站总功率（多块电表求和）按小时 / 按天改严格口径

- `GET /api/history` 等走 `history_series` 的历史曲线（字段、`openapi.json` 不变）：没有总进线表的站，全站总功率只统计所有电表同时有数的时段。出图格小于 1 小时（自动选格时即窗口 ≤ 10 天）照旧按 1 分钟判；出图格 1 小时 / 1 天（自动选格时窗口 > 10 天；也可以显式要 1 小时格）或区间早于 1 分钟数据保留期时按小时判（以前查 `telemetry_1h` / `telemetry_1d`，一格里每块表有一个样本就相加）：每块表这一小时的有效样本数达到「满小时样本数」（这块表前后 3 小时内最多的那小时，查询区间外的也算）的 90% 才算完整（所以一块表连续多个小时都少报时，因为邻近没有更满的小时可比，仍会算完整；还没结束的小时不判），小时值 / 天值 = 所有表都完整的小时的均值。
- 有效秒数（用于 `stats.kwh` 区间电量）随之改为「完整小时数 × 3600」（按分钟判的照旧是「所有表都有数的分钟数 × 60」）。以前能拼出「完整」值、现在不完整的格子会变成空格（线上测量：演示站近 7 天没有新空格）。还没结束的小时（含整点后 10 分钟内刚结束的那小时，给晚到的数据留时间）不输出，`gaps` 的结尾缺数也只算到它之前（没结束的小时不算缺数）。单块电表、有总进线表的站不受影响。

## 2026-12-09 · 站点实时总览的网关带名称；AI 巡检告警对象写网关名称、时长写成人话

- 站点实时总览（`GET /api/realtime`，AI 取数工具 `get_site_overview` 也读它；字段、`openapi.json` 不变）`gateways[]` 每台多一个 `name`（网关登记的名称，没填为空串）。只加字段，不影响旧调用方。
- AI 巡检 / 日报（`agent_insight` 的 summary / findings 文字）：网关告警的对象写「网关 名称（编号）」；文字里引用的持续时长写成「约 6 天 9 小时」（不再是「551820 s」）；「网关来源 IP 变化」按一次性事件交给模型，不给持续时长。

## 2026-12-08 · P1-02：日报时间线的告警行带起止时间和对象

- `GET /api/sites/{site}/ai/daily`（没有响应模型，`openapi.json` 不变；只加字段，不删不改）：`report.timeline[]` 里 `kind = "alarm"` 的行，
  新生成的日报多五项——`start_at`、`end_at`（带日期和时区的完整时刻；还没恢复的 `end_at` 为 `null`）、`active`、
  `objects`（对象键：设备位号，同一台设备不同测点的告警都是这台设备的位号；网关离线是「网关/编号」，网关的其他告警是「网关/编号/规则名」；站级告警是「全站/规则名」；对象不明时为空数组）、`gateway`（所属网关，不明为 `null`）。同一分钟里的几行按真实开始时刻排；同一分钟、同一类告警只有同一个对象的才并成一行（不同设备各占一行）。
  前端按这几项决定哪些告警合成一件。此前生成的日报没有这几项，原样返回，前端按旧办法显示。
- 巡检 / 日报的 `findings[].evidence[]` 可能出现逐条告警的持续时长（`path` 形如 `items[规则|对象|开始时刻].duration_s`，
  `label` 是「告警持续 · 开始时刻 告警标题」）；此前只有按规则汇总的 `by_rule.<规则>.…`。

## 2026-12-08 · P1-03：日报 / 巡检文字里用项目名

- `GET /api/sites/{site}/ai/latest`、`/ai/patrols`、`/ai/daily`（字段不变，没有响应模型，只改说明和文字内容）：巡检 / 日报里给人看的文字——`summary`、`error`、`markdown`（含标题行）、`findings[].title` / `cause` / `suggestion`、`timeline[].event`、`basis[].label` / `range` / `error` / `note`——出现本站站码时，返回前换成项目名（`station.name`）。旧记录是按站码写的，只在读的时候换，库里不改；项目名为空时不换。
- 不换的：`site` 字段（仍是站码）、`findings[].key`、`evidence`、`kpis`、`alarm_review` 等结构化字段（后三样由代码拼，本来就没有站码）；文字里给机器读的写法——链接 / 路径 / 参数值（`/sites/st-…`、`site="st-…"`、`site = st-…`、`--site st-…`）、被 ASCII 引号或反引号包住的站码（`"st-…"`、`'st-…'`）——宁可漏换，不多换；别的站的站码。
- 新生成的巡检 / 日报在生成时就用项目名（任务说明写「站点名称：「项目名」」，Markdown 标题用项目名）。没有开关，部署即生效；无迁移，无破坏性变更。

## 2026-12-08 · P1-01 前置：设备「移回项目」接口

- 新接口 `POST /api/admin/config-devices/{device_id}/restore`（分组「设备与网关」；权限、可见范围、开关和「移出项目」完全相同：能力 `devices` 写，平台管理员全部项目、代理商管理员本代理商名下项目，客户侧 403，看不到的设备 404，`PROJECT_DEVICE_CONFIG` 关时 404）：把已移出（`status = retired`）的设备移回项目。请求体 `{bus?, conn?, asset_id?, reason?}`（不接受其它字段）：`bus` 接网关的设备必填（移出时总线已清空），没接网关的不能填；`conn` 不填用移出前留着的地址；`asset_id` 只在原硬件已不可用时用来换一台同型号的；`reason` ≤ 200 字。不要 `confirm`。
- 响应是设备对象（同配入 / 移出）加三个字段：`config_pending`（移回后还要不要「提交版本」并下发：`true` = 要，网关才会采这台设备；`false` = 草稿和最新已提交的版本相同（移出后没再提交过新版本），不用；没接网关为 `null`。网关从没提交过版本、草稿拼不出配置包、或移回已成功但读草稿出错时都是 `true`，最后一种 `draft` / `latest` 为 `null`）、`draft`、`latest`（同「网关配置草稿」接口里的两项）。接口本身只改草稿，不提交版本、不下发。
- 错误：在用的设备 409 `state_changed`；YAML 管理的设备 / 网关 409 `yaml_managed`；没给总线、总线不存在、点表协议和总线不匹配、地址缺失或被别的在用设备占用（detail 写明被谁占）、钉的点表版本还是草稿 → 422 `config_invalid`；原硬件已不可用（被收回、报修、报废、装到别处、项目换了代理商）、换上的硬件不是「已分配」给本项目代理商或型号不同、原硬件还能用却带了 `asset_id`（带的是原台账 id 也一样）、客户自有设备带了 `asset_id`（不管带的是哪一台，包括原台账 id）→ 409 `asset_unavailable`；代理商带别家名下的 `asset_id` → 404。原硬件不可用时，detail 对平台管理员写明它的现状；调用方是代理商、原硬件已不在它名下时只说「已不在本代理商名下」，不带状态和归属。换上的硬件在台账里还绑着别的设备（只可能是手工改过库）→ 409 `already_exists`。
- 台账：原硬件仍是「已分配」→ 装回，设备库履历 `install`（`detail.restore = true`）；客户自有设备（移出即报废，终态）→ 新建一条客户台账记录（SN = 新的资产编码，原 SN 留在报废那条上），履历 `register`（`detail.restore = true`、`restored_from` = 原台账 id）。
- 告警：移出时关掉的告警不重开、不补报；移回后下一轮评估按现状重新判（设备没在上数会新开一条「测点无数据」）。
- 新错误码 `meter_conflict`（409）：移回电表时，被测设备已有另一块在用电表，或本站已有在用的总进线表。
- 审计：新动作 `device_config.restore`（带 `station_id`；detail = `{code, bus, conn, asset_id, asset_source, restored_from, reason}`，`asset_source` = `original` 原硬件装回 / `replaced` 换了一台 / `customer_new` 客户设备新建台账）；`device_config.remove` 的 detail 多记 `bus`（移出前挂的总线，移回时可参考）。
- 项目设备配置这一组写接口（配入、改配置、移出、移回、原位更换、总线、提交版本）：数据库判死锁时，被回滚的那个请求由 500 改为 409 `conflict`「请重试」（没有生效，重试即可）。配入和移回 / 原位更换拿台账行、网关行的先后相反，两个人同时操作同一台硬件和同一个网关时可能碰到。
- 已知限制：移出后本站又配入了一台有同名测点的设备（比如换了新模块）时，旧设备移回后，站级按测点名取数的地方（告警 / 诊断的站级量）会指回设备 id 更小的那台，也就是旧的。接口不拦、响应里也没有提示字段（误移出再移回时指回原来那台正是想要的），由 P1-01 界面的确认框提示。
- `asset_unavailable` 的说明补上「随设备移回」。无迁移，无破坏性变更。

## 2026-12-08 · 被场景配置引用的设备不许移出

- `POST /api/admin/config-devices/{device_id}/remove` 新增拒绝条件：设备（或它的测点）被本站场景配置（`config/scenes/{站码}.yaml`）引用——公式角色（`refs`）、趋势图曲线（`trends[].series`）、场景告警对象（`alarms[].subject`）——时 409，新错误码 `scene_referenced`，detail 列出是哪几处。拒绝时什么都不改（设备仍在用、告警不关、台账不解绑、不写操作日志）。
- 只在场景站检查：`station.module`（库里有值用库）或 `config/stations.yaml` 任一边不是缺省的 `aircomp`。没有场景配置的站（空压站）不受影响；现有的场景站 `st-chiller-01` 设备全部由 YAML 管理，本来就不能移出，所以线上现有数据的行为不变。
- `DELETE /api/admin/gateways/{id}/buses/{code}` 只改说明：还有设备行引用这条总线才 409；经「移出项目」移出的设备移出时已摘下总线，挡不住删总线（行为一直如此）。无迁移，无破坏性变更。

## 2026-12-08 · 近期曲线的全站总功率口径

- `GET /api/series`、`GET /api/points/{point_id}/series` 的站级虚拟点 `site:p_total`（字段不变，快照不变，只改口径）：有在用的、带 `p_total` 测点的总进线表时只取总表，不再把总表和分表相加，取哪几块表和 `GET /api/history` 一致（多块表的样本时间不完全相同时，两个接口对齐时间的方式仍不同）。没有总表的站结果不变。

## 2026-12-08 · P1-06b（二）：看板各处排除已移出设备

- `GET /api/history/points`（只改说明，没有响应模型）：已移出项目的设备仍然列出，组上新增 `retired`（布尔），排在最后；「全站总功率」只算在用的电表，总进线表被移出、改按分表合计时，这个点新增 `caveat`（一句口径说明「总表已移出，按分表合计」，页面直接显示），`note` 同时改成带这句话；总表被移出后只要还有在用的分表（哪怕只剩一块）就给出这个点，本来就没有总表、只有一块电表的站照旧不出。没有已移出设备的站响应不变（只多 `retired: false`）。
- `GET /api/realtime` 的 `process` 新增 `total_note`（同一句说明，没有时为 `null`）；它和 `total_partial`（缺表）互不排斥，可以同时有，页面两句都显示。`GET /api/history` 里已移出设备的 `device_name` 带「（已移出）」后缀。
- `GET /api/alarms/{alarm_id}`（字段不变）：详情曲线用的测点 `points` 在同一台机器挂过多块电表、或同一台设备被多块模块测量时，优先取在用设备上的；只剩已移出的设备时仍取它。
- 其余看板接口（站点列表、总览、孪生、设备台账、网关状态）字段不变，只是不再包含 / 不再计入已移出的设备。无破坏性变更，无迁移。

## 2026-11-28 · 二期第 18 段 PR-G：告警中心人员显示与指派校验

- 客户侧看平台账号（口径同操作日志）：看的人对告警所在项目是客户侧（不是平台，也不是该项目所属代理商的管理员，按项目判）时，告警中心接口里平台账号的登录名和显示名一律换成「刻度云平台运维」，账号 id 给 `null`。涉及 `GET /api/admin/alarms`、`GET /api/admin/alarms/{id}`、指派 / 关闭接口返回的告警行（`acked_by`、`closed_by`、`assignee`）、详情时间线 `events`（`actor_id`、`actor_login`，`assigned` 的 `detail.from` / `detail.to`）、维护窗口（列表、详情里的 `windows`、新建 / 提前结束的返回）的 `created_by_login`、`ended_by_login`。平台账号 = 持有平台管理员授权（含已撤销的），或平台侧账号且不是代理商管理员；只有登录名、对不上账号的历史记录也按平台账号处理。代理商的人照常显示；平台和代理商自己看不遮。看板 `/api/alarms` 不变。
- `UserRef.id` 改为可空（见上）。告警行新增 `assignee_lost`：有负责人、告警未关闭，而负责人已停用或在该项目上不再有运维员及以上角色（撤销、过期、所属代理商停用）时为 true；负责人不会被自动清掉。
- 时间线 `assigned` 事件的 `detail` 多带 `from_user`、`to_user`（`{id, login, display_name}`，读时解析，没有为 `null`；客户侧看平台账号时按上面的规则换）。库里的事件不变。
- `AlarmItem.suppressed` 和新建维护窗口接口的说明由「不通知、不计入统计」改为「不计入统计，也不进未处理数」（只改说明）。无迁移。

### 破坏性变更

- `POST /api/admin/alarms/{id}/assign`：负责人只接受调用者自己在这条告警上的候选人（同 `GET /api/admin/alarms/{id}/assignees` 的列表），否则 422 `invalid_assignee`。之前接受任何启用中、在该项目上有运维员及以上角色的账号：客户侧（租户管理员、管理员、运维员）不能再指派给平台管理员和代理商管理员，任何人都不能再指派给只读账号（demo-admin）。取消指派（`null`）不变。生产上还没有任何指派，接口没有别的调用方。同意人：按 s18-design §2.2 / §7 默认项（客户侧不能指派给代理商的人），主会话转达强哥未提异议前先按默认。

## 2026-11-28 · 二期第 17 段 PR-F：指派候选人接口

- 新接口 `GET /api/admin/alarms/{id}/assignees`（分组「告警管理」，能力 `alarms` **写**：平台 / 代理商 / 租户管理员、管理员、运维员；巡查员、AI 巡检账号、只读账号 403）：返回 `{items: [{id, login, display_name, role}]}`，即这条告警可以指派给谁：启用中、在告警所在项目上有运维员及以上角色的账号，`role` = 该账号在这个项目上的最高角色；不含只读账号（demo-admin）；按角色从高到低、再按登录名排序，不分页。范围判断同详情（看不到该项目 403；不存在的告警平台管理员 404、其他人 403）。
- 客户侧调用者（对该项目不是平台、也不是它所属代理商的管理员）只看到租户管理员、管理员、运维员，不列平台管理员和代理商管理员。
- 列表是 `POST /api/admin/alarms/{id}/assign` 所接受集合的子集；指派接口本身的校验不变。已关闭的告警照样返回列表，但指派接口对它回 409 `alarm_closed`。无迁移，无不兼容变更。

## 2026-11-28 · 二期第 17 段 PR-E：告警计数接口与时间线取最新 500 条

- 新接口 `GET /api/admin/alarm-counts`（分组「告警管理」，能力 `alarms` 读，六个角色和 AI 巡检账号都可读；无参数）：返回 `{open, active, unacked, critical, mine}`，只数本人告警中心可见范围内的项目（平台管理员不过滤）。`open` = 未关闭且不是维护窗口内触发的，等于列表 `closed=0&suppressed=0` 的 `total`；其余四个是 `open` 的子集，分别等于再加 `cond=active` / `acked=0` / `severity=critical` / `assignee_id=me`。不封顶。管理平台顶栏显示 `open`。
- `GET /api/admin/alarms/{id}` 的 `events` 改为取**最新**的 500 条（仍按时间正序返回；原来是最早的 500 条，超出后丢的是最新的），新增字段 `events_truncated`（true = 超过 500 条，更早的没有返回）。不到 500 条的告警内容不变。无迁移，无不兼容变更。

## 2026-11-27 · 二期第 16 段 PR-B：告警处置与维护窗口接口

- 新分组「告警管理」（管理平台大组），9 个接口：`GET /api/admin/alarms`（跨项目告警列表，游标分页；筛选 station_id / agent_id / tenant_id / severity / cond / acked / closed / rule / device_id / assignee_id（含 `me`）/ suppressed / since / until / q，排序同看板；代理商的 `agent_id` 只能是自己管辖的，否则 400 `invalid_filter`）、`GET /api/admin/alarms/{id}`（全部字段 + 时间线 `events` + 覆盖它的生效窗口 `windows` + `prev` / `next`）、`POST /api/admin/alarms/{id}/ack`（响应同看板确认）、`POST .../assign`、`POST .../notes`（201）、`POST .../close`、`GET /api/admin/maintenance-windows`（页码分页，`state=active|upcoming|ended`）、`POST /api/admin/maintenance-windows`（201；带 `alarm_id` = 从告警快捷屏蔽，告警无设备时建整个项目的窗口）、`POST /api/admin/maintenance-windows/{id}/end`（同事务只解除本项目的屏蔽）。备注和窗口都没有修改、删除接口。
- 能力表新增 `alarms`、`maintenance` 两格（平台 / 代理商 / 租户管理员 / 管理员 / 运维员写，巡查员读）；`GET /api/admin/me` 的 `caps` 多这两个键。AI 巡检账号（巡查员）和只读账号写一律 403。
- 新错误码：`alarm_active`（409，触发中不能关闭）、`alarm_closed`（409）、`window_ended`（409）、`invalid_assignee`（422）、`window_too_long`（422，`detail[0].max_s` = 本人在该项目上的上限秒数：平台 30 天，代理商 / 租户管理员、管理员 7 天，运维员 24 小时）。
- 审计新动作 `alarm.assign` / `alarm.note` / `alarm.close` / `maintenance.create` / `maintenance.end`；操作日志客户可见类由 `alarm.ack` 扩到上面 4 个告警动作和 2 个维护窗口动作（逐个列名，新动作默认不可见），类别筛选新增 `maintenance`。
- 看板 `/api/alarms`、`/api/alarms/{id}`、两个确认接口的请求和响应不变（确认 SQL 收进 `alarm_lifecycle.ack()` 三处共用，逐字相同）。无迁移，无不兼容变更。

## 2026-11-17 · 四个小修（fix/small-four）

- `POST /api/admin/gateways`（登记网关）请求体新增可选字段 `config_source`（`db` / `yaml`，缺省 `yaml`，与原行为一致）；选 `db` 但服务端 `CONFIG_PUSH=0` 时 409 `not_enabled`。审计 `gateway.register` 的 detail 带 `config_source`。
- `GET /api/admin/gateways`（网关列表）响应新增 `config_push`（服务端是否开启配置下发），登记表单据此决定能否选「平台管理（db）」。
- 平台配入的设备：测点 `expected_interval_s` 按点表 poll 的实际周期写（不小于网关 `poll_interval_s`），不再一律 1 s；`device.model` 按型号写入，台账列表「型号」在文字为空时按 `model_id` 取型号编号（迁移 `99z`）。无不兼容变更。

## 2026-11-17 · 网关交付加固（PR #44）

- 网关对象新增只读字段 `first_seen_at`（首次上线时间）、`first_seen_ip`（首次来源 IP）、`last_ip`（最近来源 IP）、`last_ip_at`（最近 IP 时间）；从没连过平台的网关为 `null`。来源 IP 由 configd 解析 mosquitto 连接日志写入（迁移 `99y`，函数 `record_gateway_ip`）。
- 新平台告警：`gateway_new_ip`（网关从新的来源 IP 连上，每网关每天最多 1 条）、`gateway_hw_serial_dup`（两台网关上报同一个 `hw_serial`，对方离线或复查后不再撞号自动恢复）。诊断任务不处理平台规则告警。
- 开通包 `config.yaml` 可选 `ntp_servers`（1–8 个主机名 / IP）；不写时网关用缺省 NTP（阿里云 / 腾讯）；cloud 模式重装时包里没写则保留本机原值。无不兼容变更。

## 2026-11-17 · 第 13 段联调修复

- 新接口 `POST /api/admin/gateways/{id}/config-source`（只给平台管理员；`confirm_id` = 网关编号；`config_source` = `db` 平台管理 / `yaml` 切回本机）：`CONFIG_PUSH=0` 时 409 `not_enabled`，已是该来源 409 `state_changed`；审计 `gateway.config_source`。迁移 `99x-gateway-config-source.sql`（api 可改 `gateway.config_source`，已挂 compose）。
- 开通包：服务端配了平台公钥（`CONFIGD_PUBLIC_KEY_FILE` 或 `CONFIGD_PUBLIC_KEY`，只读公钥）时 zip 多一个 `platform-pubkey`（`kid=… public=…`），install.sh 自动安装；没配时照样生成，README 注明要另外拷贝。`config_source = db` 的网关 `config.yaml` 写 `config_source: cloud`，不再带 `driver` / `site_config`。
- 网关 `load_public_key` 兼容 configd genkey / pubkey 的输出 `kid=… public=…`（校验 kid），纯 base64 / PEM 照旧。
- mosquitto：`MQTT_DB_AUTH=1` 冷启动时生成卷和存档都不合格 → 拒绝启动并在日志写明原因（原来回落整份静态 acl）。
- 管理台：网关写操作（下发 / 回滚 / 开通包 / 启停 / 登记）按 `gateways` 写能力显示。错误码说明更新：`not_enabled`、`yaml_managed`。无不兼容变更。

## 2026-11-17 · 第 13 段前置修复

- 配置包结构校验抽成纯函数模块 `newco.cfgcheck`（不依赖 paho / pymodbus / drivers），网关 `gwconfig` 与云端共用一套规则。
- 云端预检：提交版本（`POST /api/admin/gateways/{id}/configs`，拼包时）和下发 / 回滚（`POST .../config-push`、`POST .../config-rollback`）先过网关同一套结构校验，不通过返回 422 `config_invalid`，`detail` 是问题清单（前缀「网关校验：」）。下发 / 回滚接口文档新增 422 响应。
- configd 发布前、重发前复查网关 caps：没有 `config.v1` → 任务 failed（reason 以 `gateway_caps_missing` 开头）。回执 `rolled_back` 把 applied 改 failed 只限该网关最新一条 applied，并开平台告警 `config_push_failed`。
- 网关端：未确认回执先补发、写盘失败直接 rejected、观察窗采集全停（`STALL_S` = 180 s）回滚、试读总时长上限（`TRIAL_TOTAL_S` = 300 s）。无不兼容变更。

## 2026-11-17 · 二期第 8 段：项目设备配置前端（含第 7 段遗留）

- 新接口 `GET /api/admin/gateways/{id}/configs/{seq}`：版本详情（配置包全文 `content`），前端拿两版做差异；客户侧 403，开关关时 404。
- 保留字段改为写接口当场 422（`config_invalid`）：总线 params 不能含 `id` / `driver`（加总线、改总线），设备 params 不能含 `id` / `bus` / `template` / `byte_order` / `driver`（配入、改配置）；点表协议与总线驱动不兼容（配入、改配置换总线、更换换型号）同样当场 422。原先只在拼包 / 提交版本时报。无不兼容变更。

## 2026-11-17 · 二期第 7 段：项目设备配置后端

- 迁移 `99u-project-device-config.sql`（可重复执行、整文件事务、`lock_timeout`、已挂 compose）：新表 `gateway_bus`（总线）、`gateway_config`（配置版本，`UNIQUE (gateway_id, seq)`，触发器禁止改删）；`device` 加 `bus_id` / `conn` / `params` / `overrides` / `profile_id` / `status`（active / retired）；`gateway` 加 `site_params`、`desired_config_id` 外键；`station` 加 `module` / `simulated`。
- 新命令 `python -m newco.siteconf import-site [--publish-missing]`（站点 YAML 的 buses / devices 入库，幂等；设备仍 `managed_by = yaml`、网关仍 `config_source = yaml`）和 `check-site`（库拼包 vs `load_site()` 等价性，差异为零退出 0）。`pointmap.load_site()` 拆出 `site_from_docs()`，行为不变。
- 新接口（分组「设备与网关」，能力 `devices`：平台 / 代理商管理员改为 rw，客户侧仍只读且这组接口 403）：`GET /api/admin/gateways/{id}/device-config`、`POST|PATCH|DELETE /api/admin/gateways/{id}/buses[/{code}]`、`GET|POST /api/admin/projects/{id}/config-devices`（列表页码分页）、`PATCH /api/admin/config-devices/{id}`、`POST /{id}/remove`（confirm = 位号）、`POST /{id}/replace`、`GET|POST /api/admin/gateways/{id}/configs`（版本列表页码分页 / 提交版本）。整组由 `PROJECT_DEVICE_CONFIG=1` 打开，缺省关（404）。审计 `device_config.*`。
- 新错误码：`yaml_managed`（409）、`asset_unavailable`（409）、`config_invalid`（422）、`override_not_allowed`（422）。无不兼容变更。

## 2026-11-17 · 二期第 6 段：网关登记、库生成 broker 账号

- 迁移 `99r-gateway-config.sql`（可重复执行、整文件事务、已挂 compose）：`gateway` 加 `status`（pending / active / disabled；现有 4 个有静态账号的网关 = active，`gw-sim-03` = pending）、`config_source`（缺省 yaml）、`desired_config_id`、`caps`；新表 `gateway_credential`（只存 mosquitto `$7$` 哈希，只能吊销一次、不能删）。
- 新接口（分组「设备与网关」，能力 `gateways`，平台管理员改为 rw，其他角色仍只读）：`GET /api/admin/gateways/{id}`（详情；平台 / 代理商另带最近 10 条凭据记录，不含哈希）、`POST /api/admin/gateways`（登记：绑定 edge_gateway 类别、在库或已分配的资产，生成 `gw-<6 位>`）、`POST /{id}/credentials`（生成 / 重置账号，直接返回开通包 zip，明文只此一次，`Cache-Control: no-store`）、`POST /{id}/disable`、`POST /{id}/enable`。写接口只给平台管理员、要 `confirm_id` = 网关编号，审计 `gateway.register` / `gateway.credential.issue` / `.reset` / `gateway.disable` / `gateway.enable`（不含密码）。
- 新错误码：`not_enabled`（409，`MQTT_DB_AUTH=0`）、`not_configured`（409，缺 `MQTT_PUBLIC_URL`）。
- 新环境变量（缺省关）：`MQTT_DB_AUTH`（api 写共享卷 `mqttauth`，mosquitto 每 5 秒合并 + SIGHUP）、`MQTT_PUBLIC_URL`。无不兼容变更。
- `tests/test_openapi.py`：非 JSON 响应按第一个媒体类型检查说明和示例。

## 2026-11-17 · 列表分页 P7：站房类型字典

- 新表 `station_type`（迁移 `99s-station-type.sql`，可重复执行）：种子为原写死的 `air_compressor` 空压站 / `chiller` 冷站 / `other` 其他。`station.station_type`、`project_application.station_type` 加外键（`ON UPDATE / DELETE RESTRICT`），取代报备单上写死的 CHECK；迁移遇到字典以外的值会中止并列出。
- 新接口（分组「型号库」，能力沿用 `models`）：`GET /api/admin/station-types`（字典，不分页，`{items}`；平台管理员看全部并带 `project_count` / `locked`，代理商管理员只看启用的、不带这两个字段，客户侧 403）、`POST /api/admin/station-types`、`PATCH /api/admin/station-types/{code}`（被项目或报备单引用后改编码 → 409 `conflict`）、`POST /{code}/enable`、`POST /{code}/disable`（最后一个启用的 → 409 `last_active`）。写接口只给平台管理员，记审计 `station_type.create` / `update` / `enable` / `disable`，操作日志类别加「站房类型」。不提供删除。
- `POST /api/admin/applications`：`station_type` 改读字典，不在字典里 → 400 `bad_request`，已停用 → 409 `station_type_disabled`（新错误码）。
- `GET /api/admin/projects`：`station_type` 筛选值改按字典校验（停用的仍可筛，未知值仍是 400 `invalid_filter`）；带 `facets=station_type` 时另给 `facet_labels.station_type`（`{code: {name, status, sort}}`，客户侧不能调字典接口，靠它显示筛选项名称和「已停用」）。项目、报备单的 `station_type_name` 改为联表字典。
- 新错误码：`station_type_disabled`（409）、`last_active`（409）。
- 前端调用方（已同步）：型号库新增「站房类型」页签；报备抽屉的类型单选、项目筛选和列表的类型名改读字典 / `facet_labels`。无不兼容变更。

## 2026-11-17 · 列表分页 P6：项目、许可、网关、设备台账页码分页

- `GET /api/admin/projects` 改为页码分页：`q`（项目名、站码、客户名、地址）、`status`（pending / online / offline）、`license_state`（active / expiring / grace / suspended / archive_due；内部许可算 active）、`agent_id`、`station_type` 均可逗号多值；`view=brief`（id、code、name，内部口径另带 agent_id）；`sort`（`default` 配置里的站序再按 id / `name` / `created_at` / `license_end`，可带 `-`）；`facets=status,license_state,station_type`。状态和许可状态改为 SQL 计算列（与 `license.state` 逐状态比对见 `tests/test_list_p6_db.py`）。响应 `{items, page, page_size, total, facets?}`。
- `GET /api/admin/licenses` 改为页码分页：`state` 多值、`q`、`sort`（`default` / `ends_on` / `-ends_on`）、`facets=state`。响应 `{items, page, page_size, total, facets?, enforced, today}`。
- `GET /api/admin/gateways` 改为页码分页：`station_id`（单值）、`status` 多值、`q`（网关编号、名称、项目名、站码）、`sort`（`default` 离线 → 接入中 → 在线再按站序 / `last_seen_at`，可带 `-`）。`counts` 只受可见范围和 `station_id` 影响，与 `status` / `q` 无关（同改造前），`stale_s` 保留。
- `GET /api/admin/devices` 改为页码分页：`q`（名称、编码、型号、网关）、`station_id` / `kind` / `gateway_id` 多值、`sort`（`default` 站序 + 设备编码 / `name` / `last_seen_at`，可带 `-`；按 `last_seen_at` 排序时要给所有设备算最近数据时间）、`facets=kind,station_id`（`station_id` 维度的键是站 id 字符串）。
- `GET /api/stations` 新增 `q`（站名、站码包含匹配）和 `view=brief`（返回 `{items: [{id, code, name, tenant}]}`，按站序）；不带时形状不变。
- **不兼容**：`projects` / `licenses` / `gateways` / `devices` 键名 → `items`，不带 `page_size` 时默认 20 条；未知 `status` / `license_state` / `kind` / `station_type` 返回 400 `invalid_filter`；`GET /api/admin/agents/{id}` 不再带 `stations`（项目页签改用 `/api/admin/projects?agent_id=`，`project_count` 保留）。暂无外部调用方。
- 前端调用方（已同步）：项目列表、网关状态、设备台账改为服务端分页（筛选 / 搜索 / 排序 / 页码进地址栏）；侧栏网关角标用 `page_size=1` 读 `counts.offline`、许可角标用 `state=expiring&page_size=1` 读 `total`；项目抽屉网关数读 `total`、设备数另取 `devices?station_id=&page_size=1` 的 `total`；代理商详情项目页签改用 `projects?agent_id=` 嵌入分页（每页 10）。设备台账旧链接 `?gateway=` / `?project=` 前端转成 `gateway_id` / `station_id`。代理商下拉（换代理商、报备、日志、设备库）改为远程搜索，不再按显示名本地过滤。

## 2026-11-17 · 列表分页 P5：代理商、报备单、账号页码分页

- `GET /api/admin/agents` 改为页码分页：`q`（名称、编码、联系人、电话）、`status`、`province`（省级码，多值）、`ids`（≤ 100）、`view=brief`、`sort`（`default` 直营在前再按创建时间倒序 / `name` / `created_at` / `project_count`，可带 `-`）、`facets=status,province`、`summary=1`（统计卡）。响应 `{items, page, page_size, total, facets?, summary?}`。
- `GET /api/admin/users` 改为按账号分页：`station_id`、`agent_id`（新增，grants 只带挂在该代理商上的）、`role`、`status`、`q`（登录名、姓名）、`sort`、`facets=role`（另给 `total_all`）。一个账号无论几条授权只占一行。
- `GET /api/admin/applications` 改为页码分页：`status` / `agent_id` 多值、`q`（项目名、客户名）、`sort`、`facets=status`、`summary=1`（待审核 / 跨区 / 疑似重复）。侧栏角标用 `status=pending&page_size=1` 读 `total`。
- `GET /api/admin/agents/{id}` 不再带 `users`（账号页签改用 `/api/admin/users?agent_id=`）；`stations` 暂留到 P6（项目列表分页后再改）。
- **不兼容**：三个接口的键名 `agents` / `users` / `applications` → `items`，不带 `page_size` 时默认 20 条；未知 `status` / `role` 返回 400 `invalid_filter`。前端（代理商、账号、报备审核、代理商 / 项目详情账号页签、5 处代理商下拉）已同步，暂无外部调用方。

## 2026-11-17 · 列表分页 P4：设备库与型号库页码分页

- `GET /api/admin/assets` 改为页码分页：`page` / `page_size`（默认 20，上限 100）、`sort`（`-created_at` 默认 / `asset_code` / `sn` / `warranty_until`，可带 `-`）、`facets=status,category`。响应 `{items, page, page_size, total, facets?}`，翻到超出末尾时 `items` 为空、`total` 仍是真实总数。`limit`（> 100 按 100）/ `offset` 保留为废弃别名。
- `GET /api/admin/models` 改为页码分页：`page` / `page_size`、`q`（型号、名称、品牌名）、`sort`（`default` 类别 → 品牌 → 型号 / `model_no` / `-id`）、`facets=category,brand,status`；`category` / `brand_id` / `status` 支持逗号分隔多值。响应 `{items, page, page_size, total, facets?}`。
- `GET /api/admin/models/categories`、`/brands` 是字典，不分页（`test_openapi` 的豁免清单登记）。
- 索引（`99t-list-indexes.sql`）：`device_asset (created_at DESC, id DESC)`。
- **不兼容**：`GET /api/admin/assets` 的键名 `assets` → `items`，不带 `page_size` 时默认 20 条；`GET /api/admin/models` 的键名 `models` → `items`，不再一次返回全部（默认 20 条，最多 100 条一页）；`status` 取值不对的错误码从 `bad_request` 变为 `invalid_filter`；`/api/admin/models/categories` 的 `categories`、`/brands` 的 `brands` 键名改为 `items`。前端（设备库、型号库、录入级联）已同步，暂无外部调用方。

## 2026-11-17 · 列表分页 P3：流水类游标分页

- `GET /api/admin/audit` 改为游标分页：新增 `cursor`、`anchor`、`with_total`、`sort`（`-at` 默认 / `at`）。响应 `{items, page_size, next_cursor}`，`with_total=1` 加 `total` / `total_capped`。`page_size` 默认 20，上限 100（超过按 100，不报错；> 200 仍是 422）。
- 兼容：`page`（deprecated）：`page > 1` 且不带 `cursor` / `anchor` / `with_total` 时走旧的 offset 分页，返回 `{items, total, page, page_size}`（`next_cursor` 为 null）；不带 `cursor` / `anchor` / `with_total` 的请求另返回精确 `total` 和 `page: 1`。
- 新增 `GET /api/admin/assets/{id}/events`：设备履历游标分页（`sort` = `-at` 默认 / `at`，`anchor`），不给 total。`GET /api/admin/assets/{id}` 的 `events` 从最近 200 条改为最近 20 条，新增 `events_next_cursor`（接着翻 /events）。
- `GET /api/sites/{site}/ai/patrols`：带 `cursor` / `anchor` / `since` / `until` / `sort`（`-created_at` 默认 / `created_at`）/ `page_size` / `with_total` 任一参数时走游标分页，响应 `{site, items, page_size, next_cursor}`；同时带 `date` 时等于当天起止。只带 `date` 或不带参数时形状 `{site, date, count, items}` 不变。
- 新增 `GET /api/sites/{site}/ai/reports`：日报目录游标分页（`sort` = `-date` 默认 / `date`，`anchor`），每行 `{id, date, status, findings, attention}`。`/ai/daily` 的 `index` 保留到前端切换后再删。
- 索引（`99t-list-indexes.sql`）：`audit_log (at DESC, id DESC)`、`(station_id, at DESC, id DESC)`、`(actor_id, at DESC, id DESC)`，删 `audit_log_at_idx`（99d 不再建）。
- **不兼容**：`GET /api/admin/audit` 不带 `page_size` 时默认从 50 条变为 20 条；`page_size` 上限 200 → 100（超过按 100）；`GET /api/admin/assets/{id}` 的 `events` 只带 20 条。

## 2026-11-17 · 列表分页 P2：告警游标分页

- `GET /api/alarms` 改为游标分页（列表分页规范 §3）：新增 `cursor`、`page_size`（默认 20，上限 100）、`with_total`、`anchor`、`sort`（`active` 默认 / `-started_at` / `started_at` / `-severity`）、`q`（标题、对象）。响应新增 `page_size`、`next_cursor`；`total` / `total_capped` 只在 `with_total=1` 时出现。
- 兼容：`limit`（deprecated）：不带 `cursor` / `anchor` 时按旧语义走 offset 分页、保留原条数（≤ 500，不返回 `next_cursor`）；与 `cursor` 同用时作为 `page_size` 别名（超过 100 按 100）；`offset` 继续可用（deprecated，不返回 `next_cursor`）；`since` / `until` 纯数字仍按毫秒，另接受 ISO 8601 / `YYYY-MM-DD`；没带 `cursor` 也没带 `with_total` 的旧式请求照旧返回精确 `total`。
- **不兼容**：`severity` 里不认识的值不再悄悄丢掉，返回 400 `invalid_filter`；不带 `limit` 时默认每页从 200 条变为 20 条。

## 2026-11-16 · 二期第 11 段：配置下发服务 configd

- 迁移 `99w-config-push.sql`（可重复执行、整文件事务、`lock_timeout`、已挂 compose）：新表 `gateway_config_push`（下发任务，状态 queued / sent / waiting / received / applied / failed / timeout / superseded；一个配置版本最多一个任务；每网关最多一个进行中任务）、`gateway_config_state`（configd 从 status 保留消息解析的在线 / 运行版本 / 对账结果）、`configd_heartbeat`；SECURITY DEFINER 函数 `raise_config_push_alarm` / `clear_config_push_alarm`（configd 无 alarm 表权限）；新库账号 `newco_configd`（NOLOGIN，上线时再设密码）。
- 新服务 `newco.configd`（compose 服务 `configd`，`profiles: [configd]`，缺省不起）：Ed25519 签名信封 `{kid, payload, sig}` 发布到保留主题 `v1/{tenant}/{site}/{gw}/config`，订阅 `.../config/ack` 和 `.../status`；失败 / 超时清保留消息、期望版本指回上一个已生效版本；超时开平台告警 `config_push_failed`（诊断任务不会自动恢复它）。私钥只从文件读（`CONFIGD_SIGNING_KEY_FILE`）。新依赖 `cryptography`。
- ACL：网关段加 `topic read .../config`、`topic write .../config/ack`（库生成段和静态 `acl` 同步）；静态段新账号 `configd`（只写 `v1/+/+/+/config`、读 `config/ack` 和 `status`），`MQTT_CONFIGD_PASSWORD` 为空时不建账号。
- 新接口（分组「设备与网关」，能力 `gateways`：代理商管理员改为 rw，限本代理商项目，且网关须先由平台成功下发一次；登记 / 账号 / 停用仍只给平台）：`GET|POST /api/admin/gateways/{id}/config-push`、`POST /api/admin/gateways/{id}/config-rollback`（confirm = 网关编号）。由 `CONFIG_PUSH=1` 打开，缺省关（404）。审计 `config_push.create` / `config_push.rollback`。
- 新错误码：`first_push_by_platform`（403）、`gateway_caps_missing`（409）、`config_seq_stale`（409）、`configd_unavailable`（503）、`service_unavailable`（503 默认码）。无不兼容变更。

## 2026-11-16 · 看板轮询优化

- `GET /api/series` 新增可选参数 `since`（毫秒时间戳，只返回之后的样本），`points` 支持站级虚拟点 `site:p_total` / `site:p_tank` / `site:p_outlet`（与 `/api/points/{id}/series` 同口径：求和、全 GOOD 才给值、time_bucket；站内没有对应测点时返回空 data）。不带 `since`、只用 `device:key` 时响应不变。看板趋势图两条曲线改为一次批量请求。`since` 在两个接口上都加了范围校验（0 ≤ since ≤ 2100-01-01 毫秒），越界返回 422（以前负数照常、超大值 500）。无其他不兼容变更。

## 2026-11-16 · 二期第 9 段：ingest 准入控制

- 迁移 `99v-ingest-reject.sql`（可重复执行、整文件事务、`lock_timeout`、已挂 compose）：新表 `ingest_reject`，唯一键 (gateway_id, device_code, point_key, reason)，count 累加；ingest 加 `ingest_reject` 读写、`device_asset` 只读，api 只读。
- ingest 三层校验：网关（不变）/ 设备（存在且归本网关，不变；`REGISTRY_ENFORCE=1` 时还要求在设备库登记）/ 测点（开关开时 `config_source = db` 的网关点表外的 key 不建测点）。拒收按组合去重计数，提交后 best-effort 写，不影响入库和 ACK。新环境变量 `REGISTRY_ENFORCE`，缺省关（关时入库行为不变，只多记现有的丢弃）。
- 新接口 `GET /api/admin/gateways/{id}/rejects`（分组「设备与网关」，能力 `gateways`，范围同网关详情；游标分页，`-last_at` / `last_at`，支持 `anchor`；响应带 `enforce`）。无新错误码（沿用 `invalid_sort` / `invalid_cursor` / `invalid_anchor` / `not_found`）。
- 新平台告警规则 `unregistered_device`（`config/alarm-rules.yaml`，`window_s` 缺省 600）：窗口内有设备类拒收的设备告警，窗口外自动恢复。无不兼容变更。

## 未发布

- 2026-11-16 列表分页 P1：阅读指引加「分页约定」一节；错误码表新增 `invalid_sort`、`invalid_filter`、`invalid_cursor`、`invalid_anchor`（400）。只是文档与公共件（`newco/listing.py`），没有接口挂上，接口路径、参数、响应都不变。
- 2026-11-15 第 2 段：所有错误响应加顶层 `code`（`detail` 形状不变）；新增 `ErrorResponse` 模型和公共 401 / 403 / 422 响应（`components/responses`），422 不再引用 `HTTPValidationError`；阅读指引加「错误格式」和由 `newco/errors.py` 生成的错误码表。状态码不变；未捕获异常的 500 响应从纯文本变成同格式的 JSON。
- 2026-11-15 新增 `GET /api/admin/overview`（运营概览，管理平台首页）；新分组「运营概览」；能力表新增 `overview`（平台管理员、代理商管理员只读）。八项文档已写全，不入豁免清单。
- 新增 4 个接口（管理平台第 17 段）：`GET /api/admin/audit/export`、`GET/PUT /api/admin/settings`、`GET /api/admin/settings/public`；新分组「平台设置」。`GET /api/admin/audit` 新增 `category` / `result` / `actor` 筛选与 `action_name` 字段。八项文档未补，暂入豁免清单。

## 0.1.0

- 2026-11-15 第 1 段：首次导出快照。62 个接口加分组（tags）和 operationId（= 处理函数名）；接口行为无变化。
- 2026-11-15 第 1 段评审修正：登录、健康检查标 `security: []`；阅读指引补上退出登录例外。接口行为无变化。

### 破坏性变更

- 无
