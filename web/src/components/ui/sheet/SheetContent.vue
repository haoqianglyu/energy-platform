<script setup>
import { X } from "@lucide/vue";
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/lib/utils";
import {
  DialogClose,
  DialogContent,
  DialogPortal,
  useForwardPropsEmits,
} from "@animate-ui/vue/primitives/reka-ui";
import SheetOverlay from "./SheetOverlay.vue";

defineOptions({ inheritAttrs: false });

const props = defineProps({
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
  side: { type: String, required: false, default: "right" },
  forceMount: { type: Boolean, required: false },
  disableOutsidePointerEvents: { type: Boolean, required: false },
  asChild: { type: Boolean, required: false },
  as: { type: null, required: false },
  // 右上角关闭按钮：closeDisabled 禁用（如提交请求进行中）；closeClass 追加样式（如手机上放大可点区域）
  closeDisabled: { type: Boolean, required: false },
  closeClass: { type: [String, Array, Object], required: false },
});
const emits = defineEmits([
  "escapeKeyDown",
  "pointerDownOutside",
  "focusOutside",
  "interactOutside",
  "openAutoFocus",
  "closeAutoFocus",
]);

const delegatedProps = reactiveOmit(props, "class", "side", "closeDisabled", "closeClass");

const forwarded = useForwardPropsEmits(delegatedProps, emits);
</script>

<template>
  <DialogPortal>
    <SheetOverlay />
    <DialogContent :data-side="side"
      data-slot="sheet-content"
      :class="
        cn(
          'bg-background fixed z-50 flex flex-col gap-4 shadow-lg',
          side === 'right' &&
            'top-0 right-0 w-3/4 border-l sm:max-w-sm',
          side === 'left' &&
            'top-0 left-0 w-3/4 border-r sm:max-w-sm',
          side === 'top' &&
            'inset-x-0 top-0 h-auto border-b',
          side === 'bottom' &&
            'inset-x-0 bottom-0 h-auto border-t',
          props.class,
        )
      "
      v-bind="{ ...$attrs, ...forwarded }"
      data-sheet-content
    >
      <slot />

      <DialogClose
        :disabled="closeDisabled"
        data-slot="sheet-close"
        :class="cn('ring-offset-background focus:ring-ring data-[state=open]:bg-secondary absolute top-4 right-4 rounded-xs opacity-70 transition-opacity hover:opacity-100 focus:ring-2 focus:ring-offset-2 focus:outline-hidden disabled:pointer-events-none disabled:opacity-30', closeClass)"
      >
        <X class="size-4" />
        <span class="sr-only">Close</span>
      </DialogClose>
    </DialogContent>
  </DialogPortal>
</template>
