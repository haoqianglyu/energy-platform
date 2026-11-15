<script setup>
// 换代理商（平台管理员，G15 危险操作）：选新代理商 + 输入站码确认；请求体 confirm = 站码。
import { ref, watch, computed } from 'vue'
import { toast } from 'vue-sonner'
import ConfirmDanger from './ConfirmDanger.vue'
import { api, errText } from '../api.js'

const props = defineProps({ open: Boolean, project: { type: Object, default: null } })
const emit = defineEmits(['update:open', 'saved'])
const agents = ref([]), to = ref(''), busy = ref(false), error = ref('')
watch(() => props.open, async (o) => {
  if (!o) return
  to.value = ''; error.value = ''
  if (!agents.value.length) agents.value = await api.agents().catch(() => [])
})
const opts = computed(() => agents.value.filter((a) => a.status === 'active' && a.id !== props.project?.agent?.id))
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
    :title="`换掉「${project.name}」的代理商？`" confirm-text="换代理商"
    description="换完立即生效：原代理商的管理员马上看不到这个项目，项目上的客户账号和数据不变。"
    @update:open="emit('update:open', $event)" @confirm="go">
    <label for="change-agent-to" class="text-sm">换到</label>
    <select id="change-agent-to" v-model="to" data-testid="change-agent-to" class="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/30">
      <option value="" disabled>选择代理商…</option>
      <option v-for="a in opts" :key="a.id" :value="a.id">{{ a.name }}</option>
    </select>
    <p class="text-xs text-muted-foreground">现在属于 {{ project.agent?.name }}</p>
  </ConfirmDanger>
</template>
