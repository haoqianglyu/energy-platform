<script setup>
// 看板顶部的年费许可横幅（站内提醒，不发短信 / 邮件）。规则在 src/license.js bannerFor：
// expiring ≤ 30 天只给管理类角色（≤ 7 天醒目）；宽限期、停服所有人都看到；未开通（跟进阶段，P1-08）不出横幅，不当欠费。数据来自 /api/stations 每站的 license。
import { computed } from 'vue'
import { CalendarClock, TriangleAlert, CircleSlash } from '@lucide/vue'
import { stations, stationId } from '../store.js'
import { bannerFor, BANNER_TONE } from '../license.js'
import { renewContact } from '../brand.js'
const st = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value))
const b = computed(() => bannerFor(st.value?.license, st.value?.roles || [], renewContact()))
const ICON = { notice: CalendarClock, urgent: TriangleAlert, grace: TriangleAlert, suspended: CircleSlash }
</script>

<template>
  <div v-if="b" class="ui-scope mx-6 mt-3 flex items-start gap-2.5 rounded-lg border px-4 py-2.5 text-[13px] leading-5 max-[900px]:mx-3" :class="BANNER_TONE[b.tone]"
    role="status" data-testid="license-banner" :data-tone="b.tone">
    <component :is="ICON[b.tone]" class="mt-0.5 size-4 shrink-0" />
    <p class="min-w-0"><span class="font-medium">{{ b.title }}</span><span class="mx-1.5 opacity-40 max-sm:hidden">·</span><span class="opacity-90 max-sm:block">{{ b.text }}</span></p>
  </div>
</template>
