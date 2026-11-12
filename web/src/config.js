// 前端展示开关（构建时决定，vite 环境变量）。
// SHOW_MONEY：首页「每年浪费估算」、展示模式「年可省电费」等金额 / 浪费估算。11-12 用户决定：现阶段先做数据监控，
// 演示时不显示金额（避免被追问口径），代码保留；要打开：构建时 VITE_SHOW_MONEY=1（deploy/caddy/Dockerfile 的 build 参数）。
export const SHOW_MONEY = import.meta.env.VITE_SHOW_MONEY === '1'
