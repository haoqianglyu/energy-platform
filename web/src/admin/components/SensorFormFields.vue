<script setup>
// 添加设备 · 传感器那套（P2-04b，开关 CATEGORY_FORMS）：接入方式四选一（form.access；两种 LoRa 12/18 放开），
// 测的是哪台设备（measures_device_id，本项目在用的）或哪个区域（area_id），至少填一个（同 newco/category_forms.py）。
// 接在采集模块通道上的不接网关：对话框藏掉总线和地址、请求体不带网关；通道在采集模块的测点上指过来（配入后在那台模块的测点里设计量对象）。
// 下拉只列前 cap 台（用电分类开时 DEV_CAP，关时 100）：没列全（refs.devCapped）时下面给按位号 / 名称搜，搜到的并进下拉（同 EnergyFields，Codex r1 建议）
import { ref, computed } from 'vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import ChoiceSelect from '@/components/form/ChoiceSelect.vue'
import { ACCESS, ACCESS_PENDING } from '../categoryForms.js'
import { areaTree, energyErr } from '../energy.js'

const form = defineModel('form', { type: Object, required: true })
const props = defineProps({ refs: { type: Object, required: true }, showArea: Boolean, disabled: Boolean, cap: { type: Number, default: 100 } })
const label = 'mb-1.5 block text-xs text-muted-foreground'
const devs = computed(() => props.refs.devices.filter((d) => d.status === 'active'))
const areas = computed(() => areaTree(props.refs.areas))
const mq = ref(''), mBusy = ref(false), mNote = ref('')
async function findDev() {
  mBusy.value = true; mNote.value = ''
  try { const n = await props.refs.findDevices(mq.value.trim()); mNote.value = n ? `找到 ${n} 台，已加进下拉` : '没有找到，换个位号或名称试试' }
  catch (e) { mNote.value = `没查到：${energyErr(e)}` } finally { mBusy.value = false }
}
</script>

<template>
  <fieldset :disabled="disabled" class="grid min-w-0 grid-cols-1 gap-3 border-t pt-4 disabled:opacity-60 sm:grid-cols-2" data-testid="sensor-form">
    <fieldset class="sm:col-span-2"><legend :class="label">接入方式</legend>
      <div class="grid grid-cols-1 gap-x-4 sm:grid-cols-2">
        <label v-for="(t, k) in ACCESS" :key="k" :class="['flex min-h-10 items-center gap-2 text-sm md:min-h-8', ACCESS_PENDING.includes(k) ? 'cursor-not-allowed text-muted-foreground' : 'cursor-pointer']">
          <input v-model="form.access" type="radio" name="add-access" :value="k" :disabled="ACCESS_PENDING.includes(k)" class="peer sr-only" :data-testid="`sf-access-${k}`" />
          <span class="grid size-4 shrink-0 place-items-center rounded-full border border-input peer-checked:border-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring/50 peer-disabled:opacity-50 after:size-2 after:rounded-full after:bg-primary after:opacity-0 peer-checked:after:opacity-100" aria-hidden="true" />
          {{ t }}<span v-if="ACCESS_PENDING.includes(k)" class="text-xs">（待接入线）</span></label>
      </div>
      <p v-if="form.access === 'ai_channel'" class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="sf-ai-hint">不接网关，不用选总线和地址。配入后到那台采集模块的测点里，把对应通道的计量对象指到这台传感器。</p>
      <p v-else-if="form.access === 'lora_node'" class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="sf-lora-node-hint">不接网关，不用选总线和地址。配入后到那个 LoRa 节点的测点里，把对应通道的计量对象指到这台传感器。</p>
      <p v-else-if="form.access === 'lora_direct'" class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="sf-lora-hint">选网关上的 LoRaWAN 总线，地址填传感器的 DevEUI（16 位十六进制，铭牌上有）。</p></fieldset>
    <div><label :class="label" for="add-measures">测的是哪台设备</label>
      <ChoiceSelect id="add-measures" v-model="form.measures_device_id" data-testid="sf-device" :options="[['', '不填'], ...devs.map((d) => [String(d.id), `${d.code} · ${d.name}`])]" />
      <div v-if="refs.devCapped" class="mt-1.5 flex flex-col gap-1.5" data-testid="sf-device-cap">
        <span class="text-xs text-muted-foreground">只列出前 {{ cap }} 台，找不到请按位号或名称搜一下，搜到的会加进下拉。</span>
        <div class="flex gap-2"><Input v-model="mq" maxlength="80" placeholder="位号或名称" class="h-9 min-w-0 flex-1 max-md:h-10 max-md:text-base" aria-label="搜设备" data-testid="sf-device-q" @keydown.enter.prevent="mq.trim() && findDev()" />
          <Button type="button" size="sm" variant="outline" class="max-md:h-10" :disabled="!mq.trim() || mBusy" data-testid="sf-device-find" @click="findDev">搜设备</Button></div>
        <span v-if="mNote" class="text-xs text-muted-foreground" data-testid="sf-device-note">{{ mNote }}</span></div></div>
    <div v-if="showArea"><label :class="label" for="add-sarea">或者哪个区域</label>
      <ChoiceSelect id="add-sarea" v-model="form.area_id" data-testid="sf-area" :options="[['', '不填'], ...areas.map((a) => [String(a.id), a.path])]" /></div>
    <p class="text-xs text-muted-foreground sm:col-span-2" data-testid="sf-rule">设备和区域至少选一个，都选也可以。</p>
  </fieldset>
</template>
