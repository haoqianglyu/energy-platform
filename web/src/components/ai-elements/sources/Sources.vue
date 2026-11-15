<script setup>
import { Collapsible } from "@/components/ui/collapsible";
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
  <Collapsible :class="cn('not-prose text-xs', props.class)">
    <slot />
  </Collapsible>
</template>
