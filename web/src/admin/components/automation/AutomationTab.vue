<script setup>
// 项目详情「自动化」页签（自动化 A 期 R6a，设计图 1、2、6、7）：本站规则列表、按状态看、停用 / 启用、「规则没有在判断」的提示。
// 只读角色看得到发布过的规则，没有按钮。新建和修改（搭建页）在 R6b。停在第一页时每分钟自动刷新（心跳、触发次数）；翻到后面不刷，免得看着看着行挪了位（列表共用规矩，useServerList 第 8 条）。
import { ref, computed, onUnmounted } from 'vue'
import { toast } from 'vue-sonner'
import { Plus, TriangleAlert, Workflow } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import ListPager from '@/components/list/ListPager.vue'
import { RouterLink, useRouter } from 'vue-router'
import { useServerList } from '@/lib/useServerList.js'
import { api } from '../../api.js'
import { SEV, STATUS, when, rowNote, ruleErr } from '../../automation.js'
import { TYPES, blank } from '../../rule-draft.js'
import DisableRuleDialog from './DisableRuleDialog.vue'

const props = defineProps({ project: { type: Object, required: true } })
const sid = props.project.id   // 换项目时整个页签重建（ProjectDetail 的 :key）
const meta = ref(null)         // { counts, can_edit, judging, judged_at }
const list = useServerList({ mode: 'page', pageSize: 20, filters: { status: '' }, poll: 60000,
  fetch: async (q, o) => { const r = await api.rules(sid, q, o); if (!o?.signal?.aborted) meta.value = r; return r } })
const all = computed(() => Object.values(meta.value?.counts || {}).reduce((a, b) => a + b, 0))
const tabs = computed(() => [['', '全部', all.value], ...['enabled', ...(edit.value ? ['draft'] : []), 'disabled'].map((k) => [k, STATUS[k][0], meta.value.counts[k] || 0])])
const edit = computed(() => !!meta.value?.can_edit)
const empty = computed(() => meta.value && !all.value)
const stopped = computed(() => meta.value && !meta.value.judging && meta.value.counts.enabled > 0)   // 一条启用的都没有，停着也没影响

const off = ref(null), busy = ref(null)
// 新建：直接建一条草稿进搭建页，名字先叫「新规则」，在那边改；重名就往后编号
const router = useRouter(), making = ref(false)
let here = true; onUnmounted(() => { here = false })   // 建好时人已经去别处了：不拽过来，草稿留在列表里
const to = (rid, view) => `/projects/${sid}/automation/rules/${rid}${view ? `?view=${view}` : ''}`, open = (rid) => router.push(to(rid))
const LINK = 'underline-offset-4 hover:underline'
async function create(type) {
  if (making.value) return
  making.value = true
  try {
    for (let n = 1; ; n++) {
      try { const { id } = await api.createRule(sid, n > 1 ? `新规则 ${n}` : '新规则', blank(type)); return here && open(id) } catch (e) { if (e?.code !== 'already_exists' || n >= 50) throw e }
    }
  } catch (e) { toast.error(`没有新建：${ruleErr(e, '新建')}`) } finally { making.value = false }
}
const reload = () => list.reload()
function disabled(name, ended) { off.value = null; toast.success(ended ? `已停用「${name}」，${ended} 条告警一起结束了` : `已停用「${name}」`); reload() }
function gone(msg) { off.value = null; toast.warning(msg); reload() }
async function enable(r) {
  busy.value = r.id
  try { await api.enableRule(sid, r.id); toast.success(`已启用「${r.name}」，从现在开始重新计时`) } catch (e) {
    if (e?.code === 'state_changed') toast.warning('这条规则的状态刚被别人改过，已刷新')
    else toast.error(ruleErr(e, '启用'))
  } finally { busy.value = null; reload() }
}
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="automation-tab">
    <p v-if="meta && list.error" role="status" class="text-sm text-destructive" data-testid="rules-stale">刷新失败，下面可能是旧的：{{ ruleErr(list.error, '刷新') }}</p>
    <div v-if="!meta && list.error" class="flex flex-wrap items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" data-testid="rules-error">
      <span>加载失败：{{ ruleErr(list.error, '加载') }}</span><Button size="sm" variant="outline" @click="reload">重试</Button>
    </div>
    <template v-else-if="!meta"><Skeleton class="h-10 w-72 max-w-full" /><Skeleton class="h-56 w-full" /></template>

    <section v-else-if="empty" class="flex flex-col items-center rounded-lg border px-5 py-10 text-center md:py-14" data-testid="rules-empty">
      <span class="ac-title-ico size-11! rounded-xl! [&_svg]:size-6!"><Workflow /></span>
      <h2 class="mt-4 text-lg font-semibold">还没有规则</h2>
      <p class="mt-1.5 max-w-md text-sm leading-6 text-muted-foreground">选好「出现什么情况」和「要做什么」，现场一出现这种情况，平台就自动产生告警，不用一直盯着看板。</p>
      <template v-if="edit">
        <Button class="mt-5 max-md:h-11 max-md:w-full" data-write data-testid="rule-new" :disabled="making" @click="create()"><Plus />新建规则</Button>
        <div class="mt-9 w-full max-w-5xl border-t pt-5 text-left">
          <div class="text-sm font-medium">先想好要看哪种情况，点一个开始</div>
          <div class="mt-3 grid gap-3 md:grid-cols-4">
            <button v-for="[k, ic, name, , eg] in TYPES" :key="k" type="button" data-write :data-testid="`start-${k}`" :disabled="making" class="flex gap-3 rounded-lg border p-4 text-left hover:bg-accent" @click="create(k)"><component :is="ic" class="mt-0.5 size-4.5 shrink-0 text-muted-foreground" /><span><span class="block text-sm font-medium">{{ name }}</span><span class="mt-1 block text-sm leading-6 text-muted-foreground">{{ eg }}</span></span></button>
          </div>
        </div>
      </template>
    </section>

    <template v-else>
      <div v-if="stopped" role="status" class="flex gap-3 rounded-lg border border-warning/50 bg-warning/10 px-4 py-3 text-sm" data-testid="rules-stopped">
        <TriangleAlert class="mt-0.5 size-4 shrink-0 text-warning-ink" />
        <div><div class="font-medium">{{ meta.judged_at ? `从${when(meta.judged_at)} 起，规则没有在判断` : '规则还没有开始判断' }}</div>
          <p class="mt-0.5 text-muted-foreground">这段时间就算现场出现情况，也不会产生告警；已经开着的规则告警也不会自己恢复。平台恢复后会自动接着判断。</p></div>
      </div>
      <div class="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 class="text-base font-semibold">本站规则</h2>
          <p class="mt-0.5 text-sm text-muted-foreground">现场出现你关心的情况时，自动产生告警。</p>
        </div>
        <Button v-if="edit" class="max-md:h-11 max-md:w-full" data-write data-testid="rule-new" :disabled="making" @click="create()"><Plus />新建规则</Button>
      </div>
      <div class="inline-flex h-9 w-fit max-w-full items-center rounded-md border p-0.5 max-md:h-12 max-md:w-full" role="group" aria-label="按状态看">
        <button v-for="[k, t, n] in tabs" :key="k" type="button" :aria-pressed="list.filters.status === k" :data-testid="`rules-filter-${k || 'all'}`"
          class="h-full shrink-0 rounded-[5px] px-2.5 text-sm whitespace-nowrap max-md:flex-1 max-md:px-1" :class="list.filters.status === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground'"
          @click="list.filters.status = k">{{ t }} <span class="tabular-nums">{{ n }}</span></button>
      </div>
      <p v-if="!list.items.length" class="rounded-lg border px-4 py-10 text-center text-sm text-muted-foreground" data-testid="rules-none">{{ list.loading ? '加载中…' : '没有这种状态的规则' }}</p>

      <div v-if="list.items.length" class="hidden overflow-x-auto rounded-lg border md:block">
        <Table data-testid="rules-table">
          <TableHeader><TableRow><TableHead class="pl-4">规则</TableHead><TableHead>告警级别</TableHead><TableHead>状态</TableHead><TableHead>近 7 天触发</TableHead><TableHead v-if="edit" class="w-40"><span class="sr-only">操作</span></TableHead></TableRow></TableHeader>
          <TableBody>
            <TableRow v-for="r in list.items" :key="r.id" :data-testid="`rule-row-${r.id}`">
              <TableCell class="py-3 pl-4 whitespace-normal"><RouterLink :to="to(r.id)" class="font-medium break-words" :class="LINK" :data-testid="`rule-open-${r.id}`">{{ r.name }}</RouterLink><div class="mt-0.5 text-sm text-muted-foreground">{{ r.sentence || '还没填完' }}</div></TableCell>
              <TableCell><span v-if="r.severity" class="ac-badge" :data-ac="SEV[r.severity][1]">{{ SEV[r.severity][0] }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
              <TableCell class="max-w-64 whitespace-normal"><span class="ac-badge" :data-ac="STATUS[r.status][1]">{{ STATUS[r.status][0] }}</span>
                <div v-if="rowNote(r)" class="mt-1 text-xs break-words" :class="rowNote(r).warn ? 'text-warning-ink' : 'text-muted-foreground'">{{ rowNote(r).text }}</div>
                <div v-if="rowNote(r)?.draft" class="mt-0.5 text-xs text-warning-ink">有未发布的改动</div></TableCell>
              <TableCell class="tabular-nums"><span v-if="r.status === 'draft'" class="text-muted-foreground">—</span>
                <template v-else><RouterLink :to="to(r.id, 'runs')" :class="[LINK, r.fired_7d ? 'font-medium' : 'text-muted-foreground']" :aria-label="`近 7 天触发 ${r.fired_7d} 次，看触发记录`" :data-testid="`rule-runs-${r.id}`">{{ r.fired_7d }} 次</RouterLink><div v-if="r.last_fired_at" class="mt-0.5 text-xs text-muted-foreground">最近 {{ when(r.last_fired_at) }}</div></template></TableCell>
              <TableCell v-if="edit" class="pr-3 text-right">
                <Button v-if="r.status === 'enabled'" size="sm" variant="outline" data-write data-testid="rule-disable" @click="off = r">停用</Button>
                <Button v-else-if="r.status === 'disabled'" size="sm" variant="outline" data-write data-testid="rule-enable" :disabled="busy === r.id" @click="enable(r)">启用</Button>
                <Button size="sm" variant="outline" class="ml-1 w-18" data-write data-testid="rule-edit" @click="open(r.id)">{{ r.has_draft ? '继续改' : '修改' }}</Button></TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>

      <div v-if="list.items.length" class="flex flex-col divide-y rounded-lg border md:hidden">
        <div v-for="r in list.items" :key="r.id" class="flex flex-col gap-3 p-4" :data-testid="`rule-card-${r.id}`">
          <div class="min-w-0">
            <div class="flex items-start gap-2"><RouterLink :to="to(r.id)" class="-my-2 min-w-0 py-2 text-base font-medium break-words">{{ r.name }}</RouterLink><span v-if="r.severity" class="ac-badge shrink-0" :data-ac="SEV[r.severity][1]">{{ SEV[r.severity][0] }}</span></div>
            <div class="mt-1 text-sm leading-6 text-muted-foreground">{{ r.sentence || '还没填完' }}</div>
            <div class="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px]"><span class="ac-badge" :data-ac="STATUS[r.status][1]">{{ STATUS[r.status][0] }}</span>
              <span v-if="r.status !== 'draft'" class="text-muted-foreground tabular-nums">近 7 天 {{ r.fired_7d }} 次</span>
              <span v-if="rowNote(r)" class="min-w-0 break-words" :class="rowNote(r).warn ? 'text-warning-ink' : 'text-muted-foreground'">{{ rowNote(r).text }}</span>
              <span v-if="rowNote(r)?.draft" class="text-warning-ink">有未发布的改动</span></div>
          </div>
          <div v-if="edit || r.status !== 'draft'" class="flex gap-2 [&>*]:h-11 [&>*]:flex-1">
            <Button v-if="r.status !== 'draft'" variant="outline" as-child><RouterLink :to="to(r.id, 'runs')" data-testid="rule-card-runs">记录</RouterLink></Button>
            <Button v-if="edit && r.status === 'enabled'" variant="outline" data-write data-testid="rule-card-disable" @click="off = r">停用</Button>
            <Button v-else-if="edit && r.status === 'disabled'" variant="outline" data-write data-testid="rule-card-enable" :disabled="busy === r.id" @click="enable(r)">启用</Button>
            <Button v-if="edit" variant="outline" data-write data-testid="rule-card-edit" @click="open(r.id)">{{ r.has_draft ? '继续改' : '修改' }}</Button></div>
        </div>
      </div>
      <ListPager :list="list" embedded />
    </template>
    <DisableRuleDialog :rule="off" :sid="sid" :on-saved="disabled" :on-gone="gone" @close="off = null" />
  </div>
</template>
