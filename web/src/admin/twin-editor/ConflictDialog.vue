<script setup>
// 孪生图编辑器 E2：冲突弹窗（编辑器设计 §3.4，视觉稿 m4-conflict）。存草稿遇到 409 时弹。
// kind = 'draft'：对方存了草稿 → 先不保存，继续编辑（默认，焦点在它上面）/ 放弃我的，载入对方的 / 用我的覆盖（红）。
// kind = 'published' | 'discarded'：对方已把草稿发布了 / 丢弃了（草稿接口上两种长得一样，编辑器再读一次状态接口分开）→
// 载入第 N 版（或「也丢掉我的」）/ 把我的改动存成新草稿；「先不保存」仍保留在第一行，Esc 关窗等同于它。
// 动作：keep 关窗（顶栏保持提醒）；load 整份重新载入（撤销栈清空）；overwrite 带 409 里的 draft_rev 再存。
import { ref, computed } from 'vue'
import { User, Users, Clock, Download, Upload, Info, ExternalLink } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { agoText, serverNow } from '@/lib/fresh.js'
import { shortTime } from '../twin.js'

const props = defineProps({ open: Boolean, info: Object, mine: Object, pubSeq: Number, theirsUrl: String, busy: Boolean })
const emit = defineEmits(['keep', 'load', 'overwrite'])
const keepBtn = ref(null)
const ago = (t) => { const s = t ? (serverNow() - new Date(t)) / 1000 : 0; return s < 60 ? '刚才' : s < 3600 ? agoText(s) : shortTime(t) }
const hhmm = (t) => (t ? shortTime(t).slice(6) : '')
const who = computed(() => props.info?.by || '别人')
const title = computed(() => ({ draft: '别人刚改过这张图', published: `${who.value} 刚把草稿发布成了第 ${props.info?.seq} 版`, discarded: `${who.value} 刚丢弃了草稿` }[props.info?.kind]))
const opts = computed(() => {
  const k = props.info?.kind, n = props.mine?.count || 0
  const mineNew = { act: 'overwrite', icon: Upload, b: '把我的改动存成新草稿', s: k === 'published' ? `你这份是从第 ${props.pubSeq ?? '—'} 版改出来的，发布它会盖掉第 ${props.info.seq} 版里对方的改动` : '你的改动存成一份新草稿', btn: '存成新草稿' }
  return [{ act: 'keep', icon: Clock, b: '先不保存，继续编辑', s: '你的改动留在这台电脑上，顶栏保持提醒，之后再决定', btn: '继续编辑', rec: true },
    ...(k === 'draft' ? [{ act: 'load', icon: Download, b: '放弃我的，载入对方的', s: `你这 ${n} 处改动会丢掉`, btn: '载入对方的' },
      { act: 'overwrite', icon: Upload, b: '用我的覆盖', s: `${who.value}${props.info.theirs?.changes ? `那 ${props.info.theirs.changes} 处改动` : '那份草稿里的改动'}会被盖掉，找不回来`, btn: '用我的覆盖', danger: true }]
      : [{ act: 'load', icon: Download, b: k === 'published' ? `载入第 ${props.info?.seq} 版` : '也丢掉我的', s: `你这 ${n} 处改动会丢掉`, btn: k === 'published' ? '载入' : '丢掉我的' }, mineNew])]
})
const focusKeep = (e) => { e.preventDefault(); keepBtn.value?.[0]?.$el?.focus?.() }
</script>

<template>
  <Dialog :open="open" @update:open="(o) => !o && emit('keep')">
    <DialogContent class="gap-0 p-0 sm:max-w-[560px]" data-testid="twin-conflict" @open-auto-focus="focusKeep">
      <DialogHeader class="px-6 pt-6 text-left">
        <DialogTitle class="font-serif text-[19px] font-semibold">{{ title }}</DialogTitle>
        <DialogDescription class="text-[13.5px] leading-relaxed">
          <template v-if="info?.kind === 'draft'">{{ who }}在 {{ ago(info?.at) }}保存了草稿，你这边是在那之前打开的。两份不能自动合并，选一种处理：</template>
          <template v-else>你这边还有 {{ mine?.count || 0 }} 处改动没保存。选一种处理：</template>
        </DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-2.5 px-6 pt-4">
        <div v-if="info?.kind === 'draft'" class="mb-1.5 grid grid-cols-2 gap-2.5 text-[12.5px]">
          <div class="rounded-[10px] border border-primary/35 bg-primary-soft px-3.5 py-3"><b class="flex items-center gap-1.5 text-[13.5px]"><User class="size-4" />你的（还没保存）</b>
            <p class="mt-1 leading-relaxed text-muted-foreground">{{ mine?.count }} 处改动{{ mine?.summary ? `：${mine.summary}` : '' }}<br>从 {{ hhmm(mine?.since) }} 开始改</p></div>
          <div class="rounded-[10px] border bg-card px-3.5 py-3"><b class="flex items-center gap-1.5 text-[13.5px]"><Users class="size-4" />{{ who }}的（已保存）</b>
            <p class="mt-1 leading-relaxed text-muted-foreground">{{ info.theirs?.changes ? `${info.theirs.changes} 处改动${info.theirs.summary ? `：${info.theirs.summary}` : ''}` : '改了哪些没读到' }}<br>{{ hhmm(info.at) }} 保存
              <a :href="theirsUrl" target="_blank" rel="noopener" class="inline-flex items-center gap-0.5 font-medium text-primary hover:underline" data-testid="twin-conflict-theirs">看看对方的<ExternalLink class="size-3" /></a></p></div>
        </div>
        <div v-for="o in opts" :key="o.b" class="flex items-center gap-3 rounded-[10px] border bg-card px-3.5 py-2.5" :class="o.rec && 'border-primary shadow-[inset_0_0_0_1px_var(--ui-primary)]'">
          <span class="inline-flex size-[30px] flex-none items-center justify-center rounded-lg" :class="o.rec ? 'bg-primary text-primary-foreground' : o.danger ? 'bg-destructive/10 text-destructive-ink' : 'bg-muted text-muted-foreground'"><component :is="o.icon" class="size-4" /></span>
          <div class="min-w-0 flex-1"><b class="block text-[13.5px] font-semibold">{{ o.b }}</b><span class="text-[12.5px] text-muted-foreground">{{ o.s }}</span></div>
          <Button :ref="o.rec ? (c) => (keepBtn = [c]) : undefined" size="sm" :variant="o.rec ? 'default' : 'outline'" :disabled="busy && !o.rec"
            :class="o.danger && 'border-destructive/40 text-destructive-ink hover:bg-destructive/10'" :data-testid="`twin-conflict-${o.act}`" @click="emit(o.act)">{{ o.btn }}</Button>
        </div>
      </div>
      <p class="flex items-center gap-1.5 px-6 pt-4 pb-6 text-[12.5px] text-muted-foreground"><Info class="size-3.5" />
        {{ info?.kind === 'published' ? `线上已经换成第 ${info.seq} 版` : pubSeq ? `发布过的第 ${pubSeq} 版不受影响，客户看到的没变` : '客户看到的没变' }}</p>
    </DialogContent>
  </Dialog>
</template>
