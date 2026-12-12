<script setup>
// 编辑器路由 /projects/:id/twin 的门口（编辑器设计 §3.1、§5）：先看宽度和权限，再决定加不加载编辑器那个包（TwinEditor 按需分包）。
// - 手机（< 768）：「请在电脑上编辑」+ 草稿的只读预览（手机只看，不给任何写操作：强哥 12-12）（视觉稿 m5-phone，和页签同一个组件、竖排），不加载编辑器代码；
//   预览右上「2D / 3D」（强哥 12-12）：3D 是看板手机那一档（低档画质），设备不够不出，出错退回 2D 并写原因；
// - 没有孪生图写能力（只读角色直接敲地址）：「没有编辑权限」+ 回到孪生图页签；
// - 有写能力但这个项目编辑不了（后端 can_edit = false，例如别家服务商的项目）由编辑器读到状态后显示同一张卡。
import { ref, computed, watch, defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, Monitor, Copy, Eye, Lock, CircleAlert, RotateCw, Layers, Box } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Toaster } from '@/components/ui/sonner'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import Notice from '../twin-editor/Notice.vue'
import TwinView3D from '../components/TwinView3D.vue'
import { twin3dOk } from '../twin3d.js'
import { can } from '../me.js'
import { api, errText } from '../api.js'
import { canEditTwin, phoneDevice } from '../twin.js'
import { theme } from '../../theme.js'
import '../twin-host.css'

const TwinEditor = defineAsyncComponent(() => import('./TwinEditor.vue'))
const route = useRoute(), sid = computed(() => +route.params.id), tab = computed(() => `/projects/${sid.value}?tab=twin`)
// 宽度只在进门时判断一次：编辑中把窗口拉窄不会把编辑器换掉（换掉就丢了没保存的改动）
const phone = window.matchMedia('(max-width: 767.98px)').matches || phoneDevice(), rw = computed(() => can('twin_layout', 'rw'))
const dim = ref('2d'), fb3d = ref(''), can3d = phone && twin3dOk(true)
const seg = (on) => ['inline-flex h-full items-center gap-1 rounded-md px-3 text-[13px] font-medium [&_svg]:size-3.5', on ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : '']
const name = ref(''), pv = ref(null), draft = ref(false), live = ref(null), perr = ref('')
// 手机：项目名 + 能编辑的人看草稿（没有草稿看客户现在看到的），只读角色看客户现在看到的；读失败写原因、给重试（不一直转骨架）
async function preview(id) {
  perr.value = ''; pv.value = null
  try { const s = await api.twin(id); draft.value = canEditTwin(s) && !!s.draft; pv.value = await api.twinPreview(id, { source: draft.value ? 'draft' : 'current' }) } catch (e) { perr.value = errText(e); return }
  live.value = await api.twinLive(id).catch(() => null)   // 和编辑器一样叠实时读数，取不到只画结构
}
watch(() => (phone || !rw.value) && sid.value, (id) => {
  if (!id) return
  api.project(id).then((p) => { name.value = [p.tenant?.name, p.name].filter(Boolean).join(' · ') }).catch(() => {})
  if (phone) preview(id)
}, { immediate: true })
const copy = async () => { try { await navigator.clipboard.writeText(location.href); toast.success('链接已复制，到电脑上打开') } catch { toast.error('复制没成功，请手动复制地址栏') } }
</script>

<template>
  <!-- 这条路由不在 AdminLayout 里，提示条（保存失败的原因、链接已复制）要自己挂 -->
  <Toaster :theme="theme === 'dark' ? 'dark' : 'light'" :position="phone ? 'top-center' : 'bottom-right'" :duration="3500" rich-colors />
  <TwinEditor v-if="!phone && rw" :key="sid" />
  <div v-else class="ui-scope min-h-svh bg-background text-foreground" data-testid="twin-editor-gate">
    <header class="sticky top-0 z-10 flex h-[52px] items-center gap-2.5 border-b bg-background px-3.5">
      <RouterLink :to="tab" class="-ml-1 inline-flex size-9 items-center justify-center rounded-md hover:bg-muted" aria-label="回到孪生图页签"><ArrowLeft class="size-5" /></RouterLink>
      <b class="truncate text-[15px] font-semibold">{{ name || '孪生图' }}</b>
    </header>
    <main class="mx-auto flex max-w-xl flex-col gap-4 p-4">
      <section class="rounded-2xl border bg-card">
        <Notice v-if="phone && rw" :icon="Monitor" title="请在电脑上编辑" :text="'手机上只能看图。\n编辑、发布、回滚请在电脑上打开这个链接。'" :to="tab">
          <Button variant="outline" class="h-11 text-[15px]" data-testid="twin-copy-link" @click="copy"><Copy />复制链接，到电脑上打开</Button>
        </Notice>
        <Notice v-else :icon="Lock" title="没有编辑权限" text="你可以在孪生图页签看图和版本记录。调整孪生图请联系服务商。" :to="tab" />
      </section>
      <section v-if="phone" class="twin-host overflow-hidden rounded-2xl border bg-card" data-testid="twin-phone-preview">
        <div class="flex items-center gap-2 border-b px-3.5 py-2.5 text-[13px] font-medium"><Eye class="size-4" />{{ draft ? '草稿' : '客户现在看到的' }} · 只读预览
          <Badge v-if="draft" variant="outline" class="border-transparent bg-warning/15 text-warning-ink">未发布</Badge>
          <div v-if="can3d && pv?.layout" class="ml-auto inline-flex h-9 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="2D 还是 3D" data-testid="twin-dim">
            <button type="button" :class="seg(dim === '2d')" :aria-pressed="dim === '2d'" data-testid="twin-dim-2d" @click="dim = '2d'; fb3d = ''"><Layers />2D</button>
            <button type="button" :class="seg(dim === '3d')" :aria-pressed="dim === '3d'" data-testid="twin-dim-3d" @click="dim = '3d'; fb3d = ''"><Box />3D</button>
          </div></div>
        <TwinView3D v-if="dim === '3d' && pv?.layout" class="h-[min(56vh,440px)]" :layout="pv.layout" :live="live" phone @fallback="(why) => { fb3d = why; dim = '2d' }" @back="dim = '2d'" />
        <div v-else class="tw-canvas rounded-none! p-2"><p v-if="fb3d" class="mb-2 flex flex-wrap items-center gap-x-2 rounded-md bg-warning/10 px-3 py-2 text-xs text-warning-ink" role="status" data-testid="twin-3d-fallback">{{ fb3d }}
            <button type="button" class="min-h-8 font-medium text-primary" data-testid="twin-3d-retry" @click="dim = '3d'; fb3d = ''">再试一次</button></p>
          <TwinProcess2D v-if="pv?.layout" :layout="pv.layout" :live="live" />
          <div v-else-if="perr" class="flex h-72 flex-col items-center justify-center gap-3 text-center text-[13.5px] text-muted-foreground" data-testid="twin-phone-error">
            <span class="inline-flex items-center gap-1.5"><CircleAlert class="size-4 text-destructive" />没读到图：{{ perr }}</span>
            <Button variant="outline" class="h-11" data-testid="twin-phone-retry" @click="preview(sid)"><RotateCw />重试</Button></div>
          <div v-else class="h-72 animate-pulse rounded-lg bg-muted/60" /></div>
      </section>
    </main>
  </div>
</template>
