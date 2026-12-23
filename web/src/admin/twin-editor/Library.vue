<script setup>
// 孪生图编辑器 F1：左栏设备库（编辑器设计 §4.1 左栏、§4.3，视觉稿 f2-library）。一个滚动列表，不分页签，搜索框同时筛全部（/ 跳到搜索框）：
// 1. 未摆放（有才出现）：按住拖到画布上；点一下 = 在画布上选中并对过去（它在「未摆放」框里）。
// 2. 本站设备：按类别分组，已上图的打勾；点一下 = 在画布上选中并居中。
// 3. 示意图元：三列图标格。按住拖到画布；鼠标点一下 = 「拿起来」，再到画布上点位置（Esc 不放了）；键盘 ↵ / 空格 = 直接放在画布可见区中间（之后方向键挪）。
// 4. 栏底：已隐藏 N 台 + 恢复（1 台直接恢复，多台展开逐台恢复）。
// 搜不到：「没有找到『xx』。新设备要先在设备配置里录入」+ 设备配置 ↗（§4.7）。
// 拖动本身交给画布（grab → Canvas.startLib），这里只抛事件、不碰改动层。文字、区域框随 F3 出。
import { ref, computed, watch } from 'vue'
import { Columns2, Merge, Search, Check, Plus, EyeOff, ExternalLink, Cylinder, Funnel, RectangleHorizontal, Split, Factory, ArrowRightLeft, Box, Fan, Snowflake, Gauge, Server, Type, SquareDashed, Waypoints, AirVent } from '@lucide/vue'
import { libraryView } from './library.js'

const props = defineProps({ tool: { type: String, default: 'select' }, auto: Object, layout: Object, unplaced: { type: Array, default: () => [] }, hidden: { type: Array, default: () => [] },
  names: { type: Object, default: () => ({}) }, tiles: { type: Array, default: () => [] }, selected: String, group: { type: Array, default: () => [] },
  placing: Object, cfgUrl: String })
const emit = defineEmits(['tool', 'select', 'grab', 'arm', 'drop-key', 'restore'])
const q = ref('')
// 本站设备：自动底图里的全部 2D 设备；图上的名字（改过名的）优先，已隐藏的用隐藏前的名字
const stations = computed(() => {
  const on = new Map((props.layout?.devices || []).map((d) => [d.id, d]))
  return (props.auto?.devices || []).filter((d) => d.view !== '3d').map((d) => ({ ...d, ...(on.get(d.id) ? { name: on.get(d.id).name, tag: on.get(d.id).tag } : props.names[d.id] || {}) }))
})
const vw = computed(() => libraryView({ stations: stations.value, unplaced: props.unplaced, hidden: props.hidden, tiles: props.tiles, q: q.value }))
const ICON = { compressor: Fan, tank: Cylinder, filter: Funnel, dryer: Snowflake, joint: Split, header: RectangleHorizontal, workshop: Factory, vent: ArrowRightLeft, sensor: Gauge, meter: Gauge, controller: Server, panel: Server }
const TILE_ICON = { 'tank.vertical': Cylinder, 'filter.line': Funnel, 'dryer.refrigerated': Snowflake, 'dryer.adsorption': Columns2, 'pipe.split': Split, 'pipe.merge': Merge, 'header.air': RectangleHorizontal, 'manifold.block': Split, 'zone.workshop': Factory, 'valve.vent': ArrowRightLeft, 'header.water': Waypoints, 'zone.ahu': AirVent }
// F3b：文字、区域框不拖，点一下就是换到那个工具
const markTiles = computed(() => [{ k: 'note', label: '文字', key: 'T', icon: Type }, { k: 'area', label: '区域框', key: 'R', icon: SquareDashed }].filter((t) => t.label.includes(q.value.trim())))
const picked = (id) => id === props.selected || props.group.includes(id)

// 按住拖：交给画布；动过了的这次点击不算（不然拖回格子上松手会变成「拿起来」）
let dragged = false
function down(item, e) { if (e.button !== 0) return; dragged = false; const mv = () => { dragged = true }; addEventListener('pointermove', mv, { once: true }); addEventListener('pointerup', () => removeEventListener('pointermove', mv), { once: true }); emit('grab', item, e) }
function tileClick(t, e) {
  if (dragged) { dragged = false; return }
  // detail = 0：键盘（↵ / 空格）按的，直接放到画布可见区中间；鼠标点 = 拿起来（再点一下放下 / 取消）
  if (e.detail === 0) emit('drop-key', tileItem(t))
  else emit('arm', props.placing?.template === t.template ? null : tileItem(t))
}
const tileItem = (t) => ({ kind: 'element', template: t.template, type: t.type, label: t.label, name: t.name || t.label })
const showHidden = ref(false)
watch(() => props.hidden.length, (n) => { if (n < 2) showHidden.value = false })
function restoreClick() { if (vw.value.hidden.length === 1) emit('restore', vw.value.hidden[0].id); else showHidden.value = !showHidden.value }
const search = ref(null)
defineExpose({ focusSearch: () => { search.value?.focus(); search.value?.select() } })
const ROW = 'flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-muted/60'
</script>

<template>
  <aside class="flex w-[252px] flex-none select-none flex-col border-r bg-card" aria-label="设备库" data-testid="twin-library">
    <div class="p-3 pb-2">
      <label class="relative block">
        <span class="sr-only">搜设备、位号、图元</span>
        <Search class="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <input ref="search" v-model="q" type="search" class="h-8 w-full rounded-md border border-input bg-background pr-8 pl-8 text-[13px] outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
               placeholder="搜设备、位号、图元" data-testid="twin-lib-search" @keydown.esc.stop="q ? (q = '') : $event.target.blur()" />
        <kbd v-if="!q" class="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 rounded border px-1 font-mono text-[10.5px] text-muted-foreground">/</kbd>
      </label>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-3 pb-3" data-testid="twin-lib-list">
      <p v-if="vw.empty && !markTiles.length" class="rounded-lg border border-dashed px-3 py-4 text-[13px] leading-relaxed text-muted-foreground" role="status" data-testid="twin-lib-empty">
        没有找到「{{ q.trim() }}」。新设备要先在设备配置里录入
        <a v-if="cfgUrl" :href="cfgUrl" target="_blank" rel="noopener" class="ml-1 inline-flex items-center gap-0.5 font-medium text-primary hover:underline">设备配置<ExternalLink class="size-3" /></a>
      </p>

      <section v-if="vw.unplaced.length" class="mb-3" aria-labelledby="twin-lib-un" data-testid="twin-lib-unplaced">
        <h3 id="twin-lib-un" class="flex items-center py-1.5 text-xs font-medium text-muted-foreground">未摆放<span class="ml-auto font-mono">{{ vw.unplaced.length }}</span></h3>
        <ul class="space-y-1">
          <li v-for="r in vw.unplaced" :key="r.id">
            <button type="button" :class="[ROW, 'touch-none border border-dashed border-warning/70 bg-warning/5', picked(r.id) && 'ring-2 ring-primary/40']" :data-id="r.id"
                    :aria-label="`${r.name}，未摆放。按住拖到画布上；点一下在画布上选中`" @pointerdown="down({ kind: 'device', id: r.id }, $event)" @click="emit('select', r.id)">
              <Plus class="size-4 flex-none text-warning-ink" /><span class="truncate font-medium">{{ r.name }}</span>
              <span class="ml-auto flex-none text-[11px] text-warning-ink">拖到画布</span>
            </button>
          </li>
        </ul>
      </section>

      <section v-if="vw.groups.length" class="mb-3" aria-labelledby="twin-lib-st" data-testid="twin-lib-stations">
        <h3 id="twin-lib-st" class="flex items-center py-1.5 text-xs font-medium text-muted-foreground">本站设备<span class="ml-auto">{{ vw.placedN }} 台已上图</span></h3>
        <div v-for="g in vw.groups" :key="g.label" class="mb-1">
          <h4 class="px-2 pt-1 pb-0.5 text-[11.5px] text-muted-foreground">{{ g.label }}</h4>
          <ul class="space-y-0.5">
            <li v-for="r in g.rows" :key="r.id">
              <button type="button" :class="[ROW, picked(r.id) && 'bg-primary-soft']" :data-id="r.id" :aria-current="picked(r.id) ? 'true' : undefined" @click="emit('select', r.id)">
                <span class="flex size-6 flex-none items-center justify-center rounded-md bg-muted text-muted-foreground"><component :is="ICON[r.type] || Box" class="size-3.5" /></span>
                <span class="min-w-0 flex-1 truncate">{{ r.name }}</span>
                <span v-if="r.tag" class="flex-none font-mono text-[11px] text-muted-foreground">{{ r.tag }}</span>
                <Check v-if="r.on" class="size-3.5 flex-none text-success" aria-label="已上图" />
              </button>
            </li>
          </ul>
        </div>
      </section>

      <section v-if="vw.tiles.length || markTiles.length" aria-labelledby="twin-lib-el" data-testid="twin-lib-tiles">
        <h3 id="twin-lib-el" class="flex items-center py-1.5 text-xs font-medium text-muted-foreground">示意图元<span class="ml-auto">拖到画布</span></h3>
        <div class="grid grid-cols-3 gap-1.5">
          <button v-for="t in vw.tiles" :key="t.template" type="button" :data-template="t.template" :aria-pressed="placing?.template === t.template"
                  :aria-label="`${t.label}：按住拖到画布；点一下再到画布上点位置；按回车放到画布中间`" :title="`${t.label}（图上画的，设备台账里没有）`"
                  :class="['flex h-16 touch-none flex-col items-center justify-center gap-1 rounded-lg border bg-background text-[12px] hover:border-primary/50 hover:bg-muted/40',
                    placing?.template === t.template && 'border-primary ring-2 ring-primary/30']"
                  @pointerdown="down(tileItem(t), $event)" @click="tileClick(t, $event)">
            <component :is="TILE_ICON[t.template] || Box" class="size-5 text-muted-foreground" />{{ t.label }}</button>
          <button v-for="t in markTiles" :key="t.k" type="button" :data-tool="t.k" :aria-pressed="tool === t.k" :title="`${t.label}（${t.key}）`" :aria-label="`${t.label}：点一下，再到画布上${t.k === 'note' ? '点位置打字' : '拖出一个框'}`"
                  :class="['flex h-16 flex-col items-center justify-center gap-1 rounded-lg border bg-background text-[12px] hover:border-primary/50 hover:bg-muted/40', tool === t.k && 'border-primary ring-2 ring-primary/30']" @click="emit('tool', t.k)">
            <component :is="t.icon" class="size-5 text-muted-foreground" />{{ t.label }}</button>
        </div>
        <p class="mt-2 text-[11.5px] leading-relaxed text-muted-foreground">示意图元是图上画的、设备台账里没有的东西。本站设备不用加，录进台账就自动出现在「未摆放」。</p>
      </section>
    </div>

    <footer v-if="vw.hidden.length" class="border-t" data-testid="twin-lib-hidden">
      <ul v-if="showHidden" class="max-h-40 space-y-0.5 overflow-y-auto p-2" aria-label="已隐藏的设备">
        <li v-for="r in vw.hidden" :key="r.id" class="flex items-center gap-2 px-2 py-1 text-[13px]">
          <span class="min-w-0 flex-1 truncate text-muted-foreground line-through">{{ r.name }}</span>
          <button type="button" class="flex-none font-medium text-primary hover:underline" :aria-label="`恢复 ${r.name}`" :data-testid="`twin-lib-restore-${r.id}`" @click="emit('restore', r.id)">恢复</button>
        </li>
      </ul>
      <div class="flex items-center gap-2 px-3 py-2.5 text-[12.5px] text-muted-foreground">
        <EyeOff class="size-4 flex-none" />
        <span class="min-w-0 flex-1 truncate">已隐藏 {{ vw.hidden.length }} 台<template v-if="vw.hidden.length === 1"> · {{ vw.hidden[0].name }}</template></span>
        <button type="button" class="flex-none font-medium text-primary hover:underline" :aria-expanded="vw.hidden.length > 1 ? showHidden : undefined"
                :aria-label="vw.hidden.length === 1 ? `恢复 ${vw.hidden[0].name}` : '恢复已隐藏的设备'" data-testid="twin-lib-restore" @click="restoreClick">{{ vw.hidden.length > 1 && showHidden ? '收起' : '恢复' }}</button>
      </div>
    </footer>
  </aside>
</template>
