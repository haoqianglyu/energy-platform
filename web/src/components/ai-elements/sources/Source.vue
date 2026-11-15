<script setup>
import { BookIcon } from "@lucide/vue";
import { cn } from "@/lib/utils";

const props = defineProps({
  href: { type: String, required: true },
  title: { type: String, required: true },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});
</script>

<template>
  <a
    :class="cn('flex items-center gap-2', props.class)"
    :href="props.href"
    rel="noreferrer"
    target="_blank"
  >
    <!-- Default slot content -->
    <slot>
      <BookIcon class="h-4 w-4" />
      <span class="block font-medium">{{ props.title }}</span>
    </slot>
  </a>
</template>
