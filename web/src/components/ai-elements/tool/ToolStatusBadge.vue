<!-- StatusBadge.vue（刻度云：AI SDK 状态枚举改成「已取到 / 未取到 / 出错」三态，见 AiBar.vue basisState） -->
<script setup>
import { CheckCircleIcon, CircleAlertIcon, XCircleIcon } from "@lucide/vue";
import { Badge } from "@/components/ui/badge";
import { computed } from "vue";

const props = defineProps({ state: { type: String, required: true } });

const META = {
  ok: { label: "已取到", icon: CheckCircleIcon, cls: "size-3.5 text-success-ink" },
  missing: { label: "未取到", icon: CircleAlertIcon, cls: "size-3.5 text-warning-ink" },
  error: { label: "出错", icon: XCircleIcon, cls: "size-3.5 text-destructive" },
};
const m = computed(() => META[props.state] || META.ok);
</script>

<template>
  <Badge
    class="h-5 shrink-0 gap-1 whitespace-nowrap rounded-full px-1.5 text-[11px] font-normal"
    :class="props.state === 'ok' ? '' : props.state === 'error' ? 'text-destructive' : 'text-warning-ink'"
    variant="secondary"
  >
    <component :is="m.icon" :class="m.cls" />
    <span>{{ m.label }}</span>
  </Badge>
</template>
