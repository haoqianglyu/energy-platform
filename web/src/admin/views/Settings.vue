<script setup>
// 平台设置（第 17 段，只给平台管理员）：一期只有「服务联系方式」能改（platform_setting 表，立即生效）；
// 其余是运行中进程的实际值，只读展示，并写明改法（改 .env 重启 / 随版本发布 / 库脚本）。保存前弹框列出原值 → 新值，记 settings.update。
import AiUsage from '../components/AiUsage.vue'
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed } from 'vue'
import { toast } from 'vue-sonner'
import { Save, Undo2 } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'
import { can, me } from '../me.js'
import { setSupport, supportLine } from '../support.js'

const data = ref(null), loadErr = ref(''), form = ref({}), asking = ref(false), busy = ref(false), saveErr = ref('')
const rw = computed(() => can('settings', 'rw'))
const aiUsage = computed(() => me.value?.role === 'platform_admin' && me.value?.features?.ai_chat_scope === true)
function apply(d) { data.value = d; form.value = Object.fromEntries(d.editable.map((e) => [e.key, e.value])) }
async function load() { try { apply(await api.settings()) } catch (e) { loadErr.value = `加载失败（${errText(e)}）` } }
load()
const PH = { 'support.name': '如：刻度云客户服务', 'support.phone': '如：400-820-1234', 'support.email': '如：service@example.com', 'support.hours': '如：工作日 9:00–18:00' }
const HINT = { 'support.phone': '数字、+、- 和空格' }
const check = (k, v) => {
  v = (v || '').trim()
  if (k === 'support.phone' && !/^[0-9+\- ]*$/.test(v)) return '只能填数字、+、- 和空格'
  if (k === 'support.email' && v && v.split('@').length !== 2) return '邮箱格式不对'
  return ''
}
const errs = computed(() => Object.fromEntries(Object.entries(form.value).map(([k, v]) => [k, check(k, v)])))
const changes = computed(() => (data.value?.editable || []).filter((e) => (form.value[e.key] || '').trim() !== e.value).map((e) => ({ ...e, next: (form.value[e.key] || '').trim() })))
const invalid = computed(() => Object.values(errs.value).some(Boolean))
const preview = computed(() => supportLine(Object.fromEntries(Object.entries(form.value).map(([k, v]) => [k.split('.')[1], (v || '').trim()]))))
const groups = computed(() => {
  const m = new Map()
  for (const r of data.value?.readonly || []) (m.get(r.group) || m.set(r.group, []).get(r.group)).push(r)
  return [...m.entries()]
})
const SOURCE = { env: '环境变量', code: '代码', db: '数据库' }
const EFFECT = { restart: '改服务器 .env 后重启 api', release: '随版本发布修改', db: '由数据库脚本维护' }
const when = (t) => (t ? new Date(t).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '')
const last = computed(() => (data.value?.editable || []).filter((e) => e.updated_at).sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0])
async function save() {
  busy.value = true; saveErr.value = ''
  try {
    const d = await api.saveSettings(Object.fromEntries(changes.value.map((c) => [c.key, c.next])))
    apply(d); setSupport(Object.fromEntries(d.editable.map((e) => [e.key.split('.')[1], e.value])))
    asking.value = false; toast.success('服务联系方式已保存，立即生效')
  } catch (e) { saveErr.value = errText(e) } finally { busy.value = false }
}
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="settings-page">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />平台设置</h1>
      <p class="mt-1 text-sm text-muted-foreground">服务联系方式可在这里修改，保存后立即生效。其余为服务当前实际运行的值，只能查看，改法见各项说明。</p>
    </div>
    <p v-if="loadErr" class="text-sm text-destructive">{{ loadErr }}</p>
    <Skeleton v-else-if="!data" class="h-72 w-full" />
    <template v-else>
      <section class="rounded-lg border" data-testid="settings-support">
        <div class="flex flex-wrap items-baseline justify-between gap-2 border-b px-5 py-4">
          <div>
            <h2 class="font-medium">服务联系方式</h2>
            <p class="mt-0.5 text-sm text-muted-foreground">显示在客户的年费许可卡片和「没有有效授权」页上；四项都留空则不显示。</p>
          </div>
          <span v-if="last" class="text-xs text-muted-foreground">最近由 {{ last.updated_by || '—' }} 修改于 {{ when(last.updated_at) }}</span>
        </div>
        <div class="grid gap-x-6 gap-y-4 px-5 py-5 sm:grid-cols-2">
          <label v-for="e in data.editable" :key="e.key" class="flex flex-col gap-1.5 text-sm">
            <span class="flex items-baseline justify-between gap-2"><span>{{ e.label }}</span><span class="text-xs text-muted-foreground">{{ HINT[e.key] || `最多 ${e.max_len} 字` }}</span></span>
            <Input v-model="form[e.key]" :maxlength="e.max_len" :placeholder="PH[e.key]" :disabled="!rw" :aria-invalid="!!errs[e.key]" :data-testid="`setting-${e.key}`" />
            <span v-if="errs[e.key]" class="text-xs text-destructive">{{ errs[e.key] }}</span>
          </label>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-3 border-t bg-muted/30 px-5 py-3 text-sm">
          <span class="min-w-0 text-muted-foreground">客户看到：<span class="text-foreground" data-testid="support-preview">{{ preview || '（不显示）' }}</span></span>
          <div v-if="rw" class="flex gap-2">
            <Button v-if="changes.length" variant="ghost" size="sm" @click="apply(data)"><Undo2 />撤销修改</Button>
            <Button size="sm" :disabled="!changes.length || invalid" data-testid="settings-save" @click="saveErr = ''; asking = true"><Save />保存设置{{ changes.length ? `（${changes.length} 项）` : '' }}</Button>
          </div>
        </div>
      </section>

      <AiUsage v-if="aiUsage" />

      <section v-for="[g, items] in groups" :key="g" class="rounded-lg border" :data-testid="`settings-group-${g}`">
        <div class="flex items-baseline justify-between gap-2 border-b px-5 py-3">
          <h2 class="font-medium">{{ g }}</h2><span class="text-xs text-muted-foreground">只读</span>
        </div>
        <dl class="divide-y">
          <div v-for="r in items" :key="r.key" class="grid gap-1 px-5 py-3 text-sm sm:grid-cols-[12rem_1fr_auto] sm:items-baseline sm:gap-4">
            <dt class="text-muted-foreground">{{ r.label }}</dt>
            <dd class="min-w-0">
              <div class="font-medium break-words">{{ r.display }}</div>
              <div v-if="r.note && r.note !== EFFECT[r.effect]" class="mt-0.5 text-xs text-muted-foreground">{{ r.note }}</div>
            </dd>
            <dd class="flex items-center gap-2 text-xs text-muted-foreground sm:justify-end">
              <Badge variant="outline" class="font-normal" :title="r.key">{{ SOURCE[r.source] || r.source }}</Badge><span>{{ EFFECT[r.effect] }}</span>
            </dd>
          </div>
        </dl>
      </section>
    </template>

    <Dialog :open="asking" :modal="false" @update:open="(o) => !busy && (asking = o)">
      <DialogContent class="sm:max-w-md" data-testid="settings-confirm">
        <DialogHeader>
          <DialogTitle>保存服务联系方式</DialogTitle>
          <DialogDescription>保存后立即生效，客户下次打开页面就会看到。这次修改会记入操作日志。</DialogDescription>
        </DialogHeader>
        <ul class="flex flex-col divide-y rounded-md border text-sm">
          <li v-for="c in changes" :key="c.key" class="grid grid-cols-[5.5rem_1fr] gap-x-3 gap-y-0.5 px-3 py-2.5">
            <span class="row-span-2 text-muted-foreground">{{ c.label }}</span>
            <span class="break-all text-muted-foreground" :class="c.value && 'line-through decoration-muted-foreground/50'">{{ c.value || '未填' }}</span>
            <span class="break-all font-medium">{{ c.next || '（清空）' }}</span>
          </li>
        </ul>
        <p v-if="saveErr" class="text-sm text-destructive">{{ saveErr }}</p>
        <DialogFooter>
          <Button variant="outline" :disabled="busy" data-testid="settings-cancel" @click="asking = false">取消</Button>
          <Button :disabled="busy" data-testid="settings-confirm-ok" @click="save">{{ busy ? '保存中…' : '确认保存' }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
