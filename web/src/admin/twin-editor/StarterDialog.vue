<script setup>
// 「按冷站模板生成」的确认框：人要定的只有每台水泵是冷冻泵还是冷却泵。名称、编码里认得出的先填好，认不出的必须选。
import { ref, computed, watch } from 'vue'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ROLES, MAX, guessRoles, partsOf } from './starter.js'

const props = defineProps({ open: Boolean, layout: Object })
const emit = defineEmits(['update:open', 'run'])   // run({ 水泵 id: 'chw' | 'cw' | 'none' })
const roles = ref({}), guess = ref({}), P = ref({ chiller: [], pump: [], tower: [], meter: [] })
watch(() => props.open, (o) => { if (!o) return; P.value = partsOf(props.layout); guess.value = guessRoles(props.layout); roles.value = { ...guess.value } }, { immediate: true })   // 打开那一刻的设备
const left = computed(() => P.value.pump.filter((d) => !roles.value[d.id]).length)
const n = (k) => P.value.pump.filter((d) => roles.value[d.id] === k).length
const over = computed(() => [['冷水机组', P.value.chiller.length], ['冷却塔', P.value.tower.length], ['冷冻泵', n('chw')], ['冷却泵', n('cw')]].filter(([, c]) => c > MAX).map(([t, c]) => `${t} ${c} 台`))
</script>

<template>
  <Dialog :open="open" @update:open="(o) => emit('update:open', o)">
    <DialogContent class="sm:max-w-[560px]" data-testid="twin-starter">
      <DialogHeader class="text-left"><DialogTitle>按冷站模板生成</DialogTitle>
        <DialogDescription>把 {{ P.chiller.length }} 台冷水机组、{{ P.pump.length }} 台水泵、{{ P.tower.length }} 台冷却塔重新摆开，补上分水器、集水器、末端和母管，连好冷冻水、冷却水管道，画两个区域框。已有的文字和区域框留在原处，可能要重新对一下。生成后都能再改，也能一步撤销；发布前客户看不到。</DialogDescription></DialogHeader>
      <div v-if="P.pump.length" class="flex flex-col gap-2">
        <p class="text-sm font-medium">每台水泵是哪种？<span class="font-normal text-muted-foreground">按名称先填好了，请核对。</span></p>
        <ul class="flex max-h-[45vh] flex-col divide-y overflow-y-auto rounded-lg border">
          <li v-for="d in P.pump" :key="d.id" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 px-3 py-2" :data-testid="`twin-starter-${d.id}`">
            <div class="min-w-0 flex-1 text-sm"><span class="[overflow-wrap:anywhere]">{{ d.name || d.id }}</span><span v-if="!guess[d.id]" class="ml-2 text-xs" :class="roles[d.id] ? 'text-muted-foreground' : 'text-warning-ink'">名称里看不出，请选</span></div>
            <div class="inline-flex flex-none rounded-lg border p-0.5" role="radiogroup" :aria-label="`${d.name || d.id} 是哪种泵`">
              <button v-for="r in ROLES" :key="r.v" type="button" role="radio" :aria-checked="roles[d.id] === r.v" :data-role="r.v" class="h-7 rounded-md px-2.5 text-[13px]" :class="roles[d.id] === r.v ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground'" @click="roles[d.id] = r.v">{{ r.t }}</button>
            </div>
          </li>
        </ul>
      </div>
      <p v-if="over.length" class="rounded-md bg-warning/15 p-2.5 text-sm text-warning-ink" data-testid="twin-starter-over">{{ over.join('、') }}，超过 {{ MAX }} 台的环路只摆好、不连管，要手工连。</p>
      <DialogFooter class="items-center"><span v-if="left" class="mr-auto text-sm text-muted-foreground" data-testid="twin-starter-left">还有 {{ left }} 台没选</span>
        <Button variant="outline" @click="emit('update:open', false)">取消</Button><Button :disabled="!!left" data-testid="twin-starter-ok" @click="emit('run', { ...roles })">生成</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
