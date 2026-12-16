<script setup>
// 退回旧版的确认（自动化 A 期 R7），样子同发布确认。每次打开都重新读：规则现在什么状态、现行是第几版、换过去改什么、那一版现在还能不能用。
// 照看到的说，也把看到的状态和版本带去（同发布）：刚被停用、换了版本 → 409，什么都没改，这里换成现在的情况，让他看过再点。
// at = { sid, rid, seq }：退哪条规则的哪一版。请求挂着时页面可能换成了别的规则，结果连 at 一起交回去，由搭建页认。
import { computed, ref, shallowRef, watch } from 'vue'
import { CircleX, TriangleAlert, Undo2 } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import RuleChanges from './RuleChanges.vue'
import { api } from '../../api.js'
import { INK, ruleErr } from '../../automation.js'
import { CLOSE_BIG, SHEET } from '../../twin.js'
const props = defineProps({ at: { type: Object, default: null }, onDone: { type: Function, required: true }, onFail: { type: Function, required: true } })
const emit = defineEmits(['close'])
const got = shallowRef(null), busy = ref(false), err = ref(''), shown = shallowRef(null)   // got = { r 规则, v 那一版 }；shown：关闭动画期间标题不变空
async function read(at, lead = '') {   // lead：刚才没退成的那句，这次没读到也要留着
  got.value = null
  try { const [r, v] = await Promise.all([api.rule(at.sid, at.rid), api.ruleVersion(at.sid, at.rid, at.seq)]); if (at === props.at) got.value = { r, v } } catch (e) { if (at === props.at) err.value = `${lead}${lead ? '现在的情况也' : ''}没有读到：${ruleErr(e, '读取')}` }
}
watch(() => props.at, (at) => { if (at) { shown.value = at; err.value = ''; busy.value = false; read(at) } }, { immediate: true })
const uniq = (level) => [...new Set((got.value?.v.issues || []).filter((i) => i.level === level).map((i) => i.msg))]
const errors = computed(() => uniq('error')), warns = computed(() => uniq('warn')), now = computed(() => got.value?.v.current_seq)
const same = computed(() => !!got.value && !got.value.v.changes.length)
const about = computed(() => (!got.value ? '' : `会用第 ${shown.value.seq} 版的内容发布成第 ${now.value + 1} 版，${got.value.r.status === 'disabled' ? `换掉现在的第 ${now.value} 版。这条规则停用着，退回后还是停用，启用了才开始判断。` : `马上换掉现在的第 ${now.value} 版。正在计的时间会从头算，已经开着的告警按换过的规则接着判断。`}`))
async function go() {
  const at = props.at, g = got.value
  if (busy.value || !g || errors.value.length || same.value) return
  busy.value = true; err.value = ''
  try { props.onDone(await api.rollbackRule(at.sid, at.rid, at.seq, { status: g.r.status, seq: g.v.current_seq }), at) } catch (e) {
    if (props.onFail(e, at)) return   // 已经换了别的规则
    const moved = e?.code === 'state_changed', lead = moved ? '没有退回：刚才有人改了这条规则。' : `没有退回：${ruleErr(e, '退回')}`
    err.value = moved ? `${lead}下面已经换成现在的情况，看过再决定。` : lead
    if (moved || e?.code === 'rule_invalid') await read(at, lead)
  } finally { if (at === props.at) busy.value = false }
}
</script>
<template>
  <Dialog :open="!!at" @update:open="(v) => v || busy || emit('close')">
    <DialogContent v-if="shown" :class="['sm:max-w-xl', SHEET, CLOSE_BIG]" data-testid="rollback-dialog">
      <DialogHeader><DialogTitle>退回到第 {{ shown.seq }} 版？</DialogTitle><DialogDescription data-testid="rollback-about">{{ about || '正在读这一版…' }}</DialogDescription></DialogHeader>
      <div class="flex min-w-0 flex-col gap-4 text-sm">
        <p v-if="err" class="text-destructive" role="alert" data-testid="rollback-err">{{ err }}</p>
        <Skeleton v-if="!got && (busy || !err)" class="h-32 w-full" />
        <template v-else-if="got">
          <div class="rounded-lg bg-muted/60 px-4 py-3"><div class="text-[13px] text-muted-foreground">退回后，这条规则的意思是</div><p class="mt-1 text-base leading-7 break-words" data-testid="rollback-sentence"><span v-for="([x, s], i) in got.v.parts" :key="i" :class="INK[s]">{{ x }}</span></p></div>
          <p v-if="same" data-testid="rollback-same">和现在的第 {{ now }} 版一样，不用退回。</p>
          <div v-else><div class="font-medium">和现在比，会改 {{ got.v.changes.length }} 处</div><RuleChanges :changes="got.v.changes" class="mt-2 rounded-lg border px-4 py-3" /></div>
          <div v-if="errors.length" class="flex gap-3 rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3" data-testid="rollback-blocked"><CircleX class="mt-0.5 size-4 shrink-0 text-destructive" /><div class="min-w-0"><div class="font-medium">这一版现在用不了</div><p class="mt-0.5 break-words">{{ errors.join('；') }}。设备或读数变了，要在「设置」里改好再发布。</p></div></div>
          <p v-for="x in warns" :key="x" class="flex gap-2" data-testid="rollback-warn"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" /><span class="min-w-0">{{ x }}</span></p>
          <p v-if="got.r.draft?.content" class="text-muted-foreground" data-testid="rollback-draft">没发布的草稿不受影响，还留着。</p>
        </template>
        <DialogFooter><Button variant="outline" class="max-md:h-11" :disabled="busy" @click="emit('close')">取消</Button>
          <Button v-if="!got && err && !busy" class="max-md:h-11" data-testid="rollback-retry" @click="err = ''; read(at)">重试</Button>
          <Button v-else class="max-md:h-11" data-write data-testid="rollback-ok" :disabled="busy || !got || same || !!errors.length" @click="go"><Undo2 />{{ busy ? '提交中…' : `退回到第 ${shown.seq} 版` }}</Button></DialogFooter>
      </div>
    </DialogContent>
  </Dialog>
</template>
