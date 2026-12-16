<script setup>
// 网关抽屉「程序升级」：支不支持远程升级、两个槽位的版本、最近几次升级。只看不操作。开关关、不是平台管理员时整块不出。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { Button } from '@/components/ui/button'
import { api } from '../../api.js'
import { me } from '../../me.js'
import { subTime } from '../../modelReview.js'
import { T_LIVE, T_STATUS, T_TONE, archText, otaErr, otaOn } from '../../ota.js'

const props = defineProps({ gatewayId: { type: String, required: true } })
const d = ref(null), err = ref(''), all = ref(false)
let seq = 0, timer = null
async function load() {
  clearTimeout(timer)
  const my = ++seq
  if (!otaOn(me.value)) return
  try {
    const r = await api.gatewayOta(props.gatewayId)
    if (my !== seq) return
    d.value = r; err.value = ''
    if (r.history.some((x) => T_LIVE.has(x.status))) timer = setTimeout(load, 10000)
  } catch (e) {
    if (my !== seq) return
    err.value = otaErr(e, '没收到服务器的回复')
    if (d.value) timer = setTimeout(load, 10000)      // 看着的时候断了一次，接着刷
  }
}
watch(() => props.gatewayId, () => { d.value = null; err.value = ''; load() }, { immediate: true })
onBeforeUnmount(() => { seq++; clearTimeout(timer) })
const support = computed(() => (d.value.caps_ok ? '支持' : !d.value.sw_version ? '还不知道，网关没报过版本' : '不支持：程序太旧，或这台网关上没打开远程升级'))
const shown = computed(() => (all.value ? d.value.history : d.value.history.slice(0, 5)))
</script>

<template>
  <section v-if="otaOn(me)" class="flex flex-col gap-3 text-sm" data-testid="drawer-ota">
    <h3 class="font-medium">程序升级</h3>
    <p v-if="err" class="text-destructive" role="alert">加载失败：{{ err }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
    <template v-if="d">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-2">
        <dt class="text-muted-foreground">远程升级</dt><dd data-testid="drawer-ota-support">{{ support }}</dd>
        <template v-if="d.arch"><dt class="text-muted-foreground">架构</dt><dd>{{ archText(d.arch, d.python) }}</dd></template>
        <template v-if="d.ota.prev"><dt class="text-muted-foreground">上一版本</dt><dd class="tabular-nums">{{ d.ota.prev }}，出问题时会退回到它</dd></template>
      </dl>
      <ul v-if="d.history.length" class="flex flex-col divide-y rounded-md border" data-testid="drawer-ota-history">
        <li v-for="x in shown" :key="x.rollout_id" class="flex flex-col gap-0.5 px-3 py-2">
          <span class="flex items-center justify-between gap-3"><RouterLink :to="`/gateway-ota/${x.rollout_id}`" class="inline-flex min-h-10 items-center tabular-nums underline underline-offset-4">{{ x.from_version || '—' }} → {{ x.to_version }}</RouterLink><span class="ac-badge shrink-0" :data-ac="T_TONE[x.status]">{{ T_STATUS[x.status] || x.status }}</span></span>
          <span v-if="x.finished_at || x.reason" class="text-xs break-words text-muted-foreground">{{ [subTime(x.finished_at), x.reason].filter(Boolean).join('，') }}</span>
        </li>
      </ul>
      <p v-else class="text-muted-foreground">还没有远程升级过。</p>
      <Button v-if="!all && d.history.length > 5" variant="ghost" class="h-10 w-fit" @click="all = true">看全部 {{ d.history.length }} 次</Button>
    </template>
  </section>
</template>
