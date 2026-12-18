<script setup>
// 网关 MQTT 账号的四个危险动作：生成 / 重置开通包、作废、停用、启用。输网关编号确认；下载开通包后提示保管。
// 网关抽屉（drawer/GatewayCreds.vue）和开通包页（views/Provision.vue）共用。kind = 当前要做的动作（空 = 没开），active = 现在有有效账号。
import { ref, computed, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ConfirmDanger from './ConfirmDanger.vue'
import { api, errText } from '../api.js'
import { TOUCH } from '../models.js'

const props = defineProps({ gatewayId: { type: String, default: '' }, kind: { type: String, default: '' }, active: Boolean, offline: { type: String, default: '' }, checking: Boolean })   // offline：'disabled' 已停用 / 'waiting' 还没上线过，作废的说法不一样。checking：外面正在问这台现在有没有账号，问完才能点确认
const emit = defineEmits(['update:kind', 'done', 'failed'])   // done(动作, 接口返回)；failed(动作)：没成，外面的数据可能已经旧了
const busy = ref(false), err = ref(''), pack = ref(null)
watch(() => props.kind, (k) => { if (k) err.value = '' })
const T = {
  issue: { title: '生成开通包', ok: '生成并下载', text: '生成 MQTT 账号并下载开通包，交给现场用 install.sh 安装。' },
  reset: { title: '重置账号并下载开通包', ok: '生成并下载', text: '旧密码会被吊销，broker 重载后网关立即掉线，要用新开通包重新安装。' },
  revoke: { title: '作废开通包', ok: '作废', text: '作废后网关立即掉线、数据中断，会产生网关离线告警。恢复要重新生成开通包并到现场重装。' },
  disable: { title: '停用网关', ok: '停用', text: '从 broker 撤销该网关的账号，网关会断开、不再上报。' },
  enable: { title: '启用网关', ok: '启用', text: '恢复网关；有有效账号时直接可用。' },
}
// 关的时候文字先别变，等收起动画走完
const last = ref(T.issue)
const REVOKE = { disabled: '网关已停用，作废后这份开通包也不能再用，启用了也连不上。恢复要先启用，再重新生成开通包并到现场重装。', waiting: '作废后这份开通包不能再用；如果网关刚上线，会立即掉线。恢复要重新生成开通包并到现场重装。' }
const now = computed(() => (props.kind === 'cred' ? T[props.active ? 'reset' : 'issue'] : props.kind === 'revoke' && REVOKE[props.offline] ? { ...T.revoke, text: REVOKE[props.offline] } : T[props.kind]))
watch(now, (t) => { if (t) last.value = t }, { immediate: true })

async function act(confirm) {
  const kind = props.kind, id = props.gatewayId
  busy.value = true; err.value = ''
  try {
    let r
    if (kind === 'cred') {
      r = await api.gatewayCredentials(id, confirm)
      const url = URL.createObjectURL(r.blob), a = document.createElement('a')
      a.href = url; a.download = r.filename; document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      pack.value = { filename: r.filename, brokerSync: r.brokerSync }   // 不留住含明文的 Blob
      r = { broker_sync: { ok: r.brokerSync !== 'failed' } }
    } else r = await { revoke: api.revokeGatewayCredentials, disable: api.disableGateway, enable: api.enableGateway }[kind](id, confirm)
    emit('update:kind', ''); emit('done', kind, r)
  } catch (e) { err.value = errText(e); emit('failed', kind) } finally { busy.value = false }
}
</script>

<template>
  <ConfirmDanger :open="!!kind" :title="last.title" expect-label="网关编号" :expect="gatewayId" :busy="busy" :error="err" :description="last.text" :confirm-text="last.ok" :content-class="TOUCH" :blocked="checking"
    @update:open="(o) => !o && !busy && emit('update:kind', '')" @confirm="act"><p v-if="checking" role="status" class="text-muted-foreground" data-testid="gw-cred-checking">正在核对这台现在有没有账号…</p></ConfirmDanger>
  <Dialog :open="!!pack" @update:open="(o) => !o && (pack = null)">
    <DialogContent :class="['sm:max-w-md', TOUCH]" data-testid="gw-cred-done">
      <DialogHeader><DialogTitle>开通包已下载</DialogTitle>
        <DialogDescription>压缩包里的 MQTT 密码是明文，只出现这一次，平台只保存哈希、不能重新下载。请妥善保管，只交给安装人员；丢了只能重置。</DialogDescription></DialogHeader>
      <p class="text-sm [overflow-wrap:anywhere]">文件：<code>{{ pack?.filename }}</code></p>
      <p v-if="pack?.brokerSync === 'failed'" class="text-sm text-destructive">账号已入库但还没写到 broker，后台每分钟重试。</p>
      <DialogFooter><Button data-testid="gw-cred-done-ok" @click="pack = null">我已妥善保管</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
