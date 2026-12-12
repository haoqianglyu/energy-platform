<script setup>
// P2-11c 设备别名（设备配置页签的「别名」）：AI 问询按别名找设备。手工加的和问答里学来的（标「学习」）都能删；
// 不进网关配置，保存即生效，YAML 管理的、已移出的设备也能加。只读账号只看列表。
// 换设备（或关掉再开）时 seq 变：在途的读 / 加 / 删晚到不写进这一轮的列表；加 / 删晚到时开着的还是同一台就重读一次。
import { ref, watch } from 'vue'
import { Plus, Trash2 } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'
import { checkAlias, aliasErrText } from '../alias.js'
import { DIALOG_TOUCH } from '../devcfg.js'

const props = defineProps({ device: { type: Object, default: null }, projectId: { type: Number, required: true }, editable: { type: Boolean, default: false } })
const emit = defineEmits(['close'])
const items = ref(null), loadErr = ref(''), text = ref(''), addErr = ref(''), adding = ref(false), deleting = ref(null)
let seq = 0, wseq = 0   // wseq：本轮列表上落过几次写（重读的结果早于某次写时作废重读，Codex r3）
const failText = (e) => aliasErrText(e, errText)

async function load() {
  const my = ++seq, d = props.device
  items.value = null; loadErr.value = ''; text.value = ''; addErr.value = ''; adding.value = false; deleting.value = null
  if (!d) return
  try { const r = await api.deviceAliases(props.projectId, d.id); if (my === seq) items.value = r.items }
  catch (e) { if (my === seq) loadErr.value = failText(e) }
}
// 只重读列表：输入框里正在写的不清、本轮在途的加 / 删不作废（Codex r2）；note = 要告诉用户的那句（之前那次写的结果）
async function reloadList(note = '') {
  const my = seq, did = props.device?.id, w0 = wseq
  if (note) addErr.value = note
  try {
    const r = await api.deviceAliases(props.projectId, did)
    if (my !== seq || props.device?.id !== did) return
    if (w0 !== wseq) return reloadList(note)   // 读的途中这里又加 / 删过：这份是旧快照，再读一次
    items.value = r.items
  } catch (e) { if (my === seq && props.device?.id === did && !note) addErr.value = failText(e) }
}
watch(() => props.device?.id, load, { immediate: true })

// 写请求晚到（关掉再开同一台、或开着别的设备时）：这一轮的列表不是写之前读的，不能自己拼；若现在开着的还是同一台，重读一次（Codex r1）
const settle = (did, note = '') => { if (props.device?.id === did) reloadList(note) }
async function add() {
  if (adding.value || !items.value) return
  const { value, error } = checkAlias(text.value, items.value)
  addErr.value = error; if (error) return
  const my = seq, did = props.device.id, raw = text.value; adding.value = true
  try {
    const a = await api.addDeviceAlias(props.projectId, did, value); if (my !== seq) return settle(did)
    wseq++; items.value = [...items.value.filter((x) => x.id !== a.id), a]   // 重读的快照里可能已有这条（Fable 建议）
    if (text.value === raw) text.value = ''   // 等回包时又改了输入框：留着新写的（Codex r3）
  }
  catch (e) { if (my === seq) addErr.value = failText(e); else settle(did, `刚才添加「${value}」没成功：${failText(e)}`) }
  finally { if (my === seq) adding.value = false }
}
async function remove(a) {
  if (deleting.value) return
  const my = seq, did = props.device.id; deleting.value = a.id; addErr.value = ''
  try { await api.deleteDeviceAlias(props.projectId, did, a.id); if (my !== seq) return settle(did); wseq++; items.value = items.value.filter((x) => x.id !== a.id) }
  catch (e) {
    if (my !== seq) settle(did, `刚才删除「${a.alias}」没成功：${failText(e)}`)
    // 只有后端明说「这台设备没有这个别名」才当成已被删（Opus r1 建议 1）；AI 问询关了、设备看不到也是 404，那时不下结论，重读（Codex r2）
    else if (e?.status === 404 && /没有这个别名/.test(e.detail || '')) { wseq++; items.value = items.value.filter((x) => x.id !== a.id); addErr.value = `别名「${a.alias}」已不存在（可能别人刚删掉）` }
    else { addErr.value = `删除「${a.alias}」没成功：${failText(e)}`; if (e?.status === 404) reloadList() }
  }
  finally { if (my === seq) deleting.value = null }
}
</script>

<template>
  <Dialog :open="!!device" :modal="false" @update:open="(o) => !o && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', DIALOG_TOUCH]" data-testid="alias-dialog">
      <DialogHeader><DialogTitle class="[overflow-wrap:anywhere]">别名 · {{ device?.code }}</DialogTitle>
        <DialogDescription>AI 问询按别名找设备，保存即生效，不用提交版本。</DialogDescription></DialogHeader>
      <p v-if="loadErr" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="alias-load-error">{{ loadErr }}</p>
      <Skeleton v-else-if="!items" class="h-20 w-full" data-testid="alias-loading" />
      <p v-else-if="!items.length" class="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground" data-testid="alias-empty">还没有别名</p>
      <ul v-else class="flex flex-col divide-y rounded-md border" data-testid="alias-list">
        <li v-for="a in items" :key="a.id" class="flex min-h-10 items-center gap-2 py-1 pl-3 pr-1 text-sm" data-testid="alias-item">
          <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">{{ a.alias }}</span>
          <Badge v-if="a.source === 'learned'" variant="secondary" class="shrink-0" data-testid="alias-learned">学习</Badge>
          <Button v-if="editable" variant="ghost" size="icon" class="size-10 shrink-0 text-muted-foreground hover:text-destructive md:size-8" :disabled="!!deleting || adding"
            :aria-label="`删除别名 ${a.alias}`" data-testid="alias-delete" @click="remove(a)"><Trash2 /></Button>
        </li>
      </ul>
      <form v-if="editable && items" class="flex gap-2" @submit.prevent="add">
        <Input v-model="text" placeholder="如：1 号冷机、东边那台空压机" class="h-10 min-w-0 flex-1 md:h-9" aria-label="新别名" :aria-invalid="!!addErr" :aria-describedby="addErr ? 'alias-error' : undefined" data-testid="alias-input" @input="addErr = ''" />
        <Button type="submit" class="h-10 shrink-0 md:h-9" :disabled="adding || !!deleting" data-testid="alias-add"><Plus />添加</Button>
      </form>
      <p v-if="addErr" class="text-sm text-destructive [overflow-wrap:anywhere]" id="alias-error" role="alert" data-testid="alias-error">{{ addErr }}</p>
    </DialogContent>
  </Dialog>
</template>
