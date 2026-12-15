<script setup>
// 型号详情里的「AI 导入」（P2-30b）：上传入口 + 这个型号最近几次导入（点进去看进度、核对）。父组件按 importOn 决定要不要挂。
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ChevronRight, Sparkles } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import ProfileImportDialog from './ProfileImportDialog.vue'
import { api } from '../api.js'
import { IMPORT_STATUS, IMPORT_TONE, importErrText, importTime } from '../profileImport.js'

const SHOW = 5, MAX = 100   // 先列 5 次，「全部显示」列到 100 次（接口一页的上限）
const props = defineProps({ model: { type: Object, required: true }, variants: { type: Array, default: () => [] }, variant: { type: Object, default: null } })
const router = useRouter(), open = ref(false), items = ref([]), total = ref(0), err = ref('')
const size = ref(SHOW)
let seq = 0
async function load() {
  const my = ++seq
  err.value = ''
  try { const r = await api.profileImports({ model_id: props.model.id, page_size: size.value }); if (my === seq) { items.value = r.items; total.value = r.total } }
  catch (e) { if (my === seq) err.value = importErrText(e) }
}
watch(() => props.model.id, () => { items.value = []; total.value = 0; size.value = SHOW; load() }, { immediate: true })
const more = () => { size.value = MAX; load() }
const go = (x) => router.push(`/models/${props.model.id}/imports/${x.id}`)
const variantName = (id) => props.variants.find((v) => v.id === id)?.name || ''
</script>

<template>
  <section class="flex flex-col gap-3" aria-labelledby="imp-h" data-testid="profile-imports">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 id="imp-h" class="text-base font-semibold">AI 导入</h2>
      <Button v-if="model.status !== 'retired' && variant && variant.status !== 'retired'" variant="outline" size="sm" class="max-md:h-10" data-testid="import-new" @click="open = true"><Sparkles />上传说明书</Button>
    </div>
    <p v-if="err" class="text-sm text-destructive" role="alert">导入记录没读出来：{{ err }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
    <p v-else-if="!items.length" class="text-sm text-muted-foreground">有厂家的通讯说明书，可以让 AI 先整理成点表，你核对后存草稿。</p>
    <ul v-else class="flex flex-col divide-y rounded-lg border" data-testid="import-list">
      <li v-for="x in items" :key="x.id">
        <button type="button" class="flex min-h-11 w-full min-w-0 items-center gap-3 px-3 py-2 text-left text-sm hover:bg-accent/60" :data-testid="`import-row-${x.id}`" @click="go(x)">
          <span class="min-w-0 flex-1"><span class="block [overflow-wrap:anywhere]">{{ x.filename }}</span>
            <span class="text-xs text-muted-foreground tabular-nums">{{ importTime(x.created_at) }}<template v-if="variants.length > 1 && variantName(x.variant_id)">，{{ variantName(x.variant_id) }}</template></span></span>
          <span class="ac-badge shrink-0" :data-ac="IMPORT_TONE[x.status]">{{ IMPORT_STATUS[x.status] }}</span>
          <ChevronRight class="size-4 shrink-0 text-muted-foreground" />
        </button>
      </li>
    </ul>
    <p v-if="total > items.length" class="flex flex-wrap items-center text-xs text-muted-foreground">只列最近 {{ items.length }} 次，一共 {{ total }} 次。<Button v-if="size < MAX" variant="link" class="h-10 min-w-10 px-2 text-xs" data-testid="import-more" @click="more">全部显示</Button></p>
    <ProfileImportDialog v-model:open="open" :model-id="model.id" :variant="variant" @created="go" @unsure="load" />
  </section>
</template>
