<script setup>
// 通过 / 驳回型号提交单（P2-10b）。挂在服务商私有品牌下的，通过时要选品牌也转公共还是并入已有的公共品牌；选了并入就按那个品牌再查一次同号。
import { computed, reactive, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import Combobox from '@/components/form/Combobox.vue'
import { api } from '../api.js'
import { TOUCH } from '../models.js'
import { noReply, reviewErrText } from '../modelReview.js'

const kind = defineModel('kind', { type: String, default: '' })   // '' 关 / approve / reject
const props = defineProps({ sub: { type: Object, required: true } })
const emit = defineEmits(['done'])
const f = reactive({ brand: '', brand_id: null, comment: '', busy: false, err: '', brands: [], brandErr: '', same: '' })
const ok = computed(() => (kind.value === 'reject' ? !!f.comment.trim() : !props.sub.brand_private || f.brand === 'publish' || (f.brand === 'merge' && f.brand_id)) && !f.busy)
const opts = computed(() => f.brands.filter((b) => b.visibility !== 'private' && b.status === 'active').map((b) => ({ value: b.id, label: b.name, hint: b.code })))
async function loadBrands() { f.brandErr = ''; try { f.brands = await api.modelBrands() } catch (e) { f.brandErr = reviewErrText(e) } }
watch(kind, (k) => { if (!k) return; Object.assign(f, { brand: '', brand_id: null, comment: '', busy: false, err: '', same: '' }); if (k === 'approve' && props.sub.brand_private) loadBrands() })
let seq = 0
watch(() => [f.brand, f.brand_id], async ([b, id]) => {
  const my = ++seq
  f.same = ''
  if (b !== 'merge' || !id) return
  try { const r = await api.modelSubmission(props.sub.id, id), x = r.similar.find((y) => y.same_no && y.brand_id === id); if (my === seq && x) f.same = x.model_no } catch { /* 查不到不挡，通过时后端还会查 */ }
})
async function go() {
  f.busy = true; f.err = ''
  const c = f.comment.trim()
  try {
    if (kind.value === 'reject') await api.rejectSubmission(props.sub.id, c)
    else await api.approveSubmission(props.sub.id, { ...(c ? { comment: c } : {}), ...(f.brand ? { brand: f.brand } : {}), ...(f.brand === 'merge' ? { brand_id: f.brand_id } : {}) })
    toast.success(`${props.sub.model_no} ${kind.value === 'reject' ? '已驳回' : '已通过，所有服务商都能用了'}`); kind.value = ''; emit('done')
  } catch (e) { f.err = reviewErrText(e, '没收到服务器的回复，请稍等一下再试'); if (noReply(e) || e.status === 409) emit('done') }   // 重读：可能已经办成，或者刚被撤回、改过；不是待审核了页面会关掉这个框
  finally { f.busy = false }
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
        <button type="button" role="radio" :aria-checked="f.brand === 'publish'" :class="radio(f.brand === 'publish')" data-testid="rv-publish" @click="f.brand = 'publish'"><span>品牌也转成公共的<span class="block text-xs text-muted-foreground">它下面别的私有型号还是私有的</span></span></button>
        <button type="button" role="radio" :aria-checked="f.brand === 'merge'" :class="radio(f.brand === 'merge')" data-testid="rv-merge" @click="f.brand = 'merge'"><span>型号并入已有的公共品牌<span class="block text-xs text-muted-foreground">公共库里已经有这个牌子时选这个</span></span></button>
        <Combobox v-if="f.brand === 'merge'" v-model="f.brand_id" :options="opts" placeholder="选公共品牌" search-placeholder="搜索品牌…" data-testid="rv-brand-pick" class="max-md:h-10 max-md:text-base" content-class="max-md:[&_input]:text-base max-md:[&_[role=option]]:min-h-10" />
        <p v-if="f.brandErr" class="text-sm text-destructive" role="alert">品牌没读出来：{{ f.brandErr }}<Button variant="link" class="h-10 px-2" @click="loadBrands">重试</Button></p>
        <p v-if="f.same" class="text-sm text-destructive" role="alert" data-testid="rv-same">这个品牌下已有同号的型号 {{ f.same }}，通过不了。</p>
      </div>
      <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="rv-comment">{{ kind === 'reject' ? '驳回原因' : '意见（选填）' }}</label>
        <textarea id="rv-comment" v-model="f.comment" rows="3" maxlength="1000" class="w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 max-md:text-base" :placeholder="kind === 'reject' ? '写清要改哪里' : ''" />
        <p class="text-xs text-muted-foreground">服务商看得到。</p></div>
      <p v-if="f.err" class="text-sm text-destructive" role="alert" data-testid="rv-err">{{ f.err }}</p>
      <DialogFooter><Button variant="outline" :disabled="f.busy" @click="kind = ''">取消</Button>
        <Button :variant="kind === 'reject' ? 'destructive' : 'default'" :disabled="!ok || !!f.same" data-testid="rv-ok" @click="go">{{ f.busy ? '处理中…' : kind === 'reject' ? '驳回' : '通过' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
