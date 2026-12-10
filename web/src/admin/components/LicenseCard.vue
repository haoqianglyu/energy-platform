<script setup>
// 项目详情的年费许可卡片：状态、起止日期、剩余天数。平台 / 代理商另看类型、备注和历史；只有平台管理员能续费、改到期日
// （ConfirmDanger 输入站码确认，对应后端 confirm）。客户侧只读，接口本来就不给类型 / 备注 / 历史（§1.3 细则 4）。
// 未开通（not_activated，P1-08）：项目在跟进阶段、还没有许可行——只写一句什么时候开通，不出起止日期，也不给续费（后端跟进阶段续费 409）。
// 产品模块（P1-12）：卡片上写开通了哪些（客户侧也写）；续费对话框勾模块（缺省沿用当前）；平台管理员另有「改开通模块」（加购 / 减购，
// POST license/products，到期日不变），代理商、客户没有这个入口。未开通的项目不写模块。
import { bjDay } from '@/format.js'
import { ref, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { RefreshCw, CalendarCog, Blocks } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import DatePicker from '@/components/form/DatePicker.vue'
import LicenseBadge from './LicenseBadge.vue'
import ConfirmDanger from './ConfirmDanger.vue'
import ProductChecks from './ProductChecks.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { support, loadSupport, contactLine } from '../support.js'
import { daysText, addDays, plusYear, todayYmd, LIC_LABEL, licKey } from '../../license.js'
import { PRODUCTS, normProducts, productsText } from '../../products.js'

const props = defineProps({ project: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const l = ref(null), err = ref(''), act = ref(null), busy = ref(false), actErr = ref('')
const starts = ref(''), ends = ref(''), note = ref(''), prods = ref([])
const platformRw = computed(() => can('licenses', 'rw') && me.value?.caps?.licenses?.scope === 'platform')
const inner = computed(() => ['platform', 'agent'].includes(me.value?.caps?.licenses?.scope))
async function load() { err.value = ''; try { l.value = await api.projectLicense(props.project.id) } catch (e) { err.value = errText(e) } }
watch(() => props.project.id, load, { immediate: true })
loadSupport()
// 客户侧的「续费请联系服务商」后面接谁的客服：按这个项目取品牌（跨两家代理商的账号也对得上，P1-18）；取失败按平台缺省（平台客服）
const projBrand = ref(null)
watch(() => props.project.id, async (id) => { projBrand.value = null; if (inner.value) return; const b = await api.currentBrand(id).catch(() => ({ source: 'default' })); if (id === props.project.id) projBrand.value = b }, { immediate: true })
const contact = computed(() => (projBrand.value ? contactLine(projBrand.value, support.value) : ''))   // 品牌没取到前不显示，免得先闪平台客服
const KIND = { paid: '付费', internal: '内部' }
const inactive = computed(() => l.value?.state === 'not_activated')
const rows = computed(() => {
  const x = l.value; if (!x) return []
  return [['模块', productsText(x.products)], ['起始日', x.starts_on || '—'], ['到期日', x.ends_on || (x.kind === 'internal' ? '长期' : '—')], ['剩余', daysText(x)],
    ...(inner.value ? [['类型', KIND[x.kind] || '—'], ...(x.note ? [['备注', x.note]] : [])] : [])]
})
function ask(kind) {
  const x = l.value; act.value = kind; actErr.value = ''; note.value = ''
  prods.value = normProducts(x.products).length ? normProducts(x.products) : [...PRODUCTS]   // 续费 / 改模块：缺省沿用当前
  if (kind === 'renew') { starts.value = x.ends_on ? addDays(x.ends_on, 1) : todayYmd(); ends.value = plusYear(starts.value) }
  else ends.value = x.ends_on
}
const sameProds = computed(() => prods.value.join() === normProducts(l.value?.products).join())
const valid = computed(() => (act.value === 'products' ? prods.value.length > 0 && !sameProds.value
  : !!ends.value && (act.value === 'renew' ? !!starts.value && ends.value >= starts.value && prods.value.length > 0 : ends.value >= l.value?.starts_on && ends.value !== l.value?.ends_on)))
const TITLE = { renew: (n) => `为「${n}」续费`, end: (n) => `改「${n}」的到期日`, products: (n) => `改「${n}」开通的模块` }
const OK = { renew: '续费', end: '改到期日', products: '改开通模块' }
const desc = computed(() => ({ renew: '追加一条付费许可，下一次请求就按新日期算，停服的项目立即恢复。', end: `起始日沿用 ${l.value?.starts_on}；改早了可能立即进入宽限期或停服。`,
  products: `加购或减购模块：追加一条许可，类型和起止日期沿用当前，到期日不变（${l.value?.ends_on || '长期'}）。看板菜单下一次刷新就按新模块显示。` })[act.value] || '')
async function run(confirm) {
  busy.value = true; actErr.value = ''
  try {
    const b = { ends_on: ends.value, note: note.value.trim() || null, confirm }
    if (act.value === 'products') {
      l.value = await api.setLicenseProducts(props.project.id, { products: prods.value, note: b.note, confirm })
      toast.success(`开通模块已改为「${productsText(l.value.products)}」，到期日不变`)
    } else {
      l.value = act.value === 'renew' ? await api.renewLicense(props.project.id, { ...b, starts_on: starts.value, products: prods.value }) : await api.setLicenseEnd(props.project.id, b)
      toast.success(`${act.value === 'renew' ? '已续费' : '到期日已改'}，现在是「${LIC_LABEL[licKey(l.value)]}」，到 ${l.value.ends_on}`)
    }
    act.value = null; emit('changed', l.value)
  } catch (e) { actErr.value = errText(e) } finally { busy.value = false }
}
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串
</script>

<template>
  <section class="flex flex-col gap-3 rounded-lg border p-5 text-sm" data-testid="license-card">
    <div class="flex items-center justify-between gap-2">
      <div class="font-medium">年费许可</div>
      <LicenseBadge v-if="l" :lic="l" />
    </div>
    <p v-if="err" class="text-destructive">许可没有取到：{{ err }}</p>
    <Skeleton v-else-if="!l" class="h-20 w-full" />
    <template v-else>
      <p v-if="inactive" class="text-muted-foreground" data-testid="lic-not-activated">{{ inner ? '项目还在跟进阶段。在上方阶段条「标记已签合同」时开通年费许可。' : '项目还在跟进阶段，签合同后由服务商开通年费许可。' }}</p>
      <dl v-else class="grid grid-cols-[4.5rem_1fr] gap-x-3 gap-y-2">
        <template v-for="[k, v] in rows" :key="k"><dt class="text-muted-foreground">{{ k }}</dt><dd class="min-w-0 break-words tabular-nums" :data-testid="`lic-${k}`">{{ v }}</dd></template>
      </dl>
      <div v-if="platformRw && !inactive" class="flex flex-wrap gap-2 border-t pt-3">
        <Button size="sm" class="max-md:h-10" data-testid="lic-renew" @click="ask('renew')"><RefreshCw />续费</Button>
        <Button v-if="l.kind === 'paid'" size="sm" variant="outline" class="max-md:h-10" data-testid="lic-set-end" @click="ask('end')"><CalendarCog />改到期日</Button>
        <Button v-if="l.license_id" size="sm" variant="outline" class="max-md:h-10" data-testid="lic-products" @click="ask('products')"><Blocks />改开通模块</Button>
      </div>
      <details v-if="l.history?.length" class="group border-t pt-3" data-testid="lic-history">
        <summary class="cursor-pointer list-none text-muted-foreground select-none hover:text-foreground">历史记录（{{ l.history.length }}）<span class="ml-1 inline-block transition-transform group-open:rotate-90">›</span></summary>
        <ol class="mt-2 flex flex-col gap-2">
          <li v-for="h in l.history" :key="h.id" class="rounded-md bg-muted/50 px-3 py-2">
            <div class="flex justify-between gap-2 tabular-nums"><span>{{ KIND[h.kind] }} · {{ h.starts_on }} → {{ h.ends_on || '长期' }}</span><span class="text-xs text-muted-foreground">{{ productsText(h.products) }}</span></div>
            <div class="mt-0.5 text-xs text-muted-foreground">{{ h.created_by || '系统' }} · {{ day(h.created_at) }}<template v-if="h.note"> · {{ h.note }}</template></div>
          </li>
        </ol>
      </details>
      <p v-if="!inner && !inactive" class="text-xs text-muted-foreground">续费请联系服务商。<template v-if="contact"><span class="text-foreground" data-testid="lic-support">{{ contact }}</span>。</template>到期前 30 天、7 天会在看板提醒管理员。</p>
    </template>

    <ConfirmDanger v-if="l" :open="!!act" :expect="project.code" expect-label="站码" :busy="busy" :error="actErr" :blocked="!valid"
      :title="act ? TITLE[act](project.name) : ''" :confirm-text="OK[act]" :description="desc"
      @update:open="(o) => !o && (act = null)" @confirm="run">
      <div v-if="act === 'products'" class="flex flex-col gap-3">
        <ProductChecks v-model="prods" testid="lic-prods" :hint="sameProds ? '和当前开通的模块相同，改一下再提交' : ''" />
        <label class="flex flex-col gap-1.5"><span class="text-muted-foreground">备注（选填，客户看不到）</span><Input v-model="note" maxlength="200" placeholder="如加购合同号" data-testid="lic-prods-note" /></label>
      </div>
      <div v-else class="grid grid-cols-2 gap-3">
        <label v-if="act === 'renew'" class="flex flex-col gap-1.5"><span class="text-muted-foreground">起始日</span><DatePicker v-model="starts" data-testid="renew-start" /></label>
        <label class="flex flex-col gap-1.5" :class="act !== 'renew' && 'col-span-2'"><span class="text-muted-foreground">{{ act === 'renew' ? '新到期日' : '到期日' }}</span><DatePicker v-model="ends" :min="act === 'renew' ? starts : l.starts_on" :shortcuts="(act === 'renew' ? starts : l.starts_on) ? [{ label: '+1 年', value: plusYear(act === 'renew' ? starts : l.starts_on) }] : []" data-testid="renew-end" /></label>
        <ProductChecks v-if="act === 'renew'" v-model="prods" testid="renew-products" class="col-span-2" hint="缺省沿用当前开通的模块。" />
        <label class="col-span-2 flex flex-col gap-1.5"><span class="text-muted-foreground">备注（选填，客户看不到）</span><Input v-model="note" maxlength="200" placeholder="如合同号" data-testid="renew-note" /></label>
      </div>
    </ConfirmDanger>
  </section>
</template>
