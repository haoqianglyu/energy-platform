<script setup>
// 网关抽屉「MQTT 账号 / 开通包」（二期第 13 段）：账号状态、签发历史（后端只给平台 / 该项目服务商管理员，没返回就整块不出）、
// 生成 / 重置开通包（下载 zip，明文密码只此一次）、停用 / 启用。只有平台管理员能操作（后端 _platform）；
// MQTT_DB_AUTH=0 时生成 / 停用都会 409 not_enabled，按钮置灰并说明原因。
import { ref, computed, watch } from 'vue'
import { KeyRound, Ban, RotateCcw } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ConfirmDanger from '../ConfirmDanger.vue'
import { api, errText } from '../../api.js'
import { canPlatformWrite } from '../../me.js'
import { stamp } from '../../ledger.js'

const props = defineProps({ gatewayId: { type: String, required: true } })
const emit = defineEmits(['changed'])
const g = ref(null), err = ref(''), dlg = ref(''), busy = ref(false), actErr = ref(''), done = ref(null)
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

async function act(confirm) {
  busy.value = true; actErr.value = ''
  try {
    if (dlg.value === 'cred') {
      const r = await api.gatewayCredentials(props.gatewayId, confirm)
      const url = URL.createObjectURL(r.blob), a = document.createElement('a')
      a.href = url; a.download = r.filename; document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      done.value = { filename: r.filename, brokerSync: r.brokerSync }   // 不留住含明文的 Blob
    } else if (dlg.value === 'disable') await api.disableGateway(props.gatewayId, confirm)
    else await api.enableGateway(props.gatewayId, confirm)
    dlg.value = ''; await load(); emit('changed')
  } catch (e) { actErr.value = errText(e) } finally { busy.value = false }
}
const open = (k) => { actErr.value = ''; dlg.value = k }
const TITLE = { cred: '', disable: '停用网关', enable: '启用网关' }
</script>

<template>
  <section v-if="creds" class="flex flex-col gap-3" :aria-busy="busy || undefined" data-testid="gw-creds">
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
      <Button size="sm" variant="outline" :disabled="!!why" data-testid="gw-cred-btn" @click="open('cred')"><KeyRound />{{ active ? '重置并下载开通包' : '生成开通包' }}</Button>
      <Button v-if="isOff" size="sm" variant="outline" data-testid="gw-enable-btn" @click="open('enable')"><RotateCcw />启用</Button>
      <Button v-else size="sm" variant="outline" class="text-destructive" :disabled="!g.mqtt_db_auth" :title="g.mqtt_db_auth ? '' : '停用要从 broker 撤权，需先开启 MQTT_DB_AUTH'" data-testid="gw-disable-btn" @click="open('disable')"><Ban />停用</Button>
    </div>
    <details v-if="creds.length" class="text-sm" data-testid="gw-cred-history">
      <summary class="cursor-pointer text-muted-foreground">签发记录（{{ creds.length }}）</summary>
      <ol class="mt-2 flex flex-col gap-1">
        <li v-for="k in creds" :key="k.id" class="flex justify-between gap-2 text-xs tabular-nums"><span>{{ stamp(k.issued_at) }} · {{ k.issued_by || '—' }}</span><span :class="k.revoked_at ? 'text-muted-foreground' : ''">{{ k.revoked_at ? `已吊销 ${stamp(k.revoked_at)}` : '有效' }}</span></li>
      </ol>
    </details>
    <ConfirmDanger :open="!!dlg" :title="dlg === 'cred' ? (active ? '重置账号并下载开通包' : '生成开通包') : TITLE[dlg]" expect-label="网关编号" :expect="gatewayId" :busy="busy" :error="actErr"
      :description="dlg === 'cred' ? (active ? '旧密码会被吊销，broker 重载后网关立即掉线，要用新开通包重新安装。' : '生成 MQTT 账号并下载开通包，交给现场用 install.sh 安装。') : dlg === 'disable' ? '从 broker 撤销该网关的账号，网关会断开、不再上报。' : '恢复网关；有有效账号时直接可用。'"
      :confirm-text="dlg === 'cred' ? '生成并下载' : dlg === 'disable' ? '停用' : '启用'" @update:open="(o) => !o && (dlg = '')" @confirm="act" />
    <Dialog :open="!!done" @update:open="(o) => !o && (done = null)">
      <DialogContent class="sm:max-w-md" data-testid="gw-cred-done">
        <DialogHeader><DialogTitle>开通包已下载</DialogTitle>
          <DialogDescription>压缩包里的 MQTT 密码是明文，只出现这一次，平台只保存哈希、不能重新下载。请妥善保管，只交给安装人员；丢了只能重置。</DialogDescription></DialogHeader>
        <p class="text-sm">文件：<code>{{ done?.filename }}</code></p>
        <p v-if="done?.brokerSync === 'failed'" class="text-sm text-destructive">账号已入库但还没写到 broker，后台每分钟重试。</p>
        <DialogFooter><Button data-testid="gw-cred-done-ok" @click="done = null">我已妥善保管</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </section>
  <p v-else-if="err" role="alert" class="text-sm text-destructive">{{ err }} <button type="button" class="underline" @click="load">重试</button></p>
</template>
