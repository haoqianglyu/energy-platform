<script setup>
// 孪生图编辑器 E3a：右栏（编辑器设计 §3.2「右栏」，视觉稿 m3-props）。两个页签：
// - 这张图：标题（可改）、已上图 / 未摆放 / 已隐藏三个数、设备清单（点名字 = 选中并居中；眼睛 = 隐藏 / 恢复；未摆放琥珀虚线、已隐藏灰色划线）。
// - 选中设备：名称、位号（问题 C：只改图上的显示，写明台账里叫什么 + 恢复原名 + 设备配置 ↗）、X / Y、在图上显示开关、读数（只看）、
//   从图上隐藏 H、回到自动位置。名字随打字即时变（emit draft），回车 / 失焦才算一步改动（emit rename），Esc 取消。
// 改动都抛给编辑器（它管撤销栈和改动层），这里不碰改动层。names：已隐藏设备隐藏前在图上的名字 / 位号（隐藏时从改动层拿掉、编辑器记着）。
// 回车 / Esc 在中文输入法选词时（isComposing）不算：选词的回车不提交，取消候选的 Esc 不取消整个编辑。
// F1（§4.3、§4.5）：选中示意图元时写「示意图元 · 储气罐」，名称、位号直接改（台账里没有它），栏底是「删除 Del」「再来一个 ⌘D」；
// 选中 ≥ 2 个（group）时换成多选：已选 N 个、六个对齐 + 两个等距按钮（AlignBar）、现在的间距、「从图上拿掉」。
// F2（§4.2，视觉稿 f1-pipe 右栏）：选中一根管道（pipe）或在管道工具里什么都没选时换成管道属性：介质六个色块（没选管道时是「新管道用的」，
// 记住上次选的）、流向（起点、终点、对调起点和终点 X）、删管道 Del。「这张图」里多一节「管道」：自动 / 手画几根、把管道交还自动。
import { Checkbox } from '@/components/ui/checkbox'
import { ref, computed, watch, nextTick } from 'vue'
import { Eye, EyeOff, ExternalLink, Undo2, Gauge, Trash2, Copy, Layers, Info, Spline, ArrowLeftRight, Type, SquareDashed, RotateCw } from '@lucide/vue'
import { fmtVal, MEDIA, autoLook, canTurn, rotOf } from '@/twin/state.js'
import AlignBar from './AlignBar.vue'
import BindList from './BindList.vue'
import BandEdit from './BandEdit.vue'
import { tplOf } from '@/twin/ports.js'
import { areasOf, inside } from '@/twin/marks.js'
import { MAX_ZONES } from '@/twin/views3d.js'
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import { templateChoices } from './library.js'
import { gaps } from './align.js'
import { kbd } from './keys.js'

// F4b（§4.4）：「绑点位」一栏（BindList）换掉只看的读数；模板清单没读到（binds = null）时照旧列读数。
// F4c：「模板」下拉（templates = 模板清单，没读到不出）和压力带（BandEdit，模板清单写着 band 的才出）
const props = defineProps({ made: Boolean, templates: Array, binds: Array, points: Array, layout: Object, auto: Object, selected: String, unplaced: { type: Array, default: () => [] }, hidden: { type: Array, default: () => [] },
  title: String, live: Object, cfgUrl: String, names: { type: Object, default: () => ({}) },
  group: { type: Array, default: () => [] }, added: { type: Array, default: () => [] }, tips: { type: Object, default: () => ({}) },
  boxes: { type: Array, default: () => [] },   // 多选的框：图上画出来的图元本体（编辑器从画布拿，同选中框），间距按它算
  pipe: Object, tool: { type: String, default: 'select' }, medium: { type: String, default: 'air' }, manual: Boolean, hand: Boolean, pipeCount: { type: Number, default: 0 }, broken: { type: Number, default: 0 },
  mark: Object, marks: { type: Array, default: () => [] } })   // F3b：{ kind: 'note' | 'area', i, text, size }
const emit = defineEmits(['drop-broken', 'auto-route', 'select', 'title', 'rename', 'draft', 'move', 'hide', 'restore', 'reset', 'back', 'align', 'align-hover', 'delete', 'duplicate', 'remove-many',
  'medium', 'bypass', 'swap', 'delete-pipe', 'give-back', 'mark-pick', 'mark-set', 'mark-del', 'bind', 'bind-open', 'template', 'band', 'rotate'])
// 旋转（F6）：能转的图元才有按钮；还没摆上图的不给
const rot = computed(() => (canTurn(dev.value, autoLook(props.layout)) && !props.unplaced.includes(props.selected) ? rotOf(props.layout?.view2d?.nodes?.[props.selected]) : null))
const pipeMode = computed(() => !!props.pipe || (props.tool === 'pipe' && !props.selected && props.group.length < 2))
const MEDS = [['air', '压缩空气'], ['water', '水'], ['chw_s', '冷冻水 · 供'], ['chw_r', '冷冻水 · 回'], ['cw_s', '冷却水 · 供'], ['cw_r', '冷却水 · 回']]
const curMed = computed(() => props.pipe?.medium || props.medium)
// 输入框显示打字中的原样（去掉首尾空格后才写进图，不然打不进空格）；输入法选词时先不写
const typed = ref(null)
// 区域框作 3D 视角按钮（计划 07）：没标题的按钮没字可写，开关灰着；默认值（出按钮、斜看）不写进改动层
const named = computed(() => !!(props.mark?.text || '').trim()), asView = computed(() => named.value && !byShots.value && props.mark.view !== false)
// 说清楚为什么有、为什么没有按钮：和看板同一套取法（twin/views3d.js）。站点文件配了分镜的，区域框一个都不用
const byShots = computed(() => (props.layout?.scene?.shots || []).some((s) => s.id !== 'home' && s.title))
const viewHint = computed(() => {
  if (byShots.value) return '这张图已经配好了视角，区域框不另出按钮'
  if (!named.value) return '先写标题，按钮上显示的就是它'
  if (!asView.value) return '打开后，3D 图底部出一个同名按钮，点了镜头飞过去'
  const all = areasOf(props.layout?.view2d).filter(({ m }) => m.view !== false && String(m.label ?? '').trim() && inside(props.layout.view2d, m.rect).ids.length)
  const k = all.findIndex((x) => x.i === props.mark.i)
  if (k < 0) return '框里还没有设备，放进设备后 3D 图底部才出按钮'
  return k < MAX_ZONES ? '3D 图底部出一个同名按钮，点了镜头飞过去' : `最多出 ${MAX_ZONES} 个按钮，这个排在第 ${k + 1}，不会出`
})
watch(() => props.mark && props.mark.kind + props.mark.i, () => { typed.value = null })
function markInput(e) { typed.value = e.target.value; if (e.isComposing) return; const s = e.target.value.trim(); if (s || props.mark.kind === 'area') emit('mark-set', props.mark.kind === 'note' ? { text: s } : { label: s || undefined }) }   // 文字清空了先不动：要删按 Del
const isEl = computed(() => props.added.includes(props.selected))
const multi = computed(() => props.group.length > 1)
const gDevs = computed(() => props.group.map((id) => onMap.value.get(id)).filter(Boolean))
// 现在的间距（视觉稿 f4「现在上下间距是 56、56，已经相等」）：选中 3 个以上才写；取横、竖里排得更开的那个方向
const gapText = computed(() => {
  const bs = props.boxes
  if (bs.length < 3) return ''
  const span = (k) => Math.max(...bs.map((b) => b[k])) - Math.min(...bs.map((b) => b[k])), ax = span('x') >= span('y') ? 'x' : 'y', g = gaps(bs, ax)
  if (g.some((x) => x < 0)) return ''   // 有叠在一起的：间距说不清，不写
  return `现在${ax === 'x' ? '左右' : '上下'}间距是 ${g.join('、')}${g.every((x) => x === g[0]) ? '，已经相等' : ''}。`
})
const tab = ref(props.selected ? 'dev' : 'map')
watch(() => props.selected, (id, old) => {
  // 正打着名字 / 位号 / 坐标就换了选中：先把这一笔记在原来那台上，框里再换成新那台的
  if (editing.value && editing.value !== 'title' && old) done(editing.value)
  tab.value = id ? 'dev' : 'map'
}, { flush: 'sync' })

const TYPE = { compressor: '空压机', tank: '储气罐', filter: '过滤器', dryer: '干燥机', header: '总管', workshop: '用气车间', controller: '联控柜', sensor: '传感器', meter: '电表', panel: '卡片' }
const all = computed(() => (props.auto?.devices || []).filter((d) => d.view !== '3d'))
const onMap = computed(() => new Map((props.layout?.devices || []).map((d) => [d.id, d])))
const rows = computed(() => all.value.map((d) => {
  const hid = props.hidden.includes(d.id), un = props.unplaced.includes(d.id), cur = onMap.value.get(d.id) || d
  const nm = hid ? { ...d, ...props.names[d.id] } : cur
  return { id: d.id, name: nm.name, tag: nm.tag, state: hid ? 'hidden' : un ? 'unplaced' : 'placed' }
}))
// 示意图元（改动层加的）：和本站设备分开列，能点选、删除
// 清单里删：焦点落到下一行的垃圾桶（没有了 → 「这张图」标签），不掉到页面上
function delEl(id) {
  const ids = els.value.map((d) => d.id), i = ids.indexOf(id), next = ids[i + 1] ?? ids[i - 1]
  emit('delete', id, false, true)
  nextTick(() => (document.querySelector(`[data-testid="twin-el-del-${next}"]`) || tabs.value?.querySelector('[aria-selected="true"]'))?.focus())
}
const els = computed(() => (props.layout?.devices || []).filter((d) => props.added.includes(d.id)))
const count = (s) => rows.value.filter((r) => r.state === s).length

const dev = computed(() => props.selected && onMap.value.get(props.selected))
// 一体机里的内含件（机内储气罐）：没有自己的 3D 模型，挂在这台身上。先隐藏了它也算（恢复回来就没处挂了），所以底图也看
const inner = computed(() => !!dev.value && [props.layout, props.auto].some((l) => l?.devices?.some((d) => d.model3d === null && d.part_of === dev.value.id)))
const tpl = computed(() => tplOf(dev.value)), choices = computed(() => (props.templates && dev.value ? templateChoices(props.templates, dev.value, tpl.value, inner.value) : []))
const hasBand = computed(() => props.templates?.find((t) => t.name === tpl.value)?.band)
// 选了先不换：要确认的话可能取消，下拉先退回现在这个，真换了再跟着图变
function pickTpl(v) { if (v !== tpl.value) emit('template', props.selected, v) }   // 下拉跟着 tpl 走，没真换就不动
const tplOptions = computed(() => [...(choices.value.some((g) => g.items.some((t) => t.name === tpl.value)) ? [] : [[tpl.value, dev.value?.type_label || tpl.value]]),
  ...choices.value.map((g) => ({ group: g.label, items: g.items.map((t) => [t.name, t.label]) }))])
const led = computed(() => props.auto?.devices?.find((d) => d.id === props.selected) || {})
const pos = computed(() => props.layout?.view2d?.nodes?.[props.selected] || null)
const vals = computed(() => (props.live?.devices?.[props.selected]?.values || []).filter((v) => v.label || v.name))
// 输入框：选中换了、改动层变了（撤销）就重新填；正在打字时不覆盖
const f = ref({ name: '', tag: '', x: '', y: '' }), editing = ref(null)
const refill = () => { f.value = { name: dev.value?.name ?? '', tag: dev.value?.tag ?? '', x: pos.value?.[0] ?? '', y: pos.value?.[1] ?? '' } }
watch([dev, pos], () => { if (!editing.value) refill() }, { immediate: true })
// 开始打字时记下是哪一台：边打边点图上另一台时，选中先换、失焦后到，改动仍记在原来那台上
let eid = null
const tf = ref(props.title || '')
watch(() => props.title, (t) => { if (editing.value !== 'title') tf.value = t || '' })

function done(k) {
  const id = eid; editing.value = null
  if (k === 'title') return emit('title', tf.value)
  if (k === 'name' || k === 'tag') { emit('draft', null); emit('rename', id, { [k]: f.value[k] }); return refill() }
  const x = Math.round(+f.value.x), y = Math.round(+f.value.y), num = (v) => String(v ?? '').trim() !== ''   // 空 / 不是数（number 框给空串）不能当 0
  const at = props.layout?.view2d?.nodes?.[id]
  if (num(f.value.x) && num(f.value.y) && Number.isFinite(x) && Number.isFinite(y) && (x !== at?.[0] || y !== at?.[1])) emit('move', id, [x, y])
  refill()
}
function cancel(k, e) {
  if (e.isComposing) return
  editing.value = null
  if (k === 'title') tf.value = props.title || ''
  else { refill(); emit('draft', null) }
  e.target.blur(); if (k !== 'title') emit('back')   // 设备的名称 / 位号 / 坐标改完：焦点回到图上这台（TwinEditor）
}
const enter = (e) => { if (e.isComposing) return; e.target.blur(); if (e.target.id !== 'twin-title') emit('back') }
// 页签：左右方向键切换（WAI-ARIA tabs），焦点跟着走
const tabs = ref(null)
function arrow(e) {
  const next = tab.value === 'map' && dev.value ? 'dev' : 'map'
  if (next === tab.value) return
  tab.value = next; nextTick(() => tabs.value?.querySelector(`[aria-selected="true"]`)?.focus())
}
const typing = (k) => { if (!editing.value) eid = props.selected; editing.value = k; if (k === 'name') emit('draft', { id: eid, name: f.value.name }) }
const nameInput = ref(null)
/** 双击图上的名字 / 键盘改名：切到选中设备、焦点进名称框并全选 */
async function focusName() { tab.value = 'dev'; await nextTick(); nameInput.value?.focus(); nameInput.value?.select() }
const bindList = ref(null)
/** 「去解决」断头管道：切到「这张图」 */
async function openMap() { tab.value = 'map'; await nextTick(); document.querySelector('[data-testid=twin-pipes-drop-broken]')?.focus() }
/** 「去绑定」：切到选中设备、滚到那一行并打开下拉 */
async function openBind(key) { tab.value = 'dev'; await nextTick(); bindList.value?.openRow(key) }
/** 「去解决」压力带：切到选中设备、光标进第一个数 */
async function openBand() { tab.value = 'dev'; await nextTick(); document.querySelector('[data-testid=twin-band-low_mpa]')?.focus() }
defineExpose({ focusName, openBind, openMap, openBand })
const IN = 'h-8 w-full rounded-md border border-input bg-background px-2.5 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30'
const TAB = 'flex-1 border-b-2 py-2.5 text-[13px] font-medium'
</script>

<template>
  <aside class="flex w-[316px] flex-none flex-col border-l bg-card" aria-label="属性" data-testid="twin-panel">
    <div v-if="pipeMode" class="flex min-h-0 flex-1 flex-col" data-testid="twin-pipe-props">
      <header class="flex items-start gap-3 border-b p-4">
        <span class="flex size-9 flex-none items-center justify-center rounded-lg bg-primary-soft text-primary"><Spline class="size-4.5" /></span>
        <div class="min-w-0"><b class="block text-[15px] font-semibold">{{ pipe ? '管道' : '画管道' }}</b>
          <p class="mt-0.5 truncate text-xs text-muted-foreground">{{ pipe ? `${MEDIA[pipe.medium]} · 从起点流到终点` : '从一个接口拖到另一个接口' }}</p></div>
      </header>
      <div class="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 text-[13px]">
        <section>
          <h4 class="mb-2 flex items-center text-xs font-medium text-muted-foreground">介质<span class="ml-auto font-normal">{{ pipe ? '' : '新管道用这个 · 记住上次选的' }}</span></h4>
          <div class="grid grid-cols-2 gap-1.5" role="group" aria-label="介质" data-testid="twin-media">
            <button v-for="[k, t] in MEDS" :key="k" type="button" :aria-pressed="curMed === k" :data-medium="k"
              :class="['flex h-8.5 items-center gap-2 rounded-lg border bg-background px-2.5 text-left', `tsc-${k}`, curMed === k ? 'border-primary font-medium shadow-[inset_0_0_0_1px_var(--ui-primary)]' : 'hover:bg-muted']"
              @click="emit('medium', k)"><i class="h-1.5 w-4.5 flex-none rounded-full" :style="{ background: 'var(--m)' }" />{{ t }}</button>
          </div>
        </section>
        <section v-if="pipe">
          <h4 class="mb-2 flex items-center text-xs font-medium text-muted-foreground">流向<span class="ml-auto font-normal">从起点流到终点</span></h4>
          <dl class="space-y-1.5" data-testid="twin-pipe-ends">
            <div class="grid grid-cols-[36px_1fr] items-center gap-2"><dt class="text-muted-foreground">起点</dt><dd class="truncate rounded-md border bg-background px-2.5 py-1.5" data-testid="twin-pipe-from">{{ pipe.from }}</dd></div>
            <div class="grid grid-cols-[36px_1fr] items-center gap-2"><dt class="text-muted-foreground">终点</dt><dd class="truncate rounded-md border bg-background px-2.5 py-1.5" data-testid="twin-pipe-to">{{ pipe.to }}</dd></div>
          </dl>
          <button type="button" class="mt-2 inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" data-testid="twin-pipe-swap" @click="emit('swap')">
            <ArrowLeftRight class="size-4" />对调起点和终点<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">X</kbd></button>
        </section>
        <section v-if="pipe">
          <label class="flex min-h-8 cursor-pointer items-center gap-2"><Checkbox :model-value="!!pipe.bypass" data-testid="twin-pipe-bypass" @update:model-value="(v) => emit('bypass', !!v)" />旁通（常闭）</label>
          <p class="mt-1 text-xs leading-relaxed text-muted-foreground">画成细虚线，不算气流。</p>
        </section>
        <section v-if="pipe" data-testid="twin-pipe-route" :data-route="pipe.bent ? 'hand' : 'auto'">
          <h4 class="mb-2 text-xs font-medium text-muted-foreground">走线</h4>
          <div class="flex items-center gap-2"><span>{{ pipe.bent ? '手工 · 拖过拐点' : '自动' }}</span>
            <button v-if="pipe.bent" type="button" class="ml-auto text-xs font-medium text-primary hover:underline" data-testid="twin-pipe-auto" @click="emit('auto-route')">回到自动走线</button></div>
          <p class="mt-1.5 text-xs leading-relaxed text-muted-foreground">拖管道上的小圆点改走线。双击管道加拐点，点一下圆点再按 Del 删掉它。</p>
        </section>
        <p class="flex gap-1.5 text-xs leading-relaxed text-muted-foreground"><Info class="mt-0.5 size-3.5 flex-none" />空心圈是还能接的接口，灰点是已经接了管的。一个接口只接一根管，要分支、汇合就从左边拖一个「分流接头」「汇流接头」（看板上只看到管子交汇）。拖一个过滤器到管道上，就串进这根管道。</p>
        <p v-if="!manual" class="flex gap-1.5 text-xs leading-relaxed text-warning-ink" data-testid="twin-pipe-auto-note"><Info class="mt-0.5 size-3.5 flex-none" />现在管道是自动连的。画、删、改第一根管道时会问一次：之后管道全部由你来管。</p>
      </div>
      <footer v-if="pipe" class="border-t p-3">
        <button type="button" class="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium text-destructive-ink hover:bg-destructive/10" data-testid="twin-pipe-delete" @click="emit('delete-pipe')">
          <Trash2 class="size-4" />删除管道<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">Del</kbd></button>
      </footer>
    </div>
    <div v-else-if="mark" class="flex min-h-0 flex-1 flex-col" data-testid="twin-mark" :data-kind="mark.kind">
      <header class="flex items-center gap-3 border-b p-4">
        <span class="flex size-9 flex-none items-center justify-center rounded-lg bg-primary-soft text-primary"><component :is="mark.kind === 'note' ? Type : SquareDashed" class="size-4.5" /></span>
        <div class="min-w-0"><b class="block text-[15px] font-semibold">{{ mark.kind === 'note' ? '文字' : '区域框' }}</b>
          <p class="mt-0.5 text-xs text-muted-foreground">画在图上的标注，客户在看板上也看得到（手机上图改成竖排时不显示）</p></div>
      </header>
      <div class="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 text-[13px]">
        <label class="block"><span class="mb-1.5 block text-xs font-medium text-muted-foreground">{{ mark.kind === 'note' ? '内容' : '标题' }}</span>
          <input :key="mark.kind + mark.i" :class="IN" :value="typed ?? mark.text" :maxlength="mark.kind === 'note' ? 80 : 30" :placeholder="mark.kind === 'note' ? '' : '可以不写'" data-testid="twin-mark-text"
            @input="markInput" @compositionend="markInput" @keydown.enter="$event.isComposing || $event.target.blur()" @blur="typed = null" /></label>
        <div v-if="mark.kind === 'note'"><span class="mb-1.5 block text-xs font-medium text-muted-foreground">字号</span>
          <div class="grid grid-cols-3 gap-1.5" role="group" aria-label="字号" data-testid="twin-mark-size">
            <button v-for="[k, t] in [['s', '小'], ['m', '中'], ['l', '大']]" :key="k" type="button" :aria-pressed="mark.size === k" :data-size="k"
              :class="['h-8.5 rounded-lg border bg-background', mark.size === k ? 'border-primary font-medium shadow-[inset_0_0_0_1px_var(--ui-primary)]' : 'hover:bg-muted']" @click="emit('mark-set', { size: k })">{{ t }}</button></div></div>
        <template v-else>
          <div class="flex items-start gap-3"><div class="min-w-0 flex-1"><span id="twin-view-label" class="block">作为视角按钮</span>
            <span class="mt-0.5 block text-xs text-muted-foreground" data-testid="twin-mark-view-hint">{{ viewHint }}</span></div>
            <button type="button" role="switch" :aria-checked="asView" :disabled="!named || byShots" aria-labelledby="twin-view-label" data-testid="twin-mark-view"
              :class="['relative mt-0.5 h-5 w-9 flex-none rounded-full disabled:cursor-not-allowed disabled:opacity-50', asView ? 'bg-primary' : 'bg-input']" @click="emit('mark-set', { view: mark.view ? false : undefined })">
              <span :class="['absolute top-0.5 size-4 rounded-full bg-white shadow-sm', asView ? 'right-0.5' : 'left-0.5']" /></button></div>
          <div v-if="asView"><span class="mb-1.5 block text-xs font-medium text-muted-foreground">看的方向</span>
            <div class="grid grid-cols-3 gap-1.5" role="group" aria-label="看的方向" data-testid="twin-mark-dir">
              <button v-for="[k, t] in [['iso', '斜看'], ['top', '俯视'], ['front', '正面']]" :key="k" type="button" :aria-pressed="mark.dir === k" :data-dir="k"
                :class="['h-8.5 rounded-lg border bg-background', mark.dir === k ? 'border-primary font-medium shadow-[inset_0_0_0_1px_var(--ui-primary)]' : 'hover:bg-muted']" @click="emit('mark-set', { dir: k === 'iso' ? undefined : k })">{{ t }}</button></div></div>
        </template>
        <p class="flex gap-1.5 text-xs leading-relaxed text-muted-foreground"><Info class="mt-0.5 size-3.5 flex-none" />{{ mark.kind === 'note' ? '拖动换位置，双击直接改字。' : '拖边线或标题挪整个框，框里的设备和文字一起走；拖四个角改大小。双击边线改标题。' }}</p>
      </div>
      <footer class="border-t p-3">
        <button type="button" class="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium text-destructive-ink hover:bg-destructive/10" data-testid="twin-mark-delete" @click="emit('mark-del')">
          <Trash2 class="size-4" />{{ mark.kind === 'note' ? '删除文字' : '删除区域框' }}<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">Del</kbd></button>
      </footer>
    </div>
    <div v-else-if="multi" class="flex min-h-0 flex-1 flex-col" data-testid="twin-multi">
      <header class="flex items-start gap-3 border-b p-4">
        <span class="flex size-9 flex-none items-center justify-center rounded-lg bg-primary-soft text-primary"><Layers class="size-4.5" /></span>
        <div class="min-w-0"><b class="block text-[15px] font-semibold">已选 {{ group.length }} 个</b>
          <p class="mt-0.5 truncate text-xs text-muted-foreground" :title="gDevs.map((d) => d.name).join('、')">{{ gDevs.map((d) => d.name).join('、') }}</p></div>
      </header>
      <div class="min-h-0 flex-1 space-y-2 overflow-y-auto p-4 text-[13px]">
        <AlignBar big :n="group.length" :tips="tips" @run="(k) => emit('align', k)" @hover="(k) => emit('align-hover', k)" />
        <p v-if="gapText" class="text-xs text-muted-foreground" data-testid="twin-gaps">{{ gapText }}</p>
        <p class="flex gap-1.5 pt-3 text-xs leading-relaxed text-muted-foreground"><Info class="mt-0.5 size-3.5 flex-none" />{{ kbd('框选或按住 ⇧ 点选。选中后整体拖动，相对位置不变；方向键一起挪。') }}</p>
      </div>
      <footer class="border-t p-3">
        <button type="button" class="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" title="本站设备隐藏、示意图元删除，可以撤销" data-testid="twin-remove-many" @click="emit('remove-many')">
          <EyeOff class="size-4" />从图上拿掉<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">Del</kbd></button>
      </footer>
    </div>
    <template v-else>
    <div ref="tabs" class="flex px-2" role="tablist" aria-label="属性" @keydown.left.prevent="arrow" @keydown.right.prevent="arrow">
      <button type="button" role="tab" id="twin-tab-map" aria-controls="twin-tabpanel" :tabindex="tab === 'map' ? 0 : -1" :aria-selected="tab === 'map'" :class="[TAB, tab === 'map' ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground']" data-testid="twin-panel-map" @click="tab = 'map'">这张图</button>
      <button type="button" role="tab" id="twin-tab-dev" aria-controls="twin-tabpanel" :tabindex="tab === 'dev' ? 0 : -1" :aria-selected="tab === 'dev'" :disabled="!dev" :class="[TAB, tab === 'dev' ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground', !dev && 'opacity-40']" data-testid="twin-panel-dev" @click="tab = 'dev'">{{ isEl ? '选中图元' : '选中设备' }}</button>
    </div>

    <div v-if="tab === 'map' || !dev" id="twin-tabpanel" role="tabpanel" aria-labelledby="twin-tab-map" class="flex min-h-0 flex-1 flex-col">
      <section class="border-b p-4">
        <label class="mb-1.5 block text-xs font-medium text-muted-foreground" for="twin-title">标题</label>
        <input id="twin-title" v-model="tf" :class="IN" data-testid="twin-title" placeholder="留空 = 用自动图的标题" @input="editing = 'title'" @keydown.enter="enter" @keydown.esc="cancel('title', $event)" @blur="editing === 'title' && done('title')" />
        <div class="mt-3 grid grid-cols-3 gap-2 text-center" data-testid="twin-counts">
          <div v-for="[s, t] in [['placed', '已上图'], ['unplaced', '未摆放'], ['hidden', '已隐藏']]" :key="s" class="rounded-lg bg-muted/60 py-2">
            <b class="block font-mono text-[17px] font-semibold" :class="s === 'unplaced' && count(s) && 'text-warning-ink'">{{ count(s) }}</b><span class="text-xs text-muted-foreground">{{ t }}</span></div>
        </div>
      </section>
      <section class="border-b px-4 py-3" data-testid="twin-pipes-mode" :data-mode="manual ? 'manual' : 'auto'">
        <div class="flex items-center gap-2"><span class="text-xs font-medium text-muted-foreground">管道</span>
          <span class="text-[13px]">{{ manual || hand ? `${made ? '按模板生成' : '手画'} · ${pipeCount} 根` : '自动 · 按设备清单连' }}</span>
          <button v-if="manual && !hand" type="button" class="ml-auto text-xs font-medium text-primary hover:underline" data-testid="twin-pipes-giveback" @click="emit('give-back')">把管道交还自动</button></div>
        <p v-if="manual" class="mt-1 text-xs leading-relaxed text-muted-foreground">以后新加的设备要自己连。</p>
        <p v-if="broken" class="mt-1 text-xs leading-relaxed text-warning-ink" data-testid="twin-pipes-broken">有 {{ broken }} 根管道接不上（另一头的设备已经不在图上，或者接口被后画的管道占了），看板不画。<button type="button" class="ml-1 font-medium text-primary hover:underline" data-testid="twin-pipes-drop-broken" @click="emit('drop-broken')">清掉</button></p>
      </section>
      <div class="min-h-0 flex-1 overflow-y-auto p-2">
      <ul class="space-y-1" aria-label="设备清单" data-testid="twin-dev-list">
        <li v-for="r in rows" :key="r.id" class="flex items-center gap-1 rounded-lg pr-1" :data-state="r.state" :data-id="r.id"
            :class="[r.state === 'unplaced' && 'border border-dashed border-warning/70 bg-warning/5', r.id === selected && 'bg-primary-soft']">
          <button type="button" class="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-muted/60 disabled:cursor-default disabled:hover:bg-transparent"
                  :disabled="r.state === 'hidden'" :aria-current="r.id === selected ? 'true' : undefined" @click="emit('select', r.id, true)">
            <span class="truncate" :class="r.state === 'hidden' && 'text-muted-foreground line-through'">{{ r.name }}</span>
            <span v-if="r.tag" class="flex-none font-mono text-[11px] text-muted-foreground">{{ r.tag }}</span>
            <span v-if="r.state === 'unplaced'" class="ml-auto flex-none text-[11px] text-warning-ink">未摆放</span>
          </button>
          <button type="button" class="inline-flex size-7 flex-none items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                  :aria-label="`${r.state === 'hidden' ? '恢复' : '隐藏'} ${r.name}`" :title="r.state === 'hidden' ? '恢复到图上' : '从图上隐藏'" :data-testid="`twin-eye-${r.id}`"
                  @click="emit(r.state === 'hidden' ? 'restore' : 'hide', r.id)"><component :is="r.state === 'hidden' ? EyeOff : Eye" class="size-4" /></button>
        </li>
      </ul>
      <template v-if="els.length">
        <h4 class="mb-1 mt-4 px-2.5 text-xs font-medium text-muted-foreground">示意图元 · {{ els.length }}</h4>
        <ul class="space-y-0.5" aria-label="示意图元" data-testid="twin-els">
          <li v-for="d in els" :key="d.id" class="flex items-center gap-1 rounded-lg pr-1" :data-id="d.id" :class="d.id === selected && 'bg-primary-soft'">
            <button type="button" class="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-muted/60" :aria-current="d.id === selected ? 'true' : undefined" @click="emit('select', d.id, true)">
              <span class="truncate">{{ d.name }}</span><span v-if="d.tag" class="flex-none font-mono text-[11px] text-muted-foreground">{{ d.tag }}</span></button>
            <button type="button" class="inline-flex size-7 flex-none items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground" :aria-label="`删除 ${d.name}`" title="删除（可撤销）" :data-testid="`twin-el-del-${d.id}`" @click="delEl(d.id)"><Trash2 class="size-4" /></button>
          </li>
        </ul>
      </template>
      <template v-if="marks.length">
        <h4 class="mb-1 mt-4 px-2.5 text-xs font-medium text-muted-foreground">文字和区域框 · {{ marks.length }}</h4>
        <ul class="space-y-0.5" aria-label="文字和区域框" data-testid="twin-marks">
          <li v-for="m in marks" :key="m.kind + m.i" class="flex items-center gap-1 rounded-lg pr-1" :data-kind="m.kind">
            <button type="button" class="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-muted/60" @click="emit('mark-pick', { kind: m.kind, i: m.i })">
              <component :is="m.kind === 'note' ? Type : SquareDashed" class="size-3.5 flex-none text-muted-foreground" /><span class="truncate" :class="!m.text && 'text-muted-foreground'">{{ m.text || '没写标题的区域框' }}</span></button>
            <button type="button" class="inline-flex size-7 flex-none items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground" :aria-label="`删除${m.kind === 'note' ? '文字' : '区域框'} ${m.text}`" title="删除（可撤销）" :data-testid="`twin-mark-del-${m.kind}-${m.i}`" @click="emit('mark-del', { kind: m.kind, i: m.i })"><Trash2 class="size-4" /></button>
          </li>
        </ul>
      </template>
      </div>
    </div>

    <div v-else id="twin-tabpanel" role="tabpanel" aria-labelledby="twin-tab-dev" class="flex min-h-0 flex-1 flex-col" data-testid="twin-dev-props">
      <header class="border-b p-4">
        <b class="block truncate text-[15px] font-semibold">{{ dev.name }}</b>
        <p v-if="isEl" class="mt-0.5 text-xs text-muted-foreground" data-testid="twin-el-kind">示意图元 · {{ dev.type_label || dev.type }}</p>
        <p v-else class="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">本站设备 · {{ [TYPE[dev.type] || dev.type, dev.rated_kw && `${dev.rated_kw} kW`].filter(Boolean).join(' ') }}
          <a v-if="cfgUrl" :href="cfgUrl" target="_blank" rel="noopener" class="ml-auto inline-flex items-center gap-0.5 font-medium text-primary hover:underline">设备配置<ExternalLink class="size-3" /></a></p>
      </header>
      <div class="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 text-[13px]">
        <section>
          <h4 class="mb-2 text-xs font-medium text-muted-foreground">基本</h4>
          <label class="mb-2 grid grid-cols-[44px_1fr] items-center gap-2"><span>名称</span>
            <input ref="nameInput" v-model="f.name" :class="IN" data-testid="twin-name" @input="typing('name')" @keydown.enter="enter" @keydown.esc="cancel('name', $event)" @blur="editing === 'name' && done('name')" /></label>
          <label class="grid grid-cols-[44px_1fr] items-center gap-2"><span>位号</span>
            <input v-model="f.tag" :class="[IN, 'font-mono']" placeholder="不显示" data-testid="twin-tag" @input="typing('tag')" @keydown.enter="enter" @keydown.esc="cancel('tag', $event)" @blur="editing === 'tag' && done('tag')" /></label>
          <label v-if="choices.length" class="mt-2 grid grid-cols-[44px_1fr] items-center gap-2"><span>模板</span>
            <ChoiceSelect class="h-8! text-[13px]!" :model-value="tpl" :options="tplOptions" title="这台在图上用哪种图元画" data-testid="twin-template" @update:model-value="pickTpl" /></label>
          <p v-if="inner && templates" class="mt-2 text-xs leading-relaxed text-muted-foreground" data-testid="twin-template-host">这是一体机，机内的设备跟着它，不能换模板。</p>
          <p v-if="isEl" class="mt-2 text-xs leading-relaxed text-muted-foreground" data-testid="twin-name-note">示意图元是图上画的、设备台账里没有的东西，名字随便起。位号选填。</p>
          <p v-else class="mt-2 text-xs leading-relaxed text-muted-foreground" data-testid="twin-name-note">只改图上的显示。设备台账里仍叫「{{ led.name }}」。
            <button v-if="dev.name !== led.name || (dev.tag ?? '') !== (led.tag ?? '')" type="button" class="font-medium text-primary hover:underline" data-testid="twin-name-reset"
                    @click="emit('rename', selected, { name: led.name ?? '', tag: led.tag ?? '' })">恢复原名</button></p>
        </section>
        <section>
          <h4 class="mb-2 text-xs font-medium text-muted-foreground">位置</h4>
          <div class="grid grid-cols-2 gap-2">
            <label v-for="k in ['x', 'y']" :key="k" class="flex items-center gap-2"><span class="w-3 uppercase text-muted-foreground">{{ k }}</span>
              <input v-model="f[k]" type="number" step="10" :class="[IN, 'font-mono']" :data-testid="`twin-pos-${k}`" @input="typing(k)" @keydown.enter="enter" @keydown.esc="cancel(k, $event)" @blur="editing === k && done(k)" /></label>
          </div>
          <button v-if="rot !== null" type="button" class="mt-2 inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" data-testid="twin-rotate" @click="emit('rotate', [selected])">
            <RotateCw class="size-4" />旋转 90°<span v-if="rot" class="text-muted-foreground">现在 {{ rot }}°</span><kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">{{ kbd('⇧R') }}</kbd></button>
        </section>
        <section v-if="!isEl">
          <h4 class="mb-2 text-xs font-medium text-muted-foreground">在图上显示</h4>
          <!-- 文字不包 label：点字不会误触隐藏；开关用 aria-labelledby 拿名字 -->
          <div class="flex items-center gap-2"><span id="twin-show-label" class="flex-1">显示这台设备</span>
            <button type="button" role="switch" :aria-checked="!hidden.includes(selected)" aria-labelledby="twin-show-label" class="relative h-5 w-9 rounded-full bg-primary" data-testid="twin-show" @click="emit('hide', selected)">
              <span class="absolute top-0.5 right-0.5 size-4 rounded-full bg-primary-foreground shadow" /></button></div>
          <p class="mt-2 text-xs leading-relaxed text-muted-foreground">关掉后进「已隐藏」，连着它的管道一起收起。不会删设备，随时能恢复。</p>
        </section>
        <BindList v-if="binds" ref="bindList" :dev="dev" :rows="binds" :points="points" @bind="(k, r) => emit('bind', selected, k, r)" @open="emit('bind-open')" />
        <section v-else-if="vals.length" data-testid="twin-vals-box">
          <h4 class="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground"><Gauge class="size-3.5" />读数 · {{ vals.length }} 条</h4>
          <dl class="space-y-1.5" data-testid="twin-vals">
            <div v-for="v in vals" :key="v.key || v.name" class="flex gap-2"><dt class="flex-1 truncate text-muted-foreground">{{ v.label || v.name }}</dt><dd class="font-mono">{{ v.value == null ? '—' : `${fmtVal(v)} ${v.unit || ''}` }}</dd></div>
          </dl>
          <p class="mt-2 text-xs text-muted-foreground">测点清单没读到，暂时只能看。刷新页面再试。</p>
        </section>
        <BandEdit v-if="hasBand" :id="selected" :band="dev.band" @band="(id, b) => emit('band', id, b)" />
      </div>
      <footer v-if="isEl" class="flex gap-2 border-t p-3">
        <button type="button" class="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" data-testid="twin-el-dup" @click="emit('duplicate', selected)">
          <Copy class="size-4" />再来一个<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">{{ kbd('⌘D') }}</kbd></button>
        <button type="button" class="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium text-destructive-ink hover:bg-destructive/10" data-testid="twin-el-delete" @click="emit('delete', selected)">
          <Trash2 class="size-4" />删除<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">Del</kbd></button>
      </footer>
      <footer v-else class="flex gap-2 border-t p-3">
        <button type="button" class="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" data-testid="twin-hide" @click="emit('hide', selected)">
          <EyeOff class="size-4" />从图上隐藏<kbd class="rounded border px-1 font-mono text-[10.5px] text-muted-foreground">H</kbd></button>
        <button type="button" class="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-md border bg-card text-[13px] font-medium hover:bg-muted" data-testid="twin-reset" @click="emit('reset', selected)">
          <Undo2 class="size-4" />{{ hand ? '回到原来的位置' : '回到自动位置' }}</button>
      </footer>
    </div>
    </template>
  </aside>
</template>
