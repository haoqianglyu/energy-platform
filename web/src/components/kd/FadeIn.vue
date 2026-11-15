<script setup>
// 卡片进入：淡入 + 上移 6px（MotionConfig reducedMotion="user" 时只淡入）
import { motion } from 'motion-v'
defineProps({ delay: { type: Number, default: 0 }, as: { type: String, default: 'div' } })
</script>
<template>
  <motion.div :as="as" :initial="{ opacity: 0, y: 6 }" :animate="{ opacity: 1, y: 0 }" :transition="{ duration: 0.28, delay, ease: 'easeOut' }"><slot /></motion.div>
</template>
