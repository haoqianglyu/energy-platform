<script setup>
// 改一条授权的到期日（PATCH /api/admin/grants/{id}，null = 长期有效）。立即收回用「撤销」，不在这里。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import DatePicker from '@/components/form/DatePicker.vue'
import { api, errText } from '../api.js'

const props = defineProps({ open: Boolean, user: Object, grant: Object })
const emit = defineEmits(['update:open', 'saved'])
const day = (t) => new Date(new Date(t).getTime() + 8 * 3600000).toISOString().slice(0, 10)   // 按北京时间取日期
const min = day(Date.now() + 86400000)
const forever = ref(true), date = ref(''), busy = ref(false), err = ref('')
const current = computed(() => (props.grant?.expires_at ? `${day(props.grant.expires_at)} 到期` : '长期有效'))
watch(() => props.open, (o) => {
  if (!o) return
  forever.value = !props.grant?.expires_at; date.value = props.grant?.expires_at ? day(props.grant.expires_at) : ''; err.value = ''
})
const changed = computed(() => (forever.value ? !!props.grant?.expires_at : !!date.value && date.value !== (props.grant?.expires_at && day(props.grant.expires_at))))
const plus = (m) => { const d = new Date(Date.now() + 8 * 3600000); d.setUTCMonth(d.getUTCMonth() + m); return d.toISOString().slice(0, 10) }

async function save() {
  busy.value = true; err.value = ''
  try {
    const r = await api.updateGrant(props.grant.id, forever.value ? null : `${date.value}T23:59:59+08:00`)
    emit('saved', r.expires_at ? `到期日已改为 ${day(r.expires_at)}` : '已改为长期有效'); emit('update:open', false)
  } catch (e) { err.value = errText(e) } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="expiry-dialog">
      <DialogHeader>
        <DialogTitle>修改到期日</DialogTitle>
        <DialogDescription>{{ user?.display_name }}（{{ user?.login }}）在「{{ grant?.station_name || '组织' }}」的{{ grant?.role_name }}授权，当前{{ current }}。到期当天结束后自动失效。</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-3 text-sm">
        <div class="grid grid-cols-2 gap-2" role="radiogroup" aria-label="有效期">
          <label v-for="o in [{ v: true, t: '长期有效', id: 'expiry-forever' }, { v: false, t: '指定到期日', id: 'expiry-dated' }]" :key="o.id" :data-testid="o.id"
            :class="['flex cursor-pointer items-center justify-center rounded-md border px-3 py-2 transition-colors has-[:focus-visible]:ring-3 has-[:focus-visible]:ring-ring/50',
              forever === o.v ? 'border-primary bg-primary/5 font-medium text-foreground' : 'text-muted-foreground hover:bg-muted']">
            <input v-model="forever" type="radio" :value="o.v" class="sr-only" />{{ o.t }}
          </label>
        </div>
        <DatePicker v-if="!forever" v-model="date" :min="min" :shortcuts="[{ label: '+3 个月', value: plus(3) }, { label: '+1 年', value: plus(12) }]" aria-label="到期日" data-testid="expiry-date" />
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!changed || busy" data-testid="expiry-save" @click="save">{{ busy ? '保存中…' : '保存到期日' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
