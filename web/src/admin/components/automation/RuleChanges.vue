<script setup>
// 改了什么：[[哪一项, 原来, 现在]]，服务端比好的（rule_core.changes）
defineProps({ changes: { type: Array, required: true } })
</script>
<template>
  <dl class="flex flex-col gap-3 text-sm"><div v-for="([k, a, b], i) in changes" :key="i" data-testid="change"><dt class="text-[13px] text-muted-foreground">{{ k }}</dt>
    <dd class="mt-0.5 break-words"><del v-if="a" class="text-muted-foreground">{{ a }}</del><template v-if="a && b"> → </template><b v-if="b" class="font-medium">{{ b }}</b></dd></div></dl>
</template>
