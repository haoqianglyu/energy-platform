// 屏幕统计数据（M1：按规划第 3.1 节冬天 18:30 的设定值，每秒小幅跳动）。全部是模拟值，不含电价、费用。
// 之后 P5 换成「排产 → 工件 → 设备负荷」的模拟引擎；界面只认这里返回的格式。

// 各车间 18:30 的用电（kW，设定）和用气（标方/时）。合计 2,318 kW。
export const SHOPS = [
  { id: 'paint', name: '涂装', kw: 530, gas: 230 },
  { id: 'weld', name: '焊接', kw: 410, gas: 0 },
  { id: 'cut', name: '机加工', kw: 390, gas: 0 },
  { id: 'blank', name: '下料', kw: 240, gas: 0 },
  { id: 'air', name: '空压站', kw: 230, gas: 0 },
  { id: 'asm', name: '总装', kw: 150, gas: 0 },
  { id: 'chill', name: '冷站', kw: 120, gas: 0 },
  { id: 'test', name: '试车', kw: 80, gas: 0 },
  { id: 'log', name: '物流', kw: 60, gas: 0 },
  { id: 'boiler', name: '锅炉房', kw: 30, gas: 55 },
  { id: 'other', name: '办公及未分项', kw: 78, gas: 0 },
]
export const SPLIT = [
  { name: '工艺生产', pct: 61, color: '#4fd1c5' },
  { name: '空压', pct: 10, color: '#63b3ed' },
  { name: '制冷', pct: 5, color: '#9f7aea' },
  { name: '锅炉', pct: 2, color: '#f6ad55' },
  { name: '照明空调', pct: 9, color: '#ecc94b' },
  { name: '未分项', pct: 13, color: '#718096' },
]

// 24 小时全厂负荷（kW，整点）：两班 06–13、13–20；午间回落；20 点后回到 0.4–0.5 MW
const LOAD = [460, 440, 430, 430, 450, 620, 1450, 2250, 2600, 2700, 2650, 2550, 1350, 2300, 2650, 2700, 2600, 2450, 2380, 2320, 900, 520, 480, 470]
const PV = [0, 0, 0, 0, 0, 0, 0, 40, 380, 900, 1350, 1600, 1700, 1600, 1300, 850, 350, 60, 0, 0, 0, 0, 0, 0]
export function day() { return LOAD.map((l, h) => ({ h, load: l, pv: PV[h], grid: Math.max(0, l - PV[h] - (h >= 17 && h <= 20 ? 300 : 0)) })) }

/** 可复现的抖动：同一秒同一个数 */
const jit = (sec, k, amp) => { const x = Math.sin(sec * 12.9898 + k * 78.233) * 43758.5453; return (x - Math.floor(x) - 0.5) * 2 * amp }

/** t：模拟时刻的秒数（从 18:30:00 起） */
export function snapshot(sec) {
  const shops = SHOPS.map((s, i) => ({ ...s, kw: Math.round(s.kw + jit(sec, i, s.kw * 0.015)) }))
  const total = shops.reduce((a, s) => a + s.kw, 0)
  const bat = 300
  return {
    total, grid: total - bat, battery: bat, pv: 0,
    todayKwh: 29000 + Math.round(sec * total / 3600), todayGas: 3900 + Math.round(sec * 285 / 3600),
    shops, split: SPLIT,
    devices: { run: 186 + Math.round(jit(Math.floor(sec / 7), 1, 2)), idle: 31, stop: 22, offline: 2 },
    idleDist: [{ name: '< 10 分钟', n: 14 }, { name: '10–30 分钟', n: 9 }, { name: '30–60 分钟', n: 5 }, { name: '> 1 小时', n: 3 }],
    output: { today: 41 + Math.floor(sec / 600), byKind: [{ name: '联合收割机', n: 17 }, { name: '拖拉机', n: 15 }, { name: '插秧机', n: 9 }], painted: 236 + Math.floor(sec / 40), yard: 312 },
    takt: [{ name: '收割机线', s: 612 }, { name: '拖拉机线', s: 540 }, { name: '插秧机线', s: 420 }],
    storage: { soc: 46, state: '放电中' },
    pvToday: 9870,
    alarms: 3, online: 98.4,
  }
}
