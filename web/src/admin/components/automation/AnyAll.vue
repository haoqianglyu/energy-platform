<script setup>
defineProps({ modelValue: { type: String, required: true }, label: { type: String, required: true } })
const emit = defineEmits(['update:modelValue'])
</script>
<template>
  <div class="inline-flex h-8 items-center rounded-md border p-0.5 max-md:h-12" role="group" :aria-label="label">
    <button v-for="[v, t] in [['and', '全部满足'], ['or', '满足一条就行']]" :key="v" type="button" :aria-pressed="modelValue === v" class="h-full flex-1 rounded-[5px] px-2.5 text-sm whitespace-nowrap max-md:px-3"
      :class="modelValue === v ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground'" @click="emit('update:modelValue', v)">{{ t }}</button>
  </div>
</template>
