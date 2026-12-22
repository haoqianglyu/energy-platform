<script setup>
// AI 回答正文的排版。数字是普通文字：要点它跳到来源，得等后端给每个数带上来源编号（docs/platform-plan/phase2-model-ai.md）。
import { computed, h } from 'vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { inline, parseBlocks } from './markdown.js'

const props = defineProps({ text: { type: String, default: '' } })
const blocks = computed(() => parseBlocks(props.text))
const Inline = ({ s }) => inline(s).map((x) => (x.b ? h('strong', { class: 'font-semibold' }, x.s) : x.s))
/** 表格第一列（设备名）：手机上只在「（」前面折，变成两行，好让后面的数都露出来 */
const Name = ({ s }) => { const k = s.indexOf('（'); return k > 0 && s.length <= 24 ? [h('span', { class: 'whitespace-nowrap' }, s.slice(0, k)), h('wbr'), h('span', { class: 'whitespace-nowrap' }, s.slice(k))] : s }
Name.props = ['s']
Inline.props = ['s']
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
            <TableHead v-for="(c, k) in b.head" :key="k" class="h-auto px-2.5 max-[600px]:px-2 py-1.5 text-xs font-normal text-muted-foreground" :class="b.num[k] && 'text-right'">{{ c.replace(/\*\*/g, '') }}</TableHead>
          </TableRow></TableHeader>
          <TableBody><TableRow v-for="(r, j) in b.rows" :key="j" class="hover:bg-transparent">
            <TableCell v-for="(c, k) in r" :key="k" class="px-2.5 py-1.5 max-[600px]:px-2" :class="b.num[k] ? 'text-right tabular-nums' : k ? 'whitespace-normal' : c.length > 24 ? 'min-w-24 whitespace-normal' : 'max-[600px]:whitespace-normal'"><Name v-if="!k && !/\*\*/.test(c)" :s="c" /><Inline v-else :s="c" /></TableCell>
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
</style>
