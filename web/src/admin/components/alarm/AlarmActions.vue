<script setup>
// 告警处置操作区（二期第 18 段 PR-J，方案 s18-design §1.5）：AlarmBody 只在 detail.can_write 为真时渲染，放在正文顶部。
// 确认（未确认时）、指派（未关闭时，弹窗 AssignDialog）、关闭（未关闭时：还在触发的不弹窗、不发请求，只出提示；已恢复的弹窗 CloseDialog）。
// 每个写控件带 data-write（测试用它断言巡查员 / 只读账号视角一个都没有）。写成功调 onDone(提示)，由正文统一：提示、重取详情、刷新列表当前页和顶栏的数。
// 409（提交时刚好又触发、别人先关了）调 onRefetch(提示)：重取详情，并刷新列表当前页和顶栏（状态是别人改的）。
// 本组件和两个弹窗之间、本组件和正文之间都用回调 prop 不用 emit：请求回来时这些组件可能已卸载（关了弹窗 / 抽屉、换了条），emit 会被丢掉。
// 屏蔽（PR-K，§1.6）：有 maintenance 写能力、未关闭时出「屏蔽」下拉（ShieldMenu）；触发中点关闭后的提示里也带一个。
import { ref, computed } from 'vue'
import { toast } from 'vue-sonner'
import { Check, UserRound, CircleX } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import AssignDialog from './AssignDialog.vue'
import CloseDialog from './CloseDialog.vue'
import ShieldMenu from './ShieldMenu.vue'
import { can } from '../../me.js'
import { api, errText } from '../../api.js'
import { ACTIVE_HINT } from '../../alarms.js'

const props = defineProps({ d: { type: Object, required: true }, onDone: { type: Function, required: true }, onRefetch: { type: Function, required: true } })
const acking = ref(false), assigning = ref(false), closing = ref(false), hint = ref(false)
const showHint = computed(() => hint.value && props.d.active && !props.d.closed)
const canShield = computed(() => can('maintenance', 'rw') && !props.d.closed)
async function ack() {
  acking.value = true
  try { await api.ackAlarm(props.d.id); props.onDone('已确认') } catch (e) { toast.error(`确认失败：${errText(e)}`) } finally { acking.value = false }
}
// 还在触发：不弹窗、不发请求
function askClose() { if (props.d.active) hint.value = true; else closing.value = true }
// 提交关闭时刚好又触发了（409 alarm_active）：关掉弹窗，出同一条提示，重取详情
function onActive() { closing.value = false; hint.value = true; props.onRefetch() }
function onGone(msg) { assigning.value = false; closing.value = false; props.onRefetch(msg) }
function onSaved(msg) { assigning.value = false; closing.value = false; props.onDone(msg) }
</script>

<template>
  <section class="flex flex-col gap-2" aria-label="处置" data-testid="alarm-actions">
    <div class="flex flex-wrap items-center gap-2">
      <Button v-if="!d.acked" size="sm" :disabled="acking" data-write data-testid="act-ack" @click="ack"><Check />{{ acking ? '确认中…' : '确认' }}</Button>
      <Button v-if="!d.closed" size="sm" variant="outline" data-write data-testid="act-assign" @click="assigning = true"><UserRound />{{ d.assignee ? '重新指派' : '指派' }}</Button>
      <Button v-if="!d.closed" size="sm" variant="outline" data-write data-testid="act-close" @click="askClose"><CircleX />关闭</Button>
      <ShieldMenu v-if="canShield" :alarm="d" :on-done="onDone" />
    </div>
    <div v-if="showHint" class="flex flex-wrap items-center gap-2 rounded-md border border-warning/30 bg-warning/[.07] px-3 py-2 text-sm text-warning-ink" role="status" data-testid="close-active-box">
      <span data-testid="close-active-hint">{{ ACTIVE_HINT }}</span><ShieldMenu v-if="canShield" :alarm="d" :on-done="onDone" tid="hint-shield" small />
    </div>
    <AssignDialog v-if="!d.closed" v-model:open="assigning" :alarm="d" :on-saved="onSaved" :on-gone="onGone" />
    <CloseDialog v-if="!d.closed" v-model:open="closing" :alarm="d" :on-saved="onSaved" :on-active="onActive" :on-gone="onGone" />
  </section>
</template>
