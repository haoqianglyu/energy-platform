<script setup>
// 网关升级（开关 GATEWAY_OTA，只给平台管理员）：升级任务、程序版本两页，页签进地址栏（?tab=releases）。
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TitleIcon from '../components/TitleIcon.vue'
import ReleaseList from '../components/ota/ReleaseList.vue'
import RolloutList from '../components/ota/RolloutList.vue'

const TABS = [['rollouts', '升级任务'], ['releases', '版本']]
const route = useRoute(), router = useRouter()
const tab = computed(() => (route.query.tab === 'releases' ? 'releases' : 'rollouts'))
const go = (k) => router.replace({ query: k === 'rollouts' ? {} : { tab: k } })
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="ota">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />网关升级</h1>
      <p class="mt-1 max-w-3xl text-sm text-muted-foreground">{{ tab === 'releases' ? '网关程序的版本。签好的清单和包传齐以后，才能给网关升级。' : '一批一批升：先升一台，看一天没事再放下一批。出了问题网关自己退回旧版本，任务自动暂停。' }}</p>
    </div>
    <div class="inline-flex h-9 w-fit items-center rounded-md border p-0.5 max-md:h-12" role="tablist" aria-label="网关升级">
      <button v-for="[k, t] in TABS" :key="k" type="button" role="tab" :aria-selected="tab === k" :data-testid="`ota-tab-${k}`" class="h-full min-w-10 rounded-[5px] px-3 text-sm transition-colors" :class="tab === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="go(k)">{{ t }}</button>
    </div>
    <ReleaseList v-if="tab === 'releases'" />
    <RolloutList v-else />
  </div>
</template>
