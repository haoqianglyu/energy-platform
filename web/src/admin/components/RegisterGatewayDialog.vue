<script setup>
// 登记网关（二期第 13 段，只有平台管理员）：选项目（站）、选设备库里类别 edge_gateway 的资产（编号 / SN）、填名称 → POST /api/admin/gateways。
// 网关编号 gw-<6 位> 由服务端生成；登记后是「已登记未开通」，去详情面板生成开通包。
// 项目下拉（P1-08）：只列已签合同和已交付的项目——/api/admin/projects?view=brief&stage=signed,delivered，打开时按页取全；跟进阶段的项目要先「标记已签合同」。
// 配置来源：服务端 CONFIG_PUSH 开（网关列表 config_push=true）时默认「平台管理（db）」、可改选「本机 YAML」；关时只能 yaml。
import { ref, computed, watch } from 'vue'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import Combobox from '@/components/form/Combobox.vue'
import { api, errText } from '../api.js'
import { GATEWAY_STAGES } from '../stage.js'

const props = defineProps({ open: Boolean, configPush: Boolean })
const emit = defineEmits(['update:open', 'created'])
const blank = () => ({ station_id: '', asset_id: '', name: '', config_source: props.configPush ? 'db' : 'yaml' })
const f = ref(blank()), assets = ref([]), stations = ref([]), busy = ref(false), err = ref('')
watch(() => props.open, async (o) => {
  if (!o) return
  f.value = blank(); err.value = ''
  // 服务端按类别 + 状态筛（Codex 必修 2：不能先取一页再本地过滤）
  const all = async (status) => { const out = []; for (let page = 1; ; page++) { const r = await api.assets({ category: 'edge_gateway', status, page, page_size: 100 }); out.push(...r.items); if (r.items.length < 100) break } return out }
  const projects = async () => { const out = []; for (let page = 1; ; page++) { const r = await api.projects({ view: 'brief', stage: GATEWAY_STAGES, page, page_size: 100 }); out.push(...r.items); if (r.items.length < 100) break } return out }
  const [a, p] = await Promise.allSettled([Promise.all(['in_stock', 'allocated'].map(all)), projects()])
  assets.value = a.status === 'fulfilled' ? a.value.flat() : []
  stations.value = p.status === 'fulfilled' ? p.value : []
  err.value = [a.status === 'rejected' && `网关资产加载失败（${errText(a.reason)}）`, p.status === 'rejected' && `项目加载失败（${errText(p.reason)}）`].filter(Boolean).join('；')
})
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const assetOpts = computed(() => assets.value.map((a) => ({ value: String(a.id), label: a.asset_code, hint: [a.sn, a.model?.name].filter(Boolean).join(' · ') })))
const ready = computed(() => f.value.station_id && f.value.asset_id && f.value.name.trim())
async function submit() {
  busy.value = true; err.value = ''
  try {
    const g = await api.registerGateway({ station_id: Number(f.value.station_id), asset_id: Number(f.value.asset_id), name: f.value.name.trim(),
      config_source: props.configPush ? f.value.config_source : 'yaml' })
    emit('created', g); emit('update:open', false)
  } catch (e) { err.value = errText(e) } finally { busy.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="sm:max-w-md" data-testid="gw-register">
      <DialogHeader><DialogTitle>登记网关</DialogTitle>
        <DialogDescription>网关编号由平台生成（gw- 加 6 位），同时是 MQTT 账号名。登记后去详情生成开通包。</DialogDescription></DialogHeader>
      <div class="flex flex-col gap-3 text-sm">
        <label class="flex flex-col gap-1.5">所属项目（站）<Combobox v-model="f.station_id" :options="projOpts" placeholder="选择项目" search-placeholder="搜索项目或站码…" empty="没有已签合同或已交付的项目（跟进阶段的项目要先在项目详情「标记已签合同」）" data-testid="gw-reg-station" />
          <span class="text-xs text-muted-foreground">只列已签合同和已交付的项目。</span></label>
        <label class="flex flex-col gap-1.5">设备库编号 / SN<Combobox v-model="f.asset_id" :options="assetOpts" placeholder="选择网关资产" search-placeholder="搜索编号或 SN…" empty="设备库里没有可用的网关资产（类别 edge_gateway，在库或已分配）" data-testid="gw-reg-asset" /></label>
        <label class="flex flex-col gap-1.5">名称<Input v-model="f.name" maxlength="60" placeholder="如：1 号站房网关" data-testid="gw-reg-name" /></label>
        <fieldset class="flex flex-col gap-1.5" data-testid="gw-reg-source"><legend class="mb-1.5">配置来源</legend>
          <div class="flex gap-4">
            <label class="flex items-center gap-1.5" :class="!configPush && 'text-muted-foreground'"><input v-model="f.config_source" type="radio" value="db" :disabled="!configPush" data-testid="gw-reg-src-db" />平台管理（db）</label>
            <label class="flex items-center gap-1.5"><input v-model="f.config_source" type="radio" value="yaml" data-testid="gw-reg-src-yaml" />本机 YAML</label>
          </div>
          <span v-if="!configPush" class="text-xs text-muted-foreground">配置下发未开启（CONFIG_PUSH=0），只能选本机 YAML</span>
        </fieldset>
        <p v-if="err" role="alert" class="text-destructive" data-testid="gw-reg-err">{{ err }}</p>
      </div>
      <DialogFooter>
        <Button variant="outline" @click="emit('update:open', false)">取消</Button>
        <Button :disabled="!ready || busy" data-testid="gw-reg-ok" @click="submit">{{ busy ? '登记中…' : '登记' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
