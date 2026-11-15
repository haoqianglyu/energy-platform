<script setup>
// 项目 + 角色 + 到期日三个字段（建账号抽屉和追加授权对话框共用）。项目只列我能授权的站，角色随站变（users.js）。
import { computed, watch } from 'vue'
import { me } from '../me.js'
import { grantStations, grantableRoles } from '../users.js'

const props = defineProps({ stations: Array, roleNames: Object, exclude: Array })
const model = defineModel({ type: Object, required: true })   // { station_id, role, expires }
const opts = computed(() => grantStations(me.value, props.stations).filter((s) => !(props.exclude || []).includes(s.id)))
const roles = computed(() => grantableRoles(me.value, opts.value.find((s) => s.id === model.value.station_id)))
watch(opts, (o) => { if (!o.some((s) => s.id === model.value.station_id)) model.value.station_id = o[0]?.id ?? null }, { immediate: true })
watch(roles, (r) => { if (!r.includes(model.value.role)) model.value.role = r.includes('viewer') ? 'viewer' : r[0] || null }, { immediate: true })
const today = new Date(Date.now() + 86400000).toISOString().slice(0, 10)
const field = 'h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30'
</script>

<template>
  <div class="flex flex-col gap-4 text-sm">
    <label class="flex flex-col gap-1.5">项目
      <select v-model.number="model.station_id" :class="field" data-testid="f-station">
        <option v-for="s in opts" :key="s.id" :value="s.id">{{ (s.path || [s.name]).join(' / ') }}</option>
      </select>
      <span v-if="!opts.length" class="text-xs text-destructive">没有可以授权的项目</span>
    </label>
    <fieldset class="flex flex-col gap-1.5">
      <legend class="mb-1.5">角色</legend>
      <div class="grid gap-2" :class="roles.length > 2 ? 'grid-cols-3' : 'grid-cols-2'">
        <label v-for="r in roles" :key="r" :class="['flex cursor-pointer items-center justify-center rounded-md border px-3 py-2 transition-colors has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50',
          model.role === r ? 'border-primary bg-primary/5 font-medium text-foreground' : 'text-muted-foreground hover:bg-muted']" :data-testid="`f-role-${r}`">
          <input v-model="model.role" type="radio" :value="r" class="sr-only" />{{ roleNames?.[r] || r }}
        </label>
      </div>
    </fieldset>
    <label class="flex flex-col gap-1.5">到期日<span class="text-xs text-muted-foreground">可选；留空 = 长期有效，到期当天 0 点起失效</span>
      <input v-model="model.expires" type="date" :min="today" :class="field" data-testid="f-expires" />
    </label>
  </div>
</template>
