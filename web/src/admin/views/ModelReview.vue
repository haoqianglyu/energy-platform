<script setup>
// 审核一张型号提交单（P2-10b，只给平台）：改动提醒、实测、规范检查、会公开的备注、相近型号，通过 / 驳回（弹窗在 ReviewDialog.vue）。
// 点表内容不在这里重复，链接到型号详情看。
import TitleIcon from '../components/TitleIcon.vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import { ArrowLeft, Check, ExternalLink, TriangleAlert, X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import ReviewDialog from '../components/ReviewDialog.vue'
import { api } from '../api.js'
import { MODEL_STATUS } from '../models.js'
import { SUB_STATUS, SUB_TONE, pointRow, proofOf, reviewErrText, subTime } from '../modelReview.js'

const route = useRoute(), router = useRouter()
const d = ref(null), err = ref(''), kind = ref('')
let seq = 0
async function load() {
  const my = ++seq, id = route.params.id
  err.value = ''
  try { const r = await api.modelSubmission(id); if (my === seq) { d.value = r; if (r.status !== 'pending') kind.value = '' } } catch (e) { if (my === seq) err.value = e?.code === 'not_found' ? '没有这张提交单' : reviewErrText(e) }
}
watch(() => route.params.id, (id) => { if (route.name === 'model-review' && id) { d.value = null; kind.value = ''; load() } }, { immediate: true })
const m = computed(() => d.value.snapshot.model)
const specs = computed(() => (d.value.snapshot.specs || []).filter((s) => s.suffix))
const lint = computed(() => (d.value.lint_report || []).flatMap((r) => r.items.map((x) => ({ ...x, at: `${r.variant} v${r.version}` }))))
const aliases = computed(() => (d.value.snapshot.brand?.aliases || []).join('、'))
const names = computed(() => [['型号名称', m.value.name], ['品牌', d.value.snapshot.brand?.name], ['品牌别名', aliases.value], ['规格', specs.value.map((s) => s.model_no).join('、')], ...(d.value.snapshot.variants || []).map((v) => [`用法 ${v.code}`, v.name])])
const notes = computed(() => [...names.value, ['型号备注', m.value.note], ...(d.value.snapshot.variants || []).map((v) => [`用法 ${v.code} 备注`, v.note]), ...d.value.profile_notes.map((p) => [`点表 ${p.variant} v${p.version} 备注`, p.note])].filter(([, t]) => t))
const why = (p) => [[p.fresh_devices, '台跑这一版的时间不够'], [p.simulated_devices, '台用过模拟数据'], [p.overridden_devices, '台改过倍率、量程或字节序']].filter(([n]) => n).map(([n, t]) => `${n} ${t}`).join('，')
const h = 'text-base font-semibold', box = 'flex flex-col gap-3', muted = 'text-sm text-muted-foreground'
</script>

<template>
  <div class="flex max-w-4xl flex-col gap-6" data-testid="model-review">
    <button type="button" class="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground max-md:h-10" @click="router.push('/model-reviews')"><ArrowLeft class="size-4" />型号审核</button>
    <p v-if="err" class="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">加载失败：{{ err }}<Button variant="link" class="h-10 px-2" @click="load">重试</Button></p>
    <div v-if="!d && !err" class="flex flex-col gap-3"><Skeleton class="h-14 w-96 max-w-full" /><Skeleton class="h-64 w-full" /></div>
    <template v-if="d">
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2"><h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight break-all"><TitleIcon />{{ d.model_no }}</h1>
            <span class="ac-badge" :data-ac="SUB_TONE[d.status]" data-testid="rv-status">{{ SUB_STATUS[d.status] }}</span></div>
          <p :class="['mt-1', muted]">{{ m.name ? `${m.name}，` : '' }}{{ d.snapshot.brand?.name }}，{{ d.agent_name }} {{ subTime(d.submitted_at) }} 提交</p>
          <RouterLink :to="`/models/${d.model_id}`" class="mt-1 inline-flex min-h-10 items-center gap-1 text-sm underline underline-offset-4" data-testid="rv-model">看型号和点表<ExternalLink class="size-3.5" /></RouterLink>
        </div>
        <div v-if="d.status === 'pending'" class="flex gap-2">
          <Button variant="outline" class="max-md:h-10" data-testid="rv-reject" @click="kind = 'reject'"><X />驳回</Button>
          <Button class="max-md:h-10" :disabled="d.changed.length > 0" data-testid="rv-approve" @click="kind = 'approve'"><Check />通过</Button>
        </div>
      </div>
      <p v-if="d.changed.length" class="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm" role="alert" data-testid="rv-changed"><TriangleAlert class="mt-0.5 size-4 shrink-0 text-destructive" />提交后{{ d.changed.join('、') }}被改过，和检查时的不一样，不能通过。请驳回，让服务商重新提交。</p>
      <p v-if="d.reviewed_at" class="text-sm break-words" data-testid="rv-result">{{ subTime(d.reviewed_at) }} {{ d.status === 'approved' ? '通过' : '驳回' }}<template v-if="d.review_comment">，意见：{{ d.review_comment }}</template></p>
      <div v-if="d.problems.length" :class="box"><h2 :class="h">没过的原因</h2><ul class="list-disc space-y-1 pl-5 text-sm break-words"><li v-for="(p, i) in d.problems" :key="i">{{ p }}</li></ul></div>

      <section :class="box" data-testid="rv-similar">
        <h2 :class="h">公共库里相近的型号</h2>
        <p v-if="!d.similar.length" :class="muted">{{ d.brand_private ? '没有同号的。型号挂在私有品牌下，相近的要在通过时选了并入的品牌才查得到。' : '没有同号或相近的。' }}</p>
        <ul v-else class="flex flex-col divide-y rounded-lg border">
          <li v-for="x in d.similar" :key="x.id" class="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1 text-sm"><RouterLink :to="`/models/${x.id}`" class="inline-flex min-h-10 items-center font-medium break-all underline-offset-4 hover:underline">{{ x.model_no }}</RouterLink>
            <span class="text-muted-foreground">{{ x.brand_name }}<template v-if="x.name">，{{ x.name }}</template>，{{ MODEL_STATUS[x.status] }}</span><span v-if="x.same_no" class="ac-badge" data-ac="destructive">型号号相同</span></li>
        </ul>
      </section>

      <section :class="box" data-testid="rv-evidence">
        <h2 :class="h">实测数据</h2>
        <p v-if="!d.evidence" :class="muted">规范检查没过，没有取实测数据。</p>
        <template v-else>
          <p :class="muted">{{ subTime(d.evidence.from) }} 到 {{ subTime(d.evidence.to) }}，要 {{ d.evidence.thresholds.min_devices }} 台设备、每个要看的测点有效率到 {{ +(d.evidence.thresholds.min_ratio * 100).toFixed(1) }}%。有一种用法的最新版达标就能提交，没实测的版本通过后也会公开。类别有必填测点的只核对必填的，没有的才全部核对；下面没列出来的测点没有核对。</p>
          <div v-for="p in d.evidence.profiles" :key="p.profile_id" class="rounded-lg border">
            <div class="flex flex-wrap items-center gap-2 px-3 py-2 text-sm"><span class="font-mono font-medium break-all">{{ p.variant }} v{{ p.version }}</span><span class="ac-badge" :data-ac="proofOf(p)[1]">{{ proofOf(p)[0] }}</span>
              <span v-if="!p.latest" class="text-xs text-muted-foreground">旧版</span><span v-if="why(p)" class="text-xs text-muted-foreground">{{ why(p) }}</span></div>
            <div v-for="v in p.devices" :key="v.device_id" class="border-t px-3 py-2">
              <p class="text-sm break-words">{{ v.station_name }}，{{ v.name || v.code }}<span v-if="!v.ok" class="text-destructive">，没达标</span></p>
              <ul class="mt-1 divide-y">
                <li v-for="x in v.points.map(pointRow)" :key="x.key" class="grid grid-cols-2 gap-x-4 gap-y-0.5 py-1.5 text-xs tabular-nums sm:grid-cols-[minmax(0,1.4fr)_minmax(0,1.4fr)_minmax(0,1.6fr)_minmax(0,1.4fr)]">
                  <span class="font-mono break-all">{{ x.key }}</span><span>有效率 {{ x.ratio }}<span v-if="x.bad" class="whitespace-nowrap text-muted-foreground">，坏值 {{ x.bad }}</span></span>
                  <span :class="x.out && 'text-destructive'">实测 {{ x.seen }}<template v-if="x.out">，超量程</template></span><span class="text-muted-foreground">量程 {{ x.range }}</span></li>
              </ul>
            </div>
          </div>
        </template>
      </section>

      <section :class="box" data-testid="rv-lint">
        <h2 :class="h">规范检查</h2>
        <p v-if="!lint.length" :class="muted">没有问题。</p>
        <ul v-else class="flex flex-col gap-1.5 text-sm"><li v-for="(x, i) in lint" :key="i" class="flex items-start gap-2"><span class="ac-badge shrink-0" :data-ac="x.level === 'error' ? 'destructive' : 'warning'">{{ x.level === 'error' ? '错误' : '提醒' }}</span><span class="min-w-0 break-words"><span class="font-mono text-xs text-muted-foreground">{{ x.at }}</span> {{ x.msg }}</span></li></ul>
      </section>

      <section :class="box" data-testid="rv-public">
        <h2 :class="h">会一起公开的文字</h2>
        <p :class="muted">看看有没有客户名、项目名。有就驳回，让服务商改掉。</p>
        <dl class="grid grid-cols-[minmax(5rem,auto)_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          <template v-for="([k, t], i) in notes" :key="i"><dt class="break-all text-muted-foreground">{{ k }}</dt><dd class="break-words">{{ t }}</dd></template>
        </dl>
        <p class="text-sm" data-testid="rv-more">点表里的测点备注、手册出处、告警文字也会公开，这里没有列，请<RouterLink :to="`/models/${d.model_id}`" class="inline-flex min-h-10 items-center underline underline-offset-4">到型号和点表里看</RouterLink>。</p>
      </section>
      <ReviewDialog v-model:kind="kind" :sub="d" @done="load" />
    </template>
  </div>
</template>
