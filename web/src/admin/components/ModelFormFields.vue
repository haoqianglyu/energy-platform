<script setup>
// P2-05 新建型号对话框里按表单族多出的字段和按 spec_schema 生成的规格参数（规则见 ../modelForms.js）。开关关时父组件不渲染它。
// f = blankRated() 的那个对象（父组件持有，这里直接改它的字段）。
import { computed } from 'vue'
import { Input } from '@/components/ui/input'
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import { PHASE, THERMOSTAT_POINTS, specFields, rangeError } from '../modelForms.js'

const props = defineProps({ kind: { type: String, required: true }, schema: { type: Array, default: () => [] }, f: { type: Object, required: true } })
const fields = computed(() => specFields(props.kind, props.schema))
const rErr = computed(() => (props.kind === 'sensor' ? rangeError(props.f) : ''))
const seg = (on) => ['h-8 max-md:h-10 rounded-md px-3 text-sm transition-colors', on ? 'bg-background font-medium text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground']
const label = 'text-sm font-medium', field = 'flex min-w-0 flex-col gap-1.5'
</script>

<template>
  <div class="grid grid-cols-1 gap-4 sm:col-span-2 sm:grid-cols-2" :data-testid="`mf-${kind}`">
    <template v-if="kind === 'meter'">
      <div :class="field"><span :class="label">相数</span>
        <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup" aria-label="相数" data-testid="mf-phase">
          <button v-for="(t, v) in PHASE" :key="v" type="button" role="radio" :aria-checked="f.phase === v" :class="seg(f.phase === v)" :data-testid="`mf-phase-${v}`" @click="f.phase = v">{{ t }}</button></div></div>
      <div :class="field"><span :class="label">接入方式</span>
        <div class="inline-flex w-fit rounded-lg bg-muted p-1" role="radiogroup" aria-label="是否外接互感器" data-testid="mf-ct">
          <button v-for="[v, t] in [[false, '直接接入'], [true, '外接互感器']]" :key="t" type="button" role="radio" :aria-checked="f.ext_ct === v" :class="seg(f.ext_ct === v)" :data-testid="`mf-ct-${v}`" @click="f.ext_ct = v">{{ t }}</button></div>
        <p class="text-xs text-muted-foreground">外接互感器的表，配入设备时要填变比。</p></div>
    </template>
    <div v-else-if="kind === 'sensor'" :class="field" class="sm:col-span-2"><span :class="label" id="mf-range-l">量程</span>
      <div class="flex items-center gap-2" role="group" aria-labelledby="mf-range-l">
        <Input v-model="f.lo" type="number" step="any" inputmode="decimal" placeholder="下限" aria-label="量程下限" class="min-w-0 tabular-nums max-md:h-10" data-testid="mf-lo" />
        <span class="text-muted-foreground">~</span>
        <Input v-model="f.hi" type="number" step="any" inputmode="decimal" placeholder="上限" aria-label="量程上限" class="min-w-0 tabular-nums max-md:h-10" data-testid="mf-hi" /></div>
      <p v-if="rErr" class="text-xs text-destructive" role="alert" data-testid="mf-range-err">{{ rErr }}</p>
      <p v-else class="text-xs text-muted-foreground">按测点的工程单位填，如压力 0 ~ 1.6（MPa）。</p></div>
    <p v-else-if="kind === 'thermostat'" class="text-xs text-muted-foreground sm:col-span-2" data-testid="mf-thermostat-hint">
      点表发布时要有 5 个标准点：{{ THERMOSTAT_POINTS.map(([k, t]) => `${t}（${k}）`).join('、') }}。</p>
    <p v-else-if="kind === 'device'" class="text-xs text-muted-foreground sm:col-span-2" data-testid="mf-device-hint">
      新建时自动建一条默认规格{{ fields.length ? '，参数取下面填的' : '' }}；启用前要至少有一条启用的规格。</p>

    <div v-for="s in fields" :key="s.key" :class="field" :data-testid="`mf-spec-${s.key}`">
      <label :class="label" class="break-words" :for="`mf-spec-${s.key}`">{{ s.name }}<span v-if="s.unit" class="font-normal text-muted-foreground">（{{ s.unit }}）</span>
        <span v-if="!s.required" class="font-normal text-muted-foreground">（可空）</span></label>
      <ChoiceSelect v-if="s.type === 'choice'" :id="`mf-spec-${s.key}`" v-model="f.spec[s.key]" :placeholder="`选${s.name}`" :data-testid="`mf-choice-${s.key}`"
        :options="[...(s.required ? [] : [['', '不填']]), ...(s.options || []).map((o) => [o.value, o.label])]" />
      <Input v-else-if="s.type === 'number'" :id="`mf-spec-${s.key}`" v-model="f.spec[s.key]" type="number" step="any" inputmode="decimal" class="min-w-0 tabular-nums max-md:h-10" />
      <Input v-else :id="`mf-spec-${s.key}`" v-model="f.spec[s.key]" maxlength="80" class="min-w-0 max-md:h-10" /></div>
  </div>
</template>
