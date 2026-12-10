<script setup>
// 产品模块勾选（P1-12）：能源管理 / 设备运维，至少选一个。v-model = ['energy', 'ops'] 的子集（按这个顺序）。
// 标记已签合同、续费、改开通模块三个对话框共用；手机上每项 ≥ 40px 高、字 ≥ 14px。
import { Check } from '@lucide/vue'
import { PRODUCTS, PRODUCT_NAME, normProducts } from '../../products.js'

const props = defineProps({ modelValue: { type: Array, default: () => [] }, hint: { type: String, default: '' }, testid: { type: String, default: 'products' } })
const emit = defineEmits(['update:modelValue'])
const NOTE = { energy: '用能分析、电价与费用等', ops: '实时监控、工艺图 / 孪生、诊断报告' }
const toggle = (p, on) => emit('update:modelValue', normProducts(on ? [...props.modelValue, p] : props.modelValue.filter((x) => x !== p)))
</script>

<template>
  <fieldset class="flex flex-col gap-2 rounded-lg border p-3" :data-testid="testid">
    <legend class="px-1 font-medium">产品模块</legend>
    <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
      <label v-for="p in PRODUCTS" :key="p" :data-testid="`${testid}-${p}`"
        :class="['flex min-h-10 cursor-pointer items-start gap-2 rounded-md border px-3 py-2 transition-colors has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50',
          modelValue.includes(p) ? 'border-primary bg-primary/5' : 'hover:bg-muted']">
        <!-- 原生复选框只给读屏 / 键盘（sr-only），看得见的是旁边的方框；整块 label 都能点 -->
        <input type="checkbox" class="sr-only" :checked="modelValue.includes(p)" @change="toggle(p, $event.target.checked)" />
        <span aria-hidden="true" :class="['mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-[4px] border', modelValue.includes(p) ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-background']"><Check v-if="modelValue.includes(p)" class="size-3" /></span>
        <span class="flex min-w-0 flex-col"><span>{{ PRODUCT_NAME[p] }}</span><span class="text-xs text-muted-foreground">{{ NOTE[p] }}</span></span>
      </label>
    </div>
    <p v-if="!modelValue.length || hint" class="text-xs" :class="modelValue.length ? 'text-muted-foreground' : 'text-destructive'" :data-testid="`${testid}-hint`">{{ modelValue.length ? hint : '至少选一个模块' }}</p>
  </fieldset>
</template>
