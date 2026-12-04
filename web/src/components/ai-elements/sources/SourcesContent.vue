<script setup>
import { CollapsibleContent } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

const props = defineProps({
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});
</script>

<template>
  <CollapsibleContent
    :class="
      cn(
        'mt-2 flex w-full flex-col gap-1',
        'outline-none',
        props.class,
      )
    "
  >
    <slot />
  </CollapsibleContent>
</template>
