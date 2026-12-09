<script setup>
// 移出项目的确认框（P1-01）：输位号确认、填原因。POST /api/admin/config-devices/{id}/remove。
// 客户自有设备移出后台账直接报废（终态），所以先查这台设备的台账归属（GET /api/admin/assets/{id}），是客户自有就写明并要求填原因；
// 查不到归属时两种情况都写上，由后端把关（客户设备没填原因 → 400）。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import CopyCode from './CopyCode.vue'
import { api } from '../api.js'
import { devText, removeError, DIALOG_TOUCH } from '../devcfg.js'

const props = defineProps({ device: { type: Object, default: null } })
const emit = defineEmits(['close', 'done', 'stale'])

// own：loading 查询中 / platform 平台硬件 / customer 客户自有 / none 没有台账记录 / unknown 没查到
const typed = ref(''), reason = ref(''), busy = ref(false), err = ref(''), own = ref('loading'), asset = ref(null), forced = ref(false), gone = ref(false)
// cur = 对话框里显示的那台设备：关的时候（props.device 变回 null）不清，退场动画那一下内容不会变空；下次打开再整个重置
const cur = ref(null)
let seq = 0
watch(() => props.device, async (d) => {
  const my = ++seq            // 关掉或换设备后，还在路上的回包不再写状态
  if (!d) return
  cur.value = d; typed.value = ''; reason.value = ''; err.value = ''; busy.value = false; forced.value = false; gone.value = false; asset.value = null
  if (d.asset_id == null) { own.value = 'none'; return }
  own.value = 'loading'
  try {
    const a = await api.asset(d.asset_id); if (my !== seq) return
    asset.value = a; own.value = a.ownership === 'customer' ? 'customer' : 'platform'
  } catch { if (my === seq) own.value = 'unknown' }
}, { immediate: true })

const needReason = computed(() => own.value === 'customer' || forced.value)
const missing = computed(() => {
  const m = []
  if (typed.value !== cur.value?.code) m.push('位号')
  if (needReason.value && !reason.value.trim()) m.push('原因')
  return m
})
const ready = computed(() => !!props.device && own.value !== 'loading' && !missing.value.length && !busy.value && !gone.value)

// 回车提交：和按钮同一套条件（位号、原因、归属、处理中都在 ready 里）；输入法上屏候选词的那一下回车不算
function onEnter(e) { if (e.isComposing || e.keyCode === 229) return; submit() }
async function submit() {
  if (!ready.value) return
  const d = props.device, my = seq
  busy.value = true; err.value = ''
  try {
    const r = await api.removeConfigDevice(d.id, typed.value, reason.value.trim())
    emit('done', { device: d, result: r })
  } catch (e) {
    const x = removeError(e)
    if (x.refresh) emit('stale')
    if (my !== seq) return           // 等回包时对话框已经关了或换了设备
    err.value = x.text
    if (x.needReason) forced.value = true
    if (x.refresh) gone.value = true
  } finally { if (my === seq) busy.value = false }
}
</script>

<template>
  <Dialog :open="!!device" :modal="false" @update:open="(o) => !o && emit('close')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-lg', DIALOG_TOUCH]" data-testid="remove-dialog">
      <DialogHeader>
        <DialogTitle class="pr-8 [overflow-wrap:anywhere]">把 {{ devText(cur) }} 移出项目</DialogTitle>
        <DialogDescription>设备、测点和历史数据都保留；移错了可以在「已移出」里移回。</DialogDescription>
      </DialogHeader>
      <ul class="flex list-disc flex-col gap-1.5 pl-5 text-sm" data-testid="remove-notes">
        <li>看板和告警评估不再计入这台设备；它名下还没恢复的告警会自动关闭，备注「设备已移出」。</li>
        <li v-if="own === 'loading'"><Skeleton class="h-5 w-48" data-testid="remove-own-loading" /></li>
        <li v-else-if="own === 'customer'" class="font-medium text-destructive" data-testid="remove-customer">这是客户自有设备：移出后台账记录直接报废，报废不能撤销（以后移回会新建一条台账记录）。原因必填。</li>
        <li v-else-if="own === 'platform'" data-testid="remove-platform">硬件 <span class="break-all font-mono text-xs">{{ asset?.asset_code || cur?.asset_code }}</span> 回到「已分配」，可以再配到本代理商的其他项目。</li>
        <li v-else-if="own === 'unknown'" data-testid="remove-unknown">没查到这台设备的台账归属，两种情况都可能：<span class="font-medium text-destructive">如果是客户自有设备，移出后台账记录直接报废、不能撤销，并且必须填原因；</span>如果是平台硬件，移出后回到「已分配」，可以再配到本代理商的其他项目。</li>
        <li>移出只改草稿：之后还要「提交版本」并下发，网关才会停止采集。</li>
      </ul>
      <div class="flex flex-col gap-3 text-sm">
        <div class="flex flex-col gap-1.5">
          <div class="flex flex-wrap items-center gap-x-1 gap-y-1"><label for="remove-confirm">请输入位号</label>
            <span class="inline-flex min-w-0 items-center gap-0.5 rounded bg-muted py-0.5 pl-1.5 pr-0.5"><code class="break-all font-mono text-foreground" data-testid="remove-expect">{{ cur?.code }}</code><CopyCode v-if="cur" :value="cur.code" label="位号" class="max-md:size-10" /></span><span>以确认</span></div>
          <Input id="remove-confirm" v-model="typed" autocomplete="off" autocapitalize="off" spellcheck="false" :placeholder="cur?.code" class="font-mono max-md:h-10" data-testid="remove-confirm-input" @keydown.enter="onEnter" />
        </div>
        <div class="flex flex-col gap-1.5">
          <label for="remove-reason">原因<span class="ml-1 text-xs text-muted-foreground" data-testid="remove-reason-hint">{{ needReason ? '必填' : '选填，记进操作日志和设备库履历' }}</span></label>
          <Input id="remove-reason" v-model="reason" maxlength="200" placeholder="如：设备拆除、配错了项目" class="max-md:h-10" :aria-invalid="needReason && !!err && !reason.trim()" data-testid="remove-reason" @keydown.enter="onEnter" />
        </div>
      </div>
      <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive [overflow-wrap:anywhere]" data-testid="remove-error">{{ err }}</p>
      <p v-else-if="missing.length" class="text-xs text-muted-foreground" data-testid="remove-missing">还差：{{ missing.join('、') }}</p>
      <DialogFooter>
        <Button variant="outline" class="max-md:h-10" data-testid="remove-cancel" @click="emit('close')">{{ gone ? '关闭' : '取消' }}</Button>
        <Button variant="destructive" class="max-md:h-10" :disabled="!ready" data-testid="remove-ok" @click="submit">{{ busy ? '处理中…' : '移出' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
