<script setup>
// 项目详情头部的三段式阶段条（P1-08）：跟进 → 已签合同 → 已交付，带各段日期。
// 按钮只给平台管理员（产品决策：签约会触发许可和计费）：跟进阶段「标记已签合同」，已签合同「标记已交付」；其他角色只看阶段条。
// 合同编号只有平台 / 本服务商的接口里有（客户侧后端已裁）：没有值就整行不出，不留空标签。
// 跟进超过提醒天数（后端 lead_overdue，天数是后端配置）标出来，只提醒，不自动处理。
import { ref, computed } from 'vue'
import { Check, FileSignature, PackageCheck, TriangleAlert } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import StageDialog from './StageDialog.vue'
import { canPlatformWrite } from '../me.js'
import { bjDay } from '@/format.js'
import { STAGE, STAGE_KEYS, leadText } from '../stage.js'

const props = defineProps({ project: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const dlg = ref(null)
const at = computed(() => Math.max(0, STAGE_KEYS.indexOf(props.project.stage)))
const canMark = computed(() => canPlatformWrite('projects'))
const steps = computed(() => {
  const p = props.project
  return STAGE_KEYS.map((k, i) => ({ k, t: STAGE[k], done: i < at.value, cur: i === at.value,
    sub: k === 'lead' ? (p.stage === 'lead' ? leadText(p) || (p.stage_since ? `${bjDay(p.stage_since)} 起` : '') : '')
      : k === 'signed' ? p.signed_on || '' : p.delivered_on || '' }))
})
const action = computed(() => (!canMark.value ? null : props.project.stage === 'lead' ? 'sign' : props.project.stage === 'signed' ? 'deliver' : null))
function done(r) { dlg.value = null; emit('changed', r) }
</script>

<template>
  <section class="flex flex-col gap-3 rounded-lg border px-4 py-3 sm:flex-row sm:items-center sm:gap-6" data-testid="stage-bar" :data-stage="project.stage">
    <ol class="grid min-w-0 flex-1 grid-cols-3 gap-2" aria-label="项目阶段">
      <li v-for="(s, i) in steps" :key="s.k" class="flex min-w-0 items-start gap-2" :aria-current="s.cur ? 'step' : undefined" :data-testid="`stage-step-${s.k}`">
        <span class="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border text-xs tabular-nums"
          :class="s.done ? 'border-primary bg-primary text-primary-foreground' : s.cur ? 'border-primary text-primary ring-3 ring-primary/15' : 'text-muted-foreground'">
          <Check v-if="s.done" class="size-3" /><template v-else>{{ i + 1 }}</template></span>
        <span class="flex min-w-0 flex-col">
          <span class="text-sm" :class="s.cur ? 'font-medium text-foreground' : s.done ? 'text-foreground' : 'text-muted-foreground'">{{ s.t }}</span>
          <span v-if="s.sub" class="text-xs tabular-nums text-muted-foreground [overflow-wrap:anywhere]" :data-testid="`stage-sub-${s.k}`">{{ s.sub }}</span>
        </span>
      </li>
    </ol>
    <div v-if="project.lead_overdue || project.contract_no || action" class="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
      <span v-if="project.stage === 'lead' && project.lead_overdue" class="inline-flex items-center gap-1 text-[var(--ui-warning-ink)]" data-testid="stage-overdue">
        <TriangleAlert class="size-3.5" />跟进超过提醒天数</span>
      <span v-if="project.contract_no" class="text-muted-foreground" data-testid="stage-contract">合同编号 <span class="font-mono text-foreground [overflow-wrap:anywhere]">{{ project.contract_no }}</span></span>
      <Button v-if="action === 'sign'" size="sm" class="max-md:h-10" data-testid="stage-sign" @click="dlg = 'sign'"><FileSignature />标记已签合同</Button>
      <Button v-else-if="action === 'deliver'" size="sm" class="max-md:h-10" data-testid="stage-deliver" @click="dlg = 'deliver'"><PackageCheck />标记已交付</Button>
    </div>
    <StageDialog :mode="dlg" :project="project" @close="dlg = null" @done="done" @stale="emit('changed', null)" />
  </section>
</template>
