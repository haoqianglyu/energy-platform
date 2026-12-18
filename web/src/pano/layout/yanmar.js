// 厂区布局：洋马农机（无锡）演示项目的 3D 厂区（按农机整机厂常见做法示意，尺寸是估的）。
// 以后拿到无人机照片 / 总平图，只改这一个文件；Blender 那边也照这份尺寸建。
//
// 坐标：单位米，原点在厂区中心。x 向右 = 厂区长边方向（左 = 东北高架那头，右 = 西南长条厂房那头）；
// z 朝观众 = 西北沿街一侧（大门、篮球场、后门都在这条街上）；y 向上。
// 矩形一律写 [x0, x1, z0, z1]；不是矩形的地块写多边形 poly：[[x, z], …]（顺时针或逆时针都行，凸的）。

// 高架（示意）：东北端外，斜着过去，越往沿街一侧离厂区越远
export const ELEVATED = { a: [-195, -420], b: [-377, 420], width: 36, h: 11 }

/** 厂区左边界（围墙）：和高架平行的斜线，上窄下宽。给 z 返回 x */
const SLOPE = (ELEVATED.b[0] - ELEVATED.a[0]) / (ELEVATED.b[1] - ELEVATED.a[1])
export const edgeX = (z) => -227 + (z + 100) * SLOPE
/** 点在凸多边形里，并且离每条边至少 pad 米 */
export function inPoly(poly, x, z, pad = 0) {
  let sign = 0
  return poly.every(([ax, az], i) => {
    const [bx, bz] = poly[(i + 1) % poly.length], d = ((bx - ax) * (z - az) - (bz - az) * (x - ax)) / Math.hypot(bx - ax, bz - az)
    sign ||= Math.sign(d)
    return d * sign >= pad
  })
}

export const SITE = {
  name: '洋马农机（无锡）',
  poly: [[edgeX(-100), -100], [242, -100], [242, 100], [edgeX(100), 100]], // 围墙（左边是斜的）
  bounds: [edgeX(100), 242, -100, 100], // 围墙的外接矩形
  street: { z0: 106, z1: 136, name: '厂前路（示意）' },
}

// 建筑。kind 决定外观：plant = 主联合厂房；shed = 普通压型钢板厂房；brick = 红砖小房；office = 深蓝灰高楼。
// roof：pv = 铺光伏；plain = 不铺；dark = 深色屋面。h = 檐口高度
export const BUILDINGS = [
  {
id: 'main', name: '联合厂房', kind: 'plant', rect: [-128, 126, -85, 69], h: 8.3, parapet: 1.1,
    // 11 跨并排（沿 x），每跨宽 23 m、进深 15 个柱距；每跨屋脊上一条通风采光气楼，最右一跨是没有气楼的装车雨棚
    halls: [-128, -105, -82, -59, -36, -13, 10, 33, 56, 79, 102, 126], bays: 15,
    slope: 0.05, monitor: { width: 6.9, rise: 1.9, inset: 1 }, // inset = 两头各空几个柱距
    // 跨之间的内墙（有墙的那几条柱列）：out = 朝外的那面（-1 左、1 右），doors = 第几个柱距开 5 × 4 m 的大门
    inner: [{ x: -82, out: -1 }, { x: -59, out: -1 }, { x: -13, out: 1 }, { x: 10, out: -1 }, { x: 102, out: 1 }], doors: [1, 5, 9, 13],
    logo: 'e', // 山墙红色 V 标：东北端（e）
    // 车间分区（沿 x 切）：揭顶按区揭。open = 两头敞开、没有墙和门
    zones: [
      { id: 'paint', name: '涂装', x: [-128, -82] },
      { id: 'blank', name: '下料', x: [-82, -59] },
      { id: 'weld', name: '焊接 · 机加工', x: [-59, -13] },
      { id: 'road', name: '厂内通道', x: [-13, 10], open: true },
      { id: 'asm', name: '总装', x: [10, 79] },
      { id: 'test', name: '试车 · 检验', x: [79, 102] },
      { id: 'dock', name: '装车雨棚', x: [102, 126], open: true },
    ],
  },
  { id: 'annex', name: '东北附楼', kind: 'shed', rect: [-150, -128, -84, 42], h: 7.5, roof: 'pv' },
  { id: 'strip', name: '试作车间', kind: 'shed', rect: [156, 175, -86, 69], h: 9, roof: 'plain', logo: 'n' },
  { id: 'store', name: '物料库', kind: 'shed', rect: [177, 201, -86, -22], h: 8.5, roof: 'plain' },
  { id: 'power', name: '油品库', kind: 'shed', rect: [215, 229, -84, -60], h: 8, roof: 'equip' },
  { id: 'aux1', name: '辅助库房', kind: 'shed', rect: [215, 229, -47, -38], h: 4.5, roof: 'dark' },
  { id: 'aux2', name: '辅助库房', kind: 'shed', rect: [215, 229, -24, -12], h: 4.5, roof: 'plain' },
  { id: 'train', name: '培训中心', kind: 'office', rect: [159, 198, 84, 96.5], h: 9.5, logo: 'n', sign: 'YANMAR' },
  { id: 'front1', name: '事务所', kind: 'shed', rect: [-54, -4, 84, 96.5], h: 5.5, roof: 'dark' },
  { id: 'front2', name: '食堂', kind: 'shed', rect: [-3, 66, 84, 96.5], h: 5.5, roof: 'dark' },
  { id: 'front4', name: '动力房', kind: 'shed', rect: [78, 112, 84, 96.5], h: 4.5, roof: 'plain' },
  { id: 'front3', name: '综合楼', kind: 'shed', rect: [-239, -182, 74, 96], h: 8, roof: 'pv' },
  { id: 'gate1', name: '大门门卫', kind: 'brick', rect: [-143, -128, 88, 96], h: 3.6 },
  { id: 'gate2', name: '后门门卫', kind: 'brick', rect: [219, 233, 86, 96], h: 3.6 },
]

// 厂内通道：主厂房中间一跨，前后敞开，把沿街主路和厂房背面的路连起来。h = 门洞净高；trucks = 停在里面装卸的货车 [x, z, 朝向]
export const THROUGH = { rect: [-13, 10, -87, 70], h: 5.7, trucks: [[-8.6, 33, Math.PI / 2], [5.6, -22, -Math.PI / 2]] }
/** 主厂房各跨 [x0, x1] */
export const halls = (b) => b.halls.slice(1).map((c, i) => [b.halls[i], c])
/** 第 i 条横向柱列的 z（0 = 背面山墙，bays = 沿街山墙） */
export const axisZ = (b, i) => b.rect[2] + (b.rect[3] - b.rect[2]) * i / b.bays
/** x 落在没有墙和门的敞开跨里 */
export const openHall = (b, x) => b.zones.some((z) => z.open && x >= z.x[0] && x < z.x[1])
/** 沿街山墙上的大门（每跨一个，敞开的跨没有）：中心 x，隔一个开着透出灯光 */
export const frontDoors = (b) => halls(b).filter(([a]) => !openHall(b, a)).map(([a], i) => ({ x: a + 6, open: i % 2 === 0 }))

// 两个门（都在沿街一侧 z = 100）。x = 门洞中心，w = 门洞宽
export const GATES = [
  { id: 'main', name: '大门', x: -118, w: 16 },
  { id: 'back', name: '后门', x: 211, w: 12 },
]

export const COURT = { name: '篮球场', rect: [125, 157, 83, 99] }

// 停车场：左边跟着围墙斜，离墙 1 m。rows 是横排，每排左端按斜边收（中间留一条车道），右端对齐 right；
// 靠墙再停一列斜着的（edge）；上端是一块种树的绿岛
export const PARKING = {
  poly: [[edgeX(-96) + 1, -96], [-174, -96], [-174, 54], [edgeX(54) + 1, 54]],
  carport: [-239, -174, 26, 50],
  island: [-212, -178, -88, -62],
  right: -176, lane: 13, // 横排左端离墙的距离
  rows: [...[-55, -36, -17, 2].flatMap((z) => [{ z }, { z: z + 5.4 }, { z: z + 12.2, along: true }]), { z: 21 }],
  edge: { z0: -92, z1: 44, step: 3.3, off: 3.9, turn: 0.5 }, // off = 车位中心离墙；turn = 比垂直于墙再斜多少（弧度）
}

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

// 厂内道路（沥青），[x0, x1, z0, z1]。建筑、球场、堆场都不能压路；第一条从大门一直通到后门，全程 12 m 宽（tests/pano.test.mjs 查）
export const ROADS = [
  [-166, 218, 70, 82], // 沿街侧主路：大门 → 篮球场内侧 → 后门
  [-166, 236, -98, -87], // 厂房背面
  [-166, -151, -87, 70], // 东北端（停车场与附楼之间）
  [127, 153, -87, 70], // 西南端（厂房与长条厂房之间）
  [202, 214, -87, -11], // 物料库与油品库之间，通到堆场
  [176, 202, -17, -11], // 堆场北沿
  [-126, -110, 82, 100], // 大门进厂
  [205, 217, 82, 100], // 后门进厂
]

// 停在堆场前沿装车的平板车和叉车（不占主路）：[x, z]
export const LOADING = { truck: [190, 67.2], forklift: [186.8, 62.6], worker: [190.5, 60.6] }

// 周边邻厂（暗一点，只要轮廓和屋顶光伏）
export const NEIGHBORS = [
  // 背面
  { rect: [-187, -131, -207, -112], h: 14, roof: 'pv' },
  { rect: [-125, -55, -154, -112], h: 12, roof: 'pv' },
  { rect: [-12, 49, -253, -120], h: 15, roof: 'blue' },
  { rect: [71, 125, -253, -120], h: 15, roof: 'blue' },
  { rect: [146, 224, -250, -216], h: 10, roof: 'dark' },
  { rect: [146, 224, -202, -168], h: 10, roof: 'plain' },
  { rect: [146, 224, -154, -120], h: 10, roof: 'plain' },
  // 西南侧
  { rect: [259, 312, -94, -21], h: 12, roof: 'plain' },
  { rect: [252, 295, -4, 82], h: 11, roof: 'plain' },
  { rect: [310, 352, -5, 81], h: 13, roof: 'blue' },
  { rect: [389, 431, -7, 93], h: 16, roof: 'dark' },
  { rect: [362, 412, -224, -120], h: 14, roof: 'pv' },
  // 高架另一侧
  { rect: [-441, -305, -212, -123], h: 12, roof: 'pv' },
  { rect: [-425, -314, -101, -46], h: 10, roof: 'dark' },
  { rect: [-475, -345, -35, 100], h: 12, roof: 'pv' },
  { rect: [-487, -388, 154, 208], h: 10, roof: 'pv' },
  // 街对面
  { rect: [-275, -232, 163, 208], h: 12, roof: 'plain' },
  { rect: [-289, -235, 224, 277], h: 10, roof: 'dark' },
  { rect: [-176, -130, 155, 205], h: 9, roof: 'plain' },
  { rect: [-113, -59, 157, 185], h: 9, roof: 'plain' },
  { rect: [-57, 2, 175, 190], h: 9, roof: 'plain' },
  { rect: [-118, -66, 199, 222], h: 9, roof: 'plain' },
  { rect: [-63, 2, 199, 221], h: 8, roof: 'pv' },
  { rect: [5, 50, 191, 217], h: 7, roof: 'plain' },
  { rect: [98, 129, 170, 202], h: 7, roof: 'plain' },
  { rect: [-105, 77, 239, 304], h: 10, roof: 'pv' },
  { rect: [266, 383, 167, 304], h: 10, roof: 'plain' },
]
