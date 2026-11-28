<script setup>
// 指派弹窗（方案 s18-design §1.5）：打开时才取候选人（GET /api/admin/alarms/{id}/assignees，PR-F），列出显示名和角色中文名；
// 已有负责人时多一项「取消指派」（提交 null；后端不校验候选人，所以候选人取失败时这一项照样能选）。422 invalid_assignee → 「对方已不能处置这个项目的告警，请重新选」并重取候选人。
// 409 alarm_closed（别人先关了）→ onGone，由操作区关弹窗、重取详情。
// 结果用回调 prop（onSaved / onGone）而不是 emit：请求挂着时弹窗可以关、抽屉可以关或换条，回来时本组件可能已卸载，emit 会被丢掉。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../../api.js'
import { ROLE_NAME, personName } from '../../alarms.js'

const props = defineProps({ open: Boolean, alarm: { type: Object, required: true }, onSaved: { type: Function, required: true }, onGone: { type: Function, required: true } })
const emit = defineEmits(['update:open'])
const NONE = 'none'
const cands = ref(null), loadErr = ref(''), to = ref(''), busy = ref(false), err = ref('')
let seq = 0
async function loadCands() {
  const my = ++seq
  cands.value = null; loadErr.value = ''
  try { const r = await api.alarmAssignees(props.alarm.id); if (my === seq) cands.value = r } catch (e) { if (my === seq) loadErr.value = errText(e) }
}
watch(() => props.open, (o) => { if (!o) return; to.value = ''; err.value = ''; loadCands() }, { immediate: true })
const opts = computed(() => [
  ...(props.alarm.assignee ? [{ value: NONE, label: '取消指派', hint: '不再指定负责人' }] : []),
  ...(cands.value || []).map((c) => ({ value: String(c.id), label: c.display_name || c.login, hint: ROLE_NAME[c.role] || c.role })),
])
async function save() {
  busy.value = true; err.value = ''
  const id = to.value === NONE ? null : Number(to.value)
  try {
    await api.assignAlarm(props.alarm.id, id)
    const who = opts.value.find((o) => o.value === to.value)?.label
    props.onSaved(id == null ? '已取消指派' : who ? `已指派给 ${who}` : '已指派')
  } catch (e) {
    if (e?.status === 422 && e.code === 'invalid_assignee') { err.value = '对方已不能处置这个项目的告警，请重新选'; to.value = ''; loadCands() }
    else if (e?.status === 409 && e.code === 'alarm_closed') props.onGone('这条告警已被关闭')
    else err.value = errText(e)
  } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="assign-dialog">
      <DialogHeader>
        <DialogTitle>指派负责人</DialogTitle>
        <DialogDescription>{{ alarm.title }}。只能指派给在这个项目上能处置告警的人。<template v-if="personName(alarm.assignee)">现在的负责人：{{ personName(alarm.assignee) }}。</template></DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-2 text-sm">
        <label for="assign-to" class="text-sm">负责人</label>
        <Combobox id="assign-to" v-model="to" :options="opts" :disabled="!cands && !(loadErr && alarm.assignee)" :placeholder="cands ? '选择负责人…' : loadErr ? '候选人加载失败' : '加载候选人…'" search-placeholder="搜索姓名…" empty="没有可指派的人" data-write data-testid="assign-to" />
        <p v-if="loadErr" class="text-xs text-destructive" data-testid="assign-load-error">候选人加载失败：{{ loadErr }} <button type="button" class="underline underline-offset-4" @click="loadCands">重试</button></p>
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="assign-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" data-testid="assign-cancel" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!to || busy" data-write data-testid="assign-save" @click="save">{{ busy ? '提交中…' : '确定' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
