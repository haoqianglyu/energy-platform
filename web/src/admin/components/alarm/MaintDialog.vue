<script setup>
// 新建维护窗口（二期第 18 段 PR-K，方案 s18-design §1.6）：项目、设备（不选 = 整个项目；选项取该项目的设备台账）、结束时间（DateTimeField，
// 旁边快捷 2 小时 / 8 小时 / 到明早 8 点）、原因必填。开始 = 现在（不带 starts_at）。时间按北京时间，提交时带 +08:00。没有永久窗口。
// 超过本人上限（422 window_too_long）按返回的 max_s 写「你在这个项目上最长可以开 24 小时」。维护窗口页只在有 maintenance 写能力时渲染本弹窗。
// 成功调 onDone(提示)（回调 prop，同 PR-J 的弹窗）。
// 结束时间不晚于现在时提交按钮不可用，并出一句中文（评审第 1 轮 Opus 建议 2：否则后端 422 的英文原话直接给用户）；提交时按那一刻再判一次。
import { ref, computed, watch, onUnmounted } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import Combobox from '@/components/form/Combobox.vue'
import DateTimeField from '@/components/form/DateTimeField.vue'
import { api, errText } from '../../api.js'
import { QUICK, quickEnd, msToField, fieldToMs, bjIso, maintErr, reasonOk, REASON_MAX } from '../../maintenance.js'

const props = defineProps({ open: Boolean, stations: { type: Array, default: () => [] }, onDone: { type: Function, required: true } })
const emit = defineEmits(['update:open'])
const sid = ref(''), dev = ref(''), ends = ref(''), reason = ref(''), busy = ref(false), err = ref('')
const devs = ref([]), devErr = ref('')
watch(() => props.open, (o) => { if (o) { sid.value = ''; dev.value = ''; ends.value = msToField(quickEnd('2h')); reason.value = ''; err.value = '' } })
let seq = 0
watch(sid, async (v) => {
  const my = ++seq
  dev.value = ''; devs.value = []; devErr.value = ''
  if (!v) return
  try { const r = await api.devices({ station_id: v, page_size: 100 }); if (my === seq) devs.value = r.items || [] } catch (e) { if (my === seq) devErr.value = errText(e) }
})
const projOpts = computed(() => props.stations.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const devOpts = computed(() => devs.value.map((d) => ({ value: String(d.id), label: d.name || d.code, hint: d.code })))
const endsMs = computed(() => fieldToMs(ends.value))
// 「现在」：改结束时间、打开弹窗时取一次，开着时每 15 秒走一次（computed 里直接读 Date.now() 不会跟着变）
const now = ref(Date.now()), tick = () => { now.value = Date.now() }
watch([ends, () => props.open], tick)
const timer = setInterval(tick, 15e3)
onUnmounted(() => clearInterval(timer))
const past = computed(() => endsMs.value != null && endsMs.value <= now.value)
const ready = computed(() => !!sid.value && endsMs.value != null && !past.value && reasonOk(reason.value))
async function save() {
  tick()
  if (!ready.value || busy.value) return
  busy.value = true; err.value = ''
  try {
    await api.createWindow({ station_id: Number(sid.value), ...(dev.value ? { device_id: Number(dev.value) } : {}), ends_at: bjIso(endsMs.value), reason: reason.value.trim() })
    emit('update:open', false)
    props.onDone('已新建维护窗口')
  } catch (e) { err.value = maintErr(e, errText) } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-lg" data-testid="maint-dialog">
      <DialogHeader>
        <DialogTitle>新建维护窗口</DialogTitle>
        <DialogDescription>从现在开始生效。窗口内新触发的告警照常记录，不计入未处理；到期自动恢复。已经在触发的仍留在未处理里，标「维护中」。</DialogDescription>
      </DialogHeader>
      <div class="flex flex-col gap-4 text-sm">
        <div class="flex flex-col gap-1.5">
          <label for="maint-station">项目</label>
          <Combobox id="maint-station" v-model="sid" :options="projOpts" placeholder="选择项目…" search-placeholder="搜索项目或站码…" empty="没有匹配的项目" data-write data-testid="maint-station" />
        </div>
        <div class="flex flex-col gap-1.5">
          <label for="maint-device">设备<span class="text-muted-foreground">（不选 = 整个项目）</span></label>
          <Combobox id="maint-device" v-model="dev" :options="devOpts" :disabled="!sid" placeholder="整个项目" clear-text="整个项目" search-placeholder="搜索设备…" empty="这个项目没有设备" data-write data-testid="maint-device" />
          <p v-if="devErr" class="text-xs text-destructive">设备加载失败：{{ devErr }}（可以不选，按整个项目开）</p>
        </div>
        <div class="flex flex-col gap-1.5">
          <span>结束时间<span class="text-muted-foreground">（北京时间）</span></span>
          <div class="flex flex-wrap items-center gap-2">
            <DateTimeField v-model="ends" label="结束" class="h-9 min-w-56" data-testid="maint-ends" />
            <div class="flex flex-wrap gap-1.5">
              <Button v-for="q in QUICK" :key="q.key" type="button" size="xs" variant="outline" data-write :data-testid="`maint-quick-${q.key}`" @click="ends = msToField(quickEnd(q.key))">{{ q.label }}</Button>
            </div>
          </div>
          <p v-if="past" class="text-xs text-destructive" role="alert" data-testid="maint-ends-past">结束时间要晚于现在</p>
        </div>
        <div class="flex flex-col gap-1.5">
          <label for="maint-reason">原因<span class="text-destructive">（必填）</span></label>
          <textarea id="maint-reason" v-model="reason" rows="2" :maxlength="REASON_MAX" placeholder="例如：冷站检修，停机更换滤网" data-write data-testid="maint-reason"
            class="min-h-14 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 dark:bg-input/[0.13]" />
        </div>
      </div>
      <p v-if="err" class="text-sm text-destructive" role="alert" data-testid="maint-error">{{ err }}</p>
      <DialogFooter>
        <Button variant="outline" data-testid="maint-cancel" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!ready || busy" data-write data-testid="maint-save" @click="save">{{ busy ? '提交中…' : '新建' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
