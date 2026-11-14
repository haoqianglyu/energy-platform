<script setup>
// 总览顶部 AI 巡检条（设计稿 A-overview）：
// 收起 = 一句话结论 + 今日计数 + 上次 / 下次时间；展开 = 结论、今日发现（就地展开原因 / 建议 / 节省）、依据、有用 / 没用。
// 边界态：巡检中（running）/ 网关离线 / 巡检失败 / 数据过期 → 显示上次成功结果并标「结果截至 …」+ 原因；不转圈等 AI。
import { computed, ref } from 'vue'
import { patrolState, savingText, aiHhmm, LEVEL_CLS, unverifiedFor } from '../../ai.js'
import AiMark from './AiMark.vue'
import AiText from './AiText.vue'
import AiRead from './AiRead.vue'
import AiFeedback from './AiFeedback.vue'

const props = defineProps({ ai: Object, patrols: Array, site: [String, Number] })
const emit = defineEmits(['open'])
const open = ref(false)
const st = computed(() => patrolState(props.ai))
const shown = computed(() => st.value.shown)
const today = computed(() => props.ai?.today || {})
const ORDER = { 待改进: 0, 提示: 1, 正常: 2 }
const SEV = (lv) => LEVEL_CLS[lv] ?? ''
function detail(f) {
  const s = shown.value
  const fromShown = s?.findings?.find((x) => x.key === f.key)
  if (fromShown && (f.insight_id == null || f.insight_id === s.id)) return { ins: s, f: fromShown }
  const p = (props.patrols || []).find((x) => x.id === f.insight_id)
  const pf = p?.findings?.find((x) => x.key === f.key)
  if (pf) return { ins: p, f: pf }
  return fromShown ? { ins: s, f: fromShown } : null
}
// 今日发现：今天所有成功巡检出现过的（后端按 key 去重取最新）；没有今日计数时退回本次巡检的发现
const list = computed(() => {
  // 今日字段在就用它（空列表 = 今天还没有成功巡检，不拿昨天的结果冒充「今日」）
  const base = Array.isArray(today.value.findings) ? today.value.findings
    : (shown.value?.findings || []).map((f) => ({ key: f.key, title: f.title, level: f.level, insight_id: shown.value.id }))
  // 级别 → 年节省量（大的在前）
  const kwh = (x) => { const v = x?.d?.f?.saving?.kwh_per_year; return Array.isArray(v) ? v[1] : v ?? -1 }
  return base.map((f) => { const d = detail(f); return { ...f, d, sv: savingText(d?.f?.saving) } })
    .sort((a, b) => (ORDER[a.level] ?? 9) - (ORDER[b.level] ?? 9) || kwh(b) - kwh(a))
})
const nImprove = computed(() => today.value.improve ?? list.value.filter((f) => f.level === '待改进').length)
const nNote = computed(() => (today.value.attention != null && today.value.improve != null ? today.value.attention - today.value.improve : list.value.filter((f) => f.level === '提示').length))
const nOk = computed(() => today.value.normal ?? list.value.filter((f) => f.level === '正常').length)
// 收起时一句话：先放结论里「最需 / 优先 / 建议」那句（现状复述放后面，省略号截掉的是它）
const headline = computed(() => {
  const s = shown.value?.summary || ''
  const parts = s.split(/(?<=[。！；])/).filter(Boolean)
  const i = parts.findIndex((p) => /最需|优先|建议|应尽快|需处理/.test(p))
  return i > 0 ? [parts[i], ...parts.filter((_, j) => j !== i)].join('') : s
})
const openKey = ref(null)
function toggle() { open.value = !open.value; if (open.value) emit('open') }
function toggleF(f) { openKey.value = openKey.value === f.key ? null : f.key; if (!f.d) emit('open') }
const cls = computed(() => ({ offline: 'is-offline', failed: 'is-fail', stale: 'is-stale' })[st.value.kind] || '')
const t = (x) => aiHhmm(x)
const dur = computed(() => (shown.value?.duration_s ? `巡检用时 ${Math.round(shown.value.duration_s)} s` : ''))
const every = computed(() => props.ai?.schedule?.every_hours > 1 ? `每 ${props.ai.schedule.every_hours} 小时` : '每小时')
const basis = computed(() => (shown.value?.basis || []).filter((b) => b && b.label))
</script>

<template>
  <section class="aib" :class="cls" aria-label="AI 巡检">
    <button type="button" class="aib-row" :aria-expanded="open" @click="toggle">
      <AiMark label="AI 巡检" />
      <span class="aib-meta">
        <template v-if="st.kind === 'running'"><span class="running"><i aria-hidden="true"></i>巡检中（{{ st.since }} 开始）</span><template v-if="shown"><span class="ai-sep">|</span>结果截至 <b class="num">{{ t(shown.created_at) }}</b></template></template>
        <template v-else-if="st.kind === 'offline' || st.kind === 'failed' || st.kind === 'stale'"><span class="stale"><i aria-hidden="true"></i>{{ st.reason }}</span><template v-if="shown"><span class="ai-sep">|</span>结果截至 <b class="num">{{ t(shown.created_at) }}</b></template><template v-if="st.next"> · {{ st.next }} 重试</template></template>
        <template v-else-if="st.kind === 'none'">还没有巡检结果<template v-if="st.next"> · 下次 {{ st.next }}</template></template>
        <template v-else><b class="num">{{ t(shown.created_at) }}</b> 巡检</template>
        <template v-if="shown && list.length"><span class="ai-sep">|</span>今日发现 <span class="cnt"><i class="w" aria-hidden="true"></i><b>{{ nImprove }}</b> 待改进</span><span class="cnt"><i class="n" aria-hidden="true"></i>{{ nNote }} 提示</span><span class="cnt"><i class="ok" aria-hidden="true"></i>{{ nOk }} 正常</span></template>
      </span>
      <span class="aib-sum">
        <span v-if="open || !shown" class="ai-muted">{{ every }}自动巡检一次<template v-if="st.next"> · 下次 {{ st.next }}</template></span>
        <AiText v-else :text="headline" :bad="unverifiedFor(shown, 'summary')" />
      </span>
      <span class="aib-tog">{{ open ? '收起' : '结论与依据' }} <i aria-hidden="true">{{ open ? '▲' : '▼' }}</i></span>
    </button>

    <div v-if="open && shown" class="aib-body">
      <div>
        <h5>结论<template v-if="st.asOf"> · 结果截至 {{ st.asOf }}</template></h5>
        <div class="aib-text"><p><AiText :text="shown.summary" :bad="unverifiedFor(shown, 'summary')" /></p></div>
        <h5>今日发现 <span class="tag-confirm">建议，需人工确认</span></h5>
        <ul v-if="list.length" class="ai-flist">
          <li v-for="f in list" :key="f.key">
            <button type="button" class="ai-fhead" :aria-expanded="openKey === f.key" @click="toggleF(f)">
              <span class="fd-sev" :class="SEV(f.level)">{{ f.level }}</span>
              <span class="t">{{ f.title }}</span>
              <span><span v-if="f.sv" class="aiv">{{ f.sv.v }}<small>{{ f.sv.u }}</small></span></span>
              <span><span v-if="f.sv?.est" class="tag-est">估算</span></span>
              <span class="go">{{ openKey === f.key ? '收起 ‹' : '看解读 ›' }}</span>
            </button>
            <div v-if="openKey === f.key" class="ai-fopen">
              <AiRead v-if="f.d" :site="site" :insight="f.d.ins" :finding="f.d.f" label="AI 解读" show-evidence />
              <p v-else class="ai-empty">正在取这条发现的详情…</p>
            </div>
          </li>
        </ul>
        <p v-else class="ai-empty">今天的巡检没有发现需要关注的事。</p>
      </div>
      <div>
        <h5>依据（巡检时查了这些数据）</h5>
        <ul class="ai-basis">
          <li v-for="(b, i) in basis" :key="i"><b>{{ b.label }}</b><span :class="{ bad: b.ok === false }"><span class="num">{{ b.range }}</span><template v-if="b.note"> · {{ b.note }}</template><template v-if="b.ok === false"> · 未取到</template></span></li>
        </ul>
      </div>
      <div class="aib-foot">
        <span><span class="aiv">0.316</span> 等宽带底 = 平台计算 / 估算的字段</span><span class="ai-sep">·</span><span>正文由 AI 撰写</span>
        <template v-if="dur"><span class="ai-sep">·</span><span>{{ dur }}</span></template>
        <template v-if="st.next"><span class="ai-sep">·</span><span>下次 {{ st.next }}</span></template>
        <AiFeedback :site="site" :insight="shown" fkey="" />
      </div>
    </div>
  </section>
</template>
