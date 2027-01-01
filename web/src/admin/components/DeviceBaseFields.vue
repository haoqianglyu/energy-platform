<script setup>
// 添加设备的公共部分（P2-04a）：类别 → 品牌 → 型号（→ 规格）、硬件归属 / 闲置硬件，位号、名称、总线、地址。四套表单（按类别的表单族）共用，
// 各自多出来的字段在 MeterFormFields / DeviceFormFields / ThermostatFormFields / SensorFormFields。只管显示：状态、级联请求和校验都留在 AddDeviceDialog
// （s = 对话框传进来的那些 ref / 计算值 / 函数），已有测试和 P2-02 的快照都按对话框的状态驱动。
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { OWNERSHIP } from '../assets.js'
import { DRIVER } from '../devcfg.js'
import { ratedText } from '../models.js'
import Uc100Slot from './Uc100Slot.vue'

const props = defineProps({ s: { type: Object, required: true } })
const { cat, cats, brand, brands, model, modelOpts, modelQ, models, modelsMore, modelsTotal, showSpec, spec, specs, specErr, chosenSpec, loadSpecs, idle, ownership,
  direct, sn, asset, assets, assetsLoaded, assetsMore, assetsTotal, assetQ, code, name, gateway, buses, bus, cFields, conn, cErrs, profOpts, prof, profErr } = props.s
const label = 'mb-1.5 block text-xs text-muted-foreground'
const OWN_HINT = { platform: '平台发的硬件，移出后回到闲置，可以再装回去', customer: '客户原有的硬件，移出即报废' }
</script>

<template>
  <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
    <div><span :class="label">类别</span>
      <Select v-model="cat"><SelectTrigger class="w-full max-md:h-10!" aria-label="类别" data-testid="pick-cat"><SelectValue placeholder="选类别" /></SelectTrigger>
        <SelectContent><SelectItem v-for="c in cats" :key="c.code" :value="c.code" class="max-md:min-h-10">{{ c.name }}</SelectItem></SelectContent></Select></div>
    <div><span :class="label">品牌</span>
      <Select v-model="brand" :disabled="!cat"><SelectTrigger class="w-full max-md:h-10!" aria-label="品牌" data-testid="pick-brand"><SelectValue :placeholder="cat && !brands.length ? '这个类别还没有型号' : '选品牌'" /></SelectTrigger>
        <SelectContent><SelectItem v-for="b in brands" :key="b.id" :value="b.id" class="max-md:min-h-10">{{ b.name }}</SelectItem></SelectContent></Select></div>
    <div class="sm:col-span-2"><span :class="label">型号</span>
      <Select v-model="model" :disabled="!brand"><SelectTrigger class="w-full max-md:h-10!" aria-label="型号" data-testid="pick-model"><SelectValue placeholder="选型号" /></SelectTrigger>
        <SelectContent><SelectItem v-for="m in modelOpts" :key="m.id" :value="String(m.id)" class="max-md:min-h-10">{{ m.model_no }} · {{ m.name }}</SelectItem></SelectContent></Select>
      <Input v-if="cat && (modelsMore || modelQ)" v-model="modelQ" class="mt-1.5 h-8 text-xs max-md:h-10 max-md:text-base" placeholder="搜型号、名称、品牌" aria-label="搜索型号" data-testid="model-q" />
      <p v-if="modelsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="models-more">型号太多（共 {{ modelsTotal }} 个，只列前 {{ models.length }} 个），输入关键词缩小范围</p></div>
    <div v-if="showSpec" class="sm:col-span-2" data-testid="spec-pick"><span :class="label">规格</span>
      <Select v-model="spec" :disabled="!specs?.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="规格" data-testid="pick-spec"><SelectValue :placeholder="specErr ? '规格没取到' : '选规格'" /></SelectTrigger>
        <SelectContent><SelectItem v-for="s in specs || []" :key="s.id" :value="String(s.id)" class="max-md:min-h-10"><span class="font-mono">{{ s.model_no }}</span><span v-if="s.is_default" class="text-muted-foreground">（默认）</span><span v-if="ratedText(s.rated)" class="text-muted-foreground"> · {{ ratedText(s.rated) }}</span></SelectItem></SelectContent></Select>
      <p v-if="specErr" class="mt-1 flex flex-wrap items-center gap-x-1 text-xs text-destructive" role="alert" data-testid="spec-err">规格没取到（{{ specErr }}）<Button type="button" variant="link" class="h-10 px-1 text-xs md:h-auto" data-testid="spec-retry" @click="loadSpecs()">重试</Button></p>
      <p v-else-if="chosenSpec && !chosenSpec.is_default && ratedText(chosenSpec.rated)" class="mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]" data-testid="spec-hint">额定参数会抄到这台设备：{{ ratedText(chosenSpec.rated) }}</p></div>

    <template v-if="!idle">
      <fieldset class="sm:col-span-2" data-testid="ownership"><legend :class="label">硬件归属</legend>
        <div class="flex flex-wrap gap-x-5">
          <!-- 原生单选藏起来（键盘、读屏照常），点的是整个标签：手机上 40px 高 -->
          <label v-for="k in ['platform', 'customer']" :key="k" class="flex min-h-10 cursor-pointer items-center gap-2 text-sm md:min-h-8">
            <input v-model="ownership" type="radio" name="add-ownership" :value="k" class="peer sr-only" :data-testid="`own-${k}`" />
            <span class="grid size-4 place-items-center rounded-full border border-input peer-checked:border-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring/50 after:size-2 after:rounded-full after:bg-primary after:opacity-0 peer-checked:after:opacity-100" aria-hidden="true" />{{ OWNERSHIP[k] }}</label>
        </div>
        <p class="mt-0.5 text-xs text-muted-foreground" data-testid="own-hint">{{ OWN_HINT[ownership] }}{{ direct && ownership === 'customer' ? '。直营项目默认客户自有' : '' }}</p>
      </fieldset>
      <div class="sm:col-span-2"><label :class="label" for="add-sn">铭牌序列号（选填）</label>
        <Input id="add-sn" v-model="sn" maxlength="100" class="font-mono max-md:h-10 max-md:text-base" placeholder="铭牌上的序列号，不填用资产编码" data-testid="dev-sn" /></div>
    </template>
    <div v-else class="sm:col-span-2" data-testid="idle-pick"><span :class="label">闲置硬件（本项目服务商名下、已分配的同型号）</span>
      <Select v-model="asset" :disabled="!model || !assets.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="闲置硬件" data-testid="pick-asset"><SelectValue :placeholder="!model ? '先选型号' : assetsLoaded && !assets.length ? '没有闲置的同型号硬件' : '选硬件'" /></SelectTrigger>
        <SelectContent><SelectItem v-for="a in assets" :key="a.id" :value="String(a.id)" class="max-md:min-h-10"><span class="font-mono">{{ a.asset_code }}</span><span v-if="a.sn && a.sn !== a.asset_code" class="text-muted-foreground"> · {{ a.sn }}</span></SelectItem></SelectContent></Select>
      <Input v-if="model && (assetsMore || assetQ)" v-model="assetQ" class="mt-1.5 h-8 font-mono text-xs max-md:h-10 max-md:text-base" placeholder="搜资产编码或铭牌序列号" aria-label="搜索硬件" data-testid="asset-q" />
      <p v-if="assetsMore" class="mt-1 text-xs text-amber-700 dark:text-amber-400" data-testid="assets-more">硬件太多（共 {{ assetsTotal }} 台，只列前 {{ assets.length }} 台），输入资产编码缩小范围</p></div>
    <div v-if="!direct" class="sm:col-span-2 -mt-1">
      <Button type="button" variant="link" class="h-10 px-0 text-xs md:h-auto" data-testid="toggle-idle" @click="idle = !idle">{{ idle ? '不用闲置硬件，按型号新建' : '从闲置硬件选（把移出后闲置的硬件装回去）' }}</Button></div>
  </div>

  <div class="grid grid-cols-1 gap-3 border-t pt-4 sm:grid-cols-2">
    <div><span :class="label">位号</span><Input v-model="code" class="font-mono max-md:h-10 max-md:text-base" placeholder="如 meter-c2" aria-label="位号" data-testid="dev-code" /></div>
    <div><span :class="label">名称</span><Input v-model="name" class="max-md:h-10 max-md:text-base" placeholder="如 2 号机电表" aria-label="名称" data-testid="dev-name" /></div>
    <template v-if="gateway">
      <div><span :class="label">总线（{{ gateway }}）</span>
        <Select v-model="bus"><SelectTrigger class="w-full max-md:h-10!" aria-label="总线" data-testid="pick-bus"><SelectValue placeholder="选总线" /></SelectTrigger>
          <SelectContent><SelectItem v-for="b in buses" :key="b.code" :value="b.code" class="max-md:min-h-10">{{ b.code }} · {{ DRIVER[b.driver] || b.driver }}</SelectItem></SelectContent></Select></div>
      <div v-if="profOpts.length || profErr" class="sm:col-span-2" data-testid="uc100-pick"><span :class="label">接法</span>
        <Select v-model="prof" :disabled="!profOpts.length"><SelectTrigger class="w-full max-md:h-10!" aria-label="接法" data-testid="pick-profile"><SelectValue placeholder="选接法" /></SelectTrigger>
          <SelectContent><SelectItem v-for="o in profOpts" :key="o.value" :value="o.value" class="max-md:min-h-10">{{ o.label }}</SelectItem></SelectContent></Select>
        <p v-if="profErr" class="mt-1 text-xs text-destructive" role="alert">点表没取到（{{ profErr }}），关掉重开再试</p>
        <p v-else-if="cFields.some((f) => f.slot)" class="mt-1 text-xs text-muted-foreground">同一个 UC100 上的几块表各添加一次：DevEUI 填同一个，第几块选不同的。UC100 里的通道也要按这个顺序配</p></div>
      <div v-for="f in cFields" :key="f.key"><span :class="label">{{ f.label }}</span>
        <Uc100Slot v-if="f.slot" v-model="conn[f.key]" />
        <Input v-else v-model="conn[f.key]" :type="f.type || 'text'" :class="['max-md:h-10 max-md:text-base', f.type === 'number' ? 'tabular-nums' : 'font-mono']" :placeholder="f.placeholder" :aria-label="f.label" :data-testid="f.key === 'unit_id' ? 'dev-unit' : `dev-conn-${f.key}`"
          :aria-invalid="conn[f.key] != null && conn[f.key] !== '' && !!cErrs[f.key]" />
        <span v-if="conn[f.key] != null && conn[f.key] !== '' && cErrs[f.key]" class="mt-1 block text-xs text-destructive">{{ cErrs[f.key] }}</span></div>
    </template>
  </div>
</template>
