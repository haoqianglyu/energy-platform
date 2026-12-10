<script setup>
// 一块电表的用电配置字段（P1-14）：总表、大类、细分、区域、计量对象、max_kw。用电分类页签的编辑和批量、添加设备、设备「配置」对话框共用。
// 勾了总表：大类、细分置灰并清空。细分按所选大类过滤（平台预置 + 本项目自建），可就地新建项目细分；区域可就地新建（选上级，可多级）。
// batch = 批量设置：只出大类 / 细分 / 区域，每项多一个「不改」（KEEP）。下拉用原生 select：手机上是系统选择器，字号 16px。
import { ref, computed } from 'vue'
import { Plus } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import TickBox from './TickBox.vue'
import { AREA_KIND, KEEP, DEV_CAP, areaTree, subOptions, catOptions, kwError, energyErr } from '../energy.js'

const form = defineModel('form', { type: Object, required: true })
const props = defineProps({ refs: { type: Object, required: true }, orig: { type: Object, default: null }, selfId: { type: Number, default: null }, batch: Boolean, disabled: Boolean })
const SEL = 'h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-2 text-sm shadow-xs disabled:cursor-not-allowed disabled:opacity-50 max-md:h-10 max-md:text-base dark:bg-input/30'
const label = 'mb-1.5 block text-xs text-muted-foreground'
const total = computed(() => !props.batch && !!form.value.is_total)
const keep = (k) => form.value[k] === KEEP
// select 的值都是字符串：'' = 不填（null），KEEP = 不改，其余按字段转回编码 / 数字
const bind = (k, after) => computed({ get: () => (form.value[k] == null ? '' : String(form.value[k])),
  set: (v) => { form.value[k] = v === '' ? null : v === KEEP || k === 'category_code' ? v : +v; after?.(v) } })
const cat = bind('category_code', (v) => { form.value.subitem_id = v === KEEP ? KEEP : null; newSub.value = null })
const sub = bind('subitem_id'), area = bind('area_id'), meas = bind('measures_device_id')
function setTotal(on) { form.value.is_total = on; if (on) { form.value.category_code = null; form.value.subitem_id = null; newSub.value = null } }

const cats = computed(() => catOptions(props.refs.cats, props.orig?.category_code ? { code: props.orig.category_code, name: props.orig.category_name } : null))
const subs = computed(() => (keep('category_code') ? [] : subOptions(props.refs.cats, props.refs.subs, form.value.category_code,
  props.orig?.subitem_id && props.orig.category_code === form.value.category_code ? { id: props.orig.subitem_id, name: props.orig.subitem_name } : null)))
const areas = computed(() => areaTree(props.refs.areas))
const devs = computed(() => {
  const o = props.refs.devices.filter((d) => d.kind !== 'meter' && d.id !== props.selfId).map((d) => ({ id: d.id, text: `${d.code} · ${d.name}${d.status === 'retired' ? '（已移出）' : ''}` }))
  const cur = form.value.measures_device_id
  if (cur != null && !o.some((x) => x.id === cur)) o.push({ id: cur, text: `设备 #${cur}` })
  return o
})
const kwErr = computed(() => (props.batch ? '' : kwError(form.value.max_kw)))

// ---- 就地新建：细分（本项目自建，属于所选大类）、区域（可选上级） ----
const newSub = ref(null), newArea = ref(null), nBusy = ref(false), nErr = ref('')
const canNewSub = computed(() => !props.disabled && !total.value && form.value.category_code && !keep('category_code'))
async function saveSub() {
  nBusy.value = true; nErr.value = ''
  try { const x = await props.refs.addSub({ category_code: form.value.category_code, name: newSub.value.trim() }); form.value.subitem_id = x.id; newSub.value = null }
  catch (e) { nErr.value = energyErr(e) } finally { nBusy.value = false }
}
async function saveArea() {
  nBusy.value = true; nErr.value = ''
  const a = newArea.value
  try { const x = await props.refs.addArea({ name: a.name.trim(), kind: a.kind, parent_id: a.parent === '' ? null : +a.parent }); form.value.area_id = x.id; newArea.value = null }
  catch (e) { nErr.value = energyErr(e) } finally { nBusy.value = false }
}
// 设备多于 DEV_CAP 台时下拉没列全：按位号 / 名称搜，搜到的并进下拉（Codex r1 建议 3）
const mq = ref(''), mBusy = ref(false), mNote = ref('')
async function findDev() {
  mBusy.value = true; mNote.value = ''
  try { const n = await props.refs.findDevices(mq.value.trim()); mNote.value = n ? `找到 ${n} 台，已加进下拉` : '没有找到，换个位号或名称试试' }
  catch (e) { mNote.value = `没查到：${energyErr(e)}` } finally { mBusy.value = false }
}
const opener = (k) => { nErr.value = ''; if (k === 'sub') newSub.value = newSub.value == null ? '' : null; else newArea.value = newArea.value ? null : { name: '', kind: 'other', parent: '' } }
</script>

<template>
  <!-- 两步保存进行中整块只读（disabled），提交用的是点保存那一刻的值（Codex r1 建议 1） -->
  <fieldset :disabled="disabled" class="grid min-w-0 gap-3 sm:grid-cols-2" data-testid="energy-fields">
    <TickBox v-if="!batch" class="text-sm sm:col-span-2" :checked="!!form.is_total" :disabled="disabled" data-testid="ef-total" @change="setTotal($event.target.checked)">
      总表（项目总进线）<span class="text-xs text-muted-foreground">{{ total ? '总表不分大类和细分' : '' }}</span></TickBox>
    <div><span :class="label">大类</span>
      <select v-model="cat" :class="SEL" :disabled="disabled || total" aria-label="大类" data-testid="ef-cat">
        <option v-if="batch" :value="KEEP">不改</option><option value="">{{ batch ? '清空（未归类）' : '未归类' }}</option>
        <option v-for="c in cats" :key="c.code" :value="c.code">{{ c.name }}</option></select></div>
    <div><span :class="label">细分</span>
      <select v-model="sub" :class="SEL" :disabled="disabled || total || !form.category_code || keep('category_code')" aria-label="细分" data-testid="ef-sub">
        <option v-if="batch && keep('category_code')" :value="KEEP">不改</option><option value="">{{ form.category_code && !keep('category_code') ? '不细分' : '先选大类' }}</option>
        <option v-for="s in subs" :key="s.id" :value="String(s.id)">{{ s.name }}{{ s.own ? '（本项目）' : '' }}</option></select>
      <Button v-if="canNewSub" type="button" variant="link" class="h-10 px-0 text-xs md:h-7" data-testid="ef-new-sub" @click="opener('sub')"><Plus />新建本项目细分</Button></div>
    <div v-if="newSub != null" class="flex flex-wrap items-center gap-2 rounded-md border border-dashed p-2 sm:col-span-2" data-testid="ef-sub-form">
      <Input v-model="newSub" maxlength="40" placeholder="细分名称，如 注塑" class="h-9 min-w-0 flex-1 max-md:h-10 max-md:text-base" aria-label="新细分名称" data-testid="ef-sub-name" />
      <Button type="button" size="sm" class="max-md:h-10" :disabled="!newSub.trim() || nBusy" data-testid="ef-sub-save" @click="saveSub">添加</Button>
      <Button type="button" size="sm" variant="ghost" class="max-md:h-10" @click="newSub = null">取消</Button></div>
    <div><span :class="label">区域</span>
      <select v-model="area" :class="SEL" :disabled="disabled" aria-label="区域" data-testid="ef-area">
        <option v-if="batch" :value="KEEP">不改</option><option value="">{{ batch ? '清空' : '不填' }}</option>
        <option v-for="a in areas" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select>
      <Button v-if="!disabled" type="button" variant="link" class="h-10 px-0 text-xs md:h-7" data-testid="ef-new-area" @click="opener('area')"><Plus />新建区域</Button></div>
    <template v-if="!batch">
      <div><span :class="label">计量对象（这块表量的设备）</span>
        <select v-model="meas" :class="SEL" :disabled="disabled" aria-label="计量对象" data-testid="ef-measures">
          <option value="">不填</option><option v-for="d in devs" :key="d.id" :value="String(d.id)">{{ d.text }}</option></select>
        <div v-if="refs.devCapped" class="mt-1.5 flex flex-col gap-1.5" data-testid="ef-measures-cap">
          <span class="text-xs text-muted-foreground">项目设备多于 {{ DEV_CAP }} 台，下拉只列前 {{ DEV_CAP }} 台；找不到的按位号或名称搜一下，搜到的会加进下拉。</span>
          <div class="flex gap-2"><Input v-model="mq" maxlength="80" placeholder="位号或名称" class="h-9 min-w-0 flex-1 max-md:h-10 max-md:text-base" aria-label="搜设备" data-testid="ef-measures-q" @keydown.enter.prevent="mq.trim() && findDev()" />
            <Button type="button" size="sm" variant="outline" class="max-md:h-10" :disabled="!mq.trim() || mBusy" data-testid="ef-measures-find" @click="findDev">搜设备</Button></div>
          <span v-if="mNote" class="text-xs text-muted-foreground" data-testid="ef-measures-note">{{ mNote }}</span></div></div>
      <div><span :class="label">最大功率 max_kw</span>
        <Input v-model="form.max_kw" type="number" inputmode="decimal" min="0" step="any" placeholder="选填，识别读数跳变用" class="tabular-nums max-md:h-10 max-md:text-base" :disabled="disabled" :aria-invalid="!!kwErr" aria-label="最大功率" data-testid="ef-kw" />
        <span v-if="kwErr" class="mt-1 block text-xs text-destructive" data-testid="ef-kw-err">{{ kwErr }}</span></div>
    </template>
    <div v-if="newArea" class="grid gap-2 rounded-md border border-dashed p-2 sm:col-span-2 sm:grid-cols-3" data-testid="ef-area-form">
      <Input v-model="newArea.name" maxlength="40" placeholder="区域名称，如 3 号楼" class="h-9 max-md:h-10 max-md:text-base" aria-label="新区域名称" data-testid="ef-area-name" />
      <select v-model="newArea.kind" :class="SEL" aria-label="区域类型"><option v-for="(t, k) in AREA_KIND" :key="k" :value="k">{{ t }}</option></select>
      <select v-model="newArea.parent" :class="SEL" aria-label="上级区域" data-testid="ef-area-parent"><option value="">顶层（没有上级）</option><option v-for="a in areas" :key="a.id" :value="String(a.id)">{{ a.path }}</option></select>
      <div class="flex gap-2 sm:col-span-3"><Button type="button" size="sm" class="max-md:h-10" :disabled="!newArea.name.trim() || nBusy" data-testid="ef-area-save" @click="saveArea">添加区域</Button>
        <Button type="button" size="sm" variant="ghost" class="max-md:h-10" @click="newArea = null">取消</Button></div></div>
    <p v-if="nErr" class="text-xs text-destructive sm:col-span-2" role="alert" data-testid="ef-new-err">{{ nErr }}</p>
  </fieldset>
</template>
