<script setup>
// 型号详情里的「公共型号库」（P2-10，服务商看）：自己的型号提交给平台审核、看结果、撤回；通过后型号变成公共的，这里只留一句说明。
// 父组件按 reviewOn + ownModels 决定要不要挂；pending 通知父组件把编辑入口收起来（后端也会 409）。
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Send, Undo2 } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ApiError, api } from '../api.js'
import { TOUCH } from '../models.js'
import { LOST_POLL, SUB_STATUS, SUB_TONE, noReply, reviewErrText, subTime } from '../modelReview.js'

const props = defineProps({ model: { type: Object, required: true }, published: Boolean })
const emit = defineEmits(['pending', 'changed'])
const last = ref(null), loaded = ref(false), err = ref('')
let seq = 0
async function load(wait) {
  const my = ++seq
  err.value = ''
  try { const r = await api.modelSubmissions({ model_id: props.model.id }, { signal: AbortSignal.timeout(wait > 0 ? wait : LOST_POLL.wait) }); if (my === seq) { last.value = r.items[0] || null; loaded.value = true; dlg.unknown = false; return true } }
  catch (e) { if (my === seq) err.value = reviewErrText(e) }
  return false
}
watch(() => props.model.id, () => { last.value = null; loaded.value = false; load() }, { immediate: true })
const st = computed(() => last.value?.status || '')
watch(st, (s) => emit('pending', s === 'pending'))
const ready = computed(() => props.model.status === 'active' && props.published)

const dlg = reactive({ open: false, kind: 'submit', busy: false, checking: false, unknown: false, err: '' })   // unknown = 提交没收到回复、记录也读不出来：按钮变成「再查一次」，不让重交
const ask = (kind) => Object.assign(dlg, { open: true, kind, busy: false, checking: false, unknown: dlg.unknown && kind === 'submit', err: '' })
let gone = false
onBeforeUnmount(() => { gone = true })
async function go() {
  dlg.busy = true; dlg.err = ''
  const was = last.value, id = props.model.id, submit = dlg.kind === 'submit'
  const left = () => gone || id !== props.model.id   // 已经切到别的型号：结果和提示都不再显示
  const moved = async (wait) => { const ok = await load(wait), now = last.value; return ok ? !!now && (now.id !== was?.id || now.status !== was?.status) : null }   // null = 没读出来
  const shown = () => { dlg.unknown = false; dlg.open = false; toast.info(`这次提交现在是「${SUB_STATUS[last.value.status]}」`) }
  try {
    if (dlg.unknown) throw new ApiError(0, '', 'recheck')
    const r = submit ? await api.submitModel(id) : await api.withdrawSubmission(was.id)
    if (left()) return
    if (!r?.status) throw new TypeError('回复不完整')   // 正文断了：当没收到回复
    seq++; last.value = r; dlg.open = false
    if (r.status === 'pending') toast.success('已提交，等平台审核')
    else if (r.status === 'withdrawn') toast.success('已撤回，可以继续改')
    else toast.error('检查没过，没有提交给平台')
  } catch (e) {   // 页面上的状态可能旧了（平台刚审完、别的标签页交过），或者办成了没收到回复：重读提交记录再说
    if (left()) return
    const again = e.code === 'recheck', lost = again || noReply(e)
    if (lost || [403, 409, 429].includes(e.status)) {
      dlg.checking = lost && submit   // 后台可能还在检查，隔几秒查一次，查明之前不让再交
      const end = Date.now() + LOST_POLL.total, rest = (n) => Math.min(n, end - Date.now())   // 等待和读取都不超过剩下的时间，到点一定放开按钮
      let ok = await moved()
      while (dlg.checking && !again && !ok && !left() && Date.now() < end) { await new Promise((f) => setTimeout(f, rest(LOST_POLL.ms))); if (!left() && rest(1) > 0) ok = await moved(rest(LOST_POLL.wait)) }
      if (left()) return
      dlg.unknown = lost && submit && ok === null
      if (ok) shown()
      if (!lost) emit('changed')
    }
    dlg.err = dlg.unknown ? '没收到服务器的回复，提交记录也没读出来，不知道交上了没有。网络好了再查一次' : lost ? (submit ? '没收到服务器的回复，也没查到这次提交，请再试一次' : '没收到服务器的回复，请再试一次') : reviewErrText(e)
  } finally { if (!left()) dlg.busy = dlg.checking = false }
}
</script>

<template>
  <p v-if="!model.mine && st === 'approved'" class="text-sm text-muted-foreground" data-testid="sub-approved">这个型号是你提交的，{{ subTime(last.reviewed_at) }} 通过审核，现在由平台维护。想自己改，可以「复制为我的型号」。<template v-if="last.review_comment">审核意见：<span class="break-words">{{ last.review_comment }}</span></template></p>
  <section v-else-if="model.mine" class="flex max-w-3xl flex-col gap-2 rounded-lg border p-4" aria-labelledby="sub-h" data-testid="submission">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2"><h2 id="sub-h" class="text-base font-semibold">公共型号库</h2>
        <span v-if="last" class="ac-badge" :data-ac="SUB_TONE[st]" data-testid="sub-status">{{ SUB_STATUS[st] }}</span>
        <span v-if="last" class="text-xs text-muted-foreground tabular-nums">{{ subTime(last.submitted_at) }} 提交</span></div>
      <Button v-if="st === 'pending'" variant="outline" size="sm" class="max-md:h-10" data-testid="sub-withdraw" @click="ask('withdraw')"><Undo2 />撤回</Button>
      <Button v-else-if="loaded && ready" variant="outline" size="sm" class="max-md:h-10" data-testid="sub-submit" @click="ask('submit')"><Send />{{ last ? '重新提交' : '提交到公共库' }}</Button>
    </div>
    <p v-if="err" class="text-sm text-destructive" role="alert">提交记录没读出来：{{ err }}<Button variant="link" class="h-10 px-2" @click="load()">重试</Button></p>
    <p v-else-if="st === 'pending'" class="text-sm text-muted-foreground">平台正在审核，这期间不能改这个型号。要改先撤回。</p>
    <template v-else-if="st === 'need_fix'">
      <p class="text-sm">下面几处没过，处理好再提交：</p>
      <ul class="list-disc space-y-1 pl-5 text-sm break-words" data-testid="sub-problems"><li v-for="(p, i) in last.problems" :key="i">{{ p }}</li></ul>
    </template>
    <p v-else-if="st === 'rejected'" class="text-sm break-words" data-testid="sub-comment">驳回原因：{{ last.review_comment }}</p>
    <p v-else-if="loaded" class="text-sm text-muted-foreground">提交后由平台审核，通过了所有服务商都能用这个型号。</p>
    <p v-if="loaded && !ready && st !== 'pending'" class="text-sm text-muted-foreground" data-testid="sub-notready">型号启用、至少发布一份点表后才能提交。</p>
  </section>

  <Dialog :open="dlg.open" :modal="false" @update:open="(o) => !dlg.busy && (dlg.open = o)">
    <DialogContent :class="['sm:max-w-md', TOUCH]" data-testid="sub-dialog" @interact-outside="(e) => e.preventDefault()">
      <DialogHeader>
        <DialogTitle>{{ dlg.kind === 'submit' ? `提交 ${model.model_no} 到公共库？` : '撤回这次提交？' }}</DialogTitle>
        <DialogDescription>{{ dlg.kind === 'submit' ? '先自动检查点表和最近的实测数据，过了才交给平台审核。' : '撤回后可以继续改这个型号，改好再重新提交。' }}</DialogDescription>
      </DialogHeader>
      <ul v-if="dlg.kind === 'submit'" class="list-disc space-y-1 pl-5 text-sm">
        <li>通过后，型号、品牌、规格、用法和已发布的点表对所有服务商公开，备注也会公开，别写客户名。</li>
        <li>通过后由平台维护，你不能再改，也不能收回；没发布的草稿你也看不到了。已经在用的设备不受影响。</li>
        <li>审核期间不能改这个型号，要改先撤回。</li>
      </ul>
      <p v-if="dlg.err" class="text-sm text-destructive" role="alert">{{ dlg.err }}</p>
      <DialogFooter><Button variant="outline" :disabled="dlg.busy" @click="dlg.open = false">取消</Button>
        <Button :disabled="dlg.busy" data-testid="sub-ok" @click="go">{{ dlg.checking ? '没收到回复，正在查结果…' : dlg.busy ? (dlg.kind === 'submit' ? '正在检查，最长约半分钟…' : '处理中…') : dlg.unknown ? '再查一次' : dlg.kind === 'submit' ? '检查并提交' : '撤回' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
