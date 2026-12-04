<script setup>
// 项目 + 角色 + 到期日三个字段（建账号抽屉和追加授权对话框共用）。项目只列我能授权的站，角色随站变（users.js）。
import { computed, watch } from 'vue'
import { me } from '../me.js'
import { grantStations, grantableRoles } from '../users.js'
import Combobox from '@/components/form/Combobox.vue'
import DatePicker from '@/components/form/DatePicker.vue'
import { plusMonths } from '@/components/form/dates.js'
import { todayBJ } from '@/lib/listing.js'

const props = defineProps({ stations: Array, roleNames: Object, exclude: Array })
const model = defineModel({ type: Object, required: true })   // { station_id, role, expires }
const opts = computed(() => grantStations(me.value, props.stations).filter((s) => !(props.exclude || []).includes(s.id)))
const roles = computed(() => grantableRoles(me.value, opts.value.find((s) => s.id === model.value.station_id)))
watch(opts, (o) => { if (!o.some((s) => s.id === model.value.station_id)) model.value.station_id = o[0]?.id ?? null }, { immediate: true })
watch(roles, (r) => { if (!r.includes(model.value.role)) model.value.role = r.includes('viewer') ? 'viewer' : r[0] || null }, { immediate: true })
const today = todayBJ(Date.now() + 86400000)   // 北京时间的明天（原来取 UTC 日期，北京 0–8 点会少一天）
const stationOpts = computed(() => opts.value.map((s) => { const p = s.path || [s.name]; return { value: s.id, group: p.length > 1 ? p[0] : '', label: (p.length > 1 ? p.slice(1) : p).join(' / ') } }))
const plus = (m) => plusMonths(m)
</script>

<template>
  <div class="flex flex-col gap-4 text-sm">
    <label class="flex flex-col gap-1.5">项目
      <Combobox v-model="model.station_id" :options="stationOpts" placeholder="选择项目…" search-placeholder="搜索客户 / 站点 / 电站…" empty="没有匹配的项目" data-testid="f-station" />
      <span v-if="!opts.length" class="text-xs text-destructive">没有可以授权的项目</span>
    </label>
    <fieldset class="flex flex-col gap-1.5">
      <legend class="mb-1.5">角色</legend>
      <div class="grid gap-2" :class="roles.length > 2 ? 'grid-cols-3' : 'grid-cols-2'">
        <label v-for="r in roles" :key="r" :class="['flex cursor-pointer items-center justify-center rounded-md border px-3 py-2 transition-colors has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50',
          model.role === r ? 'border-primary bg-primary/5 warm:bg-accent font-medium text-foreground' : 'text-muted-foreground hover:bg-muted']" :data-testid="`f-role-${r}`">
          <input v-model="model.role" type="radio" :value="r" class="sr-only" />{{ roleNames?.[r] || r }}
        </label>
      </div>
    </fieldset>
    <label class="flex flex-col gap-1.5">到期日<span class="text-xs text-muted-foreground">可选；留空 = 长期有效，到期当天 0 点起失效</span>
      <DatePicker v-model="model.expires" clearable clear-label="改为长期有效" :min="today" placeholder="长期有效" :shortcuts="[{ label: '长期有效', value: '' }, { label: '+3 个月', value: plus(3) }, { label: '+1 年', value: plus(12) }]" data-testid="f-expires" />
    </label>
  </div>
</template>
