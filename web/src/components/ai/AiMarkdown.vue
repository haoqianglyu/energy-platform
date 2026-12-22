<script setup>
// AI 回答正文。和来源对得上的「数字 + 单位」可以点（定位到来源那一行）；对不上的（模型自己算的差值、百分比）保持普通正文。
import { computed, h } from 'vue'
import { useMediaQuery } from '@vueuse/core'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { inline, parseBlocks } from './markdown.js'
import { matchSource } from './sourceMatch.js'

const props = defineProps({ text: { type: String, default: '' }, sources: { type: Array, default: () => [] }, at: { type: Number, default: 0 } })   // at = 提问的时刻：正文里的「昨天」从它算
const emit = defineEmits(['locate'])
const blocks = computed(() => parseBlocks(props.text))
// 手机上正文里的数点得着，但不算按钮（行内的字做不到 40 px 高）：同样的内容点下面整行的「来源」也看得到
const narrow = useMediaQuery('(max-width: 600px)')
/** 列表、表格上面那行小标题，或以冒号结尾的话：里面说了是哪台、哪天的，下面各行接着用 */
const lead = (i) => { const p = blocks.value[i - 1], s = p?.t === 'h' ? p.text : p?.t === 'p' ? p.lines.at(-1) : ''; return s && (p.t === 'h' || /[:：]\s*$/.test(s)) ? `${s}\n` : '' }
const Inline = ({ s, plain, before = '' }) => {   // before = 这段字前面的话：数字说的是哪台、哪天要看它
  const segs = inline(s).map((x) => ({ ...x }))
  const ctx = segs.map((_, i) => before + segs.slice(0, i).map((x) => x.s).join(''))
  return segs.map((x, i) => {
    const at = x.n ? matchSource(props.sources, x.n, x.u, ctx[i], props.at || undefined, segs.slice(i + 1).map((y) => y.s).join('')) : null
    let body = x.s
    if (at) {
      body = h(narrow.value ? 'span' : 'button', { ...(narrow.value ? {} : { type: 'button', title: '看来源' }), class: [plain ? 'ai-num-plain' : 'aiv', 'ai-num'], 'data-testid': 'ai-num', onClick: () => emit('locate', at) }, x.s)
      const next = segs[i + 1], punct = next && !next.n && /^[，。；、：）！？]/.exec(next.s)?.[0]   // 后面的标点跟着数走，不单独落到下一行开头
      if (punct) { next.s = next.s.slice(1); body = h('span', { class: 'whitespace-nowrap' }, [body, punct]) }
    }
    return x.b ? h('strong', { class: 'font-semibold' }, [body]) : body
  })
}
/** 表格第一列（设备名）：手机上只在「（」前面折，变成两行，好让后面的数都露出来 */
const Name = ({ s }) => { const k = s.indexOf('（'); return k > 0 && s.length <= 24 ? [h('span', { class: 'whitespace-nowrap' }, s.slice(0, k)), h('wbr'), h('span', { class: 'whitespace-nowrap' }, s.slice(k))] : s }
Name.props = ['s']
Inline.props = ['s', 'plain', 'before']
</script>
<template>
  <div class="ai-md text-sm leading-[1.7] break-words max-[600px]:text-[15px]">
    <template v-for="(b, i) in blocks" :key="i">
      <p v-if="b.t === 'p'"><template v-for="(l, k) in b.lines" :key="k"><br v-if="k"><Inline :s="l" :before="b.lines.slice(0, k).join('\n')" /></template></p>
      <h4 v-else-if="b.t === 'h'" class="font-semibold">{{ b.text }}</h4>
      <component :is="b.t" v-else-if="b.t !== 'table'" :start="b.start" class="space-y-1 pl-5" :class="b.t === 'ul' ? 'list-disc' : 'list-decimal tabular-nums'">
        <li v-for="(x, k) in b.items" :key="k" class="marker:text-muted-foreground"><Inline :s="x" :before="lead(i)" /></li>
      </component>
      <div v-else data-testid="ai-table" class="ai-tb overflow-hidden rounded-md border">
        <Table class="text-[13px]">
          <TableHeader class="bg-muted/50"><TableRow class="hover:bg-transparent">
            <TableHead v-for="(c, k) in b.head" :key="k" class="h-auto px-2.5 max-[600px]:px-2 py-1.5 text-xs font-normal text-muted-foreground" :class="b.num[k] && 'text-right'">{{ c.replace(/\*\*/g, '') }}</TableHead>
          </TableRow></TableHeader>
          <TableBody><TableRow v-for="(r, j) in b.rows" :key="j" class="hover:bg-transparent">
            <TableCell v-for="(c, k) in r" :key="k" class="px-2.5 py-1.5 max-[600px]:px-2" :class="b.num[k] ? 'text-right tabular-nums' : k ? 'whitespace-normal' : c.length > 24 ? 'min-w-24 whitespace-normal' : 'max-[600px]:whitespace-normal'"><Name v-if="!k && !/\*\*/.test(c)" :s="c" /><Inline v-else :s="c" :plain="true" :before="`${lead(i)}${r[0]} ${b.head[k]} `" /></TableCell>
          </TableRow></TableBody>
        </Table>
      </div>
    </template>
  </div>
</template>
<style scoped>
.ai-md > * + *{margin-top:10px}
.ai-md > h4:not(:first-child){margin-top:16px}
.ai-md > h4 + *{margin-top:4px}
.ai-tb :is(th,td):first-child{position:sticky;left:0;background:var(--ui-background)}
.ai-tb th:first-child{background:color-mix(in srgb,var(--ui-muted) 50%,var(--ui-background))}
.ai-num{border:0;cursor:pointer;line-height:1.35;padding-block:0}
:root[data-theme="dark"] .ai-num.aiv{background:color-mix(in srgb,var(--vbg) 70%,transparent)}
.ai-num-plain{padding:0;background:none;font:inherit;color:inherit}
.ai-num:hover{text-decoration:underline;text-underline-offset:3px}
.ai-num:focus-visible{outline:2px solid var(--ui-ring);outline-offset:1px}
</style>
