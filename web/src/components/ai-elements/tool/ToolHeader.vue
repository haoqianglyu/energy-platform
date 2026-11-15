<script setup>
// 刻度云：去掉 AI SDK 的 type / toolName 推导；标题 = basis.label，右侧灰字 = range，by_model 加「AI 补查」
import { ChevronDownIcon, DatabaseIcon } from "@lucide/vue";
import { CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import StatusBadge from "./ToolStatusBadge.vue";

const props = defineProps({
  title: { type: String, required: true },
  range: { type: String, required: false },
  byModel: { type: Boolean, required: false },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
  state: { type: String, required: true },
});
</script>

<template>
  <CollapsibleTrigger
    :class="
      cn('flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left', props.class)
    "
    v-bind="$attrs"
  >
    <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
      <DatabaseIcon class="size-3.5 shrink-0 text-muted-foreground" />
      <span class="min-w-0 font-medium text-[12.5px] text-foreground">{{ props.title }}</span>
      <StatusBadge :state="props.state" />
      <span v-if="props.byModel" class="inline-flex h-[18px] items-center rounded-full border border-ai-line bg-ai-soft px-1.5 text-[11px] text-ai">AI 补查</span>
    </div>
    <div class="flex shrink-0 items-center gap-2">
      <span v-if="props.range" class="text-xs tabular-nums text-muted-foreground">{{ props.range }}</span>
      <ChevronDownIcon
        class="size-4 text-muted-foreground transition-transform print:hidden group-data-[state=open]:rotate-180 motion-reduce:transition-none"
      />
    </div>
  </CollapsibleTrigger>
</template>
