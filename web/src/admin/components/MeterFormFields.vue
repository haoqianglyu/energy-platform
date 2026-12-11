<script setup>
// 添加设备 · 电表那套多出来的字段（P2-04a，开关 CATEGORY_FORMS）：接线方式、互感器变比，加上第一期就在添加对话框里的用电配置（EnergyFields）。
// 接线方式按型号相数给选项（单相只有一种，直接选上）；型号外接互感器时变比必填，明确不外接的不出变比，没填的老型号变比选填（同 newco/category_forms.py）。
// 设备已配入、只差用电配置时（created），接线方式和变比跟着设备部分一起置灰，用电配置照旧能改（disabled / busy 分开）。
import { computed } from 'vue'
import { Input } from '@/components/ui/input'
import EnergyFields from './EnergyFields.vue'
import { WIRING, wiringOptions, ctError } from '../categoryForms.js'

const form = defineModel('form', { type: Object, required: true })
const energy = defineModel('energy', { type: Object, required: true })
const props = defineProps({ rated: { type: Object, default: () => ({}) }, refs: { type: Object, required: true }, showEnergy: Boolean, disabled: Boolean, busy: Boolean })
const SEL = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-2 text-sm shadow-xs disabled:cursor-not-allowed disabled:opacity-50 max-md:h-10 max-md:text-base dark:bg-input/30'
const label = 'mb-1.5 block text-xs text-muted-foreground'
const PHASE = { '1P': '单相', '3P': '三相' }   // 只认这两种（同 WIRING 的选项）；别的串（老型号手填的）不提示，免得和三种接线方式都给的说法对不上
const opts = computed(() => wiringOptions(props.rated))
const extCt = computed(() => props.rated?.ext_ct)
const ctErr = computed(() => (form.value.ct_ratio === '' ? '' : ctError(form.value.ct_ratio, extCt.value)))
</script>

<template>
  <fieldset :disabled="disabled" class="grid min-w-0 grid-cols-1 gap-3 border-t pt-4 disabled:opacity-60 sm:grid-cols-2" data-testid="meter-form">
    <div><label :class="label" for="add-wiring">接线方式</label>
      <select id="add-wiring" v-model="form.wiring" :class="SEL" data-testid="mf-wiring">
        <option value="" disabled>选接线方式</option>
        <option v-for="k in opts" :key="k" :value="k">{{ WIRING[k] }}（{{ k }}）</option></select>
      <span v-if="PHASE[rated?.phase]" class="mt-1 block text-xs text-muted-foreground" data-testid="mf-phase">型号是{{ PHASE[rated.phase] }}表</span></div>
    <div v-if="extCt !== false"><label :class="label" for="add-ct">互感器变比{{ extCt === true ? '' : '（选填）' }}</label>
      <Input id="add-ct" v-model="form.ct_ratio" type="number" inputmode="decimal" min="0" step="any" placeholder="如 200/5 填 40" class="tabular-nums max-md:h-10 max-md:text-base"
        :aria-invalid="!!ctErr" data-testid="mf-ct" />
      <span v-if="ctErr" class="mt-1 block text-xs text-destructive" data-testid="mf-ct-err">{{ ctErr }}</span>
      <span v-else class="mt-1 block text-xs text-muted-foreground">{{ extCt === true ? '型号外接互感器，必填' : '型号没写是否外接互感器，外接的才填' }}</span></div>
    <p v-else class="self-end text-xs text-muted-foreground" data-testid="mf-no-ct">型号直接接入，不用填互感器变比</p>
  </fieldset>
  <section v-if="showEnergy" class="flex flex-col gap-2 border-t pt-4" data-testid="add-energy">
    <h4 class="text-sm font-medium">用电配置 <span class="text-xs font-normal text-muted-foreground">选填，配入后立即生效</span></h4>
    <EnergyFields v-model:form="energy" :refs="refs" :disabled="busy" /></section>
</template>
