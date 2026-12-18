// 车间内部的示意布局：自己设计的，按农机整机厂常见流程排（下料 → 焊接 → 涂装 → 总装 → 试车），不是任何工厂的实际布置。
// 车间里有什么、摆在哪都从这里读；以后要换成别的布局，换掉这一个文件的内容就行，外形和代码不用动。

// 工段（section）：一个车间沿进深分几段，每段一块地坪、一张烘焙光（web/public/pano/light-<id>.webp），可以单独挪、单独换。
// bays = 从第几个柱距到第几个；put = 放什么：{ 模块或设备名: [[x, 第几个柱距（可以是小数，取柱距中心）, 转角], …] }，模块见 shops/plan.js。
const L = Math.PI / 2, R = -Math.PI / 2 // 朝右（+x）/ 朝左
const grid = (xs, bays, r) => xs.flatMap((x) => bays.map((b) => [x, b, r]))
const span = (a, b, n) => Array.from({ length: n }, (_, i) => a + (b - a) * i / Math.max(1, n - 1))
const pair = (c, bays) => [...grid([c - 6.2], bays, L), ...grid([c + 6.2], bays, R)] // 中间通道两侧各一排，都朝通道
const SECTIONS = [
  { id: 'weld-in', shop: 'weld', name: '待焊件', bays: [0, 2], put: {
    rack: [...grid([-79.6, -75.4, -65.6], span(-0.3, 0.94, 5), L), ...grid([-56.4, -38.4], span(-0.3, 0.94, 5), L)],
    stillage: [...grid([-54.2, -52.4, -50.6], span(-0.2, 0.8, 5), 0), ...grid([-62.6], span(-0.2, 0.8, 5), L)], cart: grid([-44.2, -42.4], [0.1, 0.5, 0.9], L) } },
  { id: 'weld-robot', shop: 'weld', name: '机器人焊接', bays: [3, 8], put: { robotCell: [...pair(-70.5, [3, 4, 5, 6, 7]), ...pair(-47.5, [3, 4, 5, 6, 7])] } },
  { id: 'weld-hand', shop: 'weld', name: '补焊', bays: [9, 14], put: { robotCell: pair(-70.5, [9, 10, 11, 12, 13]), handCell: pair(-47.5, [9, 10, 11, 12, 13]) } },
  { id: 'weld-out', shop: 'weld', name: '车架缓存', bays: [15, 16], put: {
    frames: [...grid([-79, -76.6, -64.4, -62], [15.05, 15.55, 16.05], L), ...grid([-56, -53.6], [15.05, 15.55, 16.05], L)], cart: grid([-41.6, -39.6], span(14.9, 16.1, 4), L) } },
]
// 车间里的公用件：aisles = 纵向主通道中线 x；cross = 第几个柱距是横向通道（对着内墙的门）；cranes = 行车 [跨中线 x, 停在第几个柱距, 小车偏多少]
const SHOPS = {
  weld: { aisles: [-70.5, -47.5], aisleW: 4, cross: [2, 8, 14], cranes: [[-70.5, 1.6, 4], [-47.5, 15.4, -5]],
    walks: [[-70.5, 3, 13], [-47.5, 0, 7], [-47.5, 9, 16]], trucks: [[-70.5, 0.3, 15.5], [-47.5, 2.4, 14.6]] },
}

export const SHOP_PLAN = {
  demo: true, // 界面上标「示意布局」
  // 车间分区（沿 x 切，边界落在跨的分界上）：揭顶按区揭。open = 两头敞开、没有墙和门
  zones: [
    { id: 'cut', name: '下料 · 机加工', x: [-128, -82] },
    { id: 'weld', name: '焊接', x: [-82, -36] },
    { id: 'paint', name: '涂装', x: [-36, -13] },
    { id: 'road', name: '厂内通道', x: [-13, 10], open: true },
    { id: 'asm', name: '总装', x: [10, 102] },
    { id: 'test', name: '试车 · 检验', x: [102, 126] },
  ],
  // 跨之间的内墙：out = 朝外的那面（-1 左、1 右）；doors = 第几个柱距开大门
  inner: [{ x: -82, out: -1 }, { x: -36, out: -1 }, { x: -13, out: 1 }, { x: 10, out: -1 }, { x: 102, out: 1 }],
  doors: [2, 8, 14],
  sections: SECTIONS,
  shops: SHOPS,
}
