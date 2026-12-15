// 孪生图编辑器 E3c：快捷键的写法（编辑器设计 §3.3 快捷键表末行）。苹果电脑上写 ⌘ ⌥ ⇧ ↵，别的系统写 Ctrl / Alt / Shift / Enter。
// 文案里一律按苹果的写，显示前过一遍 kbd()。测试里要哪种写法自己定 navigator.platform（happy-dom 给的是「X11; 系统名」）。
export const isMac = () => /Mac|iP(hone|ad|od)/i.test(globalThis.navigator?.userAgentData?.platform || globalThis.navigator?.platform || '')

export const kbd = (s, mac = isMac()) => (mac ? s : s.replace(/⇧⌘/g, 'Ctrl+Shift+').replace(/⌘ /g, 'Ctrl ').replace(/⌘/g, 'Ctrl+')
  .replace(/⌥/g, 'Alt').replace(/⇧(?=\w)/g, 'Shift+').replace(/⇧/g, 'Shift').replace(/↵/g, 'Enter'))

/** 焦点在能打字的地方（输入框、下拉、可编辑区）：编辑器和画布的快捷键都不管（F6 例外，见 TwinEditor 的 key()） */
export const typing = (e) => /^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName) || !!e.target?.isContentEditable

/** 快捷键表：[键, 作用]，两列排（同设计 §3.3 的表：方向键挪一格 10 px，⇧ 微调 1 px；F1 加完整档的 Del / ⌘D / 多选 / / / [，§4.5） */
export const SHORTCUTS = [
  ['⌘Z / ⇧⌘Z', '撤销 / 重做'], ['⌘S', '立即保存'],
  ['方向键', '选中的挪 10 px（一格）'], ['⇧ + 方向键', '挪 1 px（微调）'],
  ['H / Del', '隐藏选中的本站设备'], ['↵ / F2', '改名'],
  ['Tab / ⇧Tab', '选下一个 / 上一个设备'], ['Esc', '取消当前操作 / 取消选中'],
  ['空格 + 拖', '平移画布'], ['⌘ + 滚轮', '缩放'],
  ['⌘0 / ⌘1', '适应窗口 / 100%'], ['⌥ 按住', '暂时不吸附'],
  ['⌘↵', '发布…'], ['?', '快捷键表'],
  [']', '收起 / 展开右栏'], ['F6', '在顶栏、左栏、画布、右栏、底栏之间跳'],
  ['Del', '删除示意图元（可撤销）'], ['⌘D', '再来一个同样的示意图元'],
  ['⇧ + 点 / 拖框', '多选（⇧ 点再点一下是减选）'], ['⌘A', '全选图上的'],
  ['/', '跳到左栏的搜索框'], ['[', '收起 / 展开左栏'],
  ['V / P', '选择工具 / 管道工具'], ['⇧P', '用键盘连管道（先选中设备）'],
  ['X', '对调选中管道的流向'], ['Del（选中管道）', '删除这根管道（可撤销）'],
  ['双击管道', '加一个拐点（拖圆点改走线）'], ['Del（选中拐点）', '删掉这个拐点'],
  ['T', '文字：点画布直接打字'], ['R', '区域框：拖出一个框'],
  ['⇧R', '旋转 90°（泵、流量计、过滤器、调压阀、放气阀、总管）'],
]
