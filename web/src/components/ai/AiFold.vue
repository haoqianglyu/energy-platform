<script setup>
// AI 问答里的折叠行（过程、来源共用）：一行灰字 + 箭头，默认收着，点开在下面展开
import { ChevronRight } from '@lucide/vue'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
defineProps({ bad: Boolean, testid: { type: String, required: true } })
const open = defineModel('open', { type: Boolean, default: false })
</script>
<template>
  <Collapsible v-model:open="open" :data-testid="testid">
    <CollapsibleTrigger :data-testid="`${testid}-toggle`"
      class="group -mx-1.5 inline-flex max-w-[calc(100%+0.75rem)] items-center gap-1 rounded-md px-1.5 py-1 text-left text-xs leading-normal outline-none hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 max-[600px]:min-h-11 max-[600px]:text-[13px]"
      :class="bad ? 'text-[var(--ui-destructive-ink)]' : 'text-muted-foreground hover:text-foreground'">
      <slot name="title" />
      <ChevronRight aria-hidden="true" class="size-3.5 shrink-0 transition-transform group-data-[state=open]:rotate-90 motion-reduce:transition-none" />
    </CollapsibleTrigger>
    <CollapsibleContent>
      <div class="mt-1 ml-2 border-l pl-3 text-xs leading-normal text-muted-foreground max-[600px]:text-[13px]"><slot /></div>
    </CollapsibleContent>
  </Collapsible>
</template>
