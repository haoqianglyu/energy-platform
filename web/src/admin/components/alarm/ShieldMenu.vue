<script setup>
// 告警详情里的「屏蔽」（二期第 18 段 PR-K，方案 s18-design §1.6）：下拉三项（2 小时 / 8 小时 / 到明早 8 点），选了之后弹小窗填原因，
// 再用 alarm_id 调 POST /api/admin/maintenance-windows（站和设备由后端取自告警，这里不带 station_id / device_id）。结束时间在提交那一刻算，带 +08:00。
// 小窗写明：告警没有关联设备时屏蔽的是整个项目；这一条已经在触发，仍留在未处理里（第 16 段口径）。422 window_too_long 按 max_s 写上限。
// 调用方（AlarmActions）只在有 maintenance 写能力时渲染。成功调 onDone(提示)（回调 prop：请求回来时本组件可能已卸载，emit 会被丢掉）。
import { ref, computed } from 'vue'
import { ShieldOff, ChevronDown } from '@lucide/vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Button } from '@/components/ui/button'
import { api, errText } from '../../api.js'
import { QUICK, quickEnd, bjIso, maintErr, reasonOk, REASON_MAX, SHIELD_NO_DEVICE, SHIELD_STAYS } from '../../maintenance.js'
import { stamp } from '../../ledger.js'

const props = defineProps({ alarm: { type: Object, required: true }, onDone: { type: Function, required: true }, tid: { type: String, default: 'shield' }, small: Boolean })
const pick = ref(null), reason = ref(''), busy = ref(false), err = ref('')
const open = computed({ get: () => !!pick.value, set: (v) => { if (!v) pick.value = null } })
const label = computed(() => QUICK.find((q) => q.key === pick.value)?.label || '')
const until = ref(0)
function choose(k) { pick.value = k; reason.value = ''; err.value = ''; until.value = quickEnd(k) }
async function save() {
  if (!reasonOk(reason.value) || busy.value) return
  busy.value = true; err.value = ''
  const ends = quickEnd(pick.value, Date.now())   // 提交那一刻再算（小窗可能开了一会儿）
  try {
    await api.createWindow({ alarm_id: Number(props.alarm.id), ends_at: bjIso(ends), reason: reason.value.trim() })
    pick.value = null
    props.onDone(`已屏蔽到 ${stamp(ends).slice(5, 16)}`)
  } catch (e) { err.value = maintErr(e, errText) } finally { busy.value = false }
}
</script>

<template>
  <DropdownMenu :modal="false">
    <DropdownMenuTrigger as-child>
      <Button :size="small ? 'xs' : 'sm'" variant="outline" data-write :data-testid="`${tid}-btn`"><ShieldOff />屏蔽<ChevronDown class="opacity-60" /></Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="start" :data-testid="`${tid}-menu`">
      <DropdownMenuItem v-for="q in QUICK" :key="q.key" data-write :data-testid="`${tid}-${q.key}`" @select="choose(q.key)">{{ q.key === 'morning' ? q.label : `屏蔽 ${q.label}` }}</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
  <Dialog v-model:open="open">
    <DialogContent class="sm:max-w-md" data-testid="shield-dialog">
      <DialogHeader>
        <DialogTitle>{{ pick === 'morning' ? '屏蔽到明早 8 点' : `屏蔽 ${label}` }}</DialogTitle>
        <DialogDescription>{{ alarm.title }}。到 <span class="tabular-nums">{{ stamp(until).slice(5, 16) }}</span> 自动恢复，也可以在维护窗口页提前结束。</DialogDescription>
      </DialogHeader>
      <ul class="flex flex-col gap-1.5 text-sm">
        <li v-if="alarm.device_id == null" class="rounded-md border border-warning/30 bg-warning/[.07] px-3 py-2 text-warning-ink" data-testid="shield-whole">{{ SHIELD_NO_DEVICE }}</li>
        <li class="rounded-md bg-muted px-3 py-2 text-muted-foreground" data-testid="shield-stays">{{ SHIELD_STAYS }}</li>
      </ul>
      <div class="flex flex-col gap-1.5 text-sm">
        <label for="shield-reason">原因<span class="text-destructive">（必填）</span></label>
        <textarea id="shield-reason" v-model="reason" rows="2" :maxlength="REASON_MAX" placeholder="例如：等厂家上门更换传感器" data-write data-testid="shield-reason"
          class="min-h-14 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="shield-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" data-testid="shield-cancel" @click="open = false">取消</Button>
        <Button :disabled="!reasonOk(reason) || busy" data-write data-testid="shield-save" @click="save">{{ busy ? '提交中…' : '屏蔽' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
