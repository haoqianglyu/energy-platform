<script setup>
// 网关升级（开关 GATEWAY_OTA，只给平台管理员）。
import TitleIcon from '../components/TitleIcon.vue'
import ReleaseList from '../components/ota/ReleaseList.vue'
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="ota">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />网关升级</h1>
      <p class="mt-1 max-w-3xl text-sm text-muted-foreground">网关程序的版本。签好的清单和包传齐以后，才能给网关升级。</p>
    </div>
    <ReleaseList />
  </div>
</template>
