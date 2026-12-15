<script setup>
// 通过 / 驳回型号提交单（P2-10b）。挂在服务商私有品牌下的，通过时要选品牌也转公共还是并入已有的公共品牌；选了并入就按那个品牌再查一次同号。
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import Combobox from '@/components/form/Combobox.vue'
import { api } from '../api.js'
import { MODEL_STATUS, TOUCH } from '../models.js'
import { DECIDE_POLL, LOST_POLL, SUB_STATUS, noReply, reviewErrText } from '../modelReview.js'

const kind = defineModel('kind', { type: String, default: '' })   // '' 关 / approve / reject
const props = defineProps({ sub: { type: Object, required: true } })
const emit = defineEmits(['done'])
const f = reactive({ brand: '', brand_id: null, comment: '', busy: false, err: '', brands: [], brandErr: '', checking: false, unknown: false, similar: [], looking: false, lookErr: '' })   // unknown = 没收到回复、提交单也读不出来：只能「再查一次」，关了框再开也一样，读到了才解除
watch(() => props.sub, () => { f.unknown = false })
const ok = computed(() => (f.unknown ? true : kind.value === 'reject' ? !!f.comment.trim() : !props.sub.brand_private || f.brand === 'publish' || (f.brand === 'merge' && f.brand_id && !f.looking && !same.value)) && !f.busy)
const opts = computed(() => f.brands.filter((b) => b.visibility !== 'private' && b.status === 'active').map((b) => ({ value: b.id, label: b.name, hint: b.code })))
async function loadBrands() { f.brandErr = ''; try { f.brands = await api.modelBrands() } catch (e) { f.brandErr = reviewErrText(e) } }
watch(kind, (k) => { if (!k) return; Object.assign(f, { brand: '', brand_id: null, comment: '', busy: false, err: '', similar: [], looking: false, lookErr: '' }); if (k === 'approve' && props.sub.brand_private) loadBrands() })
let seq = 0, gone = false
onBeforeUnmount(() => { gone = true })
async function look() {   // 按打算并入的品牌查相近的型号；没查完不让点通过，没查到只提醒（通过时后端还会查同号）
  const my = ++seq, id = f.brand_id
  Object.assign(f, { similar: [], looking: false, lookErr: '' })
  if (f.brand !== 'merge' || !id) return
  f.looking = true
  try { const r = await api.modelSubmission(props.sub.id, { brand_id: id, signal: AbortSignal.timeout(LOST_POLL.wait) }); if (my === seq) f.similar = r.similar.filter((x) => x.brand_id === id) }
  catch (e) { if (my === seq) f.lookErr = reviewErrText(e, '没收到服务器的回复') } finally { if (my === seq) f.looking = false }
}
watch(() => [f.brand, f.brand_id], look)
const same = computed(() => f.similar.find((x) => x.same_no)?.model_no || '')
/** 没收到回复：请求可能还在后台跑，隔一会儿查一次，等状态变了或时间到（等待和读取都不超过剩下的时间）。返回最后读到的状态，读不出来是 null */
async function settled(id, once) {   // once = 「再查一次」：读到什么状态都算数，不等它变
  const end = Date.now() + (once ? DECIDE_POLL.wait : DECIDE_POLL.total), rest = (n) => Math.min(n, end - Date.now())
  let st = null
  while (!gone && rest(1) > 0) {
    const wait = rest(DECIDE_POLL.wait)
    try { st = (await api.modelSubmission(id, { signal: AbortSignal.timeout(wait) }))?.status || null } catch { if (wait === DECIDE_POLL.wait) st = null }   // 时间不够被掐断的不算，留着前面读到的
    if (st && (once || st !== 'pending')) break
    if (rest(1) > 0) await new Promise((r) => setTimeout(r, rest(DECIDE_POLL.ms)))
  }
  return st
}
async function go() {
  f.busy = true; f.err = ''
  const c = f.comment.trim(), id = props.sub.id, reject = kind.value === 'reject', brand = props.sub.brand_private ? f.brand : ''
  try {
    if (f.unknown) throw new TypeError('先查结果')
    const r = reject ? await api.rejectSubmission(id, c) : await api.approveSubmission(id, { ...(c ? { comment: c } : {}), ...(brand ? { brand } : {}), ...(brand === 'merge' ? { brand_id: f.brand_id } : {}) })
    if (r?.status !== (reject ? 'rejected' : 'approved')) throw new TypeError('回复不完整')   // 正文断了：当没收到回复
    toast.success(`${props.sub.model_no} ${reject ? '已驳回' : '已通过，所有服务商都能用了'}`); kind.value = ''; emit('done')
  } catch (e) {
    if (gone) return
    if (noReply(e)) {
      f.checking = true
      const st = await settled(id, f.unknown)
      if (gone) return
      f.unknown = !st
      if (st && st !== 'pending') { toast.info(`${props.sub.model_no} 现在是「${SUB_STATUS[st]}」`); kind.value = ''; emit('done') }
      else f.err = st ? '没收到服务器的回复，提交单还是待审核，请再试一次' : '没收到服务器的回复，提交单也读不出来，不知道办成了没有。网络好了再查一次'
    } else { f.err = reviewErrText(e); if ([409, 422].includes(e.status)) emit('done') }   // 重读：可能刚被撤回、改过，或者品牌刚转成公共的
  } finally { f.busy = f.checking = false }
}
const radio = (on) => ['flex min-h-10 w-full items-start gap-2 rounded-md border px-3 py-2 text-left text-sm !h-auto', on ? 'border-foreground/40 bg-accent' : 'hover:bg-accent/60']
</script>

<template>
  <Dialog :open="!!kind" :modal="false" @update:open="(o) => !f.busy && !o && (kind = '')">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', TOUCH]" data-testid="rv-dialog" @interact-outside="(e) => e.preventDefault()">
      <DialogHeader><DialogTitle>{{ kind === 'reject' ? '驳回' : '通过' }} {{ sub.model_no }}？</DialogTitle>
        <DialogDescription>{{ kind === 'reject' ? '型号不变，服务商看到原因后可以改好重新提交。' : '通过后所有服务商都能看到和使用这个型号，以后由平台维护。通过了不能撤销，只能停产这个型号。' }}</DialogDescription></DialogHeader>
      <div v-if="kind === 'approve' && sub.brand_private" class="flex flex-col gap-2" role="radiogroup" aria-label="品牌怎么处理" data-testid="rv-brand">
        <p class="text-sm">品牌「{{ sub.snapshot.brand?.name }}」是这家服务商自己建的，要选怎么处理：</p>
        <button type="button" role="radio" :aria-checked="f.brand === 'publish'" :class="radio(f.brand === 'publish')" data-testid="rv-publish" @click="f.brand = 'publish'"><span>品牌也转成公共的<span class="block text-xs text-muted-foreground">同样不能撤销。它下面别的私有型号还是私有的</span></span></button>
        <button type="button" role="radio" :aria-checked="f.brand === 'merge'" :class="radio(f.brand === 'merge')" data-testid="rv-merge" @click="f.brand = 'merge'"><span>型号并入已有的公共品牌<span class="block text-xs text-muted-foreground">公共库里已经有这个牌子时选这个</span></span></button>
        <Combobox v-if="f.brand === 'merge'" v-model="f.brand_id" :options="opts" placeholder="选公共品牌" search-placeholder="搜索品牌…" data-testid="rv-brand-pick" class="max-md:h-10 max-md:text-base" content-class="max-md:[&_input]:text-base max-md:[&_[role=option]]:min-h-10" />
        <p v-if="f.brandErr" class="text-sm text-destructive" role="alert">品牌没读出来：{{ f.brandErr }}<Button variant="link" class="h-10 px-2" @click="loadBrands">重试</Button></p>
        <template v-if="f.brand === 'merge' && f.brand_id">
          <p v-if="f.looking" class="text-sm text-muted-foreground">正在查这个品牌下相近的型号…</p>
          <p v-else-if="f.lookErr" class="text-sm text-destructive" role="alert">相近的型号没查到：{{ f.lookErr }}<Button variant="link" class="h-10 px-2" @click="look">重试</Button></p>
          <p v-else-if="same" class="text-sm break-words text-destructive" role="alert" data-testid="rv-same">这个品牌下已有同号的型号 {{ same }}，通过不了。</p>
          <div v-else-if="f.similar.length" class="rounded-md border px-3 py-2 text-sm" data-testid="rv-near"><p>这个品牌下有相近的型号，先看看是不是同一个：</p>
            <ul class="mt-1 list-disc pl-5"><li v-for="x in f.similar" :key="x.id" class="break-words">{{ x.model_no }}<span class="text-muted-foreground"><template v-if="x.name">，{{ x.name }}</template>，{{ MODEL_STATUS[x.status] }}</span></li></ul></div>
          <p v-else class="text-sm text-muted-foreground">这个品牌下没有同号或相近的型号。</p>
        </template>
      </div>
      <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="rv-comment">{{ kind === 'reject' ? '驳回原因' : '意见（选填）' }}</label>
        <textarea id="rv-comment" v-model="f.comment" rows="3" maxlength="1000" class="w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 max-md:text-base" :placeholder="kind === 'reject' ? '写清要改哪里' : ''" />
        <p class="text-xs text-muted-foreground">服务商看得到。</p></div>
      <p v-if="f.err" class="text-sm text-destructive" role="alert" data-testid="rv-err">{{ f.err }}</p>
      <DialogFooter><Button variant="outline" :disabled="f.busy" @click="kind = ''">取消</Button>
        <Button :variant="kind === 'reject' ? 'destructive' : 'default'" :disabled="!ok" data-testid="rv-ok" @click="go">{{ f.checking ? '没收到回复，正在查结果…' : f.busy ? '处理中…' : f.unknown ? '再查一次' : kind === 'reject' ? '驳回' : '通过' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
