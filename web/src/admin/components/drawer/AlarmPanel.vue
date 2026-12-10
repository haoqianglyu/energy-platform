<script setup>
// 告警抽屉（方案 s18-design §1.4；处置 PR-J 在正文里）：头部（标题 + 级别 + 触发中 / 已恢复 + 告警编号复制）→ 正文 AlarmBody → 「查看完整详情」去 /alarms/:id。
// alarm = 列表行（或页面留住的那一条，见 views/Alarms.vue）；正文按 id 取详情。上一条 / 下一条交给页面换（emit goto）。
import { ref, computed, watch } from 'vue'
import ListDrawer from './ListDrawer.vue'
import AlarmBody from '../alarm/AlarmBody.vue'
import { SEVERITY, SEV_TONE } from '../../alarms.js'
import { conditionText } from '@/lib/alarmKinds.js'

const props = defineProps({ alarm: Object, narrow: Boolean })
defineEmits(['close', 'step', 'goto'])
const d = ref(null)
watch(() => props.alarm?.id, () => { d.value = null })
// 详情到了用详情（换到上一条 / 下一条时行上没有标题），没到用列表行
const head = computed(() => (d.value && String(d.value.id) === String(props.alarm?.id) ? d.value : props.alarm))
</script>

<template>
  <ListDrawer :open="!!alarm" kind="告警" :title="head?.title || (alarm ? `告警 ${alarm.id}` : '')" :code="alarm ? String(alarm.id) : ''" code-label="告警编号" :narrow="narrow"
    :detail-to="alarm ? `/alarms/${alarm.id}` : null" @close="$emit('close')" @step="(x) => $emit('step', x)">
    <template #status>
      <template v-if="head?.severity">
        <span class="ac-badge" :data-ac="SEV_TONE[head.severity]" data-testid="drawer-status">{{ SEVERITY[head.severity] }}</span>
        <span class="ac-badge" :data-ac="head.active ? 'destructive' : 'none'" data-testid="drawer-cond">{{ conditionText(head) }}</span>
      </template>
    </template>
    <AlarmBody v-if="alarm" :id="String(alarm.id)" :list-to="null" @loaded="(x) => (d = x)" @goto="(id) => $emit('goto', id)" />
  </ListDrawer>
</template>
