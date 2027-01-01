<script setup>
// 网关抽屉「低频网关」（开关 UC100_SPLIT，只给平台管理员）：只接 LoRa 设备的网关一两分钟才来一批数据，登记实际周期后按 3 倍周期判离线。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api, errText } from '../../api.js'
import { me, canPlatformWrite } from '../../me.js'
import { uc100On } from '../../devcfg.js'

const props = defineProps({ gatewayId: { type: String, required: true } })
const emit = defineEmits(['changed'])
const show = computed(() => uc100On(me.value) && canPlatformWrite('gateways'))
const cur = ref(undefined), val = ref(''), err = ref(''), busy = ref(false)   // cur：undefined = 还没读到，null = 没登记
let seq = 0
const take = (r) => { cur.value = r.low_freq_period_s ?? null; val.value = cur.value ?? '' }
async function load() {
  const my = ++seq
  if (!show.value) return
  try { const r = await api.gateway(props.gatewayId); if (my === seq) { take(r); err.value = '' } } catch (e) { if (my === seq) err.value = errText(e) }
}
watch(() => props.gatewayId, () => { cur.value = undefined; load() }, { immediate: true })
onBeforeUnmount(() => { seq++ })
const bad = computed(() => !/^\d+$/.test(String(val.value)) || +val.value < 31 || +val.value > 600)
async function save(period_s) {
  const my = ++seq
  busy.value = true; err.value = ''
  try { const r = await api.setLowFreq(props.gatewayId, period_s); if (my === seq) { take(r); emit('changed') } } catch (e) { if (my === seq) err.value = errText(e) } finally { if (my === seq) busy.value = false }
}
</script>

<template>
  <section v-if="show" class="flex flex-col gap-2 text-sm" data-testid="drawer-low-freq">
    <h3 class="font-medium">低频网关</h3>
    <p class="text-muted-foreground">{{ cur ? `每 ${cur} 秒来一批数据，超过 ${cur * 3} 秒没有新数据才算离线。` : '只接 LoRa 设备、一两分钟才来一批数据的网关在这里登记周期，免得在线、离线来回跳。有线网关不要填。' }}</p>
    <div class="flex flex-wrap items-center gap-2">
      <Input v-model="val" inputmode="numeric" class="w-40 tabular-nums max-md:h-10 max-md:w-48 max-md:text-base" placeholder="周期（31–600 秒）" aria-label="上报周期（秒）" data-testid="low-freq-input" :disabled="busy || cur === undefined" :aria-invalid="val !== '' && bad" />
      <Button size="sm" class="max-md:h-10" :disabled="busy || bad || +val === cur" data-testid="low-freq-save" @click="save(+val)">保存</Button>
      <Button v-if="cur" size="sm" variant="ghost" class="max-md:h-10" :disabled="busy" data-testid="low-freq-clear" @click="save(null)">取消登记</Button>
    </div>
    <p v-if="err" class="text-destructive" role="alert">{{ err }}<Button v-if="cur === undefined" variant="link" class="h-10 px-2" @click="load">重试</Button></p>
  </section>
</template>
