<script setup>
// 发布确认（设计图 4）。发布的就是打开时看到的那一份（带 draft_rev，别人又改过 → 409；带看到的状态和版本，刚被停用、回滚 → 409）。
// at = { sid, rid }：给哪一次打开的规则开的。请求挂着时页面可能换成了别的规则，结果连 at 一起交回去，由搭建页认。
// 结果用回调 prop（同 DisableRuleDialog）：请求挂着时弹窗可能已经关掉，emit 会丢。onFail 返回 true = 搭建页接手了。
import { computed, ref, watch } from 'vue'
import { TriangleAlert, Upload } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import RuleChanges from './RuleChanges.vue'
import { api } from '../../api.js'
import { INK, oneLine, ruleErr } from '../../automation.js'
import { CLOSE_BIG, SHEET } from '../../twin.js'
const open = defineModel('open', { type: Boolean, required: true })
const props = defineProps({ rule: { type: Object, default: null }, at: { type: Object, default: null }, rev: { type: Number, required: true }, said: { type: Array, default: null }, changes: { type: Array, default: null },
  warns: { type: Array, required: true }, onDone: { type: Function, required: true }, onFail: { type: Function, required: true } })
const note = ref(''), busy = ref(false), err = ref('')
watch(open, (v) => { if (v) { note.value = ''; err.value = ''; busy.value = false } })
const next = computed(() => (props.rule?.seq || 0) + 1), long = computed(() => [...oneLine(note.value)].length > 200)
const about = computed(() => (props.rule.seq ? (props.rule.status === 'disabled' ? `这条规则现在停用着，发布后会一起启用，按第 ${next.value} 版从头开始判断。` : `发布后马上替换第 ${props.rule.seq} 版。正在计的时间会从头算，已经开着的告警按新规则接着判断。`) : '发布后马上开始判断。'))
async function go() {
  if (busy.value || long.value) return
  const at = props.at, { name } = props.rule, mine = () => at === props.at
  busy.value = true; err.value = ''
  try { props.onDone(await api.publishRule(at.sid, at.rid, props.rev, props.rule, oneLine(note.value)), at) } catch (e) { if (!props.onFail(e, at, name)) err.value = ruleErr(e, '发布') } finally { if (mine()) busy.value = false }
}
</script>
<template>
  <Dialog :open="open" @update:open="(v) => { if (v || !busy) open = v }">
    <DialogContent v-if="rule" :class="['sm:max-w-xl', SHEET, CLOSE_BIG]" data-testid="publish-dialog">
      <DialogHeader><DialogTitle>{{ rule.seq ? `把草稿发布为第 ${next} 版？` : `发布「${rule.name}」？` }}</DialogTitle><DialogDescription data-testid="publish-about">{{ about }}</DialogDescription></DialogHeader>
      <form class="flex min-w-0 flex-col gap-4 text-sm" @submit.prevent="go">
        <div class="rounded-lg bg-muted/60 px-4 py-3"><div class="text-[13px] text-muted-foreground">发布后，这条规则的意思是</div><p class="mt-1 text-base leading-7 break-words" data-testid="publish-sentence"><span v-for="([x, s], i) in said" :key="i" :class="INK[s]">{{ x }}</span></p></div>
        <div v-if="changes?.length"><div class="font-medium">比第 {{ rule.seq }} 版改了 {{ changes.length }} 处</div><RuleChanges :changes="changes" class="mt-2 rounded-lg border px-4 py-3" /></div>
        <ul v-if="warns.length" class="flex flex-col gap-2" data-testid="publish-warns"><li v-for="x in warns" :key="x" class="flex gap-2"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" /><span class="min-w-0">{{ x }}</span></li></ul>
        <div class="flex gap-3 rounded-lg border border-warning/50 bg-warning/10 px-4 py-3"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" /><div><div class="font-medium">这条规则的告警暂时不会发通知</div><p class="mt-0.5 text-muted-foreground">通知方式待定。告警会显示在告警中心，要自己去看。</p></div></div>
        <label class="flex flex-col gap-1.5"><span>备注 <span class="text-muted-foreground">（可以不填）</span></span><Input v-model="note" placeholder="比如：客户说 3 分钟太敏感" class="max-md:h-11" :aria-invalid="long || undefined" data-testid="publish-note" /></label>
        <p v-if="err || long" class="text-destructive" role="alert" data-testid="publish-err">{{ err || '备注最多 200 个字' }}</p>
        <DialogFooter><Button type="button" variant="outline" class="max-md:h-11" :disabled="busy" @click="open = false">取消</Button><Button type="submit" class="max-md:h-11" :disabled="busy || long" data-testid="publish-ok"><Upload />{{ rule.seq ? `发布第 ${next} 版` : '发布' }}</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
</template>
