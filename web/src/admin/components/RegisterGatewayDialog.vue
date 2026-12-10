<script setup>
// 登记网关（二期第 13 段，只有平台管理员）：选项目（站）、填名称 → POST /api/admin/gateways。
// P1-10 去 SN：不用先在设备库录网关资产。平台生成编号（KD-GW- 加 6 位，库里存小写），同一事务建好台账；
// 成功后对话框不关，大字显示接口给的 display_code（大写，前端不自己拼）供贴标，点「完成」再去详情生成开通包。
// 次要入口「从已有网关资产登记」：选一台在库 / 已分配的网关资产（asset_id），网关编号 = 它的资产编码（后端定）。
// 项目下拉（P1-08）：只列已签合同和已交付的项目——/api/admin/projects?view=brief&stage=signed,delivered，打开时按页取全；跟进阶段的项目要先「标记已签合同」。
// 配置来源：服务端 CONFIG_PUSH 开（网关列表 config_push=true）时默认「平台管理（db）」、可改选「本机 YAML」；关时只能 yaml。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import Combobox from '@/components/form/Combobox.vue'
import CopyCode from './CopyCode.vue'
import { api, errText } from '../api.js'
import { DIALOG_TOUCH } from '../devcfg.js'
import { GATEWAY_STAGES } from '../stage.js'

const props = defineProps({ open: Boolean, configPush: Boolean })
const emit = defineEmits(['update:open', 'created'])
const blank = () => ({ station_id: '', asset_id: '', name: '', config_source: props.configPush ? 'db' : 'yaml' })
const f = ref(blank()), assets = ref(null), stations = ref([]), busy = ref(false), err = ref(''), fromAsset = ref(false), done = ref(null)
// 加载失败各提示各的（项目 / 网关资产），跟提交报错分开放，切次要入口清提交报错时不把「项目加载失败」也清掉
const projErr = ref(''), assetErr = ref('')
const errMsg = computed(() => [projErr.value, assetErr.value, err.value].filter(Boolean).join('；'))
let openSeq = 0
watch(() => props.open, async (o) => {
  if (!o) return
  f.value = blank(); err.value = ''; projErr.value = ''; assetErr.value = ''; fromAsset.value = false; done.value = null; assets.value = null
  // 项目下拉打开时自己按页取全（P1-08）；网关资产不在这里拉（P1-10：只有点次要入口才拉）
  const seq = ++openSeq
  try {
    const out = []; for (let page = 1; ; page++) { const r = await api.projects({ view: 'brief', stage: GATEWAY_STAGES, page, page_size: 100 }); out.push(...r.items); if (r.items.length < 100) break }
    if (seq === openSeq) stations.value = out
  } catch (e) { if (seq === openSeq) { stations.value = []; projErr.value = `项目加载失败（${errText(e)}）` } }
})
// 网关资产只在点了次要入口时才拉。服务端按类别 + 状态筛（Codex 必修 2：不能先取一页再本地过滤）
async function loadAssets() {
  const all = async (status) => { const out = []; for (let page = 1; ; page++) { const r = await api.assets({ category: 'edge_gateway', status, page, page_size: 100 }); out.push(...r.items); if (r.items.length < 100) break } return out }
  assetErr.value = ''
  try { assets.value = (await Promise.all(['in_stock', 'allocated'].map(all))).flat() }
  catch (e) { assets.value = []; assetErr.value = `网关资产加载失败（${errText(e)}）` }
}
function toggleAsset() { fromAsset.value = !fromAsset.value; f.value.asset_id = ''; err.value = ''; if (!fromAsset.value) assetErr.value = ''; if (fromAsset.value && !assets.value) loadAssets() }
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const assetOpts = computed(() => (assets.value || []).map((a) => ({ value: String(a.id), label: a.asset_code, hint: [a.sn !== a.asset_code && a.sn, a.model?.name].filter(Boolean).join(' · ') })))
const ready = computed(() => f.value.station_id && f.value.name.trim() && (!fromAsset.value || f.value.asset_id))
const code = computed(() => done.value?.display_code || done.value?.id || '')
async function submit() {
  busy.value = true; err.value = ''
  try {
    const g = await api.registerGateway({ station_id: Number(f.value.station_id), ...(fromAsset.value ? { asset_id: Number(f.value.asset_id) } : {}), name: f.value.name.trim(),
      config_source: props.configPush ? f.value.config_source : 'yaml' })
    done.value = g
  } catch (e) { err.value = errText(e) } finally { busy.value = false }
}
// 关对话框：登记成功过就通知列表（刷新并打开新网关的面板），不管是点「完成」还是右上角关掉
// 登记请求在路上时不让关（Esc、点外面、右上角、取消都不行）：关了的话成功也看不到编号，容易以为没登记上又登一次
function close() { if (busy.value) return; const g = done.value; emit('update:open', false); if (g) { done.value = null; emit('created', g) } }
const field = 'flex flex-col gap-1.5'
</script>

<template>
  <Dialog :open="open" @update:open="(o) => (o ? emit('update:open', true) : close())">
    <DialogContent :class="['max-h-[92vh] overflow-y-auto sm:max-w-md', DIALOG_TOUCH]" data-testid="gw-register">
      <template v-if="done">
        <DialogHeader><DialogTitle>网关已登记</DialogTitle>
          <DialogDescription>把下面的网关编号贴在机壳上（现场报号、扫码都用它）。下一步去网关详情生成开通包。</DialogDescription></DialogHeader>
        <div class="flex flex-col items-center gap-1 rounded-md border bg-muted/40 px-4 py-5" data-testid="gw-reg-done">
          <span class="text-xs text-muted-foreground">网关编号</span>
          <div class="flex items-center gap-1"><span class="font-mono text-2xl font-semibold tracking-wider break-all" data-testid="gw-reg-code">{{ code }}</span><CopyCode :value="code" label="网关编号" class="max-md:size-10" /></div>
          <span class="text-sm text-muted-foreground [overflow-wrap:anywhere]">{{ done.name }}</span>
        </div>
        <DialogFooter><Button class="max-md:h-10" data-testid="gw-reg-finish" @click="close">完成</Button></DialogFooter>
      </template>
      <template v-else>
        <DialogHeader><DialogTitle>登记网关</DialogTitle>
          <DialogDescription>网关编号由平台生成（KD-GW- 加 6 位），同时是 MQTT 账号名，登记成功后显示出来供贴标。登记后去详情生成开通包。</DialogDescription></DialogHeader>
        <div class="flex flex-col gap-3 text-sm">
          <label :class="field">所属项目（站）<Combobox v-model="f.station_id" :options="projOpts" placeholder="选择项目" search-placeholder="搜索项目或站码…" empty="没有已签合同或已交付的项目（跟进阶段的项目要先在项目详情「标记已签合同」）" class="max-md:h-10" data-testid="gw-reg-station" />
            <span class="text-xs text-muted-foreground">只列已签合同和已交付的项目。</span></label>
          <label :class="field">名称<Input v-model="f.name" maxlength="60" placeholder="如：1 号站房网关" class="max-md:h-10" data-testid="gw-reg-name" /></label>
          <div v-if="fromAsset" :class="field" data-testid="gw-reg-asset-field">
            <label :class="field">已有的网关资产<Combobox v-model="f.asset_id" :options="assetOpts" :placeholder="assets ? '选择网关资产' : '加载中…'" search-placeholder="搜索资产编码或序列号…" empty="没有可用的网关资产（类别 edge_gateway，在库或已分配）" class="max-md:h-10" data-testid="gw-reg-asset" /></label>
            <span class="text-xs text-muted-foreground">网关编号用这台资产的资产编码。</span>
          </div>
          <div class="-mt-1"><Button type="button" variant="link" class="h-10 px-0 text-xs md:h-auto" data-testid="gw-reg-toggle-asset" @click="toggleAsset">{{ fromAsset ? '不用已有资产，由平台生成编号' : '从已有网关资产登记' }}</Button></div>
          <fieldset class="flex flex-col gap-1.5" data-testid="gw-reg-source"><legend class="mb-1.5">配置来源</legend>
            <div class="flex flex-wrap gap-x-4">
              <label class="flex min-h-10 items-center gap-1.5 md:min-h-8" :class="!configPush && 'text-muted-foreground'"><input v-model="f.config_source" type="radio" value="db" :disabled="!configPush" data-testid="gw-reg-src-db" />平台管理（db）</label>
              <label class="flex min-h-10 items-center gap-1.5 md:min-h-8"><input v-model="f.config_source" type="radio" value="yaml" data-testid="gw-reg-src-yaml" />本机 YAML</label>
            </div>
            <span v-if="!configPush" class="text-xs text-muted-foreground">配置下发未开启（CONFIG_PUSH=0），只能选本机 YAML</span>
          </fieldset>
          <p v-if="errMsg" role="alert" class="text-destructive [overflow-wrap:anywhere]" data-testid="gw-reg-err">{{ errMsg }}</p>
        </div>
        <DialogFooter>
          <Button variant="outline" class="max-md:h-10" :disabled="busy" data-testid="gw-reg-cancel" @click="close">取消</Button>
          <Button class="max-md:h-10" :disabled="!ready || busy" data-testid="gw-reg-ok" @click="submit">{{ busy ? '登记中…' : '登记' }}</Button>
        </DialogFooter>
      </template>
    </DialogContent>
  </Dialog>
</template>
