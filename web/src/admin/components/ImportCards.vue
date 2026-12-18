<script setup>
// 点表 AI 导入：一张卡确认整表字节序（开关 PROFILE_IMPORT_CARDS；后端给卡才显示）。一份点表只能有一种字节序，所以看一次出处、选一次，代替 32 位的行逐格点。
// 不预选：AI 读到的只写出来，人自己选。父组件按 gsig 给 key：卡的内容一变就重来，不留着旧的选择。
import { ref, computed, useId } from 'vue'
import { Check } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { cellOf, contextLines } from '../importReview.js'

const props = defineProps({ card: { type: Object, required: true }, rows: { type: Array, required: true }, src: { type: Object, required: true }, busy: Boolean, dirty: Boolean })
const emit = defineEmits(['pick'])
const BLANK = '', pick = ref(null), id = useId()
const lines = computed(() => contextLines(props.src, { cells: { order: { src: props.card.src } } }))
const hot = computed(() => new Set(props.card.src.map((x) => x.b)))
const opts = computed(() => [...props.card.choices.map((v) => [v, v]), ...(props.card.allow_blank ? [[BLANK, '先空着']] : [])])
// 卡管到的每一行是怎么来的，从行里数（后端的 agreed 是「不用再确认」，人改过、核对过的也算在里面，不能说成两遍一致）
const orderOf = (i) => props.rows[i]?.point?.order ?? null, cell = (i) => cellOf(props.rows[i], 'order')
const how = computed(() => {
  const n = { same: 0, half: 0, spell: 0, human: 0, blank: 0 }
  for (const i of props.card.rows) {
    const c = cell(i), dis = c.flag?.includes('disagree')
    if (c.edited) n.human++
    else if (dis && (c.v == null || c.alt == null)) n.half++
    else if (c.v == null) n.blank++
    else if (dis) n.spell++
    else n.same++
  }
  return [[n.same, '行整理两遍都一样'], [n.half, '行只有一遍写了'], [n.spell, '行两遍写法不同、意思一样'], [n.human, '行是人改的'], [n.blank, '行没写']].filter(([k]) => k).map(([k, t]) => `${k} ${t}`).join('，')
})
// 已经写着别的字节序的行：选了不一样的，这些也会一起改（没写的行只算进按钮上的总数）
const also = computed(() => (pick.value == null || pick.value === props.card.read ? 0 : props.card.rows.filter((i) => orderOf(i) && orderOf(i) !== pick.value).length))
const changed = computed(() => props.card.rows.filter((i) => orderOf(i) !== pick.value).length)
// 选的就是读到的：有要导入的 32 位行写着它 → 后端只确认；一行都没有（只在另一遍里、或写在别的行上）→ 会写进去，按钮照实说
const only = computed(() => pick.value === props.card.read && props.card.rows.some((i) => orderOf(i) === pick.value))
const label = computed(() => (pick.value == null ? '先选一个' : pick.value === BLANK ? `先空着，这 ${props.card.n} 处不再问` : only.value ? `确认是 ${pick.value}` : `把 ${changed.value} 行都写成 ${pick.value}`))
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3 rounded-lg border border-primary/30 bg-primary/5 p-3" :aria-labelledby="`${id}-h`" data-testid="order-card">
    <div class="flex flex-col gap-1">
      <h3 :id="`${id}-h`" class="text-sm font-medium">整张表的字节序，一次确认 {{ card.n }} 处</h3>
      <p class="text-sm text-muted-foreground [overflow-wrap:anywhere]" data-testid="order-card-text">
        <template v-if="card.case === 'A'">原文没写 32 位数据的字节序，有 {{ card.n }} 个测点要用。知道就选；不知道可以先空着，网关会按 ABCD 读，上线时拿真机对一下读数。</template>
        <template v-else>{{ card.by_hand ? '已经有人改成' : 'AI 读到的是' }} <b class="font-mono text-foreground">{{ card.read }}</b>。{{ card.rows.length }} 个 32 位的点里，{{ how }}。{{ card.by_hand ? '请对着说明书核对再选。' : '对着原文看一眼再选。' }}</template>
      </p>
      <p v-if="card.not_in_text" class="text-sm text-[var(--ui-warning)]" data-testid="order-card-guess">有 {{ card.not_in_text }} 处在原文里找不到这个写法，是 AI 推断的。</p>
    </div>
    <ol v-if="lines.length" tabindex="0" class="flex max-h-64 flex-col overflow-y-auto rounded-md border bg-background text-sm" aria-label="说明书原文" data-testid="order-card-source">
      <li v-for="l in lines" :key="l.n" class="flex min-w-0 flex-col gap-0.5 px-3 py-1.5" :class="l.gap && 'border-t border-dashed'">
        <span class="text-xs text-muted-foreground tabular-nums">{{ l.at }}</span>
        <span class="flex flex-wrap gap-x-3 [overflow-wrap:anywhere]"><span v-for="c in l.cells" :key="c.b" class="min-w-0" :class="hot.has(c.b) && 'rounded-sm bg-[var(--ui-warning)]/20 px-1 font-medium'" :data-hot="hot.has(c.b) || undefined">{{ c.text }}</span></span>
      </li>
    </ol>
    <p v-else-if="card.case === 'B' && !card.by_hand" class="text-sm text-[var(--ui-warning)]" data-testid="order-card-nosrc">AI 没指出依据的原文，请打开说明书核对。</p>
    <fieldset class="flex min-w-0 flex-wrap gap-2" :disabled="busy || dirty"><legend class="sr-only">选字节序</legend>
      <label v-for="[v, t] in opts" :key="v" class="relative flex h-10 cursor-pointer items-center gap-2 rounded-md border bg-background px-3 text-sm has-checked:border-primary has-checked:bg-primary/10 has-focus-visible:ring-2 has-focus-visible:ring-ring md:h-9" :class="[v !== BLANK && 'font-mono', pick === v && 'font-medium', (busy || dirty) && 'cursor-not-allowed opacity-50']" :data-testid="`order-pick-${v || 'blank'}`">
        <input v-model="pick" type="radio" :name="`${id}-o`" :value="v" class="peer sr-only" />
        <span class="grid size-4 place-items-center rounded-full border bg-background peer-checked:border-primary" aria-hidden="true"><span v-if="pick === v" class="size-2 rounded-full bg-primary" /></span>{{ t }}</label>
    </fieldset>
    <p role="status" class="text-sm text-[var(--ui-warning)] empty:hidden" data-testid="order-card-warn"><template v-if="card.case === 'B' && also">和{{ card.by_hand ? '改过的' : ' AI 读到的' }}不一样：已经写着别的字节序的 {{ also }} 行也会改成 {{ pick }}。</template></p>
    <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Button type="button" class="max-md:h-10" :disabled="busy || dirty || pick == null" data-testid="order-card-ok" @click="emit('pick', pick === BLANK ? null : pick)"><Check />{{ label }}</Button>
      <span v-if="dirty" class="text-xs text-muted-foreground">有一行改了还没保存，先保存再点。</span>
    </div>
  </section>
</template>
