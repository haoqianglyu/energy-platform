<script setup>
import AiSpark from './AiSpark.vue'
defineProps({ label: { type: String, default: 'AI' } })
</script>
<template><span class="ai-mark"><AiSpark />{{ label }}</span></template>
