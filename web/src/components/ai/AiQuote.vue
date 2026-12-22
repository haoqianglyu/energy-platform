<script setup>
// 带附件的回答下面：用到的附件原文（后端 sources[].quote，数和单位都是原样）。文件标「以这个为准」；图片的字是模型读出来的，
// 可能读错，标「请对照图片」并放缩略图。表格一行写成「列名：值」往下排，窄屏不用横着滚；用到的那格加粗。先显示 4 行，其余点开。
import { computed, ref } from 'vue'
import { FileText, ImageOff } from '@lucide/vue'
import { Button } from '@/components/ui/button'

const props = defineProps({ sources: { type: Array, required: true }, files: { type: Array, default: () => [] } })
defineEmits(['view'])
const HEAD = 4
const all = ref(new Set())
const list = computed(() => props.sources.filter((s) => s.quote?.rows?.length).map((s) => {
  const f = props.files.find((x) => x.id === s.attachment_id) || { name: s.name, state: 'expired' }
  return { ...s.quote, id: s.attachment_id, name: s.name, f, ok: !!f.url && (f.state || 'ok') === 'ok' }
}))
const flip = (id) => { const s = new Set(all.value); if (!s.delete(id)) s.add(id); all.value = s }
const place = (r) => [r.part, r.no && !r.part.startsWith('第') && `第 ${r.no} ${!r.part && r.text != null ? '段' : '行'}`].filter(Boolean).join(' · ')
</script>
<template>
  <div v-if="list.length" class="space-y-2">
    <section v-for="q in list" :key="q.id" data-testid="ai-quote" class="overflow-hidden rounded-lg border text-[13px] leading-[1.6] max-[600px]:text-sm">
      <header class="flex items-center gap-2 border-b bg-muted/50 px-3 py-2">
        <button v-if="q.image" type="button" :disabled="!q.ok" :aria-label="`看大图 ${q.name}`" class="size-11 shrink-0 overflow-hidden rounded-md border bg-muted" @click="$emit('view', q.f)">
          <img v-if="q.ok" :src="q.f.thumb_url || q.f.url" alt="" class="size-full object-cover"><ImageOff v-else aria-hidden="true" class="mx-auto size-4 text-muted-foreground" />
        </button>
        <FileText v-else aria-hidden="true" class="size-4 shrink-0 text-muted-foreground" />
        <div class="min-w-0 flex-1">
          <p class="font-medium">{{ q.image ? '从图片读出的文字，请对照图片' : '附件原文，以这个为准' }}</p>
          <p class="truncate text-xs text-muted-foreground" :title="q.name">{{ q.name }}</p>
        </div>
        <Button v-if="q.ok" type="button" variant="link" class="h-auto shrink-0 p-0 text-[13px] max-[600px]:min-h-11" :aria-label="`${q.image ? '看图片' : '打开'} ${q.name}`" @click="$emit('view', q.f)">{{ q.image ? '看图片' : '打开' }}</Button>
      </header>
      <ul class="divide-y">
        <li v-for="(r, i) in all.has(q.id) ? q.rows : q.rows.slice(0, HEAD)" :key="i" data-testid="ai-quote-row" class="px-3 py-1.5">
          <p v-if="!q.image && place(r)" class="text-xs text-muted-foreground">{{ place(r) }}<template v-if="r.part_of_line">（{{ r.text != null ? '这一段较长，只摆有关的几句' : '这一行较长，只摆有关的几格' }}）</template></p>
          <p v-if="r.text != null" class="break-words">{{ r.text }}</p>
          <p v-else class="flex flex-wrap gap-x-4">
            <span v-for="(c, k) in r.cells" :key="k" class="min-w-0 break-words"><span v-if="c.head" class="text-muted-foreground">{{ c.head }}：</span><span :class="c.on && 'font-semibold'">{{ c.text }}</span></span>
          </p>
        </li>
      </ul>
      <button v-if="q.rows.length > HEAD" type="button" data-testid="ai-quote-more" :aria-expanded="all.has(q.id)" class="w-full border-t px-3 py-1.5 text-left text-primary hover:underline max-[600px]:min-h-11" @click="flip(q.id)">{{ all.has(q.id) ? '收起' : `展开其余 ${q.rows.length - HEAD} 行` }}</button>
      <p v-if="q.more && (q.rows.length <= HEAD || all.has(q.id))" class="border-t px-3 py-1.5 text-xs text-muted-foreground">还有 {{ q.more }} 行，{{ q.ok ? '打开附件看全部' : '附件已打不开' }}</p>
    </section>
  </div>
</template>
