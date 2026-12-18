// 焊接机器人的关节：给定焊枪尖要到的位置，算四节各自的姿态（模型在 scripts/pano/shop.py 的 robot0–robot3，尺寸要对得上）。
/** 转台高、肩关节离转轴、肩高（离转台）、大臂长、枪尖在小臂坐标里的位置 */
export const ARM = { base: 0.95, off: 0.16, lift: 0.4, upper: 0.95, tip: [1.15, -0.12] }
const REACH = Math.hypot(...ARM.tip), DROP = Math.atan2(ARM.tip[1], ARM.tip[0])
/**
 * 机器人底座在 (x, z)，枪尖目标 [tx, ty, tz]。返回 { yaw 转台角, up 大臂与竖直的夹角, fore 小臂仰角, shoulder, elbow, tip }；
 * 够不着时朝着目标伸直，tip 是实际到的位置
 */
export function solve(x, z, [tx, ty, tz]) {
  const yaw = Math.atan2(-(tz - z), tx - x), c = Math.cos(yaw), s = Math.sin(yaw), at = (r, y) => [x + r * c, y, z - r * s]
  const sy = ARM.base + ARM.lift, r = Math.hypot(tx - x, tz - z) - ARM.off, h = ty - sy
  const D = Math.min(Math.max(Math.hypot(r, h), Math.abs(REACH - ARM.upper) + 0.01), ARM.upper + REACH - 0.001), phi = Math.atan2(h, r)
  const a = phi + Math.acos((ARM.upper ** 2 + D * D - REACH ** 2) / (2 * ARM.upper * D)), er = ARM.upper * Math.cos(a), ey = ARM.upper * Math.sin(a)
  const b = Math.atan2(D * Math.sin(phi) - ey, D * Math.cos(phi) - er)
  return { yaw, up: a - Math.PI / 2, fore: b - DROP, shoulder: at(ARM.off, sy), elbow: at(ARM.off + er, sy + ey), tip: at(ARM.off + D * Math.cos(phi), sy + D * Math.sin(phi)) }
}
