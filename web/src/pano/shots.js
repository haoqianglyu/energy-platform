// 固定机位（视角按钮）和 M1 连续飞行的关键帧。pos / target 单位米（坐标见 layout/yanmar.js）。
// tall：竖屏（手机）另用的 pos / target，横着的主体在竖屏里放不下时才写。
// open：到这个机位时揭开哪些车间的屋顶。drift：停留时每秒绕目标转多少弧度。
export const SHOTS = {
  overview: { name: '园区', pos: [-235, 150, 255], target: [25, 0, -5], fov: 38, drift: 0.01 },
  top: { name: '俯视', pos: [0, 520, 60], target: [0, 0, 0], fov: 40, tall: { pos: [-95, 560, 0], target: [-45, 0, 0] } },
  gate: { name: '大门', pos: [-80, 22, 150], target: [-121, 6, 90], fov: 42 },
  weld: { name: '焊接', pos: [-14, 36, 80], target: [-38, 0, 4], fov: 42, open: ['weld', 'asm'], drift: 0.01 },
  asm: { name: '总装', pos: [40, 22, 52], target: [20, 0, 0], fov: 44, open: ['weld', 'asm'], drift: 0.012 },
  paint: { name: '涂装', pos: [150, 70, 120], target: [113, 0, -10], fov: 40, open: ['paint'], tall: { pos: [128, 84, 112], target: [114, 0, 2] } },
  yard: { name: '成品场', pos: [224.5, 2.3, 71.5], target: [207, 1.7, 58.5], fov: 36, drift: 0.015 },
  elevated: { name: '高架', pos: [-372, 46, 96], target: [-215, 4, -18], fov: 40, drift: 0.008 },
  court: { name: '篮球场', pos: [118, 18, 140], target: [150, 3, 87], fov: 42, tall: { pos: [138, 34, 186], target: [161, 2, 92] } },
}
export const SHOT_ORDER = ['overview', 'top', 'gate', 'weld', 'asm', 'paint', 'yard', 'court', 'elevated']

// 连续飞行：从成品场一台拖拉机前升起 → 越过成排整机 → 全厂夜景 → 揭顶看焊接和总装 → 回全厂
export const FLIGHT = [
  { shot: 'yard', hold: 4 },
  { shot: 'overview', dur: 7, hold: 5 },
  { shot: 'weld', dur: 5, hold: 3 },
  { shot: 'asm', dur: 4, hold: 5 },
  { shot: 'overview', dur: 5, hold: 2 },
]
