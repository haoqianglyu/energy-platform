// 生成 4 组自包含的静态 HTML（内联 CSS / SVG，不依赖网络）。用法：node src/build.mjs
import { writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { sceneH, sceneV, render, ART_CSS, stIcon, rpath } from './art.mjs'

const OUT = join(dirname(fileURLToPath(import.meta.url)), '..')

// ---------- 图标（线性，1.75 线宽，和现有 lucide 图标一个风格） ----------
const P = {
  back: 'M19 12H5M12 19l-7-7 7-7', gauge: 'M12 14l4-4M3.3 19a10 10 0 1 1 17.4 0', building: 'M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18ZM6 12H4a2 2 0 0 0-2 2v8h4M18 9h2a2 2 0 0 1 2 2v11h-4M10 6h4M10 10h4M10 14h4M10 18h4',
  folder: 'M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z', users: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8',
  drive: 'M22 12H2M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1ZM6 16h.01M10 16h.01', router: 'M4 14h16a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2ZM6.01 18H6M10.01 18H10M15 10v4M17.8 7.2a4 4 0 0 0-5.6 0M20.7 4.3a8 8 0 0 0-11.4 0',
  box: 'M21 8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7ZM3.3 7 12 12l8.7-5M12 22V12', bell: 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0',
  wrench: 'M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9Z', scroll: 'M8 21h12a2 2 0 0 0 2-2v-2H10v2a2 2 0 1 1-4 0V5a2 2 0 1 0-4 0v3h4M19 17V5a2 2 0 0 0-2-2H4',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.8 1.2V21a2 2 0 0 1-4 0v-.1a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3.1 14H3a2 2 0 0 1 0-4h.1a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 0 1 4 0v.1a1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 0 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z',
  pencil: 'M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5ZM15 5l4 4', upload: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12', download: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3',
  undo: 'M3 7v6h6M21 17a9 9 0 0 0-15-6.7L3 13', redo: 'M21 7v6h-6M3 17a9 9 0 0 1 15-6.7l3 2.7', history: 'M3 12a9 9 0 1 0 9-9 9.7 9.7 0 0 0-6.7 2.7L3 8M3 3v5h5M12 7v5l4 2',
  eye: 'M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7ZM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z', eyeoff: 'M9.9 4.2A10 10 0 0 1 12 5c6.4 0 10 7 10 7a13 13 0 0 1-1.7 2.7M6.6 6.6A13.5 13.5 0 0 0 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.4-1.6M2 2l20 20M9.9 9.9a3 3 0 1 0 4.2 4.2',
  more: 'M12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2ZM19 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2ZM5 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z', search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3',
  cursor: 'M4 4l7.1 17 2.5-7.4L21 11.1Z', type: 'M4 7V4h16v3M9 20h6M12 4v16', area: 'M5 3a2 2 0 0 0-2 2M19 3a2 2 0 0 1 2 2M21 19a2 2 0 0 1-2 2M5 21a2 2 0 0 1-2-2M9 3h1M9 21h1M14 3h1M14 21h1M3 9v1M21 9v1M3 14v1M21 14v1',
  pipe: 'M3 6h6a3 3 0 0 1 3 3v6a3 3 0 0 0 3 3h6M3 6a1 1 0 1 0 0 .01M21 18a1 1 0 1 0 0 .01', rotate: 'M21 12a9 9 0 1 1-9-9c2.5 0 4.9 1 6.7 2.7L21 8M21 3v5h-5',
  trash: 'M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2', warn: 'M21.7 18l-8-14a2 2 0 0 0-3.4 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3ZM12 9v4M12 17h.01',
  xcircle: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM15 9l-6 6M9 9l6 6', info: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM12 16v-4M12 8h.01', check: 'M20 6 9 17l-5-5',
  checkcircle: 'M22 11.1V12a10 10 0 1 1-5.9-9.1M22 4 12 14l-3-3', chevR: 'M9 18l6-6-6-6', chevD: 'M6 9l6 6 6-6', plus: 'M5 12h14M12 5v14', minus: 'M5 12h14',
  max: 'M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3', monitor: 'M4 3h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM8 21h8M12 17v4',
  phone: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM12 18h.01', save: 'M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7M7 3v4a1 1 0 0 0 1 1h7',
  ext: 'M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6', grid: 'M3 3h18v18H3ZM3 9h18M3 15h18M9 3v18M15 3v18', magnet: 'm6 15-4-4 6.8-6.8a6 6 0 0 1 8.5 8.5L10.5 19.5l-4-4 6.4-6.4a.5.5 0 0 0-.8-.8ZM5 8l4 4M12 15l4 4',
  alignL: 'M4 2v20M8 6h10v4H8ZM8 14h6v4H8Z', alignC: 'M12 2v20M6 6h12v4H6ZM8 14h8v4H8Z', alignT: 'M2 4h20M6 8h4v10H6ZM14 8h4v6h-4Z', distH: 'M4 2v20M20 2v20M9 7h6v10H9Z',
  menu: 'M4 6h16M4 12h16M4 18h16', map: 'M20 10c0 5-5.5 10-8 12-2.5-2-8-7-8-12a8 8 0 0 1 16 0ZM12 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z', cal: 'M8 2v4M16 2v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z',
  wand: 'M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8 19 13M15 9h.01M17.8 6.2 19 5M3 21l9-9M12.2 6.2 11 5', layers: 'm12 2 10 5-10 5L2 7ZM2 17l10 5 10-5M2 12l10 5 10-5', copy: 'M9 9h11a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2ZM5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1',
  cloud: 'M17.5 19H9a7 7 0 1 1 6.7-9h1.8a4.5 4.5 0 1 1 0 9ZM9 14l2 2 4-4', key: 'M4 6h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2ZM6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10', hand: 'M18 11V6a2 2 0 0 0-4 0M14 10V4a2 2 0 0 0-4 0v2M10 10.5V6a2 2 0 0 0-4 0v8M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.9-6-2.300l-3.600-3.600a2 2 0 0 1 2.800-2.800L7 15',
  link: 'M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.800 1.700M14 11a5 5 0 0 0-7.500-.5l-3 3a5 5 0 0 0 7 7l1.700-1.700', cube: 'M21 8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7ZM3.300 7 12 12l8.700-5M12 22V12',
}
const ic = (n, s = 16, extra = '') => `<svg class="ic ${extra}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${P[n]}"/></svg>`

const LOGO = `<svg class="logo" viewBox="113.72 83.64 262 262" width="26" height="26" aria-hidden="true"><polygon class="k1" points="140.26 93.6 140.26 247.23 164.27 247.23 164.27 255.95 140.26 255.95 140.26 275.65 156.47 275.65 156.47 284.36 140.26 284.36 140.26 303.2 164.27 303.2 164.27 311.91 140.26 311.91 140.26 335.19 189.21 335.19 189.21 93.6 140.26 93.6"/><polygon class="k1" points="290.27 94.52 348.5 94.52 209 234.01 209 175.57 287.64 96.94 290.27 94.52"/><polygon class="k2" points="290.24 335.19 348.48 335.19 209 195.72 209 254.16 287.61 332.77 290.24 335.19"/></svg>`

// ---------- 主题变量：和 web/src/styles/tailwind.css、admin.css、chart-tokens.css、themes.css 同值 ----------
const TOKENS = `
:root{
  --font-sans:"Inter","PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  --font-serif:"Source Serif 4","Source Han Serif SC","Noto Serif SC","Songti SC","PingFang SC",serif;
  --font-mono:ui-monospace,"SF Mono","JetBrains Mono",Menlo,monospace;
  --radius:10px;
  /* 暖色（管理平台浅色默认变体） */
  --bg:#f4f0e8;--fg:#2b2620;--card:#fbf9f4;--popover:#fffdf8;--muted:#ece6da;--muted-fg:#6b6456;--accent:#e9e3d6;
  --border:#e3dccd;--border-strong:#d3c9b5;--input:#857a64;
  --primary:#082756;--primary-fg:#ffffff;--primary-soft:#e3e6ea;--ring:#082756;
  --success:#1f8f63;--success-ink:#18704c;--success-soft:#e4efe7;
  --warning:#c9631c;--warning-ink:#9a4a12;--warning-soft:#f6e8da;
  --destructive:#b8322a;--destructive-ink:#a82c24;--destructive-soft:#f5e1dc;
  --info:#5d6875;--info-soft:#e8e8e6;
  --sidebar:#efeae0;--sidebar-accent:#ddd5c6;--sidebar-accent-fg:#2b2620;--sidebar-border:#e3dccd;
  --shadow-pop:0 12px 32px rgb(60 48 24 / .16),0 2px 6px rgb(60 48 24 / .08);--overlay:rgb(43 38 32 / .42);
  --k1:#082756;--k2:#41a99a;
  /* 状态色 / 物理量色（chart-tokens.css、themes.css 暖色） */
  --st-good:#1f8f63;--st-warn:#dba81f;--st-crit:#b8322a;--st-crit-ink:#a82c24;--st-off:#8c8579;--q-pressure:#1e94ae;
  /* 孪生图画布（新增 --tw-*） */
  --tw-bg:#f1ece1;--tw-dot:#d5ccb9;--tw-tile:#fffdf8;--tw-tile-dim:#f7f3ea;--tw-well:#efe9dc;--tw-line:#b5a98f;--tw-sym:#4f483b;
  --tw-ink:#2b2620;--tw-ink2:#4a453c;--tw-muted:#6b6456;--tw-chip:#f4f0e8;--tw-chip-line:#dcd3c0;--tw-shadow:rgb(60 48 24 / .10);
  --tw-air:#3aa7bf;--tw-air-edge:#197d94;--tw-flow:#ffffff;--tw-idle:#d9d1c1;--tw-idle-edge:#a69c86;
  --tw-sel:#082756;--tw-sel-soft:rgb(8 39 86 / .08);--tw-guide:#d6338a;--tw-port:#082756;
  --m-chws:#2f86e8;--m-chwr:#7db6ee;--m-cws:#e0802a;--m-cwr:#e9b07a;--m-water:#6f8fb3;
}
:root[data-theme="light"]{
  --font-serif:var(--font-sans);
  --bg:#ffffff;--fg:#09090b;--card:#ffffff;--popover:#ffffff;--muted:#f4f4f5;--muted-fg:#6a6a73;--accent:#f4f4f5;
  --border:#e4e4e7;--border-strong:rgb(0 0 0 / .12);--input:#8b8b94;
  --success-soft:#e7f4ee;--warning:#d97706;--warning-ink:#b45309;--warning-soft:#fdf1e0;--destructive:#dc2626;--destructive-ink:#b91c1c;--destructive-soft:#fdeaea;--info:#5d6875;--info-soft:#eef0f2;
  --sidebar:#fafafa;--sidebar-accent:#e8edf5;--sidebar-accent-fg:#082756;--sidebar-border:#e4e4e7;--primary-soft:#e8edf5;
  --shadow-pop:0 12px 32px rgb(15 23 42 / .14),0 2px 6px rgb(15 23 42 / .06);--overlay:rgb(9 9 11 / .45);
  --st-good:#0ca30c;--st-warn:#fab219;--st-crit:#d03b3b;--st-crit-ink:#b91c1c;--st-off:#8f8e87;--q-pressure:#4592e4;
  --tw-bg:#f5f6f8;--tw-dot:#d9dde3;--tw-tile:#ffffff;--tw-tile-dim:#f7f8f9;--tw-well:#eef0f3;--tw-line:#aab2bd;--tw-sym:#3d4650;
  --tw-ink:#0b0b0b;--tw-ink2:#42474e;--tw-muted:#6a6a73;--tw-chip:#f4f4f5;--tw-chip-line:#dcdde1;--tw-shadow:rgb(15 23 42 / .08);
  --tw-air:#2fb3a5;--tw-air-edge:#0a7f73;--tw-idle:#dcdfe4;--tw-idle-edge:#a2a9b3;
}
:root[data-theme="dark"]{
  --font-serif:var(--font-sans);
  --bg:#09090b;--fg:#fafafa;--card:#111113;--popover:#18181b;--muted:#27272a;--muted-fg:#a1a1aa;--accent:#27272a;
  --border:rgb(255 255 255 / .10);--border-strong:rgb(255 255 255 / .14);--input:rgb(255 255 255 / .35);
  --primary:#41a99a;--primary-fg:#04211d;--primary-soft:rgb(65 169 154 / .12);--ring:#6cc7b9;
  --success:#3cc48c;--success-ink:#5fd3a2;--success-soft:rgb(60 196 140 / .12);
  --warning:#f5a524;--warning-ink:#fbbf24;--warning-soft:rgb(240 160 64 / .12);
  --destructive:#f05252;--destructive-ink:#f87b7b;--destructive-soft:rgb(240 82 82 / .12);
  --info:#8d98a5;--info-soft:rgb(255 255 255 / .06);
  --sidebar:#0f0f11;--sidebar-accent:rgb(65 169 154 / .12);--sidebar-accent-fg:#8fd6cb;--sidebar-border:rgb(255 255 255 / .10);
  --shadow-pop:0 16px 40px rgb(0 0 0 / .6),0 0 0 1px rgb(255 255 255 / .06);--overlay:rgb(0 0 0 / .62);
  --k1:#41a99a;--k2:#41a99a;
  --st-good:#22b455;--st-warn:#fab219;--st-crit:#e5484d;--st-crit-ink:#f87b7b;--st-off:#6b747c;--q-pressure:#4a95ee;
  --tw-bg:#0b0e12;--tw-dot:#1d242c;--tw-tile:#151b22;--tw-tile-dim:#10151b;--tw-well:#1e2730;--tw-line:#3c4854;--tw-sym:#b4bec8;
  --tw-ink:#e8eaec;--tw-ink2:#a3abb3;--tw-muted:#7a838b;--tw-chip:#1a2129;--tw-chip-line:#2c3640;--tw-shadow:rgb(0 0 0 / .35);
  --tw-air:#1a9e93;--tw-air-edge:#0c5f58;--tw-flow:#c9fff8;--tw-idle:#3b444e;--tw-idle-edge:#262d35;
  --tw-sel:#ffffff;--tw-sel-soft:rgb(255 255 255 / .07);--tw-guide:#ff5fb0;--tw-port:#8fd6cb;
}`

const BASE = `
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--sidebar);color:var(--fg);font:14px/1.5 var(--font-sans);-webkit-font-smoothing:antialiased}
button,input,select{font:inherit;color:inherit}
.ic{flex:none;display:inline-block;vertical-align:middle}
.mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
.muted{color:var(--muted-fg)}
.logo .k1{fill:var(--k1)}.logo .k2{fill:var(--k2)}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:36px;padding:0 14px;border-radius:8px;border:1px solid transparent;font-size:14px;font-weight:500;white-space:nowrap;cursor:pointer;background:transparent}
.btn.sm{height:32px;padding:0 10px;font-size:13px}.btn.xs{height:26px;padding:0 8px;font-size:12px;border-radius:6px;gap:4px}
.btn.primary{background:var(--primary);color:var(--primary-fg);box-shadow:0 1px 2px rgb(0 0 0 / .12)}
.btn.outline{border-color:var(--border-strong);background:var(--card)}
.btn.ghost{color:var(--fg)}.btn.ghost:hover{background:var(--muted)}
.btn.danger{color:var(--destructive-ink);border-color:color-mix(in srgb,var(--destructive) 40%,transparent);background:var(--card)}
.btn.icon{width:32px;padding:0}.btn[disabled]{opacity:.45;cursor:not-allowed;box-shadow:none}
.link{color:var(--primary);font-weight:500;cursor:pointer;white-space:nowrap}
:root[data-theme="dark"] .link{color:#8fd6cb}
.badge{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 8px;border-radius:6px;font-size:12px;font-weight:500;white-space:nowrap;border:1px solid var(--border-strong);background:var(--card)}
.badge.soft{border-color:transparent;background:var(--muted)}
.badge.ok{border-color:transparent;background:var(--success-soft);color:var(--success-ink)}
.badge.warn{border-color:transparent;background:var(--warning-soft);color:var(--warning-ink)}
.badge.err{border-color:transparent;background:var(--destructive-soft);color:var(--destructive-ink)}
.badge.pri{border-color:transparent;background:var(--primary-soft);color:var(--primary)}
:root[data-theme="dark"] .badge.pri{color:#8fd6cb}
.dot{width:7px;height:7px;border-radius:50%;background:currentColor;flex:none}
.seg{display:inline-flex;padding:3px;border-radius:9px;background:var(--muted);gap:2px}
.seg button{height:28px;padding:0 12px;border:0;border-radius:6px;background:transparent;color:var(--muted-fg);font-size:13px;font-weight:500;display:inline-flex;align-items:center;gap:6px;cursor:pointer;white-space:nowrap}
.seg button.on{background:var(--card);color:var(--fg);box-shadow:0 1px 2px rgb(0 0 0 / .10),0 0 0 1px var(--border)}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius)}
.kbd{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 4px;border-radius:4px;border:1px solid var(--border-strong);background:var(--card);font:500 10.5px var(--font-mono);color:var(--muted-fg)}
.canvas{background-color:var(--tw-bg);background-image:radial-gradient(var(--tw-dot) 1px,transparent 1.2px);background-size:20px 20px}
`

// ---------- 管理平台外壳（侧栏 + 顶栏 + 项目头部 + 页签） ----------
const NAV = [['运营', [['gauge', '运营概览'], ['building', '代理商'], ['folder', '项目', 1], ['users', '用户与权限']]], ['设备', [['drive', '设备台账'], ['router', '网关状态'], ['box', '型号库']]], ['告警', [['bell', '告警中心'], ['wrench', '维护窗口']]], ['系统', [['scroll', '操作日志'], ['settings', '平台设置']]]]
const sidebar = () => `<aside class="side">
  <div class="side-brand">${LOGO}<div><b>刻度云</b><span>管理平台</span></div></div>
  <div class="side-scope"><span class="muted">范围</span>全部项目</div>
  ${NAV.map(([g, items]) => `<div class="side-g"><div class="side-gl">${g}</div>${items.map(([i, t, on]) => `<a class="side-i${on ? ' on' : ''}">${ic(i, 16)}<span>${t}</span></a>`).join('')}</div>`).join('')}
  <div class="side-user"><span class="avatar">周</span><div><b>周工</b><span>代理商管理员</span></div></div>
</aside>`

const SHELL_CSS = `
.app{display:flex;min-height:100vh}
.side{width:248px;flex:none;padding:14px 10px;display:flex;flex-direction:column;gap:14px;border-right:1px solid var(--sidebar-border)}
.side-brand{display:flex;align-items:center;gap:10px;padding:4px 8px}.side-brand b{display:block;font-size:15px;letter-spacing:.02em}.side-brand span{display:block;font-size:11px;color:var(--muted-fg);margin-top:-2px}
.side-scope{margin:0 4px;padding:7px 10px;border:1px solid var(--sidebar-border);border-radius:8px;background:var(--card);font-size:13px;display:flex;gap:8px}
.side-gl{font-size:11px;color:var(--muted-fg);padding:0 10px 4px;letter-spacing:.04em}
.side-i{display:flex;align-items:center;gap:10px;height:34px;padding:0 10px;border-radius:8px;font-size:14px;color:var(--fg)}
.side-i .ic{color:var(--muted-fg)}.side-i.on{background:var(--sidebar-accent);color:var(--sidebar-accent-fg);font-weight:500}.side-i.on .ic{color:inherit}
.side-user{margin-top:auto;display:flex;align-items:center;gap:10px;padding:8px}.side-user b{display:block;font-size:13px}.side-user span{font-size:11px;color:var(--muted-fg)}
.avatar{width:30px;height:30px;border-radius:50%;background:var(--primary);color:var(--primary-fg) !important;display:inline-flex;align-items:center;justify-content:center;font-size:13px !important;font-weight:600}
.inset{flex:1;min-width:0;background:var(--bg);margin:8px 8px 8px 0;border:1px solid var(--border);border-radius:12px;overflow:hidden;box-shadow:0 1px 2px rgb(0 0 0 / .04)}
.top{height:56px;display:flex;align-items:center;gap:10px;padding:0 20px;border-bottom:1px solid var(--border);font-size:14px}
.top .crumb{display:flex;align-items:center;gap:8px;color:var(--muted-fg)}.top .crumb b{color:var(--fg);font-weight:500}
.top .r{margin-left:auto;display:flex;gap:4px;color:var(--muted-fg)}
main{padding:24px;display:flex;flex-direction:column;gap:20px}
.backlink{display:flex;align-items:center;gap:4px;color:var(--muted-fg);font-size:14px;width:fit-content}
.ph h1{margin:0;font:600 24px/1.25 var(--font-serif);letter-spacing:-.01em;display:flex;align-items:center;gap:12px}
.ph .ti{width:32px;height:32px;border-radius:8px;background:var(--primary);color:var(--primary-fg);display:inline-flex;align-items:center;justify-content:center}
:root[data-theme="dark"] .ph .ti{background:rgb(65 169 154 / .16);color:#8fd6cb}
.ph .row{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.ph .meta{margin-top:8px;display:flex;flex-wrap:wrap;gap:4px 18px;color:var(--muted-fg);font-size:13.5px}.ph .meta span{display:inline-flex;align-items:center;gap:5px}
.tabs{display:inline-flex;padding:3px;border-radius:10px;background:var(--muted);gap:2px;width:fit-content;max-width:100%;overflow-x:auto}
.tabs a{height:30px;padding:0 13px;border-radius:7px;display:inline-flex;align-items:center;gap:6px;font-size:14px;font-weight:500;color:var(--muted-fg);white-space:nowrap}
.tabs a.on{background:var(--card);color:var(--fg);box-shadow:0 1px 2px rgb(0 0 0 / .10),0 0 0 1px var(--border)}
.tabs a i{font-style:normal;min-width:17px;height:17px;padding:0 5px;border-radius:9px;background:var(--warning-soft);color:var(--warning-ink);font-size:11px;display:inline-flex;align-items:center;justify-content:center}
`

// ---------- 孪生图页签内容 ----------
const legend = () => `<div class="legend">
  <span class="lg-t">状态</span>
  ${[['run', '运行'], ['stop', '停机'], ['alarm', '告警'], ['offline', '离线'], ['nopoint', '无测点']].map(([s, t]) => `<span><svg width="12" height="12" viewBox="-6 -6 12 12">${stIcon(s)}</svg>${t}</span>`).join('')}
  <span class="lg-sep"></span><span class="lg-t">管道</span>
  <span><i class="lg-pipe"></i>压缩空气</span><span><i class="lg-pipe idle"></i>未流动</span>
  <span class="lg-sep"></span><span><i class="lg-band"></i>压力带（加载 – 卸载）</span>
</div>`

const ISSUES = [
  ['warn', '精密过滤 F-02', '必绑测点没有绑：压差 ΔP。图上显示为「无测点」。', '去绑定'],
  ['warn', '4# 空压机 C-04', '12-09 新录入的设备，还没摆到图上（现在排在画布边上的「未摆放」区）。', '去摆放'],
  ['info', '3# 空压机 C-03', '绑定的测点「排气温度」已不在本站，这条绑定已自动摘除，其余照常显示。', '清理'],
]
const issueIco = { warn: ic('warn', 16), err: ic('xcircle', 16), info: ic('info', 16) }
const issueList = (items = ISSUES, act = true) => `<ul class="issues">${items.map(([lv, who, msg, a]) => `<li class="${lv}">${issueIco[lv]}<div><b>${who}</b><p>${msg}</p></div>${act && a ? `<a class="link">${a}${ic('chevR', 14)}</a>` : ''}</li>`).join('')}</ul>`

const VERSIONS = [
  ['草稿', 'draft', '未发布', '周工', '今天 14:32 自动保存', '相对第 7 版改了 12 处：挪了 9 个设备，加了 2 个图元，重连 1 根管道', ['继续编辑', '丢弃草稿']],
  ['第 7 版', 'cur', '当前显示', '周工', '12-09 16:42', '加干罐、精密过滤和两个车间支管', ['查看', '导出']],
  ['第 6 版', '', '回滚自第 4 版', '平台管理员', '12-08 10:15', '第 5 版管道接反，先退回', ['查看', '回滚到这一版']],
  ['第 5 版', '', '', '周工', '12-07 17:20', '试连车间支管', ['查看', '回滚到这一版']],
  ['第 4 版', '', '导入 JSON', '平台管理员', '12-05 09:03', '从仓库文件导入（整份模式）', ['查看', '回滚到这一版']],
]

const TAB_CSS = `
.status{display:grid;grid-template-columns:minmax(340px,1.5fr) 1.1fr .9fr 1fr auto;align-items:stretch}
.status .cell{padding:16px 20px;border-right:1px solid var(--border);min-width:0}
.status .cell:last-child{border-right:0;display:flex;align-items:center;gap:8px}
.status .k{font-size:12px;color:var(--muted-fg);display:flex;align-items:center;gap:6px}
.status .v{margin-top:6px;font-size:17px;font-weight:600;display:flex;align-items:center;gap:8px;flex-wrap:wrap;letter-spacing:-.01em}
.status .s{margin-top:4px;font-size:12.5px;color:var(--muted-fg)}
.chain{margin-top:10px;display:flex;align-items:center;gap:3px;font-size:11.5px;color:var(--muted-fg);white-space:nowrap}
.chain span{padding:1px 7px;border-radius:5px;border:1px dashed var(--border-strong)}
.chain span.on{border:1px solid transparent;background:var(--primary);color:var(--primary-fg);font-weight:500}
.chain .ic{opacity:.6}
.pv-head{display:flex;align-items:center;gap:12px;padding:12px 16px;border-bottom:1px solid var(--border);flex-wrap:wrap}
.pv-head .r{margin-left:auto;display:flex;align-items:center;gap:6px}
.live{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted-fg);margin-right:6px}.live i{width:7px;height:7px;border-radius:50%;background:var(--st-good);box-shadow:0 0 0 3px color-mix(in srgb,var(--st-good) 22%,transparent)}
.pv-canvas{position:relative;padding:28px 36px 18px}
.pv-note{position:absolute;left:16px;top:14px;display:flex;align-items:center;gap:8px;padding:5px 10px;border-radius:8px;background:var(--warning-soft);color:var(--warning-ink);font-size:12.5px;font-weight:500}
.pv-zoom{position:absolute;right:16px;top:14px;display:flex;gap:2px;padding:3px;border-radius:9px;background:var(--card);border:1px solid var(--border);box-shadow:0 1px 2px rgb(0 0 0 / .05)}
.pv-zoom .btn{width:28px;height:28px;padding:0;border-radius:6px;color:var(--muted-fg)}.pv-zoom span{font:500 12px var(--font-mono);align-self:center;padding:0 6px;color:var(--muted-fg)}
.legend{display:flex;flex-wrap:wrap;align-items:center;gap:6px 16px;padding:10px 16px;border-top:1px solid var(--border);font-size:12.5px;color:var(--muted-fg)}
.legend span{display:inline-flex;align-items:center;gap:6px}.legend .lg-t{color:var(--fg);font-weight:500}.legend .lg-sep{width:1px;height:14px;background:var(--border-strong)}
.lg-pipe{width:22px;height:6px;border-radius:3px;background:var(--tw-air);box-shadow:0 0 0 1px var(--tw-air-edge)}.lg-pipe.idle{background:var(--tw-idle);box-shadow:0 0 0 1px var(--tw-idle-edge)}
.lg-band{width:8px;height:14px;border-radius:2px;background:color-mix(in srgb,var(--q-pressure) 30%,transparent);border-top:1px solid var(--q-pressure);border-bottom:1px solid var(--q-pressure)}
.two{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:20px;align-items:start}
.ch{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--border)}
.ch h3{margin:0;font-size:15px;font-weight:600}.ch .r{margin-left:auto;display:flex;gap:6px;align-items:center}
.issues{list-style:none;margin:0;padding:6px 0}
.issues li{display:flex;gap:12px;align-items:flex-start;padding:11px 18px}
.issues li+li{border-top:1px solid var(--border)}
.issues li>.ic{margin-top:2px}.issues li.warn>.ic{color:var(--warning)}.issues li.err>.ic{color:var(--destructive)}.issues li.info>.ic{color:var(--info)}
.issues b{font-size:13.5px;font-weight:600}.issues p{margin:2px 0 0;font-size:13px;color:var(--muted-fg);line-height:1.5}
.issues li>div{flex:1;min-width:0}.issues .link{font-size:13px;display:inline-flex;align-items:center;gap:2px;margin-top:1px}
.vers{width:100%;border-collapse:collapse;font-size:13.5px}
.vers td{padding:12px 10px;border-top:1px solid var(--border);vertical-align:top}.vers tr:first-child td{border-top:0}
.vers td:first-child{padding-left:18px;white-space:nowrap}.vers td:last-child{padding-right:18px;text-align:right;white-space:nowrap}
.vers .vn{font-weight:600;display:flex;align-items:center;gap:8px}.vers .who{font-size:12.5px;color:var(--muted-fg);margin-top:3px}
.vers .note{color:var(--fg)}.vers .acts{display:inline-flex;gap:14px}
.vers tr.draft td{background:color-mix(in srgb,var(--warning-soft) 55%,transparent)}
.vfoot{padding:11px 18px;border-top:1px solid var(--border);font-size:12.5px;color:var(--muted-fg);display:flex;justify-content:space-between}
`

const statusBar = () => `<section class="card status">
  <div class="cell"><div class="k">客户现在看到的</div>
    <div class="v">第 7 版<span class="badge ok"><span class="dot"></span>平台已发布</span></div>
    <div class="s">周工 发布于 12-09 16:42</div>
    <div class="chain" title="显示来源按这个顺序取第一份有的"><span class="on">平台发布</span>${ic('chevR', 12)}<span>仓库文件</span>${ic('chevR', 12)}<span>主机文件</span>${ic('chevR', 12)}<span>自动图</span></div></div>
  <div class="cell"><div class="k">草稿</div>
    <div class="v"><span class="badge warn"><span class="dot"></span>有未发布的改动</span></div>
    <div class="s">12 处改动 · 今天 14:32 自动保存 · 周工</div></div>
  <div class="cell"><div class="k">问题</div>
    <div class="v"><span style="color:var(--warning-ink);display:inline-flex;align-items:center;gap:6px">${ic('warn', 18)}2 个提醒</span></div>
    <div class="s">0 个错误，可以发布</div></div>
  <div class="cell"><div class="k">本站设备</div>
    <div class="v">9 台已上图</div>
    <div class="s">1 台未摆放 · 1 台已隐藏</div></div>
  <div class="cell"><button class="btn outline">${ic('upload', 16)}发布草稿…</button><button class="btn primary">${ic('pencil', 16)}编辑孪生图</button><button class="btn outline icon" style="width:36px" aria-label="更多">${ic('more', 16)}</button></div>
</section>`

const previewCard = (svg) => `<section class="card" style="overflow:hidden">
  <div class="pv-head">
    <div class="seg"><button class="on">草稿</button><button>已发布 · 第 7 版</button><button>自动图</button></div>
    <div class="seg"><button class="on">${ic('layers', 14)}2D</button><button>${ic('cube', 14)}3D</button></div>
    <div class="r"><span class="live"><i></i>实时数据 · 3 秒前</span><button class="btn ghost sm">${ic('phone', 15)}手机效果</button><button class="btn ghost sm">${ic('ext', 15)}在看板打开</button><button class="btn ghost sm">${ic('max', 15)}全屏</button></div>
  </div>
  <div class="pv-canvas canvas">
    <div class="pv-note">${ic('eye', 14)}正在看草稿 · 客户看到的仍是第 7 版</div>
    <div class="pv-zoom"><button class="btn ghost">${ic('minus', 14)}</button><span>适应</span><button class="btn ghost">${ic('plus', 14)}</button></div>
    ${svg}
  </div>
  ${legend()}
</section>`

const issuesCard = () => `<section class="card"><div class="ch">${ic('warn', 16)}<h3>问题清单</h3><span class="badge warn">2 提醒</span><span class="badge soft">1 提示</span><div class="r muted" style="font-size:12.5px">点一条，在图上定位</div></div>${issueList()}</section>`
const versionsCard = () => `<section class="card"><div class="ch">${ic('history', 16)}<h3>版本记录</h3><div class="r"><button class="btn outline sm">${ic('upload', 14)}导入 JSON</button><button class="btn outline sm">${ic('download', 14)}导出 JSON</button><button class="btn danger sm">撤回发布…</button></div></div>
  <table class="vers">${VERSIONS.map(([v, k, tag, who, when, note, acts]) => `<tr class="${k}"><td><div class="vn">${v}${k === 'cur' ? '<span class="badge ok"><span class="dot"></span>当前显示</span>' : k === 'draft' ? '<span class="badge warn">未发布</span>' : tag ? `<span class="badge soft">${tag}</span>` : ''}</div><div class="who">${who} · ${when}</div></td><td class="note">${note}</td><td><span class="acts">${acts.map((a) => `<a class="link"${a === '丢弃草稿' ? ' style="color:var(--destructive-ink)"' : ''}>${a}</a>`).join('')}</span></td></tr>`).join('')}</table>
  <div class="vfoot"><span>回滚 = 用旧内容发一个新版本，中间的版本都还在</span><a class="link">更早的 3 个版本</a></div></section>`

const projectHead = () => `<a class="backlink">${ic('back', 16)}项目</a>
  <div class="ph"><div class="row"><h1><span class="ti">${ic('folder', 18)}</span>华东精密 · 一号空压站</h1><span class="badge"><span class="dot" style="color:var(--success)"></span>运行中</span></div>
  <div class="meta"><span>${ic('building', 14)}华东精密机械有限公司</span><span>${ic('map', 14)}苏州市工业园区星龙街 88 号</span><span>${ic('cal', 14)}创建于 2026-11-18</span><span class="mono">st-7c21e9a4</span></div></div>
  <nav class="tabs"><a>基本信息</a><a>设备配置</a><a class="on">孪生图<i>2</i></a><a>用电分类</a><a>账号</a><a>操作日志</a><a>设置</a></nav>`

const page = (title, css, body, w) => `<!doctype html>
<html lang="zh-CN" data-theme="warm"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title>
<script>var t=new URLSearchParams(location.search).get('theme');if(t)document.documentElement.dataset.theme=t</script>
<style>${TOKENS}${BASE}${ART_CSS}${css}</style></head><body>${body}</body></html>`

const tabDesktopBody = (extra = '') => `<div class="app">${sidebar()}<div class="inset">
  <header class="top"><div class="crumb">${ic('menu', 16)}<span style="width:1px;height:16px;background:var(--border-strong)"></span>管理平台 ${ic('chevR', 14)} 项目 ${ic('chevR', 14)} <b>华东精密 · 一号空压站</b></div><div class="r"><button class="btn ghost icon">${ic('bell', 16)}</button><button class="btn ghost icon">${ic('settings', 16)}</button></div></header>
  <main>${projectHead()}${statusBar()}${previewCard(render(sceneH(), { pad: [10, 0, 10, -26] }))}<div class="two">${issuesCard()}${versionsCard()}</div></main>
</div></div>${extra}`

// ---------- ① 页签（桌面） ----------
writeFileSync(join(OUT, '01-tab-desktop.html'), page('孪生图页签（桌面 1440）', SHELL_CSS + TAB_CSS, tabDesktopBody()))

// ---------- ④ 发布确认弹窗 ----------
const DLG_CSS = `
.ov{position:fixed;inset:0;background:var(--overlay);display:flex;align-items:flex-start;justify-content:center;padding-top:110px}
.dlg{width:600px;background:var(--popover);border:1px solid var(--border-strong);border-radius:14px;box-shadow:var(--shadow-pop);overflow:hidden}
.dlg-h{padding:22px 24px 0}.dlg-h h2{margin:0;font:600 19px/1.3 var(--font-serif)}.dlg-h p{margin:6px 0 0;color:var(--muted-fg);font-size:13.5px}
.dlg-b{padding:18px 24px 4px;display:flex;flex-direction:column;gap:16px}
.sum{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.sum div{padding:10px 12px;border-radius:9px;background:var(--muted)}.sum b{display:block;font:600 18px var(--font-mono)}.sum span{font-size:12px;color:var(--muted-fg)}
.box{border:1px solid var(--border);border-radius:10px;overflow:hidden;background:var(--card)}
.box-h{display:flex;align-items:center;gap:8px;padding:9px 14px;font-size:13px;font-weight:600;border-bottom:1px solid var(--border)}
.box-h.ok{background:var(--success-soft);color:var(--success-ink)}.box-h.warn{background:var(--warning-soft);color:var(--warning-ink)}.box-h.err{background:var(--destructive-soft);color:var(--destructive-ink)}
.box .issues{padding:0}.box .issues li{padding:10px 14px}
.fld label{display:block;font-size:13px;font-weight:500;margin-bottom:6px}.fld label span{font-weight:400;color:var(--muted-fg)}
.inp{width:100%;height:36px;padding:0 12px;border-radius:8px;border:1px solid var(--input);background:var(--card);font-size:14px;display:flex;align-items:center;justify-content:space-between}
.inp .muted{font-size:12px}
.dlg-f{display:flex;align-items:center;gap:8px;padding:16px 24px 20px}.dlg-f .sp{flex:1;font-size:12.5px;color:var(--muted-fg)}
`
const dialog = (blocked) => `<div class="ov"><div class="dlg" role="dialog" aria-modal="true">
  <div class="dlg-h"><h2>${blocked ? '还不能发布：有 1 个错误' : '把草稿发布为第 8 版？'}</h2><p>${blocked ? '错误会让图画不出来，要先解决。提醒可以带着发布。' : '发布后，看板和大屏马上显示这一版。不满意随时可以回滚到第 7 版。'}</p></div>
  <div class="dlg-b">
    <div class="sum"><div><b>9</b><span>挪动的设备</span></div><div><b>2</b><span>新加的图元</span></div><div><b>1</b><span>重连的管道</span></div><div><b>0</b><span>改动的绑定</span></div></div>
    ${blocked ? `<div class="box"><div class="box-h err">${ic('xcircle', 15)}1 个错误 · 必须先解决</div>${issueList([['err', '管道 P-11', '一端没有接上：起点是「总管 · 出口 2」，终点是空的。接到设备接口上，或者删掉这根管。', '去解决']])}</div>` : ''}
    <div class="box"><div class="box-h warn">${ic('warn', 15)}2 个提醒 · 可以带着发布</div>${issueList(ISSUES.slice(0, 2), blocked)}</div>
    ${blocked ? '' : `<div class="fld"><label>备注 <span>（选填，写给以后翻版本记录的人）</span></label><div class="inp"><span>按现场走向重排，车间支管改 Z 形</span><span class="muted mono">17 / 200</span></div></div>`}
  </div>
  <div class="dlg-f"><span class="sp">${blocked ? '草稿已保存，不会丢' : '会记一条操作日志'}</span><button class="btn ghost">取消</button><button class="btn outline">${ic('pencil', 15)}回编辑器${blocked ? '解决' : '再看看'}</button><button class="btn primary"${blocked ? ' disabled' : ''}>${ic('upload', 15)}发布第 8 版</button></div>
</div></div>`
writeFileSync(join(OUT, '04-publish-dialog.html'), page('发布确认弹窗', SHELL_CSS + TAB_CSS + DLG_CSS, tabDesktopBody(dialog(false))))
writeFileSync(join(OUT, '04b-publish-blocked.html'), page('发布确认弹窗（有错误，不能发布）', SHELL_CSS + TAB_CSS + DLG_CSS, tabDesktopBody(dialog(true))))

// ---------- ② 页签（手机 390） ----------
const MOB_CSS = `
body{background:var(--bg)}
.mtop{height:52px;display:flex;align-items:center;gap:10px;padding:0 14px;border-bottom:1px solid var(--border);position:sticky;top:0;background:var(--bg);z-index:2}
.mtop b{font-weight:500;font-size:15px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
main{padding:16px;gap:14px}
.ph h1{font-size:20px}.ph .meta{font-size:13px}
.tabs{max-width:100%}
.mstat{padding:14px 16px;display:flex;flex-direction:column;gap:12px}
.mstat .line{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.mstat .big{font-size:18px;font-weight:600}
.mstat .s{font-size:12.5px;color:var(--muted-fg)}
.mgrid{display:grid;grid-template-columns:1fr 1fr 1fr;border-top:1px solid var(--border)}
.mgrid div{padding:10px 12px;border-right:1px solid var(--border)}.mgrid div:last-child{border:0}
.mgrid b{display:block;font-size:14px;font-weight:600}.mgrid span{font-size:11.5px;color:var(--muted-fg)}
.mact{display:grid;grid-template-columns:1fr 1fr;gap:8px;padding:0 16px 14px}.mact .btn{height:40px}
.pc{display:flex;gap:10px;align-items:flex-start;padding:11px 14px;border-radius:10px;background:var(--muted);font-size:13px;color:var(--muted-fg)}.pc b{color:var(--fg);display:block;font-size:13.5px}
.pv-head{padding:10px 12px;gap:8px}.pv-head .seg button{padding:0 10px}
.pv-canvas{padding:14px 6px 10px}.pv-note{position:static;margin:0 6px 8px;width:fit-content}
.legend{gap:6px 12px;padding:10px 12px;font-size:12px}
.vcard{padding:12px 16px;border-top:1px solid var(--border)}.vcard:first-of-type{border-top:0}
.vcard .vn{font-weight:600;display:flex;align-items:center;gap:8px;font-size:14px}.vcard .who{font-size:12.5px;color:var(--muted-fg);margin-top:2px}
.vcard p{margin:6px 0 0;font-size:13px}.vcard .acts{margin-top:8px;display:flex;gap:16px;font-size:13.5px}
.issues li{padding:11px 16px}.ch{padding:12px 16px}
`
const mobileBody = `<header class="mtop">${ic('menu', 20)}<b>华东精密 · 一号空压站</b>${ic('bell', 18)}</header>
<main>
  <a class="backlink">${ic('back', 16)}项目</a>
  <div class="ph"><div class="row"><h1><span class="ti">${ic('folder', 18)}</span>华东精密 · 一号空压站</h1></div>
    <div class="meta"><span class="badge"><span class="dot" style="color:var(--success)"></span>运行中</span><span>${ic('building', 14)}华东精密机械有限公司</span></div></div>
  <nav class="tabs"><a>基本信息</a><a>设备配置</a><a class="on">孪生图<i>2</i></a><a>用电分类</a><a>账号</a></nav>

  <section class="card" style="overflow:hidden">
    <div class="mstat">
      <div><div class="s">客户现在看到的</div><div class="line" style="margin-top:4px"><span class="big">第 7 版</span><span class="badge ok"><span class="dot"></span>平台已发布</span></div><div class="s" style="margin-top:2px">周工 发布于 12-09 16:42</div></div>
      <div class="line"><span class="badge warn"><span class="dot"></span>有未发布的改动</span><span class="s">12 处 · 今天 14:32 保存</span></div>
    </div>
    <div class="mgrid"><div><b style="color:var(--warning-ink)">2 个提醒</b><span>0 个错误</span></div><div><b>9 台</b><span>已上图</span></div><div><b>1 台</b><span>未摆放</span></div></div>
  </section>
  <div class="mact" style="padding:0"><button class="btn primary">${ic('upload', 16)}发布草稿…</button><button class="btn outline">${ic('history', 16)}回滚…</button></div>
  <div class="pc">${ic('monitor', 18)}<div><b>编辑请用电脑打开</b>手机上可以看图、发布和回滚。拖设备、连管道要用电脑。</div></div>

  <section class="card" style="overflow:hidden">
    <div class="pv-head"><div class="seg"><button class="on">草稿</button><button>已发布</button><button>自动图</button></div><div class="seg" style="margin-left:auto"><button class="on">2D</button><button>3D</button></div></div>
    <div class="pv-canvas canvas"><div class="pv-note">${ic('eye', 14)}正在看草稿 · 客户看到的仍是第 7 版</div>${render(sceneV(), { pad: [0, 0, 6, 0] })}</div>
    ${legend()}
  </section>

  <section class="card"><div class="ch">${ic('warn', 16)}<h3>问题清单</h3><span class="badge warn">2 提醒</span><span class="badge soft">1 提示</span></div>${issueList(ISSUES, false)}</section>

  <section class="card"><div class="ch">${ic('history', 16)}<h3>版本记录</h3></div>
    ${VERSIONS.slice(0, 4).map(([v, k, tag, who, when, note, acts]) => `<div class="vcard"><div class="vn">${v}${k === 'cur' ? '<span class="badge ok"><span class="dot"></span>当前显示</span>' : k === 'draft' ? '<span class="badge warn">未发布</span>' : tag ? `<span class="badge soft">${tag}</span>` : ''}</div><div class="who">${who} · ${when}</div><p>${note}</p><div class="acts">${(k === 'draft' ? ['发布…'] : k === 'cur' ? ['查看'] : ['查看', '回滚到这一版']).map((a) => `<a class="link">${a}</a>`).join('')}</div></div>`).join('')}
    <div class="vfoot"><span>导入 / 导出 JSON 请用电脑</span><a class="link">更早</a></div></section>
</main>`
writeFileSync(join(OUT, '02-tab-mobile.html'), page('孪生图页签（手机 390）', SHELL_CSS + TAB_CSS + MOB_CSS, mobileBody))

// ---------- ③ 编辑器 ----------
const ED_CSS = `
html,body{height:100%;overflow:hidden}body{background:var(--bg);display:flex;flex-direction:column}
.etop{height:52px;flex:none;display:flex;align-items:center;gap:10px;padding:0 12px;border-bottom:1px solid var(--border);background:var(--card)}
.etop .title{display:flex;align-items:center;gap:10px;font-weight:600;font-size:14.5px;white-space:nowrap}
.etop .sep{width:1px;height:20px;background:var(--border-strong);margin:0 2px}
.etop .mid{position:absolute;left:50%;transform:translateX(-50%);display:flex;gap:10px;align-items:center}
.etop .r{margin-left:auto;display:flex;align-items:center;gap:8px}
.tool{display:inline-flex;padding:3px;border-radius:10px;background:var(--muted);gap:2px}
.tool button{height:30px;padding:0 10px;border:0;border-radius:7px;background:transparent;color:var(--muted-fg);font-size:13px;font-weight:500;display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.tool button.on{background:var(--primary);color:var(--primary-fg);box-shadow:0 1px 2px rgb(0 0 0 / .15)}.tool button.on .kbd{background:transparent;border-color:color-mix(in srgb,currentColor 40%,transparent);color:inherit}
.tool button[disabled]{opacity:.4}.tool.ico button{padding:0 8px}
.saved{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted-fg);white-space:nowrap}.saved .ic{color:var(--success)}
.ebody{flex:1;display:flex;min-height:0}
.lp{width:252px;flex:none;border-right:1px solid var(--border);background:var(--card);display:flex;flex-direction:column;min-height:0}
.rp{width:316px;flex:none;border-left:1px solid var(--border);background:var(--card);display:flex;flex-direction:column;min-height:0;overflow:hidden}
.srch{margin:12px;height:34px;display:flex;align-items:center;gap:8px;padding:0 10px;border-radius:8px;border:1px solid var(--border-strong);background:var(--bg);color:var(--muted-fg);font-size:13px}.srch span:not(.kbd){flex:1;white-space:nowrap}.srch .kbd{flex:none}
.lp-sec{padding:0 12px 4px}.lp-h{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--muted-fg);padding:8px 0 6px;letter-spacing:.02em}.lp-h i{font-style:normal;font-weight:400;margin-left:auto}
.dev{display:flex;align-items:center;gap:9px;height:38px;padding:0 8px;border-radius:8px;font-size:13px;border:1px solid transparent}
.dev .th{width:26px;height:26px;border-radius:7px;background:var(--muted);display:inline-flex;align-items:center;justify-content:center;color:var(--muted-fg);flex:none}
.dev b{font-weight:500;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.dev .tag{font:11px var(--font-mono);color:var(--muted-fg)}
.dev .on{color:var(--success);display:inline-flex}.dev.sel{background:var(--primary-soft);border-color:color-mix(in srgb,var(--primary) 30%,transparent)}
.dev.new{border:1px dashed var(--warning);background:var(--warning-soft)}.dev.new .th{background:var(--card);color:var(--warning-ink)}.dev.new .tip{font-size:11.5px;color:var(--warning-ink);white-space:nowrap}
.sym-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}
.sym{height:62px;border:1px solid var(--border);border-radius:9px;background:var(--bg);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;font-size:11.5px;color:var(--fg)}
.sym svg{color:var(--tw-sym)}
.lp-foot{margin-top:auto;border-top:1px solid var(--border);padding:10px 12px;font-size:12.5px;color:var(--muted-fg);display:flex;align-items:center;gap:8px}
.stage{flex:1;min-width:0;position:relative;overflow:hidden}
.stage>svg.tw{position:absolute;left:50%;top:47%;transform:translate(-50%,-50%);width:calc(100% - 72px);max-height:calc(100% - 96px)}
.float{position:absolute;display:flex;align-items:center;gap:2px;padding:3px;border-radius:10px;background:var(--card);border:1px solid var(--border);box-shadow:0 2px 8px rgb(0 0 0 / .08);font-size:12.5px;color:var(--muted-fg)}
.float .btn{height:28px;border-radius:7px;padding:0 8px;font-size:12.5px;color:var(--fg)}.float .btn.icon{width:28px;padding:0;color:var(--muted-fg)}
.float .btn.act{background:var(--primary-soft);color:var(--primary)}:root[data-theme="dark"] .float .btn.act{color:#8fd6cb}
.float .pct{font:500 12px var(--font-mono);padding:0 6px;color:var(--fg)}.float .sep{width:1px;height:16px;background:var(--border-strong);margin:0 3px}
.hint{position:absolute;left:50%;top:14px;transform:translateX(-50%);display:flex;align-items:center;gap:8px;padding:6px 12px;border-radius:999px;background:var(--fg);color:var(--bg);font-size:12.5px;font-weight:500;box-shadow:0 4px 14px rgb(0 0 0 / .18);white-space:nowrap}
.hint .kbd{background:transparent;border-color:color-mix(in srgb,currentColor 45%,transparent);color:inherit}
.mini{position:absolute;right:14px;bottom:14px;width:196px;border-radius:10px;border:1px solid var(--border);background:var(--card);box-shadow:0 2px 8px rgb(0 0 0 / .08);padding:8px;overflow:hidden}
.mini svg text,.mini svg .tw-chip,.mini svg .tw-flow{display:none}.mini .vp{position:absolute;inset:5px 5px 5px 5px;border:1.5px solid var(--tw-sel);border-radius:6px;background:var(--tw-sel-soft)}
.rp-h{padding:14px 16px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:10px}
.rp-h .th{width:34px;height:34px;border-radius:9px;background:var(--primary-soft);color:var(--primary);display:inline-flex;align-items:center;justify-content:center}:root[data-theme="dark"] .rp-h .th{color:#8fd6cb}
.rp-h b{display:block;font-size:14.5px}.rp-h span{font-size:12px;color:var(--muted-fg)}
.rp-s{padding:14px 16px;border-bottom:1px solid var(--border)}.rp-s h4{margin:0 0 10px;font-size:12.5px;font-weight:600;display:flex;align-items:center;gap:6px}.rp-s h4 i{font-style:normal;font-weight:400;color:var(--muted-fg);margin-left:auto;font-size:12px}
.f{display:grid;grid-template-columns:52px 1fr;align-items:center;gap:8px;margin-bottom:8px;font-size:13px}.f>label{color:var(--muted-fg)}
.in{height:32px;padding:0 10px;border-radius:7px;border:1px solid var(--border-strong);background:var(--bg);display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:13px;min-width:0}
.in.focus{border-color:var(--ring);box-shadow:0 0 0 3px color-mix(in srgb,var(--ring) 18%,transparent)}
.in span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.in .ic{color:var(--muted-fg)}
.f2{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px}.f2 .in{padding:0 8px}.f2 .in em{font-style:normal;color:var(--muted-fg);font-size:11.5px}
.bind{display:grid;grid-template-columns:76px 1fr;align-items:center;gap:8px;margin-bottom:7px;font-size:13px}
.bind label{display:flex;flex-direction:column;line-height:1.25}.bind label small{font:10.5px var(--font-mono);color:var(--muted-fg)}
.bind .in .auto{font-size:10.5px;padding:0 5px;border-radius:4px;background:var(--success-soft);color:var(--success-ink);flex:none}
.bind .in.empty{border-style:dashed;color:var(--muted-fg)}
.bandv{position:relative;height:30px;margin:4px 2px 12px}.bandv .tr{position:absolute;left:0;right:0;top:12px;height:6px;border-radius:3px;background:var(--muted)}
.bandv .bd{position:absolute;top:12px;height:6px;left:44%;width:26%;background:color-mix(in srgb,var(--q-pressure) 45%,transparent);border-left:2px solid var(--q-pressure);border-right:2px solid var(--q-pressure)}
.bandv .lim{position:absolute;top:8px;width:2px;height:14px;background:var(--st-crit)}.bandv small{position:absolute;top:22px;font:10px var(--font-mono);color:var(--muted-fg);transform:translateX(-50%)}
.rp-f{margin-top:auto;padding:12px 16px;display:flex;gap:8px;border-top:1px solid var(--border)}
.media{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.med{height:34px;display:flex;align-items:center;gap:8px;padding:0 10px;border-radius:8px;border:1px solid var(--border);font-size:13px;background:var(--bg)}
.med i{width:18px;height:6px;border-radius:3px;flex:none}.med.on{border-color:var(--primary);box-shadow:inset 0 0 0 1px var(--primary);font-weight:500}
.note{font-size:12.5px;color:var(--muted-fg);display:flex;gap:8px;line-height:1.5}.note .ic{margin-top:2px;flex:none}
.ebar{height:36px;flex:none;display:flex;align-items:center;gap:14px;padding:0 14px;border-top:1px solid var(--border);background:var(--card);font-size:12.5px;color:var(--muted-fg)}
.ebar .cnt{display:inline-flex;align-items:center;gap:5px;font-weight:500}.ebar .cnt.w{color:var(--warning-ink)}.ebar .cnt.e{color:var(--muted-fg)}
.ebar .cur{display:flex;align-items:center;gap:8px;color:var(--fg);min-width:0}.ebar .r{margin-left:auto;display:flex;gap:16px;align-items:center}
/* 画布叠加层 */
.sel-box{fill:var(--tw-sel-soft);stroke:var(--tw-sel);stroke-width:1.5}
.sel-h{fill:var(--tw-tile);stroke:var(--tw-sel);stroke-width:1.5}
.guide{stroke:var(--tw-guide);stroke-width:1;stroke-dasharray:4 3;fill:none}.guide-t{font:600 10px var(--font-mono);fill:var(--tw-guide)}.guide-s{stroke:var(--tw-guide);stroke-width:1;fill:none}
.port{fill:var(--tw-tile);stroke:var(--tw-port);stroke-width:1.75}.port.used{fill:var(--tw-line);stroke:none;opacity:.8}
.port.src{fill:var(--tw-port)}.port-ring{fill:color-mix(in srgb,var(--st-good) 22%,transparent);stroke:var(--st-good);stroke-width:1.75}
.rubber{fill:none;stroke:var(--tw-air);stroke-width:4.5;stroke-dasharray:9 6;stroke-linecap:round}
.bend{fill:var(--tw-tile);stroke:var(--tw-sel);stroke-width:1.5}
.tip-bg{fill:var(--fg)}.tip-t{font:500 11px var(--font-sans);fill:var(--bg) !important}
.cur-arrow{fill:var(--fg);stroke:var(--bg);stroke-width:1.25}
.ghost-node{opacity:.55}
.unplaced{fill:none;stroke:var(--warning);stroke-width:1.25;stroke-dasharray:5 4}
.unplaced-t{font:500 11px var(--font-sans);fill:var(--warning-ink) !important}
`
const DEVS = [
  ['空压机', [['1# 空压机', 'C-01', 'c1'], ['2# 空压机', 'C-02'], ['3# 空压机', 'C-03']]],
  ['后处理', [['冷干机', 'D-01']]],
  ['仪表', [['总管压力', 'PT-101'], ['供气流量', 'FT-101']]],
]
const symIcon = {
  储气罐: '<rect x="8" y="2" width="10" height="22" rx="5"/>', 过滤器: '<rect x="4" y="3" width="18" height="7" rx="2"/><rect x="8" y="10" width="10" height="14" rx="4"/>',
  总管: '<rect x="2" y="10" width="22" height="6" rx="3"/>', 分气块: '<rect x="3" y="8" width="20" height="7" rx="2"/><path d="M8 15v6M13 15v6M18 15v6"/>',
  车间: '<path d="M3 22V11l6 4v-4l6 4V5h6v17z"/>', 球阀: '<path d="M3 8v10l10-5zM23 8v10l-10-5zM13 13V6M9 6h8"/>',
}
const leftPanel = (selId) => `<aside class="lp">
  <div class="srch">${ic('search', 15)}<span>搜设备、位号、图元</span><span class="kbd">/</span></div>
  <div style="overflow:hidden;flex:1;min-height:0">
  <div class="lp-sec"><div class="lp-h">未摆放<i>1</i></div>
    <div class="dev new"><span class="th">${ic('plus', 14)}</span><b>4# 空压机</b><span class="tip">拖到画布</span></div></div>
  <div class="lp-sec"><div class="lp-h">本站设备<i>6 台已上图</i></div>
    ${DEVS.map(([g, list]) => `<div class="muted" style="font-size:11.5px;padding:6px 8px 2px">${g}</div>${list.map(([n, t, id]) => `<div class="dev${id && id === selId ? ' sel' : ''}"><span class="th">${ic(g === '仪表' ? 'gauge' : g === '后处理' ? 'box' : 'drive', 14)}</span><b>${n}</b><span class="tag">${t}</span><span class="on">${ic('check', 13)}</span></div>`).join('')}`).join('')}</div>
  <div class="lp-sec" style="padding-top:6px"><div class="lp-h">示意图元<i>拖到画布</i></div>
    <div class="sym-grid">${Object.entries(symIcon).map(([n, p]) => `<div class="sym"><svg width="26" height="26" viewBox="0 0 26 26" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round">${p}</svg>${n}</div>`).join('')}</div></div>
  </div>
  <div class="lp-foot">${ic('eyeoff', 15)}已隐藏 1 台 · 总进线电表<a class="link" style="margin-left:auto">恢复</a></div>
</aside>`

const topBar = (tool) => `<header class="etop">
  <button class="btn ghost sm">${ic('back', 16)}返回项目</button><span class="sep"></span>
  <div class="title">华东精密 · 一号空压站<span class="badge warn">草稿</span><span class="muted" style="font-weight:400;font-size:12.5px">基于第 7 版</span></div>
  <span class="sep"></span>
  <button class="btn ghost icon" title="撤销 ⌘Z">${ic('undo', 16)}</button><button class="btn ghost icon" title="重做 ⇧⌘Z">${ic('redo', 16)}</button>
  <div class="mid">
    <div class="tool">${[['cursor', '选择', 'V'], ['pipe', '管道', 'P'], ['type', '文字', 'T'], ['area', '区域', 'R']].map(([i, t, k]) => `<button class="${t === tool ? 'on' : ''}">${ic(i, 15)}${t}<span class="kbd">${k}</span></button>`).join('')}</div>
    <div class="tool ico">${['alignL', 'alignC', 'alignT', 'distH'].map((i) => `<button ${tool === '选择' ? '' : 'disabled'} title="对齐">${ic(i, 15)}</button>`).join('')}</div>
    <button class="btn ghost sm">${ic('wand', 15)}重新自动排布</button>
  </div>
  <div class="r"><span class="saved">${ic('cloud', 16)}已保存 14:32</span><button class="btn ghost sm">${ic('eye', 15)}预览</button><button class="btn outline sm">${ic('save', 15)}保存草稿<span class="kbd">⌘S</span></button><button class="btn primary sm">${ic('upload', 15)}发布…</button></div>
</header>`

const bottomBar = (pos) => `<footer class="ebar">
  <span class="cnt e">${ic('xcircle', 14)}0 错误</span><span class="cnt w">${ic('warn', 14)}2 提醒</span><span style="width:1px;height:14px;background:var(--border-strong)"></span>
  <span class="cur"><b style="font-weight:500">精密过滤 F-02</b>必绑测点没有绑：压差 ΔP<a class="link" style="font-size:12.5px">定位</a><span class="muted">1 / 2</span>${ic('chevD', 14)}</span>
  <div class="r"><span class="mono">${pos}</span><span>网格 10 px</span><span>${ic('key', 14)} 快捷键 <span class="kbd">?</span></span></div>
</footer>`

const stageChrome = (svg, hint, mini) => `<div class="stage canvas">
  ${svg}
  ${hint}
  <div class="float" style="left:14px;bottom:14px"><button class="btn ghost icon">${ic('minus', 14)}</button><span class="pct">90%</span><button class="btn ghost icon">${ic('plus', 14)}</button><span class="sep"></span><button class="btn ghost">适应窗口</button><span class="sep"></span><button class="btn ghost act">${ic('grid', 14)}网格</button><button class="btn ghost act">${ic('magnet', 14)}吸附</button></div>
  <div class="mini"><div class="canvas" style="border-radius:6px;padding:6px">${mini}</div><div class="vp"></div></div>
</div>`

// 未摆放区（画布左下）
const unplaced = `<g transform="translate(110,516)"><rect x="-78" y="-58" width="156" height="140" rx="12" class="unplaced"/><text x="-66" y="-40" class="unplaced-t">未摆放 · 1</text></g>`
const edScene = () => {
  const s = sceneH()
  s.size = [1180, 604]
  s.nodes.push({ id: 'c4', kind: 'compressor', x: 110, y: 526, w: 120, h: 72, name: '4# 空压机', tag: 'C-04', state: 'stop', stateText: '停机', val: '0.0', unit: 'kW', inVal: true, quiet: true })
  return s
}

// --- ③a 选中设备 + 对齐线 ---
{
  const s = edScene()
  const ports = [[170, 96, 'src']]
  const overlay = `
    <path d="M50,20V470" class="guide"/>
    <g class="guide-s"><path d="M196,138V194M192,138h8M192,194h8"/><path d="M196,278V334M192,278h8M192,334h8"/></g>
    <text x="189" y="170" text-anchor="end" class="guide-t">56</text><text x="189" y="310" text-anchor="end" class="guide-t">56</text>
    <rect x="46" y="50" width="128" height="92" rx="13" class="sel-box"/>
    ${[[46, 50], [174, 50], [46, 142], [174, 142]].map(([x, y]) => `<rect x="${x - 3.5}" y="${y - 3.5}" width="7" height="7" rx="2" class="sel-h"/>`).join('')}
    ${ports.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="5" class="port"/>`).join('')}
    <g transform="translate(52,14)"><rect width="150" height="30" rx="9" fill="var(--card)" stroke="var(--border)"/>
      <g fill="none" stroke="var(--muted-fg)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
        <g transform="translate(9,7) scale(.667)"><path d="${P.rotate}"/></g><g transform="translate(47,7) scale(.667)"><path d="${P.eyeoff}"/></g><g transform="translate(85,7) scale(.667)"><path d="${P.link}"/></g><g transform="translate(123,7) scale(.667)"><path d="${P.more}"/></g></g>
      <path d="M38,7v16M76,7v16M114,7v16" stroke="var(--border)"/></g>`
  const svg = render(s, { overlay, under: unplaced, pad: [10, 10, 0, 10] })
  const rp = `<aside class="rp">
    <div class="rp-h"><span class="th">${ic('drive', 18)}</span><div style="flex:1"><b>1# 空压机</b><span>本站设备 · 螺杆 37 kW</span></div><a class="link" style="font-size:12.5px;display:inline-flex;gap:3px;align-items:center">设备配置${ic('ext', 13)}</a></div>
    <div class="rp-s"><h4>基本</h4>
      <div class="f"><label>名称</label><div class="in focus"><span>1# 空压机</span></div></div>
      <div class="f"><label>位号</label><div class="in"><span class="mono">C-01</span></div></div>
      <div class="f"><label>模板</label><div class="in"><span>螺杆空压机（定频）</span>${ic('chevD', 14)}</div></div>
      <div class="f" style="margin-bottom:0"><label>位置</label><div class="f2"><div class="in"><em>X</em><span class="mono">50</span></div><div class="in"><em>Y</em><span class="mono">54</span></div><div class="in"><em>${ic('rotate', 12)}</em><span class="mono">0°</span></div></div></div>
    </div>
    <div class="rp-s"><h4>绑点位<i>4 / 5 已绑</i></h4>
      ${[['有功功率', 'p_kw', '1# 电表 · 总有功功率', 1], ['运行状态', 'run', '1# 空压机 · 运行', 1], ['加载状态', 'load', '1# 空压机 · 加载', 1], ['排气压力', 'p', '采集模块 · AI2 排气压力', 0]].map(([n, k, v, a]) => `<div class="bind"><label>${n}<small>${k}</small></label><div class="in"><span>${v}</span>${a ? '<span class="auto">自动</span>' : ic('chevD', 14)}</div></div>`).join('')}
      <div class="bind" style="margin-bottom:0"><label>排气温度<small>t_out</small></label><div class="in empty"><span>选择测点（选填）</span>${ic('chevD', 14)}</div></div>
    </div>
    <div class="rp-s"><h4>压力带<i>MPa</i></h4>
      <div class="bandv"><div class="tr"></div><div class="bd"></div><div class="lim" style="left:30%"></div><div class="lim" style="left:82%"></div><small style="left:30%">0.55</small><small style="left:44%">0.62</small><small style="left:70%">0.75</small><small style="left:82%">0.80</small></div>
      <div class="f2" style="grid-template-columns:1fr 1fr;gap:8px"><div class="in"><em>加载</em><span class="mono">0.62</span></div><div class="in"><em>卸载</em><span class="mono">0.75</span></div><div class="in"><em>下限</em><span class="mono">0.55</span></div><div class="in"><em>上限</em><span class="mono">0.80</span></div></div>
    </div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">${ic('eyeoff', 14)}从图上隐藏</button><button class="btn outline sm" style="flex:1">${ic('wand', 14)}回到自动位置</button></div>
  </aside>`
  const hint = `<div class="hint">与 2#、3# 左对齐 · 上下间距相等（56）<span style="opacity:.6">按住</span><span class="kbd">⌥</span><span style="opacity:.6">暂时不吸附</span></div>`
  writeFileSync(join(OUT, '03a-editor-select.html'), page('编辑器 · 选中设备', ED_CSS, `${topBar('选择')}<div class="ebody">${leftPanel('c1')}${stageChrome(svg, hint, render(sceneH()))}${rp}</div>${bottomBar('X 50  Y 54 · 已选 1 个')}`))
}

// --- ③b 正在连管道 ---
{
  const s = edScene()
  const used = [[170, 96], [170, 236], [170, 376], [212, 96], [212, 236], [212, 376], [224, 236], [284, 236], [340, 236], [390, 236], [434, 236], [466, 236], [582, 236], [614, 236], [658, 236], [708, 236], [764, 236], [811, 236], [841, 236], [933, 236], [947, 196], [1020, 150]]
  const free = [[947, 236], [170, 526]]
  const rb = rpath([[947, 276], [987, 276], [987, 322], [1011, 322]], 10)
  const overlay = `
    ${used.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="3" class="port used"/>`).join('')}
    ${free.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="5" class="port"/>`).join('')}
    <path d="${rb}" class="rubber"/>
    <circle cx="987" cy="276" r="4" class="bend"/><circle cx="987" cy="322" r="4" class="bend"/>
    <circle cx="947" cy="276" r="5.5" class="port src"/>
    <circle cx="1020" cy="322" r="11" class="port-ring"/><circle cx="1020" cy="322" r="5" class="port"/>
    <g transform="translate(1004,364)"><rect width="172" height="24" rx="7" class="tip-bg"/><text x="86" y="16" text-anchor="middle" class="tip-t">松开即接到「喷涂车间 · 进口」</text></g>
    <g transform="translate(900,292)"><rect x="-66" y="0" width="96" height="24" rx="7" fill="var(--card)" stroke="var(--border)"/><rect x="-58" y="9" width="16" height="6" rx="3" fill="var(--tw-air)"/><text x="-37" y="16" class="tw-st">压缩空气</text><path d="M14,10l3.500,3.500l3.500,-3.500" fill="none" stroke="var(--muted-fg)" stroke-width="1.4"/></g>
    <path d="M1013,325l0,17l4.600,-4.300l3.200,7l2.800,-1.300l-3.200,-6.900l6.300,-.3z" class="cur-arrow"/>`
  const svg = render(s, { overlay, under: unplaced, pad: [10, 10, 0, 10], skipPipes: ['p11'] })
  const rp = `<aside class="rp">
    <div class="rp-h"><span class="th">${ic('pipe', 18)}</span><div style="flex:1"><b>新管道</b><span>正在连接 · 还没接上终点</span></div></div>
    <div class="rp-s"><h4>介质<i>记住上次选的</i></h4>
      <div class="media">${[['压缩空气', 'var(--tw-air)', 1], ['水', 'var(--m-water)'], ['冷冻水 · 供', 'var(--m-chws)'], ['冷冻水 · 回', 'var(--m-chwr)'], ['冷却水 · 供', 'var(--m-cws)'], ['冷却水 · 回', 'var(--m-cwr)']].map(([n, c, on]) => `<div class="med${on ? ' on' : ''}"><i style="background:${c}"></i>${n}</div>`).join('')}</div>
    </div>
    <div class="rp-s"><h4>两端</h4>
      <div class="f"><label>起点</label><div class="in"><span>总管 · 出口 2</span></div></div>
      <div class="f" style="margin-bottom:0"><label>终点</label><div class="in empty"><span>拖到设备的接口上…</span></div></div>
    </div>
    <div class="rp-s"><h4>走线</h4>
      <div class="seg" style="width:100%"><button class="on" style="flex:1;justify-content:center">自动</button><button style="flex:1;justify-content:center">L 形</button><button style="flex:1;justify-content:center">Z 形</button></div>
      <div class="note" style="margin-top:10px">${ic('info', 14)}<span>接上以后，拐点可以直接拖；双击管道加一个拐点，选中拐点按 <span class="kbd">Del</span> 删掉。</span></div>
    </div>
    <div class="rp-s" style="border-bottom:0"><div class="note">${ic('info', 14)}<span>一个接口只接一根管。要分支，从左边拖一个「分气块」或「总管」上来。空心圆圈是还能接的接口。</span></div></div>
    <div class="rp-f"><button class="btn outline sm" style="flex:1">取消<span class="kbd">Esc</span></button></div>
  </aside>`
  const hint = `<div class="hint">${ic('pipe', 14)}从接口拖到另一个接口 · 松开完成<span class="kbd">Esc</span><span style="opacity:.6">取消</span></div>`
  writeFileSync(join(OUT, '03b-editor-pipe.html'), page('编辑器 · 正在连管道', ED_CSS, `${topBar('管道')}<div class="ebody">${leftPanel()}${stageChrome(svg, hint, render(sceneH()))}${rp}</div>${bottomBar('X 1013  Y 325 · 正在连管道')}`))
}
console.log('built')

// 给《组态孪生图-编辑器设计》的视觉稿复用（../../组态孪生图-编辑器设计/src/build.mjs）：同一套变量、图标和编辑器外壳样式
export { P, ic, page, ED_CSS, DLG_CSS, bottomBar }
