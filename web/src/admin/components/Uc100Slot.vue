<script setup>
// 一个 UC100 接几块电表时选「第几块」（开关 UC100_SPLIT）：每块表占 10 个通道，第 1 / 2 / 3 块从 1 / 11 / 21 开始。
// 用接口配过别的起点的，照实列出来，不悄悄改掉。添加、编辑、移回三处共用。
import { computed } from 'vue'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { uc100Slots } from '../devcfg.js'

const v = defineModel({ type: [Number, String], default: '' })
const opts = computed(() => uc100Slots(v.value))
const val = computed({ get: () => (v.value === '' || v.value == null ? '' : String(v.value)), set: (x) => { v.value = +x } })
</script>

<template>
  <Select v-model="val"><SelectTrigger class="w-full max-md:h-10!" aria-label="第几块表" data-testid="uc100-slot"><SelectValue placeholder="选第几块" /></SelectTrigger>
    <SelectContent><SelectItem v-for="o in opts" :key="o.value" :value="String(o.value)" class="max-md:min-h-10">{{ o.label }}</SelectItem></SelectContent></Select>
</template>
