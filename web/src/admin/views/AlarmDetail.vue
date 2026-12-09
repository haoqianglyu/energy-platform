<script setup>
// 告警完整详情（/alarms/:id，方案 s18-design §1.4）：从看板跳过来、分享链接用。正文同抽屉（AlarmBody）；403 / 404 由正文显示「告警不存在，或不在你的范围内」。
// 处置（PR-J）在正文里；完整页没有列表，写成功后正文自己重取详情和顶栏的数。上一条 / 下一条换地址。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from '@lucide/vue'
import AlarmBody from '../components/alarm/AlarmBody.vue'
import { SEVERITY, SEV_TONE } from '../alarms.js'
import { conditionText } from '@/lib/alarmKinds.js'

const route = useRoute(), router = useRouter()
const id = computed(() => String(route.params.id))
const d = ref(null)
const cur = computed(() => (d.value && String(d.value.id) === id.value ? d.value : null))
</script>

<template>
  <div class="flex max-w-3xl flex-col gap-6" data-testid="alarm-detail">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground" data-testid="alarm-detail-back" @click="router.push('/alarms')"><ArrowLeft class="size-4" />告警中心</button>
    <div v-if="cur" class="flex flex-wrap items-center gap-2">
      <h1 class="flex min-w-0 items-center gap-3 font-serif text-2xl font-semibold tracking-tight break-all" data-testid="alarm-detail-title"><TitleIcon />{{ cur.title }}</h1>
      <span class="ac-badge" :data-ac="SEV_TONE[cur.severity]">{{ SEVERITY[cur.severity] }}</span>
      <span class="ac-badge" :data-ac="cur.active ? 'destructive' : 'none'" data-testid="alarm-detail-cond">{{ conditionText(cur) }}</span>
      <span class="text-sm text-muted-foreground">告警编号 <span class="font-mono text-[13px]">{{ cur.id }}</span></span>
    </div>
    <AlarmBody :id="id" @loaded="(x) => (d = x)" @goto="(x) => router.push(`/alarms/${x}`)" />
  </div>
</template>
