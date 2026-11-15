<script setup>
import { TooltipProvider } from '@/components/ui/tooltip'
</script>

<template>
  <TooltipProvider :delay-duration="300">
    <router-view />
  </TooltipProvider>
</template>
