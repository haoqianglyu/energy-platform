// 孪生图编辑器 E3c：快捷键的写法（编辑器设计 §3.3 快捷键表末行）。苹果电脑上写 ⌘ ⌥ ⇧ ↵，别的系统写 Ctrl / Alt / Shift / Enter。
// 文案里一律按苹果的写，显示前过一遍 kbd()。Darwin：测试环境（happy-dom）的 platform 是「X11; Darwin arm64」，按苹果算。
export const isMac = () => /Mac|iP(hone|ad|od)|Darwin/i.test(globalThis.navigator?.userAgentData?.platform || globalThis.navigator?.platform || '')

export const kbd = (s, mac = isMac()) => (mac ? s : s.replace(/⇧⌘/g, 'Ctrl+Shift+').replace(/⌘ /g, 'Ctrl ').replace(/⌘/g, 'Ctrl+')
  .replace(/⌥/g, 'Alt').replace(/⇧(?=\w)/g, 'Shift+').replace(/⇧/g, 'Shift').replace(/↵/g, 'Enter'))

/** 快捷键表：[键, 作用]，两列排（同设计 §3.3 的表；方向键的步长按负责人定的：单按 1 px、⇧ 10 px） */
export const SHORTCUTS = [
  ['⌘Z / ⇧⌘Z', '撤销 / 重做'], ['⌘S', '立即保存'],
  ['方向键', '选中的挪 1 px'], ['⇧ + 方向键', '挪 10 px'],
  ['H / Del', '隐藏选中'], ['↵ / F2', '改名'],
  ['Tab / ⇧Tab', '选下一个 / 上一个设备'], ['Esc', '取消当前操作 / 取消选中'],
  ['空格 + 拖', '平移画布'], ['⌘ + 滚轮', '缩放'],
  ['⌘0 / ⌘1', '适应窗口 / 100%'], ['⌥ 按住', '暂时不吸附'],
  ['⌘↵', '发布…'], ['?', '快捷键表'],
  [']', '收起 / 展开右栏'], ['F6', '在顶栏、画布、右栏、底栏之间跳'],
]
