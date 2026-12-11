<script setup>
// 编辑器进不去 / 打不开时居中的一张说明卡（编辑器设计 §3.1、§3.5、§5）：图标、一句标题、说明、「回到孪生图页签」，slot 放别的按钮
import { ArrowLeft } from '@lucide/vue'
import { Button } from '@/components/ui/button'
defineProps({ icon: [Object, Function], title: String, text: String, to: String })
</script>

<template>
  <div class="flex flex-col items-center gap-2.5 px-6 py-7 text-center" data-testid="twin-notice">
    <span class="mb-1 inline-flex size-[52px] items-center justify-center rounded-[14px] bg-primary-soft text-primary dark:text-[#8fd6cb]"><component :is="icon" class="size-6" /></span>
    <h1 class="font-serif text-lg font-semibold">{{ title }}</h1>
    <p class="max-w-sm whitespace-pre-line text-[13.5px] leading-relaxed text-muted-foreground">{{ text }}</p>
    <div class="mt-2 flex w-full max-w-sm flex-col gap-2">
      <Button v-if="to" as-child class="h-11 text-[15px]"><RouterLink :to="to" class="text-primary-foreground!" data-testid="twin-back-tab"><ArrowLeft />回到孪生图页签</RouterLink></Button>
      <slot />
    </div>
  </div>
</template>
