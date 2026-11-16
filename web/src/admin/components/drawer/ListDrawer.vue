<script setup>
// 列表抽屉外壳：头部（名称 + 状态 + 编码一键复制）→ 内容 → 底部「查看完整详情」（没有详情页的对象不出）。
// 桌面 480px 贴右、不加遮罩；小于 768px 全屏，顶部返回，不出上一个 / 下一个。
import { ref, watch, nextTick, onBeforeUnmount } from 'vue'
import { ArrowLeft, X, ChevronUp, ChevronDown } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import CopyCode from '../CopyCode.vue'

const props = defineProps({ open: Boolean, kind: { type: String, required: true }, title: String, code: String, codeLabel: { type: String, default: '编码' },
  narrow: Boolean, detailTo: [String, Object] })
const emit = defineEmits(['close', 'step'])
const body = ref(null)
watch(() => [props.title, props.code], () => nextTick(() => body.value && (body.value.scrollTop = 0)))
// 焦点：打开时进抽屉（手机给返回按钮）；手机全屏时背景 inert，读屏和 Tab 都到不了被盖住的列表（fable / codex）
const root = ref(null)
watch(() => props.open, (v, was) => { if (v && !was) nextTick(() => (root.value?.querySelector('[data-testid=drawer-back]') || root.value)?.focus({ preventScroll: true })) })
const app = () => document.getElementById('app')
watch(() => props.open && props.narrow, (v) => app()?.toggleAttribute('inert', !!v), { immediate: true })
onBeforeUnmount(() => app()?.removeAttribute('inert'))
</script>

<template>
  <Teleport to="body">
  <Transition enter-active-class="transition duration-200 ease-out motion-reduce:transition-none" enter-from-class="translate-x-6 opacity-0"
    leave-active-class="transition duration-150 ease-in motion-reduce:transition-none" leave-to-class="translate-x-6 opacity-0">
    <aside v-if="open" ref="root" tabindex="-1" :role="narrow ? 'dialog' : undefined" :aria-modal="narrow ? 'true' : undefined"
      class="ui-scope fixed inset-x-0 top-0 z-40 flex h-dvh max-h-dvh flex-col bg-background outline-none md:inset-y-0 md:right-0 md:left-auto md:w-[480px] md:border-l md:shadow-[-12px_0_32px_-16px_rgb(0_0_0/0.25)]"
      :aria-label="`${kind}详情`" data-testid="list-drawer">
      <header class="flex shrink-0 items-start gap-2 border-b px-4 py-3 md:px-5 md:py-4">
        <Button v-if="narrow" variant="ghost" size="icon" class="-ml-1 size-9 shrink-0" aria-label="返回列表" data-testid="drawer-back" @click="emit('close')"><ArrowLeft /></Button>
        <div class="min-w-0 flex-1 pt-0.5">
          <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h2 class="min-w-0 truncate text-lg leading-tight font-semibold" data-testid="drawer-title">{{ title }}</h2>
            <slot name="status" />
          </div>
          <div v-if="code" class="mt-1 flex items-center text-sm text-muted-foreground">
            {{ codeLabel }}<span class="ml-2 font-mono text-[13px] text-foreground/80" data-testid="drawer-code">{{ code }}</span><CopyCode :value="code" :label="codeLabel" />
          </div>
        </div>
        <div v-if="!narrow" class="-mr-1 flex shrink-0 items-center">
          <Button variant="ghost" size="icon" class="size-8 text-muted-foreground" aria-label="上一个（↑）" title="上一个（↑）" data-testid="drawer-prev" @click="emit('step', -1)"><ChevronUp /></Button>
          <Button variant="ghost" size="icon" class="size-8 text-muted-foreground" aria-label="下一个（↓）" title="下一个（↓）" data-testid="drawer-next" @click="emit('step', 1)"><ChevronDown /></Button>
          <Button variant="ghost" size="icon" class="size-8 text-muted-foreground" aria-label="关闭（Esc）" title="关闭（Esc）" data-testid="drawer-close" @click="emit('close')"><X /></Button>
        </div>
      </header>
      <div ref="body" class="flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto overscroll-contain px-4 py-5 md:px-5"><slot /></div>
      <footer v-if="detailTo" class="shrink-0 border-t px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:px-5">
        <Button as-child variant="outline" class="w-full"><RouterLink :to="detailTo" data-testid="drawer-detail">查看完整详情</RouterLink></Button>
      </footer>
    </aside>
  </Transition>
  </Teleport>
</template>
