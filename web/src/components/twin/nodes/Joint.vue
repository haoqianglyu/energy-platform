<script setup>
// 管接头：看板上不画（TwinSchematic2D 不给它节点），编辑器里是一个小圆点，点得中、删得掉
import { nodeProps } from './common.js'
defineProps(nodeProps)
</script>

<template><circle class="tw-joint" r="4" /></template>
