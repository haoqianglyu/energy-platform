// 厂区布局：洋马农机（无锡）演示项目的 3D 厂区（按农机整机厂常见做法示意，尺寸是估的）。
// 以后拿到无人机照片 / 总平图，只改这一个文件；Blender 那边也照这份尺寸建。
//
// 坐标：单位米，原点在厂区中心。x 向右 = 厂区长边方向（左 = 东北高架那头，右 = 西南长条厂房那头）；
// z 朝观众 = 西北沿街一侧（大门、篮球场、后门都在这条街上）；y 向上。
// 矩形一律写 [x0, x1, z0, z1]。

export const SITE = {
  name: '洋马农机（无锡）',
  bounds: [-242, 242, -100, 100], // 围墙
  street: { z0: 106, z1: 136, name: '厂前路（示意）' },
}

// 建筑。kind 决定外观：plant = 主联合厂房；shed = 普通压型钢板厂房；brick = 红砖小房；office = 深蓝灰高楼。
// roof：pv = 铺光伏；plain = 不铺；dark = 深色屋面。h = 檐口高度
export const BUILDINGS = [
  {
    id: 'main', name: '联合厂房', kind: 'plant', rect: [-128, 126, -85, 69], h: 12.5,
    // 屋顶 10 条采光带（沿 z 方向），间距 23 m；最西南一跨不铺光伏（涂装）
    skylights: { first: -114, step: 23, count: 10, width: 3.2, inset: 5 },
    pvSkip: [[101, 126]],
    logo: 'e', // 山墙红色 V 标：东北端（e）
    // 车间分区（沿 x 切）：揭顶按区揭
    zones: [
      { id: 'cut', name: '下料 · 机加工', x: [-128, -62] },
      { id: 'weld', name: '焊接', x: [-62, -12] },
      { id: 'asm', name: '总装', x: [-12, 62] },
      { id: 'test', name: '试车 · 检验', x: [62, 101] },
      { id: 'paint', name: '涂装', x: [101, 126] },
    ],
  },
  { id: 'annex', name: '东北附楼', kind: 'shed', rect: [-148, -128, -80, 41], h: 7.5, roof: 'pv' },
  { id: 'strip', name: '西南长条厂房', kind: 'shed', rect: [154, 176, -85, 71], h: 9, roof: 'plain', logo: 'n' },
  { id: 'store', name: '物料库', kind: 'shed', rect: [178, 201, -85, -22], h: 8.5, roof: 'plain' },
  { id: 'power', name: '动力房', kind: 'shed', rect: [207, 233, -82, -18], h: 10, roof: 'equip' },
  { id: 'train', name: '培训中心', kind: 'office', rect: [176, 206, 74, 96], h: 17, logo: 'n', sign: 'YANMAR' },
  { id: 'front1', name: '沿街附房', kind: 'shed', rect: [-60, 4, 80, 95], h: 5.5, roof: 'dark' },
  { id: 'front2', name: '沿街附房', kind: 'shed', rect: [8, 66, 80, 95], h: 5.5, roof: 'dark' },
  { id: 'front3', name: '综合楼', kind: 'shed', rect: [-238, -176, 70, 96], h: 8, roof: 'pv' },
  { id: 'gate1', name: '大门门卫', kind: 'brick', rect: [-146, -134, 87, 96], h: 3.6 },
  { id: 'gate2', name: '后门门卫', kind: 'brick', rect: [222, 232, 88, 96], h: 3.6 },
]

// 两个门（都在沿街一侧 z = 100）。x = 门洞中心，w = 门洞宽
export const GATES = [
  { id: 'main', name: '大门', x: -121, w: 16 },
  { id: 'back', name: '后门', x: 215, w: 12 },
]

export const COURT = { name: '篮球场', rect: [128, 160, 78, 96] }

export const PARKING = { rect: [-238, -168, -88, 22], carport: [-238, -168, 26, 52] }

// 成品堆场（红色整机成排停放）。rows：每行 [x0, z, 台数, 机型]
export const YARD = {
  rect: [180, 240, -10, 66],
  rows: [
    { z: -2, x0: 186, n: 18, gap: 2.9, kind: 'transplanter' },
    { z: 8, x0: 186, n: 18, gap: 2.9, kind: 'transplanter' },
    { z: 18, x0: 186, n: 12, gap: 4.4, kind: 'combine' },
    { z: 28, x0: 186, n: 12, gap: 4.4, kind: 'combine' },
    { z: 38, x0: 186, n: 12, gap: 4.4, kind: 'combine' },
    { z: 48, x0: 186, n: 16, gap: 3.3, kind: 'tractor' },
    { z: 57, x0: 186, n: 16, gap: 3.3, kind: 'tractor' },
  ],
}

// 厂内道路（沥青），[x0, x1, z0, z1]
export const ROADS = [
  [-166, 152, 70, 79], // 厂房前（沿街侧）主路
  [-166, 240, -99, -86], // 厂房背面
  [-166, -149, -99, 79], // 东北端（停车场与附楼之间）
  [127, 153, -99, 79], // 西南端（厂房与长条厂房之间）
  [177, 240, -17, -11], // 堆场北沿
  [-128, -114, 79, 100], // 大门进厂
  [208, 222, 66, 100], // 后门进厂
  [154, 240, 66, 73], // 长条厂房前
]

// 高架（示意）：东北端外，斜着过去
export const ELEVATED = { a: [-330, -420], b: [-262, 420], width: 26, h: 11 }

// 周边邻厂（暗一点，只要轮廓和屋顶光伏）
export const NEIGHBORS = [
  { rect: [-140, -60, -250, -150], h: 14, roof: 'pv' },
  { rect: [-40, 30, -235, -125], h: 15, roof: 'blue' },
  { rect: [45, 115, -235, -125], h: 15, roof: 'blue' },
  { rect: [140, 225, -250, -200], h: 10, roof: 'plain' },
  { rect: [140, 225, -190, -160], h: 10, roof: 'plain' },
  { rect: [140, 225, -150, -120], h: 10, roof: 'plain' },
  { rect: [280, 340, -100, -10], h: 12, roof: 'plain' },
  { rect: [280, 330, 5, 90], h: 11, roof: 'dark' },
  { rect: [345, 395, -30, 90], h: 13, roof: 'blue' },
  { rect: [-430, -330, -120, -10], h: 12, roof: 'pv' },
  { rect: [-440, -360, 10, 120], h: 12, roof: 'pv' },
  // 街对面（制药厂一类）
  { rect: [-150, -110, 165, 215], h: 7, roof: 'plain' },
  { rect: [-95, -10, 160, 190], h: 9, roof: 'plain' },
  { rect: [-95, -10, 205, 240], h: 9, roof: 'plain' },
  { rect: [0, 90, 170, 195], h: 8, roof: 'plain' },
  { rect: [100, 160, 165, 215], h: 5, roof: 'dark' },
  { rect: [260, 380, 165, 260], h: 8, roof: 'plain' },
]
