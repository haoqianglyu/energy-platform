# web：刻度云（KEDU）看板（前端 v1）

Vue 3 + Vite + ECharts + vue-router（hash 路由）。设计稿：深色 = 方向 A，浅色 = 方向 B，右上角按钮切换（跟随系统 → 浅色 → 深色，选择存 `localStorage['newco.theme']`）。

```bash
cd web
npm install
npm run dev                                   # http://localhost:5173 ，无后端 → 模拟用户 + 内置模拟数据
VITE_API_TARGET=http://localhost:8000 npm run dev   # 把 /api 代理到后端
npm run build                                 # 产物在 web/dist/
```

- 生产部署：Caddy 的静态根要指向 `web/dist`（当前 compose 挂的是 `./web`，需要后端那边改成 `./web/dist`）。
- 第 1 周的链路验证页从 `web/index.html` 移到了 `web/public/verify.html`，构建后在 `/verify.html`。
- 只有「总览」页完成，其他页是占位。

## 手机端检查（CI：web-mobile）

规则：所有改动都要适配手机（390 / 430 宽和横屏不出现横向滚动）。CI 的 `web-mobile` 任务按 `tests/e2e/mobile-pages.mjs` 的清单，用开发模式的内置假数据逐页打开，查横向溢出、白屏和未捕获的 JS 报错；任何一页不过就红。

```bash
npm run test:mobile                                    # 自己起 dev server（假数据），跑完关掉；第一次先 npx playwright install chromium
SHOTS=/tmp/shots npm run test:mobile                   # 每页存一张截图（PR 里贴窄屏截图用）
ONLY=设备配置 npm run test:mobile                       # 只跑名字里带这几个字的页面
MOBILE_CONCURRENCY=1 npm run test:mobile               # 同时开几页（默认 4，CI 也是 4）；1 = 一页一页来，怀疑并发引起的问题时用
```

- 并发跑：每一页都在自己新开的浏览器上下文里（不共用 localStorage / 假数据状态），输出顺序和清单不同，每行都带「视口 页面名」；有失败时最后按清单顺序（视口 → 页 → 自检）把 FAIL 行再打印一遍，最后一行是总用时。预热出错不算失败，只打一行「预热失败 地址：原因」。

- **新页面、新页签合并时把自己加进 `tests/e2e/mobile-pages.mjs`**。菜单里的页面漏加，`tests/mobile-pages.test.mjs` 会红；详情页和页签不在菜单里，靠评审核对。
- 「横向溢出」的口径：页面不能横向滚动，也不能有内容伸出视口被裁掉；表格外面那层能横向滚动的容器、带省略号的文字不算。清单里 `ignore` = 纯装饰、有意裁掉一部分的图（写原因）。
- 清单里 `known` = 已知还没适配（写原因，不算失败，修好后脚本会提醒去掉）；`empty` = 假数据里没有这页的数据，只查到了空状态。
- 只自动查「溢出 / 白屏 / 报错」。字号不小于 12px、输入框 16px、可点区域不小于 40px、侧边栏是抽屉，这些仍然靠评审看截图。
- `tests/e2e/` 里另外三个脚本（list-layout、sidebar-nav、drawer-motion）要真实账号或 WebKit，仍然是发版前后手动跑，不在 CI 里。

## 数据源与回退

`src/api/client.js` 统一取数。**只在本地开发（`npm run dev`）**：请求失败（网络错误、非 2xx、`content-type` 不是 JSON、2.5 s 超时）时切到 `src/api/mock.js` 的内置模拟数据，页头显示黄色「模拟数据」标；模拟模式下每 30 s 重试一次后端，成功就自动切回。线上构建不回退（mock.js 不打包），失败时页头显示红色「连接中断」，下一轮轮询自动重试。

## 登录

`src/auth.js`：会话在 HttpOnly cookie 里，用 `GET /api/auth/me` 判断是否登录。路由守卫：未登录访问任何页面 → `#/login?redirect=<原页面>`，登录后回原页面；任何接口返回 401 → 跳登录页。右上角显示用户名，点开有「退出登录」。登录页 `src/views/Login.vue`，A/B 两套主题样式在 themes.css。本地开发后端不可用时 `/auth/me` 给模拟用户 `dev`。

模拟数据：3 台 37 kW 定频机，1# 常加载（主机）、2# 在 0.65 / 0.75 MPa 之间加卸载（调节）、3# 备用停机；储气罐压力 0.65–0.75 MPa 锯齿。1 s 步长，从昨天 0 点推演到当前时间（用于「较昨日同时段」），种子固定。

刷新节奏：`/api/overview` 每 1 s（实时值、机组卡、KPI）；曲线每 2 s 拉增量（`minutes=2&since=<上次末点>`）追加到图上，只更新数据和坐标范围，不重建图表。

## 接口约定（后端按此实现）

所有时间戳为毫秒 epoch（序列）或 ISO 8601（其他字段）。数值缺失用 `null`，前端显示「—」。

### GET /api/points/{point_id}/series?minutes=60[&since=<ms>]

`point_id` 用 `device:key`（URL 编码），前端用到：

| point_id | 含义 | 单位 |
|---|---|---|
| `ai8-01:p_tank` | 储气罐压力（表压） | MPa |
| `site:p_total` | 全站总有功功率（后端计算的虚拟点：有总进线表就用总表，否则各机电表 `p_total` 求和） | kW |

参数：`minutes` 1–1440（前端会用 10 / 60 / 1440，以及增量时的 2）；`since` 可选，只返回时间 > since 的点（不支持可忽略，前端会按时间戳去重）。

```json
{
  "point_id": "ai8-01:p_tank",
  "unit": "MPa",
  "interval_s": 2,
  "data": [[1794416608000, 0.7012, "GOOD"], [1794416610000, null, "BAD"]]
}
```

- `data` 按时间升序，`[ts_ms, value, quality]`；`quality != "GOOD"` 的点前端画成断线。
- 建议后端降采样：≤10 min 原始 1 s；≤60 min 2 s；更长用 1 min 连续聚合（均值）。`interval_s` 写实际粒度。

### GET /api/overview

```jsonc
{
  "ts": "2026-11-11T14:32:05+08:00",
  "site": { "id": "lab-sim", "name": "1 号空压站", "path": ["试点集团", "试点站", "1 号空压站"] },
  "gateway": { "online": true, "last_seen": "..." },
  "kpis": {
    "energy_today_kwh": 812.4,
    "energy_today_since": "2026-11-11T00:00:00+08:00",
    "energy_vs_yesterday_pct": -3.1,             // 较昨日同时段，可 null
    "sp": { "value": 6.92, "estimate": true, "window_min": 60, "outlet_mpa": 0.70, "coverage_pct": 96 },  // 比功率 kW/(m³/min)，估算
    "load_rate_pct": 71,                         // 近 1 h 运行机组平均加载率
    "devices": { "online": 3, "total": 3, "running": 2, "stopped": 1 },
    "alarms": { "unacked": 2, "today": 4, "critical": 0 }
  },
  "tank": { "p_mpa": 0.726, "load_mpa": 0.65, "unload_mpa": 0.75 },   // 加载/卸载压力画成参考线
  "total_kw": 47.6,
  "machines": [{
    "id": "c1", "name": "1# 空压机", "rated_kw": 37, "drive": "定频", "role": "主机",   // role: 主机/调节/备用
    "state": "LOAD",                    // LOAD | UNLOAD | STOP | UNKNOWN
    "p_kw": 36.8, "outlet_mpa": 0.742,  // 停机时 outlet_mpa 可 null
    "load_rate_1h_pct": 98, "cycles_1h": 0, "run_h_today": 9.8,
    "stopped_since": null               // 停机时给 ISO 时间
  }],
  "waste": {                            // 每年浪费估算（方案第 5 节报告首屏）
    "estimate": true,
    "kwh_wan": [6.9, 9.5], "cny_wan": [5.2, 7.1],          // 区间：万 kWh / 万元
    "items": [{ "key": "unload", "name": "空载电耗", "method": "卸载区间功率积分", "kwh_wan": [3.2, 4.1], "cny_wan": [2.4, 3.1] }],
    "assumptions": { "price_cny_per_kwh": 0.75, "price_note": "峰谷加权", "hours_per_year": 6000,
                     "extrapolation": "按近 14 天外推", "coverage_pct": 92, "flowmeter": false }
  },
  "diag": { "computed_at": "...", "version": 1, "1h": { /* 加载率、空载电耗、比功率、压力带、加卸载频次，见 newco/diag.py window_metrics */ }, "today": { } },
  "alarms": [{ "id": "4", "time": "...", "severity": "warning", "title": "2# 加卸载频繁", "desc": "近 1 h 14 次，阈值 12 次/h", "acked": false,
               "active": true, "ended_at": null, "acked_at": null, "rule": "cycles_high", "subject": "c2" }]
  // severity: critical | warning | info；按开始时间倒序：今日开始的 + 更早开始仍未恢复的
}
```

- `waste` 由后端诊断任务每 60 s 算一次；没有结果时为 `null`。某项算不出时该项 `unavailable: true`、区间 `[0, 0]`。
- `waste.items[].detail`、`waste.assumptions.notes` 为附加说明（报告页用），总览页目前不显示。

### POST /api/alarms/{id}/ack

确认告警（1a 无鉴权，后端记确认时间；幂等）。返回 `{ "id": "4", "acked": true, "acked_at": "..." }`，未知 id 返回 404。
前端 `ackAlarm(id)` 调这个接口后立刻刷新 overview；模拟数据模式下仍只在前端记录。

## UI 底座：Tailwind v4 + shadcn-vue（2026-11，页面外观未变）

- 组件在 `src/components/ui/`（`npx shadcn-vue@latest add <名字>` 添加，JS 版，`components.json`）；`cn()` 在 `src/lib/utils.js`；`@/` = `src/`。陈列页 `/dev/ui`（菜单无入口，开发环境或平台管理员可进）。
- 样式优先级：`src/styles/tailwind.css` 声明层顺序 `legacy < theme < base < components < utilities`，**不引 preflight**；老样式不在层里，永远优先。所以老的全局 class 不能和 Tailwind 工具类同名（`tests/tailwind-collision.test.mjs` 会拦，`.grid` 已改名 `.ov-grid`）。
- 主题变量一律 `--ui-*`（`--muted` / `--accent` 等老名字被 themes.css 占用）；`dark:` 跟随 `<html data-theme="dark">`。CLI 新加的组件如果直接写 `var(--popover)` 之类，要改成 `var(--ui-popover)`。
- Tailwind 只扫描 `components/ui` 和 `views/dev`；迁移某个页面时在 tailwind.css 里加对应 `@source`，并给页面根加 `.ui-scope`（作用域重置）。

## 目录

```
src/api/client.js   取数 + 回退          src/api/mock.js   模拟数据
src/store.js        overview 1 s 轮询    src/theme.js      主题
src/components/     页头、站点选择器、主题按钮、手机底栏、压力/功率双图
src/views/          Overview（完成）、Placeholder（待做）
src/styles/         base.css 结构；themes.css 两套主题（[data-theme]）
```

对比度：相对设计稿把浅色 `--muted` 从 `#898781` 调到 `#6f6e69`（白底 5.1:1），停机灰两套各调深/亮一档（≥ 3:1）。所有数字用等宽字体 + `tabular-nums`。
