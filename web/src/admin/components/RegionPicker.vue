<script setup>
// 负责区域：省 → 市级联多选（按市存 region_codes）。左列选省，右列勾市；已选的市以标签显示，可单个移除。
import { ref, computed } from 'vue'
import { Check, ChevronsUpDown, X } from '@lucide/vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { PROVINCES, cityLabel, provinceOf } from '../regions.js'

const model = defineModel({ type: Array, default: () => [] })
defineProps({ invalid: Boolean, id: String })
const open = ref(false)
const prov = ref(model.value[0] ? provinceOf(model.value[0]) : '320000')
const cur = computed(() => PROVINCES.find((p) => p.code === prov.value) || PROVINCES[0])
const countIn = (p) => model.value.filter((c) => provinceOf(c) === p.code).length
const toggle = (code) => { model.value = model.value.includes(code) ? model.value.filter((c) => c !== code) : [...model.value, code] }
</script>

<template>
  <Popover v-model:open="open" :modal="false">
    <PopoverTrigger as-child>
      <button :id="id" type="button" data-testid="region-trigger" :aria-invalid="invalid || undefined"
        class="flex min-h-9 w-full items-center gap-2 rounded-md border border-input bg-transparent px-3 py-1.5 text-left text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:bg-input/[0.13]">
        <span v-if="!model.length" class="flex-1 text-muted-foreground">选择省 / 市（可多选）</span>
        <span v-else class="flex flex-1 flex-wrap gap-1">
          <span v-for="c in model" :key="c" class="inline-flex items-center gap-1 rounded bg-secondary px-1.5 py-0.5 text-xs text-secondary-foreground">
            {{ cityLabel(c) }}<X class="size-3 cursor-pointer opacity-60 hover:opacity-100" :aria-label="`移除 ${cityLabel(c)}`" @click.stop="toggle(c)" />
          </span>
        </span>
        <ChevronsUpDown class="size-4 shrink-0 opacity-50" />
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" class="w-[min(30rem,calc(100vw-2rem))] p-0" data-testid="region-pop">
      <div class="grid h-72 grid-cols-[9rem_1fr] text-sm">
        <ul class="overflow-y-auto border-r py-1">
          <li v-for="p in PROVINCES" :key="p.code">
            <button type="button" class="flex w-full items-center justify-between px-3 py-1.5 text-left hover:bg-accent"
              :class="p.code === prov ? 'bg-accent font-medium text-accent-foreground' : ''" @click="prov = p.code">
              {{ p.name }}<span v-if="countIn(p)" class="rounded-full bg-primary px-1.5 text-[10px] leading-4 text-primary-foreground">{{ countIn(p) }}</span>
            </button>
          </li>
        </ul>
        <ul class="grid content-start gap-0.5 overflow-y-auto p-1 sm:grid-cols-2">
          <li v-for="c in cur.cities" :key="c.code">
            <button type="button" role="checkbox" :aria-checked="model.includes(c.code)" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-accent" @click="toggle(c.code)">
              <span class="flex size-4 items-center justify-center rounded-[4px] border" :class="model.includes(c.code) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'">
                <Check v-if="model.includes(c.code)" class="size-3" />
              </span>{{ c.name }}
            </button>
          </li>
        </ul>
      </div>
    </PopoverContent>
  </Popover>
</template>
