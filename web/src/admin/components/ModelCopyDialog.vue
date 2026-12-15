<script setup>
// 复制为我的型号（P2-10，服务商在公共型号上用）：出来的型号和点表都是草稿，改好自己发布。成功后把新型号交给父组件跳过去。
import { reactive, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '../api.js'
import { TOUCH } from '../models.js'
import { reviewErrText } from '../modelReview.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ model: { type: Object, required: true } })
const emit = defineEmits(['copied'])
const f = reactive({ no: '', busy: false, err: '' })
watch(open, (o) => { if (o) Object.assign(f, { no: props.model.model_no, busy: false, err: '' }) })
async function go() {
  f.busy = true; f.err = ''
  try { const m = await api.copyModel(props.model.id, f.no.trim()); open.value = false; emit('copied', m) } catch (e) { f.err = reviewErrText(e, '没收到服务器的回复，可能已经复制好了，请到「我的型号」里看一下再试') } finally { f.busy = false }
}
</script>

<template>
  <Dialog :open="open" :modal="false" @update:open="(o) => !f.busy && (open = o)">
    <DialogContent :class="['sm:max-w-md', TOUCH]" data-testid="copy-dialog">
      <DialogHeader><DialogTitle>复制为我的型号</DialogTitle>
        <DialogDescription>复制一份归你自己，别的服务商看不到。型号和点表都是草稿，改好后自己发布。公共型号不变。</DialogDescription></DialogHeader>
      <div class="flex flex-col gap-1.5"><label class="text-sm font-medium" for="copy-no">型号号</label>
        <Input id="copy-no" v-model="f.no" maxlength="80" class="font-mono max-md:text-base" @keydown.enter="f.no.trim() && !f.busy && go()" /></div>
      <p v-if="f.err" class="text-sm text-destructive" role="alert">{{ f.err }}</p>
      <DialogFooter><Button variant="outline" :disabled="f.busy" @click="open = false">取消</Button>
        <Button :disabled="!f.no.trim() || f.busy" data-testid="copy-ok" @click="go">{{ f.busy ? '正在复制…' : '复制' }}</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
