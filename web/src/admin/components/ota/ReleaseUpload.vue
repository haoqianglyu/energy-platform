<script setup>
// 上传一个网关程序版本：选签好的清单（.json）和各架构的包（.tar.gz），核对内容，先传清单、再逐个传包。
// release 有值 = 给还没传齐的版本补包，不用再选清单。包按 sha256 对上清单，和文件名无关。没收到回复的照实说，重新点一次是接着传，不会传重。
import { computed, reactive, ref, watch } from 'vue'
import { Check, FileUp, TriangleAlert } from '@lucide/vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '../../api.js'
import { TOUCH } from '../../models.js'
import { sizeText } from '../../profileImport.js'
import { allPages, archText, otaErr, readManifest, sha256Hex } from '../../ota.js'

const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ release: { type: Object, default: null } })
const emit = defineEmits(['changed'])
const f = reactive({ text: '', info: null, arts: [], rid: null, busy: '', sending: false, err: '', unknown: [] })
const input = ref(null)
let gen = 0, stop = null
watch(open, (o) => {
  gen++
  if (o) Object.assign(f, { text: '', info: null, rid: props.release?.id ?? null, busy: '', err: '', unknown: [], arts: (props.release?.artifacts || []).map((a) => ({ ...a, file: null, pct: 0 })) })
})
const version = computed(() => props.release?.version || f.info?.version || '')
const left = computed(() => f.arts.filter((a) => !a.uploaded))
const ready = computed(() => left.value.length > 0 && left.value.some((a) => a.file))

async function pick(ev) {
  const files = [...(ev.target.files || [])], my = gen
  ev.target.value = ''
  if (!files.length) return
  Object.assign(f, { busy: '正在核对文件…', err: '', unknown: [] })
  try {
    const man = files.filter((x) => x.name.toLowerCase().endsWith('.json')), pkgs = files.filter((x) => !man.includes(x))
    if (man.length && !props.release && f.rid == null) {
      const text = await man[0].text(), info = readManifest(text)
      if (my !== gen) return
      if (!info) { f.err = `「${man[0].name}」不是签好的发布清单`; return }
      Object.assign(f, { text, info, arts: info.artifacts.map((a) => ({ ...a, file: null, pct: 0 })) })
    }
    if (man.length > 1) f.err = '一次只能传一个版本，只用了第一份清单'
    else if (man.length && (props.release || f.rid != null)) f.err = `正在补传 ${version.value} 的包，选的清单没有用上；要传别的版本，先关掉这个窗口`
    if (!f.arts.length) { f.err = '先选签好的发布清单（.json），可以和包一起选'; return }
    for (const x of pkgs) {
      const h = await sha256Hex(x), a = f.arts.find((y) => y.sha256 === h)
      if (my !== gen) return
      if (a) a.file = x; else f.unknown.push(x.name)
    }
  } catch { if (my === gen) f.err = '文件没读出来，请重新选' } finally { if (my === gen) f.busy = '' }
}

/** 清单可能上次已经传上去了（没收到回复，或者关掉重来）：版本号和包都一样就接着传 */
async function existing() {
  const r = (await allPages((p) => api.otaReleases(p))).find((x) => x.version === f.info.version)
  const mine = f.info.artifacts.map((a) => a.sha256).sort().join()
  return r && r.status !== 'yanked' && r.artifacts.map((a) => a.sha256).sort().join() === mine ? r : null
}
async function go() {
  const my = gen, ctl = new AbortController()
  stop = ctl; f.sending = true
  Object.assign(f, { busy: '正在上传…', err: '' })
  try {
    if (f.rid == null) {
      let r
      try { r = await api.createOtaRelease({ manifest: f.text }) } catch (e) { r = e?.code === 'version_exists' ? await existing() : null; if (!r) throw e }
      if (my !== gen) return
      f.rid = r.id
      for (const a of f.arts) a.uploaded = !!r.artifacts.find((x) => x.sha256 === a.sha256)?.uploaded
      emit('changed')
    }
    for (const a of left.value.filter((x) => x.file)) {
      if (ctl.signal.aborted) throw null
      await api.uploadOtaArtifact(f.rid, a.sha256, a.file, (p) => { a.pct = p }, ctl.signal)
      if (my !== gen) return
      a.uploaded = true
    }
    emit('changed')
    if (!left.value.length) { toast.success(`${version.value} 传好了，可以建升级任务`); open.value = false }
  } catch (e) { if (my === gen) { f.err = ctl.signal.aborted ? '已经停了，再点一次上传就会接着传' : otaErr(e, '没收到服务器的回复，再点一次上传就会接着传'); emit('changed') } } finally { if (my === gen) Object.assign(f, { busy: '', sending: false }) }
}
const shut = (o) => { if (!o && f.busy) return; open.value = o }
</script>

<template>
  <Dialog :open="open" @update:open="shut">
    <DialogContent :class="['max-h-[90dvh] overflow-y-auto sm:max-w-lg', TOUCH]" data-testid="ota-upload">
      <DialogHeader>
        <DialogTitle>{{ release ? `补传 ${release.version} 的包` : '上传版本' }}</DialogTitle>
        <DialogDescription>{{ release ? '选还没传的包文件（.tar.gz）。' : '选签好的发布清单（.json）和各架构的包（.tar.gz），可以一起选。' }}</DialogDescription>
      </DialogHeader>
      <div class="flex min-w-0 flex-col gap-3 text-sm">
        <div>
          <input ref="input" type="file" multiple accept=".json,.gz" class="hidden" data-testid="ota-files" @change="pick" />
          <Button variant="outline" class="max-md:h-10 max-md:w-full" :disabled="!!f.busy" data-testid="ota-pick" @click="input.click()"><FileUp />选择文件</Button>
        </div>
        <dl v-if="f.info" class="grid grid-cols-[6.5rem_1fr] gap-x-3 gap-y-1.5 rounded-md border p-3" data-testid="ota-info">
          <dt class="text-muted-foreground">版本</dt><dd class="font-medium tabular-nums">{{ f.info.version }}</dd>
          <dt class="text-muted-foreground">代码提交</dt><dd class="font-mono text-xs leading-5 break-all">{{ f.info.git.slice(0, 12) }}</dd>
          <dt class="text-muted-foreground">能从哪升上来</dt><dd class="tabular-nums">{{ f.info.min_from }} 及以上</dd>
          <dt class="text-muted-foreground">最低退回到</dt><dd class="tabular-nums">{{ f.info.rollback_floor }}</dd>
        </dl>
        <ul v-if="f.arts.length" class="flex flex-col divide-y rounded-md border" data-testid="ota-arts">
          <li v-for="a in f.arts" :key="a.sha256" class="flex flex-col gap-1 p-3">
            <span class="flex items-center justify-between gap-3"><span class="min-w-0">{{ archText(a.arch, a.python) }}<span class="ml-2 text-xs text-muted-foreground">{{ sizeText(a.size) }}</span></span>
              <span v-if="a.uploaded" class="inline-flex shrink-0 items-center gap-1 text-xs"><Check class="size-3.5" />已上传</span>
              <span v-else-if="a.pct && f.busy" class="shrink-0 text-xs tabular-nums">{{ a.pct }}%</span>
              <span v-else class="shrink-0 text-xs" :class="!a.file && 'text-muted-foreground'">{{ a.file ? '文件对上了' : '还没选文件' }}</span></span>
            <span v-if="!a.uploaded && a.pct && f.busy" class="h-1 overflow-hidden rounded-full bg-muted"><span class="block h-full bg-primary transition-[width]" :style="{ width: `${a.pct}%` }" /></span>
          </li>
        </ul>
        <p v-if="f.unknown.length" class="flex items-start gap-2 break-all" role="alert" data-testid="ota-unknown"><TriangleAlert class="mt-0.5 size-4 shrink-0" />{{ f.unknown.join('、') }} 不在清单里，没有选上。</p>
        <p v-if="f.err" class="break-words text-destructive" role="alert" data-testid="ota-err">{{ f.err }}</p>
      </div>
      <DialogFooter class="gap-2">
        <Button v-if="f.sending" variant="outline" class="max-md:h-10" data-testid="ota-stop" @click="stop.abort()">停止上传</Button>
        <Button v-else variant="outline" class="max-md:h-10" :disabled="!!f.busy" @click="open = false">关闭</Button>
        <Button class="max-md:h-10" :disabled="!ready || !!f.busy" data-testid="ota-go" @click="go">{{ f.busy || '上传' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
