// 当前站是否模拟站（layout.simulated，后端按 diag.yaml:sim_stations 判定）。模拟站：常驻「模拟数据」水印，
// 「实测」徽标改写成「模拟·实测通道」（数据走的是和真机一样的采集链路，但源头是模拟器）。
import { ref } from 'vue'
export const simStation = ref(false)
export const kindShort = (kind, sim = simStation.value) =>
  kind === 'measured' ? (sim ? '模拟·实测通道' : '实测') : kind === 'estimated' ? '估算' : kind === 'illustrative' ? '示意' : kind
