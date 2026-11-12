<script setup>
// 「规划中」页：诊断报告、节能对比保留在菜单里给老板看规划，但现阶段不开发（11-12 用户决定）。
// 简述将来做什么 + 灰阶线框示意（不含数据），标「规划中 · 接入真实数据后上线」。Fable 审稿：线框灰阶、文案写上线条件。
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { overview } from '../store.js'

const route = useRoute()
const PAGES = {
  report: {
    title: '诊断报告',
    lead: '把一段时间的监测数据整理成一份可以带走的诊断结论：浪费在哪里、有多少、证据是什么、先改什么。',
    items: [
      ['年浪费区间', '按实测数据外推，给区间和置信说明，不给单个数字'],
      ['浪费拆分', '空载电耗、泄漏、压力带过宽分项计算，并注明相互重叠'],
      ['证据曲线', '每一项配对应曲线：卸载区间、夜间泄漏槽、压力分布'],
      ['改善建议', '按投入大小和见效快慢排序的措施清单'],
      ['PDF 导出', '附口径与假设页，可直接发给客户'],
    ],
  },
  savings: {
    title: '节能对比',
    lead: '把诊断出的浪费换算成改造方案：做哪些措施、投多少、多久回本；改造后用同一工况基线核对实际效果。',
    items: [
      ['措施清单', '修漏、收窄压力带 / 降压、联控、换变频、换滤芯'],
      ['投资测算', '每项措施的投资可编辑，给出年节电区间'],
      ['回收期', '按投资和节电区间算回收期，并给置信度'],
      ['峰谷电价', '按站点配置的峰、平、谷电价逐时段折算'],
      ['改造前后对比', '同工况基线下对比改造前后，核实真实节能量'],
    ],
  },
}
const key = computed(() => (route.name === 'savings' ? 'savings' : 'report'))
const P = computed(() => PAGES[key.value])
const simulated = computed(() => overview.value?.site?.simulated)
</script>

<template>
  <main class="page">
    <section class="panel">
      <div class="plan">
        <div>
          <span class="plan-tag"><i aria-hidden="true"></i>规划中 · 接入真实数据后上线</span>
          <h1>{{ P.title }}</h1>
          <p>{{ P.lead }}</p>
          <ul>
            <li v-for="([a, b], i) in P.items" :key="a"><span>{{ i + 1 }}</span><div>{{ a }}<small>{{ b }}</small></div></li>
          </ul>
          <div class="plan-cond"><b>上线条件</b>：至少 2–4 周连续的真实运行数据（覆盖工作日、周末和班次变化）。<br>
            <b>当前</b>：{{ simulated === false ? '本站为实测数据，积累中' : '模拟数据 + 实验台接入准备中' }}；数据监控（实时监控、历史曲线、告警）已上线。</div>
          <div class="plan-links"><router-link class="btn" to="/history">先看历史曲线 ›</router-link><router-link class="btn" to="/realtime">实时监控 ›</router-link></div>
        </div>
        <div class="wf" aria-label="页面线框示意（不含数据）">
          <svg v-if="key === 'report'" viewBox="0 0 520 340" aria-hidden="true">
            <g fill="none" stroke="var(--axisline)" stroke-dasharray="4 3"><rect x="16" y="14" width="488" height="64" rx="4" /><rect x="16" y="90" width="236" height="110" rx="4" />
              <rect x="268" y="90" width="236" height="110" rx="4" /><rect x="16" y="212" width="300" height="112" rx="4" /><rect x="332" y="212" width="172" height="112" rx="4" /></g>
            <g fill="var(--muted)" font-size="12"><text x="28" y="34">年浪费区间 · 占全年用电 %</text><text x="28" y="110">浪费拆分</text><text x="280" y="110">证据曲线</text>
              <text x="28" y="232">改善建议（按见效快慢）</text><text x="344" y="232">口径与假设</text></g>
            <g fill="var(--track)"><rect x="28" y="46" width="170" height="22" rx="3" /><rect x="28" y="124" width="180" height="9" rx="3" /><rect x="28" y="146" width="130" height="9" rx="3" />
              <rect x="28" y="168" width="90" height="9" rx="3" /><rect x="28" y="246" width="250" height="9" rx="3" /><rect x="28" y="268" width="210" height="9" rx="3" /><rect x="28" y="290" width="230" height="9" rx="3" />
              <rect x="344" y="248" width="140" height="8" rx="3" /><rect x="344" y="266" width="110" height="8" rx="3" /></g>
            <path d="M280 182 L300 152 L320 166 L340 130 L360 160 L380 142 L400 172 L420 134 L440 152 L460 140 L490 162" fill="none" stroke="var(--muted)" stroke-width="1.5" />
            <rect x="344" y="290" width="88" height="22" rx="4" fill="none" stroke="var(--ink-2)" /><text x="358" y="305" font-size="12" fill="var(--ink-2)">导出 PDF</text>
          </svg>
          <svg v-else viewBox="0 0 520 340" aria-hidden="true">
            <g fill="none" stroke="var(--axisline)" stroke-dasharray="4 3"><rect x="16" y="14" width="300" height="150" rx="4" /><rect x="332" y="14" width="172" height="150" rx="4" /><rect x="16" y="176" width="488" height="150" rx="4" /></g>
            <g fill="var(--muted)" font-size="12"><text x="28" y="34">措施清单</text><text x="344" y="34">投资 · 年节电 · 回收期</text><text x="28" y="196">改造前后对比（同工况基线，峰谷电价）</text></g>
            <g v-for="i in 5" :key="i"><rect :x="28" :y="40 + i * 22" width="13" height="13" rx="2" fill="none" stroke="var(--axisline)" /><rect :x="50" :y="43 + i * 22" :width="200 - i * 24" height="8" rx="3" fill="var(--track)" /></g>
            <text x="344" y="80" font-size="24" fill="var(--muted)" font-family="var(--font-mono)">— 个月</text>
            <rect x="344" y="100" width="130" height="8" rx="3" fill="var(--track)" /><rect x="344" y="118" width="100" height="8" rx="3" fill="var(--track)" />
            <path d="M30 300 L80 250 L130 270 L180 232 L230 262 L260 244" fill="none" stroke="var(--muted)" stroke-width="1.5" />
            <line x1="260" x2="260" y1="206" y2="316" stroke="var(--axisline)" stroke-dasharray="3 3" />
            <path d="M260 284 L310 294 L360 280 L410 296 L460 286 L490 290" fill="none" stroke="var(--ink-2)" stroke-width="1.5" stroke-dasharray="6 3" />
            <text x="206" y="222" font-size="12" fill="var(--muted)">改造前</text><text x="270" y="222" font-size="12" fill="var(--muted)">改造后</text>
          </svg>
          <p class="note" style="text-align:center;margin-top:6px">页面线框示意（不含数据）</p>
        </div>
      </div>
    </section>
  </main>
</template>
