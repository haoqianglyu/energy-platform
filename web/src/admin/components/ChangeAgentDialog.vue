<script setup>
// 换服务商（平台管理员，G15 危险操作）：选新服务商 + 输入站码确认；请求体 confirm = 站码。
import { ref, watch, computed } from 'vue'
import { toast } from 'vue-sonner'
import ConfirmDanger from './ConfirmDanger.vue'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../api.js'
import { useAgentOptions } from '../agentOptions.js'

const props = defineProps({ open: Boolean, project: { type: Object, default: null } })
const emit = defineEmits(['update:open', 'saved'])
const to = ref(''), busy = ref(false), error = ref('')
const ag = useAgentOptions({ status: 'active' })   // 远程搜索（列表分页规范第 7 项）
watch(() => props.open, async (o) => {
  if (!o) return
  to.value = ''; error.value = ''
  ag.search('')
})
// 远程搜索（remote）：后端按名称 / 编码 / 联系人命中，选项不再按显示名本地过滤；编码作提示，按编码搜到的也看得出为什么命中
const opts = ag.options(to, (a) => ({ value: a.id, label: a.name, hint: a.code }), (a) => a.id !== props.project?.agent?.id)
async function go(confirm) {
  busy.value = true; error.value = ''
  try {
    const p = await api.changeProjectAgent(props.project.id, +to.value, confirm)
    toast.success(`已把「${props.project.name}」换到 ${p.agent.name}`); emit('saved', p); emit('update:open', false)
  } catch (e) { error.value = errText(e) } finally { busy.value = false }
}
</script>

<template>
  <ConfirmDanger v-if="project" :open="open" :expect="project.code" expect-label="站码" :busy="busy" :error="error" :blocked="!to"
    :title="`换掉「${project.name}」的服务商？`" confirm-text="换服务商"
    description="换完立即生效：原服务商的管理员马上看不到这个项目，项目上的客户账号和数据不变。"
    @update:open="emit('update:open', $event)" @confirm="go">
    <label for="change-agent-to" class="text-sm">换到</label>
    <Combobox id="change-agent-to" v-model="to" :options="opts" placeholder="选择服务商…" search-placeholder="搜索服务商…" empty="没有匹配的服务商" remote data-testid="change-agent-to" @search="ag.search" />
    <p class="text-xs text-muted-foreground">现在属于 {{ project.agent?.name }}</p>
  </ConfirmDanger>
</template>
