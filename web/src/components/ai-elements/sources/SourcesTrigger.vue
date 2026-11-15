<script setup>
import { ChevronDownIcon } from "@lucide/vue";
import { CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

const props = defineProps({
  count: { type: Number, required: true },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});
</script>

<template>
  <CollapsibleTrigger :class="cn('flex items-center gap-2', props.class)">
    <slot>
      <p class="font-medium">Used {{ props.count }} sources</p>
      <ChevronDownIcon class="h-4 w-4" />
    </slot>
  </CollapsibleTrigger>
</template>
