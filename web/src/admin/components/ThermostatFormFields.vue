<script setup>
// 添加设备 · 房间温控器那套（P2-04b，开关 CATEGORY_FORMS）：选房间（区域，后端必填 form.area_id）。
// 「一次加一层楼」：选楼层、填房号范围（最多 50 间），对话框按 categoryForms.floorPlan 的规则逐间调现有配入接口；这里显示规则、预览和每间的结果。
// 区域接口在用电分类开关（ENERGY_CONFIG）后面：关着时选不了房间，说清楚、不让配。
import { computed } from 'vue'
import { Input } from '@/components/ui/input'
import TickBox from './TickBox.vue'
import { areaTree } from '../energy.js'
import { BATCH_MAX } from '../categoryForms.js'

const form = defineModel('form', { type: Object, required: true })
const batch = defineModel('batch', { type: Object, required: true })   // { on, floor, from, to }
const props = defineProps({ refs: { type: Object, required: true }, showArea: Boolean, rows: { type: Array, default: () => [] }, run: { type: Array, default: null }, hasUnit: Boolean, disabled: Boolean })
const SEL = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-2 text-sm shadow-xs disabled:cursor-not-allowed disabled:opacity-50 max-md:h-10 max-md:text-base dark:bg-input/30'
const label = 'mb-1.5 block text-xs text-muted-foreground'
const areas = computed(() => areaTree(props.refs.areas))
const ST = { wait: '等待', run: '配入中…', ok: '已配入', fail: '失败', stop: '没配（已停止）' }
const TONE = { ok: 'text-emerald-700 dark:text-emerald-400', fail: 'text-destructive', stop: 'text-amber-700 dark:text-amber-400' }
</script>

<template>
  <fieldset :disabled="disabled" class="grid min-w-0 grid-cols-1 gap-3 border-t pt-4 disabled:opacity-60 sm:grid-cols-2" data-testid="thermo-form">
    <p v-if="!showArea" class="text-xs text-amber-700 sm:col-span-2 dark:text-amber-400" data-testid="tf-no-area">温控器要选房间，房间在「用电分类」的区域里；这个项目还没打开用电分类，暂时不能配温控器。</p>
    <template v-else>
      <TickBox class="text-sm sm:col-span-2" :checked="batch.on" :disabled="disabled" data-testid="tf-batch" @change="batch.on = $event.target.checked">一次加一层楼<span class="text-xs text-muted-foreground">最多 {{ BATCH_MAX }} 台</span></TickBox>
      <div v-if="!batch.on" class="sm:col-span-2"><label :class="label" for="add-room">房间</label>
        <select id="add-room" v-model="form.area_id" :class="SEL" data-testid="tf-room">
          <option value="" disabled>选房间（区域）</option><option v-for="a in areas" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select></div>
      <template v-else>
        <div class="sm:col-span-2"><label :class="label" for="add-floor">楼层</label>
          <select id="add-floor" v-model="batch.floor" :class="SEL" data-testid="tf-floor">
            <option value="" disabled>选楼层（房间是它的下级区域）</option><option v-for="a in areas" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select></div>
        <div><label :class="label" for="add-from">起始房号</label><Input id="add-from" v-model="batch.from" inputmode="numeric" placeholder="如 301" class="tabular-nums max-md:h-10 max-md:text-base" data-testid="tf-from" /></div>
        <div><label :class="label" for="add-to">结束房号</label><Input id="add-to" v-model="batch.to" inputmode="numeric" placeholder="如 320" class="tabular-nums max-md:h-10 max-md:text-base" data-testid="tf-to" /></div>
        <p class="text-xs text-muted-foreground sm:col-span-2 [overflow-wrap:anywhere]" data-testid="tf-rule">上面的位号当前缀、名称当后缀：301 房 → 位号「前缀-301」、名称「301 名称」；房间 = 楼层下名称就是房号的区域{{ hasUnit ? '；从站地址从上面填的起逐间加 1' : '' }}。</p>
        <p v-if="rows.length && !run" class="text-xs sm:col-span-2 [overflow-wrap:anywhere]" data-testid="tf-preview">将配入 {{ rows.length }} 台：{{ rows[0].code }}{{ rows.length > 1 ? ` … ${rows.at(-1).code}` : '' }}{{ rows[0].unit_id != null ? `，地址 ${rows[0].unit_id}${rows.length > 1 ? `–${rows.at(-1).unit_id}` : ''}` : '' }}</p>
      </template>
    </template>
  </fieldset>
  <ol v-if="run" class="flex max-h-64 flex-col gap-1 overflow-y-auto rounded-md border p-2 text-xs" data-testid="tf-progress">
    <li v-for="r in run" :key="r.room" class="flex min-w-0 gap-2" :data-testid="`tf-row-${r.room}`"><span class="shrink-0 font-mono">{{ r.code }}</span>
      <span :class="['min-w-0 [overflow-wrap:anywhere]', TONE[r.st]]">{{ ST[r.st] }}{{ r.err ? `：${r.err}` : '' }}</span></li>
  </ol>
</template>
