<script setup>
// AI 回答正文。和来源对得上的「数字 + 单位」可以点（定位到来源那一行）；对不上的（模型自己算的差值、百分比）保持普通正文。
import { computed, h } from 'vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { inline, parseBlocks } from './markdown.js'
import { matchSource } from './chat.js'

const props = defineProps({ text: { type: String, default: '' }, sources: { type: Array, default: () => [] } })
const emit = defineEmits(['locate'])
const blocks = computed(() => parseBlocks(props.text))
const Inline = ({ s, plain }) => inline(s).map((x) => {
  const at = x.n ? matchSource(props.sources, x.n, x.u) : null
  const body = at ? h('button', { type: 'button', class: [plain ? 'ai-num-plain' : 'aiv', 'ai-num'], title: '看来源', 'data-testid': 'ai-num', onClick: () => emit('locate', at) }, x.s) : x.s
  return x.b ? h('strong', { class: 'font-semibold' }, body) : body
})
Inline.props = ['s', 'plain']
</script>
<template>
  <div class="ai-md text-sm leading-[1.7] break-words max-[600px]:text-[15px]">
    <template v-for="(b, i) in blocks" :key="i">
      <p v-if="b.t === 'p'"><template v-for="(l, k) in b.lines" :key="k"><br v-if="k"><Inline :s="l" /></template></p>
      <h4 v-else-if="b.t === 'h'" class="font-semibold">{{ b.text }}</h4>
      <component :is="b.t" v-else-if="b.t !== 'table'" :start="b.start" class="space-y-1 pl-5" :class="b.t === 'ul' ? 'list-disc' : 'list-decimal tabular-nums'">
        <li v-for="(x, k) in b.items" :key="k" class="marker:text-muted-foreground"><Inline :s="x" /></li>
      </component>
      <div v-else data-testid="ai-table" class="ai-tb overflow-hidden rounded-md border">
        <Table class="text-[13px]">
          <TableHeader class="bg-muted/50"><TableRow class="hover:bg-transparent">
            <TableHead v-for="(c, k) in b.head" :key="k" class="h-auto px-2.5 py-1.5 text-xs font-normal text-muted-foreground" :class="b.num[k] && 'text-right'">{{ c }}</TableHead>
          </TableRow></TableHeader>
          <TableBody><TableRow v-for="(r, j) in b.rows" :key="j" class="hover:bg-transparent">
            <TableCell v-for="(c, k) in r" :key="k" class="px-2.5 py-1.5" :class="b.num[k] ? 'text-right tabular-nums' : k || c.length > 18 ? 'min-w-24 whitespace-normal' : ''"><Inline :s="c" :plain="true" /></TableCell>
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
.ai-num{border:0;cursor:pointer;line-height:1.5}
.ai-num-plain{padding:0;background:none;font:inherit;color:inherit}
.ai-num:hover{text-decoration:underline;text-underline-offset:3px}
.ai-num:focus-visible{outline:2px solid var(--ui-ring);outline-offset:1px}
</style>
