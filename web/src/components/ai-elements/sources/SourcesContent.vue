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
        'data-[state=closed]:fade-out-0 data-[state=closed]:slide-out-to-top-2 data-[state=open]:slide-in-from-top-2 outline-none data-[state=closed]:animate-out data-[state=open]:animate-in',
        props.class,
      )
    "
  >
    <slot />
  </CollapsibleContent>
</template>
