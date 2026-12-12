<script setup>
// 一家服务商的贴牌设置（P1-18，接口 P1-17：GET / PATCH /api/admin/agents/{id}/brand、PUT / DELETE …/brand/images/{kind}）。
// 服务商管理员在「品牌设置」页改自己的；平台管理员在服务商详情的「品牌」页签里开通 / 关闭、改「技术支持：刻度云」、也能编辑。
// 开通和技术支持字样只看接口给的 can_set_enabled / can_set_powered_by：不能改的只读显示，提交时也不带（决策记录 2026-12-10 第 1 条）。
// 图片：上传前先在前端查 PNG 和大小给好懂的提示（brandImage.js），最终以后端 422 brand_invalid 的原话为准。
import { ref, computed, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Save, Undo2, Upload, Trash2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import TickBox from './TickBox.vue'
import FileDropZone from './FileDropZone.vue'
import BrandLogo from '@/components/BrandLogo.vue'
import { api, errText } from '../api.js'
import { can } from '../me.js'
import { loadBrand, supportText, POWERED_BY } from '@/brand.js'
import { KINDS, LIMITS, MAX_BYTES, checkPng, toBase64 } from '../brandImage.js'

const props = defineProps({ agentId: { type: Number, required: true } })
const FIELDS = [['brand_name', '品牌名称', 20, '如：锡能云'], ['tagline', '副标题', 40, '如：空压站节能服务'], ['support_name', '客服联系人', 40, '如：客服中心'],
  ['support_phone', '客服电话', 20, '如：0510-8000 0000'], ['support_email', '客服邮箱', 100, '如：service@example.com'], ['support_hours', '服务时间', 40, '如：工作日 9:00–18:00']]
const d = ref(null), loadErr = ref(''), form = ref({}), busy = ref(false), saveErr = ref(''), imgBusy = ref(''), imgErr = ref({})
const rw = computed(() => can('brand', 'rw'))
const toForm = (x) => ({ brand_name: x.brand_name || '', tagline: x.tagline || '', ...Object.fromEntries(['name', 'phone', 'email', 'hours'].map((k) => [`support_${k}`, x.support?.[k] || ''])),
  enabled: x.enabled, show_powered_by: x.show_powered_by })
function apply(x) { d.value = x; form.value = toForm(x) }
async function load() {
  loadErr.value = ''; d.value = null
  try { apply(await api.agentBrand(props.agentId)) } catch (e) { loadErr.value = `加载失败（${errText(e)}）` }
}
watch(() => props.agentId, load, { immediate: true })

const check = (k, v) => {
  v = (v || '').trim()
  if (k === 'support_phone' && !/^[0-9+\- ]*$/.test(v)) return '只能填数字、+、- 和空格'
  if (k === 'support_email' && v && !/^[^@\s]+@[^@\s]+\.[^@\s.]+$/.test(v)) return '邮箱格式不对'
  if (k === 'brand_name' && !v && form.value.enabled) return '开通贴牌要先填品牌名称'
  return ''
}
const errs = computed(() => Object.fromEntries(FIELDS.map(([k]) => [k, check(k, form.value[k])])))
const orig = computed(() => (d.value ? toForm(d.value) : {}))
// 改了哪些：文字去首尾空白再比；开通 / 技术支持字样只有能改的人才算（提交时也只带这些）
const changed = computed(() => {
  const out = {}
  for (const [k] of FIELDS) if ((form.value[k] || '').trim() !== orig.value[k]) out[k] = (form.value[k] || '').trim()
  if (d.value?.can_set_enabled && form.value.enabled !== orig.value.enabled) out.enabled = form.value.enabled
  if (d.value?.can_set_powered_by && form.value.show_powered_by !== orig.value.show_powered_by) out.show_powered_by = form.value.show_powered_by
  return out
})
const dirty = computed(() => Object.keys(changed.value).length > 0)
const invalid = computed(() => Object.values(errs.value).some(Boolean))
const noPhone = computed(() => !(form.value.support_phone || '').trim())
const refreshMine = () => loadBrand(() => api.currentBrand())   // 改的是自己看到的牌子时，侧栏 / 标题跟着变

async function save() {
  busy.value = true; saveErr.value = ''
  try { apply(await api.saveAgentBrand(props.agentId, changed.value)); toast.success('品牌设置已保存，客户下次打开页面就会看到'); refreshMine() }
  catch (e) { saveErr.value = errText(e) } finally { busy.value = false }
}

// ---------- 图片 ----------
const fileEl = ref({})
const onDrop = (kind, f) => pick(kind, { target: { files: [f] } })   // 拖到缩略图上的文件走同一个流程
async function pick(kind, ev) {
  const f = ev.target.files?.[0]; ev.target.value = ''
  if (!f) return
  imgErr.value = { ...imgErr.value, [kind]: '' }
  if (f.size > MAX_BYTES) { imgErr.value = { ...imgErr.value, [kind]: checkPng(kind, null, f.size) }; return }   // 先看大小，太大不读进内存
  const bytes = new Uint8Array(await f.arrayBuffer())
  const bad = checkPng(kind, bytes, f.size)
  if (bad) { imgErr.value = { ...imgErr.value, [kind]: bad }; return }
  await imgCall(kind, () => api.putBrandImage(props.agentId, kind, toBase64(bytes)), `${LIMITS[kind][0]}已更新`)
}
const drop = (kind) => imgCall(kind, () => api.deleteBrandImage(props.agentId, kind), `${LIMITS[kind][0]}已删除`)
async function imgCall(kind, fn, ok) {
  imgBusy.value = kind
  try {
    const x = await fn()
    d.value = { ...x }   // 只换图片摘要，表单里没保存的文字不动
    toast.success(ok); refreshMine()
  } catch (e) { imgErr.value = { ...imgErr.value, [kind]: errText(e) } } finally { imgBusy.value = '' }
}

// ---------- 预览：用表单里的文字（没保存的也算）+ 已经传上去的图 ----------
const pv = computed(() => {
  const f = form.value, im = d.value?.images || {}
  return { source: 'agent', name: (f.brand_name || '').trim() || '品牌名称', tagline: (f.tagline || '').trim(), logo_light_url: im.logo_light?.url || null,
    logo_dark_url: im.logo_dark?.url || null, icon_url: im.icon?.url || null, show_powered_by: f.show_powered_by }
})
const pvContact = computed(() => supportText({ name: form.value.support_name, phone: form.value.support_phone, email: form.value.support_email, hours: form.value.support_hours }))
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="brand-panel">
    <p v-if="loadErr" class="text-sm text-destructive">{{ loadErr }}</p>
    <Skeleton v-else-if="!d" class="h-72 w-full" />
    <template v-else>
      <section class="rounded-lg border" data-testid="brand-switches">
        <div class="border-b px-4 py-3 sm:px-5"><h2 class="font-medium">开通状态</h2></div>
        <div class="flex flex-col gap-3 px-4 py-4 text-sm sm:px-5">
          <template v-if="d.can_set_enabled">
            <TickBox :checked="form.enabled" :disabled="!rw" data-testid="brand-enabled" @change="form.enabled = $event.target.checked">开通贴牌（客户登录后看到这家服务商的牌子）</TickBox>
          </template>
          <p v-else data-testid="brand-enabled-ro"><span class="text-muted-foreground">贴牌：</span>{{ d.enabled ? '已开通' : '未开通' }}<span class="text-muted-foreground">（由平台开通）</span></p>
          <template v-if="d.can_set_powered_by">
            <TickBox :checked="form.show_powered_by" :disabled="!rw" data-testid="brand-powered" @change="form.show_powered_by = $event.target.checked">显示「{{ POWERED_BY }}」</TickBox>
          </template>
          <p v-else data-testid="brand-powered-ro"><span class="text-muted-foreground">「{{ POWERED_BY }}」：</span>{{ d.show_powered_by ? '显示' : '不显示' }}<span class="text-muted-foreground">（由平台设置）</span></p>
        </div>
      </section>

      <section class="rounded-lg border" data-testid="brand-texts">
        <div class="border-b px-4 py-3 sm:px-5">
          <h2 class="font-medium">名称与客服联系方式</h2>
          <p class="mt-0.5 text-sm text-muted-foreground">客户的页头、页面标题、续费提示里用。联系方式不会回退成平台客服：不填，客户就看不到。</p>
        </div>
        <div class="grid gap-x-6 gap-y-4 px-4 py-4 sm:grid-cols-2 sm:px-5">
          <label v-for="[k, label, n, ph] in FIELDS" :key="k" class="flex min-w-0 flex-col gap-1.5 text-sm">
            <span class="flex items-baseline justify-between gap-2"><span>{{ label }}</span><span class="text-xs text-muted-foreground">最多 {{ n }} 字</span></span>
            <Input v-model="form[k]" :maxlength="n" :placeholder="ph" :disabled="!rw" :aria-invalid="!!errs[k]" class="max-md:h-10" :data-testid="`brand-${k}`" />
            <span v-if="errs[k]" class="text-xs text-destructive">{{ errs[k] }}</span>
            <span v-else-if="k === 'support_phone' && noPhone" class="text-xs text-[var(--ui-warning-ink)]" data-testid="brand-no-phone">未填客服电话，客户将看不到联系方式</span>
          </label>
        </div>
      </section>

      <section class="rounded-lg border" data-testid="brand-images">
        <div class="border-b px-4 py-3 sm:px-5">
          <h2 class="font-medium">logo 与图标</h2>
          <p class="mt-0.5 text-sm text-muted-foreground">只收 PNG，单张不超过 256 KB。传上去立即生效。</p>
        </div>
        <ul class="divide-y">
          <li v-for="k in KINDS" :key="k" class="grid grid-cols-[7rem_minmax(0,1fr)] items-center gap-3 px-4 py-3 sm:grid-cols-[7rem_minmax(0,1fr)_auto] sm:px-5" :data-testid="`brand-img-${k}`">
            <FileDropZone as="span" accept="image/png" :disabled="!rw || !!imgBusy" hide-error :class="['grid h-14 w-28 place-items-center overflow-hidden rounded-md p-1.5', !rw && 'border-solid', k === 'logo_dark' ? 'bg-[#0f1720]' : 'bg-white']"
                          :title="rw ? '可以把 PNG 拖到这里' : undefined" @file="onDrop(k, $event)" @reject="imgErr = { ...imgErr, [k]: $event }">
              <img v-if="d.images[k]" :src="d.images[k].url" alt="" class="max-h-11 max-w-full object-contain" />
              <span v-else class="text-xs" :class="k === 'logo_dark' ? 'text-white/70' : 'text-zinc-500'">未上传</span>
            </FileDropZone>
            <div class="min-w-0 text-sm">
              <div class="font-medium">{{ LIMITS[k][0] }}<span v-if="d.images[k]?.width" class="ml-2 text-xs font-normal text-muted-foreground">{{ d.images[k].width }}×{{ d.images[k].height }}，{{ Math.ceil(d.images[k].bytes / 1024) }} KB</span></div>
              <div class="text-xs text-muted-foreground">{{ LIMITS[k][6] }}；{{ LIMITS[k][5] ? `边长 ${LIMITS[k][1]}–${LIMITS[k][2]}` : `宽 ${LIMITS[k][1]}–${LIMITS[k][2]}、高 ${LIMITS[k][3]}–${LIMITS[k][4]}` }} 像素</div>
              <p v-if="imgErr[k]" class="mt-1 text-xs text-destructive" role="alert" :data-testid="`brand-img-err-${k}`">{{ imgErr[k] }}</p>
            </div>
            <div v-if="rw" class="col-span-2 flex gap-2 sm:col-span-1">
              <input :ref="(el) => (fileEl[k] = el)" type="file" accept="image/png" class="hidden" :data-testid="`brand-file-${k}`" @change="pick(k, $event)" />
              <Button variant="outline" size="sm" class="max-md:h-10" :disabled="!!imgBusy" @click="fileEl[k]?.click()"><Upload />{{ imgBusy === k ? '上传中…' : d.images[k] ? '更换' : '上传' }}</Button>
              <Button v-if="d.images[k]" variant="ghost" size="sm" class="max-md:h-10" :disabled="!!imgBusy" :data-testid="`brand-del-${k}`" @click="drop(k)"><Trash2 />删除</Button>
            </div>
          </li>
        </ul>
      </section>

      <section class="rounded-lg border" data-testid="brand-preview">
        <div class="border-b px-4 py-3 sm:px-5"><h2 class="font-medium">预览</h2><p class="mt-0.5 text-sm text-muted-foreground">客户看板的页头，浅色、深色主题各一张。</p></div>
        <div class="grid gap-3 px-4 py-4 sm:grid-cols-2 sm:px-5">
          <div v-for="t in ['light', 'dark']" :key="t" class="flex h-14 min-w-0 items-center gap-2 overflow-hidden rounded-md border px-4 text-[15px] font-semibold"
               :class="t === 'dark' ? 'bg-[#0f1720] text-white' : 'bg-white text-zinc-900'" :data-testid="`brand-preview-${t}`">
            <BrandLogo :b="pv" :theme="t" :size="24" wide /><span v-if="!pv.logo_light_url" class="truncate">{{ pv.name }}</span>
          </div>
        </div>
        <p class="border-t px-4 py-3 text-sm text-muted-foreground sm:px-5">
          续费提示：续费请联系服务商<template v-if="pvContact">：<span class="text-foreground" data-testid="brand-preview-contact">{{ pvContact }}</span></template>。
          <template v-if="pv.show_powered_by">页脚显示「{{ POWERED_BY }}」。</template>
        </p>
      </section>

      <div v-if="rw" class="flex flex-wrap items-center justify-end gap-2">
        <p v-if="saveErr" class="mr-auto text-sm text-destructive" role="alert" data-testid="brand-save-err">{{ saveErr }}</p>
        <Button v-if="dirty" variant="ghost" class="max-md:h-10" @click="apply(d)"><Undo2 />撤销修改</Button>
        <Button class="max-md:h-10" :disabled="!dirty || invalid || busy" data-testid="brand-save" @click="save"><Save />{{ busy ? '保存中…' : '保存' }}</Button>
      </div>
    </template>
  </div>
</template>
