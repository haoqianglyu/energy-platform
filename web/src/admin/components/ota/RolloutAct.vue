<script setup>
// 升级任务的确认框。开始、放行、继续、取消、重试要输入版本号或网关编号；暂停只写原因，已看可以写备注。
// act = { kind, target, stage }，stage 是点开时的下一批：连点或别人先放了，后端按批号拦。
import { computed, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ConfirmDanger from '../ConfirmDanger.vue'
import { api } from '../../api.js'
import { TOUCH } from '../../models.js'
import { T_BAD, T_STATUS, otaErr, stages } from '../../ota.js'

const act = defineModel('act', { type: Object, default: null })
const props = defineProps({ rollout: { type: Object, required: true } })
const emit = defineEmits(['done'])
const text = ref(''), busy = ref(false), err = ref('')
let gen = 0
watch(act, () => { gen++; text.value = ''; err.value = ''; busy.value = false })
const kind = computed(() => act.value?.kind), gw = computed(() => act.value?.target)
const size = computed(() => stages(props.rollout.stage_sizes).find((s) => s.n === act.value?.stage)?.size)
const bad = computed(() => props.rollout.targets.filter((t) => T_BAD.has(t.status)))
const flying = computed(() => props.rollout.targets.filter((t) => t.status === 'trial').length)
const V = computed(() => props.rollout.release_version), win = computed(() => `${props.rollout.window_start} 到 ${props.rollout.window_end}`)
const C = computed(() => ({
  start: ['开始升级', `先给第 1 批的「${props.rollout.targets[0]?.name}」发升级指令，在每天 ${win.value} 之间发。升级时会重启采集，停几秒。`, '开始'],
  advance: [`放行第 ${act.value?.stage} 批`, `给这一批 ${size.value} 台网关发升级指令，在每天 ${win.value} 之间发。`, '放行'],
  resume: ['继续升级', bad.value.length ? '接着发没发的。下面这些没升成的算你看过了，不会因为它们再自动暂停；要重试的在每台后面点。' : '接着发没发的。', '继续'],
  cancel: ['取消任务', `取消后不能恢复。没发的不再发，正在下载安装的会叫停，已经升好的不退回。${flying.value ? `有 ${flying.value} 台在试运行，会自己走完。` : ''}`, '确定取消任务'],
  retry: [`重试「${gw.value?.name}」`, `重新排队，升到 ${V.value}。${props.rollout.status === 'paused' ? '任务暂停着，继续以后才发。' : ''}`, '重试'],
}[kind.value]))
const N = computed(() => ({ pause: ['暂停升级', '没发的不再发，已经发出去的会走完。', '暂停原因', '暂停'], reviewed: [`「${gw.value?.name}」看过了`, '记下你看过它升级后的数据，可以放下一批。', '备注（选填）', '确认'] }[kind.value]))
const needText = computed(() => kind.value === 'cancel' || kind.value === 'pause')
async function run(confirm) {
  const my = gen, id = props.rollout.id, t = text.value.trim(), k = kind.value
  busy.value = true; err.value = ''
  try {
    if (k === 'retry') await api.retryRolloutTarget(id, gw.value.gateway_id, { confirm })
    else if (k === 'reviewed') await api.reviewRolloutTarget(id, gw.value.gateway_id, { note: t })
    else await api.rolloutAct(id, k, { start: { confirm }, resume: { confirm }, advance: { confirm, stage: act.value.stage }, cancel: { confirm, reason: t }, pause: { reason: t } }[k])
    if (my !== gen) return
    toast.success({ start: '开始了', advance: '放行了', resume: '继续了', cancel: '已取消', retry: '重新排上了', pause: '已暂停', reviewed: '记下了' }[k])
    act.value = null
  } catch (e) { if (my === gen) err.value = otaErr(e) } finally { if (my === gen) busy.value = false; emit('done') }
}
const shut = (o) => { if (!o && !busy.value) act.value = null }
const area = 'w-full rounded-md border bg-transparent px-3 py-2 text-base md:text-sm'
</script>

<template>
  <ConfirmDanger v-if="C" :open="true" :title="C[0]" :description="C[1]" :expect="kind === 'retry' ? gw.gateway_id : V" :expect-label="kind === 'retry' ? '网关编号' : '版本号'" :confirm-text="C[2]" :busy="busy" :error="err"
    :blocked="needText && !text.trim()" :content-class="TOUCH" @update:open="shut" @confirm="run">
    <ul v-if="kind === 'resume' && bad.length" class="max-h-48 divide-y overflow-y-auto rounded-md border" data-testid="ota-a-bad"><li v-for="t in bad" :key="t.gateway_id" class="px-3 py-2"><span class="font-medium break-words">{{ t.name }}</span><span class="block text-xs text-muted-foreground">{{ T_STATUS[t.status] }}{{ t.reason ? `：${t.reason}` : '' }}</span></li></ul>
    <template v-if="kind === 'cancel'"><label for="ota-a-reason">取消原因</label><textarea id="ota-a-reason" v-model="text" rows="2" maxlength="400" :class="area" /></template>
  </ConfirmDanger>
  <Dialog v-if="N" :open="true" @update:open="shut">
    <DialogContent :class="['sm:max-w-md', TOUCH]" data-testid="ota-note">
      <DialogHeader><DialogTitle>{{ N[0] }}</DialogTitle><DialogDescription>{{ N[1] }}</DialogDescription></DialogHeader>
      <div class="flex flex-col gap-2 text-sm"><label for="ota-a-note">{{ N[2] }}</label><textarea id="ota-a-note" v-model="text" rows="2" maxlength="400" :class="area" /><p v-if="err" class="break-words text-destructive" role="alert">{{ err }}</p></div>
      <DialogFooter class="gap-2"><Button variant="outline" :disabled="busy" @click="shut(false)">关闭</Button><Button :disabled="busy || (needText && !text.trim())" data-testid="ota-note-ok" @click="run()">{{ busy ? '处理中…' : N[3] }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
