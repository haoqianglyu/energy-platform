<script setup>
// 网关抽屉「配置下发」（二期第 13 段）：期望 / 运行版本对比、配置不一致标记、下发 / 回滚（输入网关编号二次确认）、最近 20 个任务。
// 接口 GET/POST /api/admin/gateways/{id}/config-push、config-rollback。CONFIG_PUSH 关时整组 404 → 只显示「未开启」；客户侧 403 → 整块不出。
// 有进行中的任务时每 5 秒刷新一次，进入终态就停。
import { ref, computed, watch, onUnmounted } from 'vue'
import { Send, Undo2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import ConfirmDanger from '../ConfirmDanger.vue'
import { api, errText } from '../../api.js'
import { stamp } from '../../ledger.js'
import { me, can, canPlatformWrite } from '../../me.js'

const props = defineProps({ gatewayId: { type: String, required: true } })
const PUSH_STATUS = { queued: '已排队', sent: '已发出', waiting: '等待网关上线', received: '已收到', applied: '已生效', failed: '失败', timeout: '超时', superseded: '已被新任务取代' }
const TONE = { queued: 'info', sent: 'info', waiting: 'warning', received: 'info', applied: 'success', failed: 'destructive', timeout: 'destructive', superseded: 'none' }
const LIVE = new Set(['queued', 'sent', 'waiting', 'received'])

const st = ref(null), err = ref(''), off = ref(false), hidden = ref(false)
const gw = ref(null), latest = ref(null), dlg = ref(''), busy = ref(false), actErr = ref(''), toSeq = ref(null)
let timer = null, seq = 0, dead = false
const stop = () => { clearTimeout(timer); timer = null }
async function load() {
  stop()
  try {
    const my = ++seq
    const [s, g, l] = await Promise.all([api.configPush(props.gatewayId), api.gateway(props.gatewayId).catch(() => null),
      api.gatewayConfigs(props.gatewayId, { page_size: 1 }).then((r) => ({ gid: props.gatewayId, seq: r.items?.[0]?.seq ?? null })).catch(() => null)])
    if (dead || my !== seq) return   // 卸载或换网关后迟到的响应不再续轮询（Codex 必修 1）
    st.value = s; gw.value = g; latest.value = l; err.value = ''; off.value = false
    if (st.value.pushes.some((p) => LIVE.has(p.status))) timer = setTimeout(load, 5000)
  } catch (e) {
    if (dead) return
    if (e.status === 404) off.value = true
    else if (e.status === 403) hidden.value = true
    else err.value = `下发状态加载失败（${errText(e)}）`
  }
}
watch(() => props.gatewayId, () => { st.value = null; gw.value = null; off.value = hidden.value = false; load() }, { immediate: true })
onUnmounted(() => { dead = true; stop() })

// 按钮置灰的原因：按优先级只给一条
const blocked = computed(() => {
  const s = st.value
  if (!s) return ''
  if (!s.caps_ok) return '网关程序版本过低，不支持云端下发（需要 config.v1），请先升级网关程序'
  if (!s.configd_alive) return '下发服务 configd 未运行或下发开关未开，任务不会被发出'
  // 后端前置条件提前置灰（Codex 必修 4）：yaml_managed / state_changed / first_push_by_platform
  if (gw.value?.config_source === 'yaml') return '这台网关由本机 YAML 管理（config_source=yaml），不能从平台下发；平台管理员可先「切换为平台管理」'
  if (gw.value && gw.value.lifecycle !== 'active') return `网关不是启用状态（${gw.value.lifecycle_name}），不能下发`
  return ''
})
// 只影响「下发」按钮（回滚不看）：没有提交过版本 / 最新版本已在运行（Codex 第 2 轮必修 5）
const pushWhy = computed(() => {
  if (!latest.value) return ''
  if (latest.value.seq == null) return '还没有提交过配置版本，先在「设备配置」里提交'
  if (latest.value.seq === st.value?.running_seq) return `最新版本 #${latest.value.seq} 已在运行`
  return ''
})
// 服务商首次下发要由平台做：只作提示不置灰（最近 20 条看不全历史，由后端判，Codex 第 2 轮必修 3）
const agentHint = computed(() => me.value?.role !== 'platform_admin' && st.value && !st.value.pushes.some((p) => p.status === 'applied' && p.initiator_role === 'platform'))
const live = computed(() => st.value?.pushes.find((p) => LIVE.has(p.status)))
// 回滚目标：曾经生效过、且不是当前运行的版本
const rollbackSeqs = computed(() => [...new Set((st.value?.pushes || []).filter((p) => p.status === 'applied' && p.seq !== st.value.running_seq).map((p) => p.seq))])
watch(rollbackSeqs, (v) => { if (toSeq.value == null) toSeq.value = v[0] ?? null })

async function act(confirm) {
  busy.value = true; actErr.value = ''
  try {
    if (dlg.value === 'push') await api.pushConfig(props.gatewayId, confirm)
    else await api.rollbackConfig(props.gatewayId, toSeq.value, confirm)
    dlg.value = ''; await load()
  } catch (e) { actErr.value = errText(e) } finally { busy.value = false }
}
const open = (k) => { actErr.value = ''; dlg.value = k }
const canW = computed(() => can('gateways', 'rw'))   // 下发 / 回滚：有网关写能力才显示（Codex 必修）
const canSrc = computed(() => canPlatformWrite('gateways'))   // 切换配置来源：只给平台管理员
const srcTo = computed(() => (gw.value?.config_source === 'yaml' ? 'db' : 'yaml'))
const srcOpen = ref(false)
async function actSrc(confirm) {
  busy.value = true; actErr.value = ''
  try { await api.setConfigSource(props.gatewayId, srcTo.value, confirm); srcOpen.value = false; await load() } catch (e) { actErr.value = errText(e) } finally { busy.value = false }
}
const fmtSeq = (n) => (n == null ? '—' : `#${n}`)
</script>

<template>
  <section v-if="!hidden" class="flex flex-col gap-3" :aria-busy="busy || undefined" data-testid="gw-push">
    <h3 class="text-sm font-medium">配置下发</h3>
    <p v-if="off" class="rounded-md border border-dashed p-3 text-sm text-muted-foreground" data-testid="gw-push-off">配置下发未开启（服务端 CONFIG_PUSH=0），网关继续使用本机配置。</p>
    <p v-else-if="err" role="alert" class="text-sm text-destructive">{{ err }} <button type="button" class="underline" @click="load">重试</button></p>
    <template v-else-if="st">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-2 text-sm" data-testid="gw-push-versions">
        <dt class="text-muted-foreground">期望版本</dt><dd class="tabular-nums" data-testid="gw-desired">{{ fmtSeq(st.desired_seq) }}</dd>
        <dt class="text-muted-foreground">当前运行</dt>
        <dd class="flex flex-wrap items-center gap-2 tabular-nums" data-testid="gw-running">{{ fmtSeq(st.running_seq) }}<code v-if="st.running_cfg_version" class="text-xs text-muted-foreground">{{ st.running_cfg_version.slice(0, 12) }}</code>
          <span v-if="st.drift" class="ac-badge" data-ac="warning" data-testid="gw-drift" title="期望 ≠ 运行，且没有进行中的任务；不会自动重推">配置不一致</span>
          <span v-else-if="st.desired_seq != null && st.desired_seq === st.running_seq" class="ac-badge" data-ac="success">一致</span></dd>
        <dt class="text-muted-foreground">连接</dt><dd data-testid="gw-push-conn">{{ st.online == null ? '未知' : st.online ? '在线' : '断开（下发会等网关连上后自动生效）' }}<span v-if="st.seen_at" class="ml-2 text-xs text-muted-foreground tabular-nums">{{ stamp(st.seen_at) }}</span></dd>
      </dl>
      <p v-if="blocked" class="rounded-md bg-muted p-2.5 text-sm text-muted-foreground" data-testid="gw-push-blocked">{{ blocked }}</p>
      <div v-if="canW" class="flex flex-wrap items-center gap-2" data-testid="gw-push-actions">
        <Button size="sm" :disabled="!!blocked || !!live || !!pushWhy" :title="pushWhy" data-testid="gw-push-btn" @click="open('push')"><Send />下发最新版本</Button>
        <template v-if="st.running_seq != null || rollbackSeqs.length">
          <input v-model.number="toSeq" type="number" min="1" list="gw-rb-seqs" placeholder="回滚到 #" class="h-8 w-24 rounded-md border bg-background px-2 text-sm tabular-nums" aria-label="回滚到的版本序号（必须曾经生效过）" data-testid="gw-rollback-seq" />
          <datalist id="gw-rb-seqs"><option v-for="n in rollbackSeqs" :key="n" :value="n" /></datalist>
          <Button size="sm" variant="outline" :disabled="!!blocked || !!live || !Number.isInteger(toSeq) || toSeq < 1" data-testid="gw-rollback-btn" @click="open('rollback')"><Undo2 />回滚</Button>
        </template>
        <span v-if="live" class="text-xs text-muted-foreground">有任务进行中，完成后才能再下发</span><span v-else-if="pushWhy" class="text-xs text-muted-foreground" data-testid="gw-push-why">{{ pushWhy }}</span>
        <span v-if="agentHint" class="text-xs text-muted-foreground">如果平台还没成功下发过这台网关，第一次下发要由平台来做</span>
      </div>
      <div v-if="canSrc && gw" class="flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="gw-src">
        <span>配置来源：{{ gw.config_source === 'db' ? '平台管理' : '本机 YAML' }}</span>
        <Button size="sm" variant="outline" :disabled="!!live" data-testid="gw-src-btn" @click="actErr = ''; srcOpen = true">{{ srcTo === 'db' ? '切换为平台管理（db）' : '切回本机（yaml）' }}</Button>
      </div>
      <ol class="flex flex-col divide-y rounded-md border text-sm" data-testid="gw-push-list">
        <li v-for="p in st.pushes" :key="p.id" class="flex flex-col gap-0.5 px-3 py-2" data-testid="gw-push-row">
          <div class="flex items-center justify-between gap-2">
            <span class="tabular-nums">{{ p.kind === 'rollback' ? '回滚到' : '下发' }} #{{ p.seq }}<span class="ml-2 text-xs text-muted-foreground">{{ p.initiator_role === 'agent' ? '服务商' : '平台' }}</span></span>
            <span class="ac-badge" :data-ac="TONE[p.status]" data-testid="gw-push-status">{{ PUSH_STATUS[p.status] || p.status }}</span>
          </div>
          <div class="text-xs text-muted-foreground tabular-nums">{{ stamp(p.created_at) }}<template v-if="p.attempts > 1"> · 已发布 {{ p.attempts }} 次</template></div>
          <div v-if="p.reason && (p.status === 'failed' || p.status === 'timeout')" class="text-xs text-destructive" data-testid="gw-push-reason">原因：{{ p.reason }}</div>
        </li>
        <li v-if="!st.pushes.length" class="px-3 py-4 text-center text-muted-foreground">还没有下发记录</li>
      </ol>
    </template>
    <ConfirmDanger :open="!!dlg" :title="dlg === 'push' ? '下发配置' : `回滚到 #${toSeq}`" expect-label="网关编号" :expect="gatewayId" :busy="busy" :error="actErr"
      :description="dlg === 'push' ? '把最新提交的配置版本签名后发给网关。网关试读通过才会切换，失败会自动退回旧配置。' : '把网关切回这个曾经生效过的版本。'"
      :confirm-text="dlg === 'push' ? '下发' : '回滚'" @update:open="(o) => !o && (dlg = '')" @confirm="act" />
    <ConfirmDanger :open="srcOpen" :title="srcTo === 'db' ? '切换为平台管理' : '切回本机 YAML'" expect-label="网关编号" :expect="gatewayId" :busy="busy" :error="actErr"
      :description="srcTo === 'db' ? '之后这台网关的配置由平台提交版本、签名下发；网关现场要用 cloud 模式的开通包（含平台公钥）加 --reconfigure 重新安装，装完自动重启。' : '平台不再下发配置；网关现场也要改回本机模式：用 local 模式开通包加 --reconfigure 重新安装（site.yaml 保留）并重启，否则仍按平台模式运行、收不到配置。有进行中的下发时不能切换；已下发的版本记录保留。'"
      :confirm-text="srcTo === 'db' ? '切换为平台管理' : '切回本机'" @update:open="(o) => !o && (srcOpen = false)" @confirm="actSrc" />
  </section>
</template>
