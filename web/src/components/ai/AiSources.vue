<script setup>
// 来源行：默认收着；点开每条来源一组（名称 · 时间、测点和数值、跳到对应页面）。测点编号只用来拼链接，不显示。
import { computed, nextTick, ref } from 'vue'
import { ChevronRight, FileText, Image } from '@lucide/vue'
import AiFold from './AiFold.vue'
import { sourceBrief, sourceItems, sourceLink, sourceTime } from './chat.js'
import { features, pageOk } from '../../store.js'

const props = defineProps({ sources: { type: Array, required: true }, files: { type: Array, default: () => [] } })
const emit = defineEmits(['go', 'view'])
const open = defineModel('open', { type: Boolean, default: false })
const HEAD = 6
const can = (n) => pageOk(n) && (n !== 'energy' || features.value.energy)
const more = ref(new Set()), hit = ref(null), root = ref(null)
const groups = computed(() => props.sources.map((s, i) => ({ s, i })).filter(({ s }) => s.kind !== 'attachment')
  .map(({ s, i }) => ({ i, title: [s.label, sourceTime(s)].filter(Boolean).join(' · '), items: sourceItems(s), brief: sourceBrief(s), count: s.count, link: sourceLink(s, can) })))
const atts = computed(() => props.sources.filter((s) => s.kind === 'attachment').map((s) => props.files.find((f) => f.id === s.attachment_id) || { name: s.name, kind: 'file', state: 'expired' }))
let timer = null
async function locate(key) {
  const [i, k] = key.split('-').map(Number)
  open.value = true
  if (k >= HEAD) more.value = new Set([...more.value, i])
  hit.value = key
  clearTimeout(timer); timer = setTimeout(() => { hit.value = null }, 1200)
  await nextTick()
  setTimeout(() => root.value?.querySelector(`[data-src="${key}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 220)   // 等展开动画走完再滚
}
defineExpose({ locate })
</script>
<template>
  <div ref="root">
    <AiFold v-model:open="open" testid="ai-chat-sources">
      <template #title><span>来源 {{ sources.length }} 项<template v-if="atts.length">（含 {{ atts.length }} 个附件）</template></span></template>
      <div class="space-y-2 py-0.5">
        <p v-if="atts.length && groups.length" class="text-[11px] max-[600px]:text-xs">平台数据</p>
        <section v-for="g in groups" :key="g.i" data-testid="ai-source">
          <div class="flex items-baseline justify-between gap-3 max-[600px]:block">
            <div class="min-w-0 font-medium text-foreground">{{ g.title }}</div>
            <button v-if="g.link" type="button" data-testid="ai-source-link" class="inline-flex shrink-0 items-center gap-0.5 rounded-sm text-primary outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 max-[600px]:flex max-[600px]:min-h-11 max-[600px]:w-full" @click="emit('go', g.link.to)">
              {{ g.link.text }}<ChevronRight aria-hidden="true" class="size-3.5" /></button>
          </div>
          <ul v-if="g.items.length" class="mt-0.5">
            <li v-for="(x, k) in more.has(g.i) ? g.items : g.items.slice(0, HEAD)" :key="k" :data-src="`${g.i}-${k}`"
              class="-mx-1 flex items-start justify-between gap-3 rounded-sm px-1 py-0.5 transition-colors" :class="hit === `${g.i}-${k}` && 'bg-accent text-foreground'">
              <span class="min-w-0 break-words">{{ x.name }}</span>
              <span class="flex shrink-0 flex-wrap justify-end gap-x-2"><span v-for="(v, m) in x.vals" :key="m" class="whitespace-nowrap">{{ v.pre }}<span class="aiv">{{ v.text }}</span></span></span>
            </li>
          </ul>
          <p v-else-if="g.brief || g.count != null">{{ [g.brief, g.count != null && `${g.count} 条`].filter(Boolean).join(' · ') }}</p>
          <button v-if="g.items.length > HEAD && !more.has(g.i)" type="button" class="py-0.5 text-primary hover:underline max-[600px]:min-h-11" @click="more = new Set([...more, g.i])">还有 {{ g.items.length - HEAD }} 个测点</button>
        </section>
        <section v-if="atts.length" data-testid="ai-source-files">
          <p class="text-[11px] max-[600px]:text-xs"><template v-if="groups.length">你上传的附件 · </template>附件里的内容不是平台测到的数据</p>
          <button v-for="(f, i) in atts" :key="i" type="button" :disabled="f.state !== 'ok'" class="flex w-full items-center gap-2 py-1 text-left disabled:opacity-60 max-[600px]:min-h-11" @click="emit('view', f)">
            <img v-if="f.kind === 'image' && f.state === 'ok'" :src="f.thumb_url || f.url" alt="" class="size-5 shrink-0 rounded-sm object-cover"><component :is="f.kind === 'image' ? Image : FileText" v-else aria-hidden="true" class="size-4 shrink-0" />
            <span class="min-w-0 flex-1 truncate">{{ f.name }}</span>
            <span v-if="f.state === 'ok'" class="inline-flex shrink-0 items-center text-primary">查看<ChevronRight aria-hidden="true" class="size-3.5" /></span><span v-else class="shrink-0">{{ f.state === 'forbidden' ? '无权查看' : '已过期' }}</span>
          </button>
        </section>
      </div>
    </AiFold>
  </div>
</template>
