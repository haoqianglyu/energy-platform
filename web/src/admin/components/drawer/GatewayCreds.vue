<script setup>
// 网关抽屉「MQTT 账号 / 开通包」（二期第 13 段）：账号状态、签发历史（后端只给平台 / 该项目服务商管理员，没返回就整块不出）、
// 生成 / 重置开通包、停用 / 启用（确认框和下载在 GatewayCredDialogs.vue）。只有平台管理员能操作（后端 _platform）；
// MQTT_DB_AUTH=0 时生成 / 停用都会 409 not_enabled，按钮置灰并说明原因。
import { ref, computed, watch } from 'vue'
import { KeyRound, Ban, RotateCcw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import GatewayCredDialogs from '../GatewayCredDialogs.vue'
import { api, errText } from '../../api.js'
import { canPlatformWrite } from '../../me.js'
import { stamp } from '../../ledger.js'

const props = defineProps({ gatewayId: { type: String, required: true } })
const emit = defineEmits(['changed'])
const g = ref(null), err = ref(''), dlg = ref('')
const isPlatform = computed(() => canPlatformWrite('gateways'))   // 开通包 / 启停：平台专属 + 网关写能力
async function load() {
  try { g.value = await api.gateway(props.gatewayId); err.value = '' } catch (e) { g.value = null; err.value = e.status === 403 || e.status === 404 ? '' : `账号信息加载失败（${errText(e)}）` }
}
watch(() => props.gatewayId, () => { g.value = null; load() }, { immediate: true })

const creds = computed(() => g.value?.credentials)
const active = computed(() => creds.value?.find((k) => !k.revoked_at))
const isOff = computed(() => g.value?.lifecycle === 'disabled')
const why = computed(() => {
  if (!g.value) return ''
  if (!g.value.mqtt_db_auth) return '库生成账号未开启（服务端 MQTT_DB_AUTH=0），网关仍用 .env 静态账号；开启后才能生成开通包和停用'
  if (isOff.value) return '网关已停用，启用后才能生成开通包'
  return ''
})
const brokerBad = computed(() => g.value?.broker_sync && g.value.broker_sync.ok === false)

const onDone = async () => { await load(); emit('changed') }
</script>

<template>
  <section v-if="creds" class="flex flex-col gap-3" data-testid="gw-creds">
    <h3 class="text-sm font-medium">MQTT 账号与开通包</h3>
    <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-2 text-sm">
      <dt class="text-muted-foreground">网关状态</dt><dd data-testid="gw-lifecycle">{{ g.lifecycle_name }}</dd>
      <dt class="text-muted-foreground">账号</dt>
      <dd data-testid="gw-cred-state"><template v-if="active">已签发 <span class="text-xs text-muted-foreground tabular-nums">{{ stamp(active.issued_at) }} · {{ active.issued_by || '—' }}</span></template>
        <span v-else class="text-muted-foreground">{{ g.mqtt_db_auth ? '未签发' : '使用 .env 静态账号' }}</span></dd>
      <dt class="text-muted-foreground">首次上线</dt>
      <dd data-testid="gw-first-seen"><template v-if="g.first_seen_at"><span class="tabular-nums">{{ stamp(g.first_seen_at) }}</span> <code class="text-xs text-muted-foreground">{{ g.first_seen_ip }}</code></template><span v-else class="text-muted-foreground">还没连上过</span></dd>
      <dt class="text-muted-foreground">最近 IP</dt>
      <dd data-testid="gw-last-ip"><template v-if="g.last_ip"><code class="text-xs">{{ g.last_ip }}</code> <span class="text-xs text-muted-foreground tabular-nums">{{ stamp(g.last_ip_at) }}</span></template><span v-else class="text-muted-foreground">—</span></dd>
    </dl>
    <p v-if="brokerBad" class="text-sm text-destructive" data-testid="gw-broker-bad">账号还没同步到 broker，后台每分钟重试。</p>
    <p v-if="isPlatform && why" class="rounded-md bg-muted p-2.5 text-sm text-muted-foreground" data-testid="gw-cred-blocked">{{ why }}</p>
    <div v-if="isPlatform" class="flex flex-wrap gap-2">
      <Button size="sm" variant="outline" :disabled="!!why" data-testid="gw-cred-btn" @click="dlg = 'cred'"><KeyRound />{{ active ? '重置并下载开通包' : '生成开通包' }}</Button>
      <Button v-if="isOff" size="sm" variant="outline" data-testid="gw-enable-btn" @click="dlg = 'enable'"><RotateCcw />启用</Button>
      <Button v-else size="sm" variant="outline" class="text-destructive" :disabled="!g.mqtt_db_auth" :title="g.mqtt_db_auth ? '' : '停用要从 broker 撤权，需先开启 MQTT_DB_AUTH'" data-testid="gw-disable-btn" @click="dlg = 'disable'"><Ban />停用</Button>
    </div>
    <details v-if="creds.length" class="text-sm" data-testid="gw-cred-history">
      <summary class="cursor-pointer text-muted-foreground">签发记录（{{ creds.length }}）</summary>
      <ol class="mt-2 flex flex-col gap-1">
        <li v-for="k in creds" :key="k.id" class="flex justify-between gap-2 text-xs tabular-nums"><span>{{ stamp(k.issued_at) }} · {{ k.issued_by || '—' }}</span><span :class="k.revoked_at ? 'text-muted-foreground' : ''">{{ k.revoked_at ? `已吊销 ${stamp(k.revoked_at)}` : '有效' }}</span></li>
      </ol>
    </details>
    <GatewayCredDialogs v-model:kind="dlg" :gateway-id="gatewayId" :active="!!active" @done="onDone" />
  </section>
  <p v-else-if="err" role="alert" class="text-sm text-destructive">{{ err }} <button type="button" class="underline" @click="load">重试</button></p>
</template>
