<script setup>
// shadcn-vue Checkbox（reka-ui）：边框用 primary，暗色下也看得清
import { CheckboxIndicator, CheckboxRoot } from "reka-ui";
import { Check } from "@lucide/vue";
import { cn } from "@/lib/utils";

const props = defineProps({
  modelValue: { type: [Boolean, String], required: false, default: undefined },
  disabled: { type: Boolean, required: false },
  class: { type: [Boolean, null, String, Object, Array], required: false, skipCheck: true },
});
const emit = defineEmits(["update:modelValue"]);
</script>

<template>
  <CheckboxRoot
    data-slot="checkbox"
    :model-value="props.modelValue"
    :disabled="props.disabled"
    :class="cn('peer size-4 shrink-0 rounded-[4px] border border-primary/70 bg-background shadow-xs outline-none transition-shadow focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 data-[state=checked]:border-primary data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground dark:bg-input/30 dark:data-[state=checked]:bg-primary', props.class)"
    @update:model-value="(v) => emit('update:modelValue', v)"
  >
    <CheckboxIndicator class="flex items-center justify-center text-current"><Check class="size-3.5" /></CheckboxIndicator>
  </CheckboxRoot>
</template>
