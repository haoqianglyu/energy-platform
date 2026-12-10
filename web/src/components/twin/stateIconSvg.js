// 3D 标签（innerHTML 拼的 DOM 层）用的状态图标：直接渲染 StateIcon（和 2D、侧边栏同一个组件），按状态缓存成 SVG 字符串
import { h, render } from 'vue'
import StateIcon from './StateIcon.vue'

const cache = new Map()
export function stateIconSvg(st) {
  if (!cache.has(st)) {
    const box = document.createElement('div')
    render(h('svg', { class: 'tw3-ic', viewBox: '-6 -6 12 12', width: 13, height: 13, 'aria-hidden': 'true' }, [h(StateIcon, { st })]), box)
    cache.set(st, box.innerHTML)
    render(null, box)
  }
  return cache.get(st)
}
