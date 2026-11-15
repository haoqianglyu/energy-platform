<script setup>
// 给已有账号追加项目授权（POST /api/admin/users/{id}/grants）。已持有授权的站不再列出。
import { ref, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import GrantFields from './GrantFields.vue'
import { api, errText } from '../api.js'

const props = defineProps({ open: Boolean, user: Object, stations: Array, roleNames: Object })
const emit = defineEmits(['update:open', 'saved'])
const g = ref({ station_id: null, role: null, expires: '' }), busy = ref(false), err = ref('')
watch(() => props.open, (o) => { if (o) { g.value = { station_id: null, role: null, expires: '' }; err.value = '' } })

async function save() {
  busy.value = true; err.value = ''
  try {
    await api.addGrant(props.user.id, { station_id: g.value.station_id, role: g.value.role, expires_at: g.value.expires ? `${g.value.expires}T00:00:00+08:00` : null })
    emit('saved'); emit('update:open', false)
  } catch (e) { err.value = errText(e) } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="grant-dialog">
      <DialogHeader><DialogTitle>追加项目授权</DialogTitle><DialogDescription>{{ user?.display_name }}（{{ user?.login }}）将能看到所选项目的数据。</DialogDescription></DialogHeader>
      <GrantFields v-if="open" v-model="g" :stations="stations" :role-names="roleNames" :exclude="(user?.grants || []).map((x) => x.station_id)" />
      <p v-if="err" class="text-sm text-destructive" role="alert">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!g.station_id || !g.role || busy" data-testid="grant-save" @click="save">{{ busy ? '提交中…' : '授权' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
